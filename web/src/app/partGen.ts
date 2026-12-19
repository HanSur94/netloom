// Part generator pane: a name and a datasheet (link, PDF or pinout image) ->
// extraction log -> editable pin table and package -> symbol and footprint
// preview -> save into the project library.

import { ApiError, partGenBundle, partGenPreview, partGenSave, partGenStatus, startPartGen } from "../api/client";
import type { PartDims, PartDraft, PartGenLog, PartGenPreview } from "../api/types";
import { symbolSvg } from "../sch/symbolSvg";
import { footprintSvg } from "./fpBrowser";
import { esc, options } from "./libStage";
import { addPin, bannerText, canSave, dimSource, DimField, DraftOrigin, editDim, editPin, guessNote, hasPageData, mergeLog, pinCount, PIN_TYPES, PinField, pinPage, removePin, requestDraft, setPackage, startRequest } from "./partGenModel";

export interface PartGenHost {
  toast(text: string, bad?: boolean): void;
  /** A part was saved: the library lists changed. */
  saved(libId: string): void;
}

const MAX_FILE = 20 * 1024 * 1024;

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error("could not read the file"));
    r.onload = () => resolve(String(r.result).split(",", 2)[1] ?? "");
    r.readAsDataURL(file);
  });
}

function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const EXPORT_HINT = "For the Altium Import Wizard or the Fusion Electronics KiCad importer.";

export class PartGenPane {
  private draft: PartDraft | null = null;
  private log: PartGenLog[] = [];
  private view: PartGenPreview | null = null;
  private busy = false;
  private failed = "";
  private note = "";
  /** The part saved last, while the draft is unchanged: offers the bundle download. */
  private savedSymbol = "";
  private exporting = false;
  private exportError = "";
  private seq = 0;
  private timer = 0;
  private origin: DraftOrigin | null = null;

  constructor(private el: HTMLElement, private host: PartGenHost) {
    el.innerHTML = `
      <div class="pg-form">
        <label>Part name <input name="part" class="mono" spellcheck="false" placeholder="NE555" maxlength="80"></label>
        <label class="grow">Datasheet link <input name="url" class="mono" spellcheck="false" placeholder="https://… .pdf"></label>
        <label>or a PDF / pinout image <input name="file" type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"></label>
        <button class="btn primary" data-act="start">Read datasheet</button>
        <button class="btn" data-act="blank" title="Start with an empty pin table">Empty part</button>
      </div>
      <div class="pg-grid">
        <section class="pg-log" aria-live="polite"><h3>Progress</h3><ol></ol><p class="hint" data-fail></p></section>
        <section class="pg-table"></section>
        <section class="pg-view"><h3>Symbol</h3><div class="pg-svg" data-sym></div><h3>Footprint</h3><div class="pg-svg dark" data-fp></div></section>
      </div>`;
    el.addEventListener("click", (e) => void this.onClick(e));
    el.addEventListener("change", (e) => this.onChange(e));
    this.render();
  }

  private q<T extends HTMLElement>(sel: string): T {
    return this.el.querySelector(sel) as T;
  }

  private async onClick(e: Event): Promise<void> {
    const t = (e.target as HTMLElement).closest<HTMLElement>("[data-act]");
    if (!t) return;
    const act = t.dataset.act;
    if (act === "start") await this.start();
    else if (act === "blank") {
      this.draft = { part: this.q<HTMLInputElement>("input[name=part]").value.trim() || "NEW_PART", package: "SOIC-8", pins: [] };
      this.origin = null;
      this.view = null;
      this.log = [];
      this.failed = "";
      this.changed();
    } else if (act === "bundle") await this.download();
    else if (act === "add" && this.draft) {
      this.draft = addPin(this.draft);
      this.changed();
    } else if (act === "del" && this.draft) {
      this.draft = removePin(this.draft, Number(t.dataset.row));
      this.changed();
    } else if (act === "save") await this.save();
  }

  private onChange(e: Event): void {
    const t = e.target as HTMLInputElement | HTMLSelectElement;
    if (!this.draft || !t.dataset.f) return;
    const field = t.dataset.f;
    if (t.dataset.row !== undefined) this.draft = editPin(this.draft, Number(t.dataset.row), field as PinField, t.value);
    else if (field === "part") this.draft = { ...this.draft, part: t.value.trim() };
    else if (field === "package") this.draft = setPackage(this.draft, t.value.trim());
    else this.draft = editDim(this.draft, this.view?.dims, field as DimField, t.value);
    this.changed();
  }

