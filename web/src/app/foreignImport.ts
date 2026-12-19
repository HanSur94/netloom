// Import a design from another EDA tool (EAGLE, Altium, EasyEDA): pick the
// board and schematic files (or name a path on this machine), KiCad converts
// them into a new <name>-kicad folder next to the source, and the report with
// KiCad's warnings is shown before the copy is opened as a project.

import { ApiError, importForeign, openProject } from "../api/client";
import type { ForeignReport } from "../api/client";
import { fileBase64 } from "./partImport";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const FOREIGN_ACCEPT = ".brd,.sch,.pro,.kicad_pro,.kicad_pcb,.lib,.mod,.PcbDoc,.SchDoc,.pcbdoc,.schdoc,.json,.epro,.zip";
export const FOREIGN_MAX = 24 * 1024 * 1024;

/** Plain-language lines of an import report, the important ones first. */
export function reportLines(r: ForeignReport): { text: string; level: "ok" | "warn" }[] {
  const out: { text: string; level: "ok" | "warn" }[] = [];
  for (const [kind, d] of Object.entries(r.documents)) {
    const src = d.source.split("/").pop();
    if (d.output) out.push({ text: `${kind}: ${src} → ${d.output}${d.warnings.length ? ` (${d.warnings.length} warning${d.warnings.length === 1 ? "" : "s"})` : ""}`, level: d.warnings.length ? "warn" : "ok" });
    else out.push({ text: `${kind}: ${src} was not converted${d.skipped ? ` (${d.skipped})` : ""}`, level: "warn" });
  }
  for (const m of r.missing) out.push({ text: `no ${m} file was given, so the project has none`, level: "warn" });
  return out;
}

export interface ForeignImportHost {
  toast(text: string, bad?: boolean): void;
}

export class ForeignImportDialog {
  private el: HTMLElement;
  private busy = false;
  private done: { project_dir: string } | null = null;

  constructor(parent: HTMLElement, private host: ForeignImportHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "foreign-import";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg fimp" role="dialog" aria-modal="true" aria-label="Import from another EDA tool" tabindex="-1">
      <div class="dlg-head"><b>Import from EAGLE, Altium, EasyEDA or KiCad 5</b><button class="close" data-close title="Close (Esc)">×</button></div>
      <div class="fi-body">
        <p class="sub">KiCad converts the design and writes a KiCad copy into a new folder next to the source. The original is not changed.</p>
        <label class="row"><span>Files</span><input type="file" name="files" multiple accept="${FOREIGN_ACCEPT}"></label>
        <p class="sub">Pick the board and its schematic together (EAGLE .brd + .sch, Altium .PcbDoc + .SchDoc, an EasyEDA export).<br>For a KiCad 5 project, pick the <b class="mono">.pro</b> together with its <b class="mono">.sch</b>, <b class="mono">.kicad_pcb</b> and library files (<b class="mono">.lib</b>, <b class="mono">.mod</b>).</p>
        <label class="row"><span>or path</span><input name="path" class="mono" spellcheck="false" placeholder="~/Documents/old-design/board.brd"></label>
        <div class="fi-report" aria-live="polite"></div>
      </div>
      <div class="dlg-foot"><span class="spacer"></span><button class="btn" data-close>Close</button><button class="btn primary" data-run>Import</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      if (t.closest("[data-run]")) void this.run();
    });
    this.el.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") this.close();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    this.done = null;
    this.el.hidden = false;
    (this.el.querySelector(".fi-report") as HTMLElement).innerHTML = "";
    (this.el.querySelector("[data-run]") as HTMLButtonElement).textContent = "Import";
    (this.el.querySelector(".dlg") as HTMLElement).focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private async run(): Promise<void> {
    if (this.busy) return;
    const report = this.el.querySelector(".fi-report") as HTMLElement;
    const btn = this.el.querySelector("[data-run]") as HTMLButtonElement;
    if (this.done) {
      // second press: open the converted project
      try {
        await openProject(this.done.project_dir);
        location.href = `${location.pathname}?view=sch`;
      } catch (err) {
        this.host.toast(`open project: ${err instanceof Error ? err.message : err}`, true);
      }
      return;
    }
    const files = [...((this.el.querySelector("input[name=files]") as HTMLInputElement).files ?? [])];
    const path = (this.el.querySelector("input[name=path]") as HTMLInputElement).value.trim();
    if (!files.length && !path) {
      report.innerHTML = '<p class="err">Pick the design files or give a path.</p>';
      return;
    }
    if (files.reduce((n, f) => n + f.size, 0) > FOREIGN_MAX) {
      report.innerHTML = `<p class="err">The files are larger than ${FOREIGN_MAX / 1024 / 1024} MB together.</p>`;
      return;
    }
    this.busy = true;
    btn.disabled = true;
    report.innerHTML = '<p class="sub">KiCad is converting the design…</p>';
    try {
      const body = files.length ? { files: await Promise.all(files.map(async (f) => ({ name: f.name, data: await fileBase64(f) }))) } : { path };
      const out = await importForeign(body);
      this.done = out;
      const lines = reportLines(out.report);
      report.innerHTML = `<h3>${esc(out.format)} design converted</h3><p class="mono sub">${esc(out.project_dir)}</p>
        <ul class="fi-lines">${lines.map((l) => `<li class="${l.level === "warn" ? "warn" : ""}">${esc(l.text)}</li>`).join("")}</ul>
        ${out.report.warnings.length ? `<details${out.report.warnings.length <= 8 ? " open" : ""}><summary>${out.report.warnings.length} warning${out.report.warnings.length === 1 ? "" : "s"} from KiCad</summary><ul class="fi-warn">${out.report.warnings.slice(0, 200).map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>` : '<p class="sub">KiCad reported no warnings.</p>'}
        <p class="sub">The report is also saved as import-report.json in the new folder.</p>`;
      btn.textContent = "Open the KiCad project";
    } catch (err) {
      report.innerHTML = `<p class="err">${esc(err instanceof ApiError ? err.message : err instanceof Error ? err.message : err)}</p>`;
    } finally {
      this.busy = false;
      btn.disabled = false;
    }
  }
}