  private async start(): Promise<void> {
    if (this.busy) return;
    const part = this.q<HTMLInputElement>("input[name=part]").value;
    const url = this.q<HTMLInputElement>("input[name=url]").value;
    const picked = this.q<HTMLInputElement>("input[name=file]").files?.[0] ?? null;
    let file: { name: string; data: string } | null = null;
    if (picked) {
      if (picked.size > MAX_FILE) return this.fail("the file is over 20 MB");
      try {
        file = { name: picked.name, data: await readBase64(picked) };
      } catch (err) {
        return this.fail(String(err instanceof Error ? err.message : err));
      }
    }
    const req = startRequest(part, url, file);
    if (typeof req === "string") return this.fail(req);
    this.busy = true;
    this.draft = null;
    this.origin = null;
    this.view = null;
    this.failed = "";
    this.note = "";
    this.savedSymbol = "";
    this.exportError = "";
    this.log = [];
    this.render();
    try {
      const { job } = await startPartGen(req);
      for (;;) {
        const st = await partGenStatus(job);
        this.log = mergeLog(this.log, st.log);
        if (st.status === "running") {
          this.renderLog();
          await new Promise((r) => setTimeout(r, 400));
          continue;
        }
        if (st.status === "failed") this.failed = st.reason || "extraction failed";
        else this.draft = st.draft ?? null;
        break;
      }
    } catch (err) {
      this.failed = err instanceof ApiError ? err.message : String(err);
    }
    this.busy = false;
    if (this.draft) this.changed();
    else this.render();
  }

  /** Show a finished draft from outside (the agent). `origin` adds the banner; the draft's own page data fills the page column. */
  load(draft: PartDraft, origin: DraftOrigin | null = null): void {
    this.draft = draft;
    this.origin = origin;
    this.view = null;
    this.log = [];
    this.failed = "";
    this.busy = false;
    this.changed();
  }

  private fail(text: string): void {
    this.failed = text;
    this.render();
  }

  /** The draft changed: redraw the table now and ask for a fresh preview. */
  private changed(): void {
    this.note = "";
    this.savedSymbol = "";
    this.exportError = "";
    this.render();
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.preview(), 150);
  }

  private async preview(): Promise<void> {
    if (!this.draft) return;
    const ticket = ++this.seq;
    try {
      const view = await partGenPreview(requestDraft(this.draft));
      if (ticket !== this.seq) return;
      this.view = view;
    } catch (err) {
      if (ticket !== this.seq) return;
      this.view = { errors: [err instanceof ApiError ? err.message : String(err)], warnings: [], symbol: null, footprint: null, package: "", dims_source: "" };
    }
    this.render();
  }

  private async save(): Promise<void> {
    if (!this.draft || !canSave({ busy: this.busy, draft: this.draft, errors: this.view?.errors ?? [] })) return;
    this.busy = true;
    this.render();
    try {
      const out = await partGenSave(requestDraft(this.draft));
      this.note = `Saved as ${out.lib_id} with footprint ${out.footprint}.`;
      this.savedSymbol = out.lib_id.slice(out.lib_id.indexOf(":") + 1);
      this.exportError = "";
      this.host.toast(`part saved: ${out.lib_id}`);
      this.host.saved(out.lib_id);
    } catch (err) {
      this.note = "";
      this.savedSymbol = "";
      this.failed = `Not saved: ${err instanceof ApiError ? err.message : err}`;
    }
    this.busy = false;
    this.render();
  }

  private async download(): Promise<void> {
    const symbol = this.savedSymbol;
    if (!symbol || this.exporting) return;
    this.exporting = true;
    this.exportError = "";
    this.render();
    try {
      const { blob, filename } = await partGenBundle(symbol);
      saveBlob(blob, filename);
      this.host.toast(`bundle downloaded: ${filename}`);
    } catch (err) {
      this.exportError = err instanceof ApiError ? err.message : String(err);
    }
    this.exporting = false;
    this.render();
  }

  private exportRow(): string {
    if (!this.savedSymbol) return "";
    const hint = this.exporting ? `Preparing ${this.savedSymbol}-bundle.zip…` : this.exportError ? `Download failed: ${this.exportError}` : EXPORT_HINT;
    return `<div class="pg-export" data-export>
        <button class="btn${this.exporting ? " busy" : ""}" data-act="bundle"${this.exporting ? ' aria-disabled="true" aria-busy="true"' : ""}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>Download for other tools</button>
        <span class="hint${this.exportError && !this.exporting ? " bad" : ""}" data-export-hint>${esc(hint)}</span>
      </div>`;
  }

  private renderLog(): void {
    this.q("ol").innerHTML = this.log.map((r) => `<li class="${r.step === "failed" ? "bad" : r.step === "done" ? "ok" : ""}">${esc(r.text)}</li>`).join("")
      + (this.busy ? `<li class="run">working…</li>` : "");
    const fail = this.q("[data-fail]");
    fail.textContent = this.failed;
    fail.classList.toggle("bad", !!this.failed);
  }

  private dimsShown(): PartDims {
    return { ...(this.view?.dims ?? {}), ...(this.draft?.dims?.override ? this.draft.dims : {}) };
  }

  private render(): void {
    this.renderLog();
    this.q<HTMLButtonElement>("[data-act=start]").disabled = this.busy;
    const table = this.q(".pg-table");
    const d = this.draft;
    if (!d) {
      table.innerHTML = `<h3>Pins and package</h3><p class="hint">${this.busy ? "Reading the datasheet…" : "Enter a part name and a datasheet, or start with an empty part. The pin table appears here; nothing is saved until you press Save."}</p>`;
      this.q("[data-sym]").innerHTML = "";
      this.q("[data-fp]").innerHTML = "";
      return;
    }
    const dims = this.dimsShown();
    const src = (f: DimField) => (dimSource(d, f) ? ` <small class="pg-src">${esc(dimSource(d, f))}</small>` : "");
    const num = (f: DimField, v: number | null | undefined, label: string, step = "0.01") =>
      `<label>${label}${src(f)}<input data-f="${f}" type="number" min="0" step="${step}" value="${v ?? ""}"></label>`;
    const paged = hasPageData(d);
    const errors = this.view?.errors ?? [];
    const warnings = this.view?.warnings ?? [];
    const source = this.draft?.dims?.override ? "your values" : this.view?.dims_source === "table" ? `standard values for ${this.view.package}` : this.view?.dims_source === "data" ? "from the datasheet" : "";
    table.innerHTML = `
      ${this.origin ? `<p class="pg-banner" role="status">${esc(bannerText(this.origin))}</p>` : ""}
      <h3>Pins and package</h3>
      <div class="pg-meta">
        <label>Name<input data-f="part" class="mono" spellcheck="false" value="${esc(d.part)}"></label>
        <label>Package<input data-f="package" class="mono" spellcheck="false" value="${esc(d.package ?? "")}" placeholder="SOIC-8"></label>
      </div>
      ${guessNote(d) ? `<p class="pg-guess" role="status">${esc(guessNote(d))}</p>` : ""}
      <table class="pg-pins"><caption>Pins <span class="mono" data-pin-count>${esc(pinCount(d))}</span></caption><thead><tr><th>No.</th><th>Name</th><th>Type</th>${paged ? "<th>Page</th>" : ""}<th></th></tr></thead><tbody>
        ${d.pins.map((p, i) => `<tr${p.guess ? ' class="guess"' : ""}>
          <td><input data-row="${i}" data-f="number" type="number" min="1" step="1" value="${p.number}" aria-label="Pin number"></td>
          <td><input data-row="${i}" data-f="name" class="mono" spellcheck="false" value="${esc(p.name)}" aria-label="Pin name"></td>
          <td><select data-row="${i}" data-f="type" aria-label="Pin type"${p.guess ? ' title="The datasheet does not state this type: it is a guess. Choose a type to confirm it."' : ""}>${options(PIN_TYPES, p.type)}</select>${p.guess ? '<span class="pg-q" aria-label="guessed">?</span>' : ""}</td>
          ${paged ? `<td class="pg-page">${esc(pinPage(d, p))}</td>` : ""}
          <td><button class="x" data-act="del" data-row="${i}" title="Remove pin ${p.number}" aria-label="Remove pin ${p.number}">×</button></td></tr>`).join("")}
      </tbody></table>
      <button class="btn sm" data-act="add">Add pin</button>
      <h4>Package dimensions <span class="hint">${esc(source)}</span></h4>
      <div class="pg-dims">
        <label>Layout${src("layout")}<select data-f="layout">${options(["single", "dual", "quad"], dims.layout ?? "single", (v) => ({ single: "one row", dual: "two rows", quad: "four sides" })[v] ?? v)}</select></label>
        ${num("pad_count", dims.pad_count, "Pads", "1")}
        ${num("pitch_mm", dims.pitch_mm, "Pitch (mm)")}
        ${num("pad_w", dims.pad_size_mm?.[0], "Pad length (mm)")}
        ${num("pad_h", dims.pad_size_mm?.[1], "Pad width (mm)")}
        ${num("body_w", dims.body_size_mm?.[0], "Body width (mm)")}
        ${num("body_h", dims.body_size_mm?.[1], "Body length (mm)")}
        ${num("row_span_mm", dims.row_span_mm, "Row distance (mm)")}
        <label>Mounting${src("smd")}<select data-f="smd">${options(["true", "false"], String(dims.smd ?? true), (v) => (v === "true" ? "SMD" : "through-hole"))}</select></label>
      </div>
      <ul class="lib-findings" data-findings>
        ${errors.map((t) => `<li class="bad"><span>Error</span>${esc(t)}</li>`).join("")}
        ${warnings.map((t) => `<li class="warn"><span>Warning</span>${esc(t)}</li>`).join("")}
      </ul>
      <div class="actions">
        <button class="btn primary" data-act="save"${canSave({ busy: this.busy, draft: d, errors }) && this.view ? "" : " disabled"}>Save to project library</button>
        <span class="hint" data-note>${esc(this.note || (errors.length ? "Fix the errors to save." : ""))}</span>
      </div>
      ${this.exportRow()}`;
    this.q("[data-sym]").innerHTML = this.view?.symbol ? symbolSvg(this.view.symbol, { value: d.part }) : "";
    this.q("[data-fp]").innerHTML = this.view?.footprint ? footprintSvg(this.view.footprint) : "";
  }
}
