// Parts drawer: search JLCPCB/LCSC (EasyEDA CAD), DigiKey and the KiCad
// libraries; the selected result is previewed beside the list (photos,
// schematic symbol, footprint, attributes, prices, stock, links); "Add"
// imports the part when needed and starts placement in the schematic.

import { importPart, libraryFootprint, partDetail, partModel, partSources, searchParts, symbolPreview, type PartFilters } from "../api/client";
import type { Footprint, PartDetail, PartRow } from "../api/types";
import { PartModel3D } from "../board3d/partModel3d";
import { symbolSvg } from "../sch/symbolSvg";
import { footprintSvg } from "./fpBrowser";
import { IMPORT_ACCEPT, PartImportDialog } from "./partImport";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface PartsHost {
  place(libId: string, extra: Record<string, unknown>): Promise<void>;
  toast(text: string, bad?: boolean): void;
  /** Open a part's datasheet inside the app. */
  datasheet?(part: string, opts?: { label?: string; url?: string }): void;
}

/** What a datasheet button hands the host: the part key, its display name and the supplier's URL. */
export function datasheetTarget(r: { lcsc?: string; mpn?: string; name?: string; lib_id?: string; datasheet?: string }): { part: string; label: string; url: string } {
  const url = r.datasheet || "";
  const label = r.mpn || r.name || r.lib_id || url;
  return { part: r.lcsc || r.mpn || r.name || r.lib_id || url, label, url };
}

/** The in-app Datasheet control: the link look in a search row, a button in the previews. */
function datasheetButton(r: Parameters<typeof datasheetTarget>[0], cls: string, text: string): string {
  const t = datasheetTarget(r);
  return `<button class="${cls}" type="button" data-datasheet="${esc(t.part)}" data-ds-label="${esc(t.label)}" data-ds-url="${esc(t.url)}" title="Open the datasheet in the app">${text}</button>`;
}

/** Price breaks as tooltip lines: "10+  $0.0123". */
export function priceLadder(prices: { qty?: number | null; usd?: number | null }[] | undefined, currency = "$"): string {
  return (prices || [])
    .filter((p) => p.qty != null && p.usd != null)
    .map((p) => `${p.qty}+  ${currency}${Number(p.usd).toFixed(Number(p.usd) < 1 ? 4 : 2)}`)
    .join("\n");
}

/** The price of a result row; hovering shows the price ladder (from the row, else the detail call). */
export function priceCell(r: PartRow, price: string): string {
  if (!price) return "<span></span>";
  const ladder = priceLadder((r as { prices?: { qty: number; usd: number }[] }).prices, r.source === "digikey" ? "€" : "$");
  if (ladder) return `<span class="pd-price" title="${esc(ladder)}">${price}</span>`;
  return r.lcsc ? `<span class="pd-price" data-ladder="${esc(r.lcsc)}">${price}</span>` : `<span>${price}</span>`;
}

type PartView = "symbol" | "footprint" | "3d";
const VIEWS: { id: PartView; label: string }[] = [{ id: "symbol", label: "Symbol" }, { id: "footprint", label: "Footprint" }, { id: "3d", label: "3D" }];

const ICONS: Record<string, string> = {
  "square-dashed": '<path d="M5 3a2 2 0 0 0-2 2"/><path d="M19 3a2 2 0 0 1 2 2"/><path d="M21 19a2 2 0 0 1-2 2"/><path d="M5 21a2 2 0 0 1-2-2"/><path d="M9 3h1"/><path d="M9 21h1"/><path d="M14 3h1"/><path d="M14 21h1"/><path d="M3 9v1"/><path d="M21 9v1"/><path d="M3 14v1"/><path d="M21 14v1"/>',
  box: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
  "image-off": '<line x1="2" x2="22" y1="2" y2="22"/><path d="M10.41 10.41a2 2 0 1 1-2.83-2.83"/><line x1="13.5" x2="6" y1="13.5" y2="21"/><line x1="18" x2="21" y1="12" y2="15"/><path d="M3.59 3.59A1.99 1.99 0 0 0 3 5v14a2 2 0 0 0 2 2h14c.55 0 1.052-.22 1.41-.59"/><path d="M21 15V5a2 2 0 0 0-2-2H9"/>',
  "triangle-alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
};

/** The centred state inside the view box: a tile with an icon and one line, or plain loading text. */
function stateHtml(icon: string | null, text: string, bad = false): string {
  const tile = icon ? `<span class="pv-tile"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[icon]}</svg></span>` : "";
  return `<div class="pv-state${bad ? " bad" : ""}${icon ? "" : " loading"}">${tile}<span class="pv-state-t" title="${esc(text)}">${esc(text)}</span></div>`;
}

export class PartsDrawer {
  private source = "jlcpcb";
  private sources: { id: string; label: string; ready: boolean; note: string }[] = [];
  private rows: PartRow[] = []; // the rows listed
  private all: PartRow[] = []; // rows of the last search made without a category
  private category = "";
  private selected = -1;
  private searchSeq = 0; // only the latest search may render
  private details = new Map<string, PartDetail | Promise<PartDetail>>();
  private view: PartView = "symbol"; // kept while stepping through results, reset on open()
  private viewer: PartModel3D | null = null; // the one live 3D viewer
  private viewSeq = 0; // an answer is drawn only while its view is still the current one
  private current: PartRow | null = null; // the row whose stage is showing
  private fpCache = new Map<string, Promise<Footprint>>();
  private modelCache = new Map<string, Promise<string | null>>();
  private $ = <T extends HTMLElement>(sel: string) => this.el.querySelector(sel) as T;

  constructor(private el: HTMLElement, private host: PartsHost) {
    el.innerHTML = `
      <div class="pd-head"><b>Add part</b><button class="btn small" type="button" data-import title="Import part files from disk: a zip package (SnapEDA, Ultra Librarian), .kicad_sym, .kicad_mod, legacy .lib / .mod or a 3D model. You review what is added">Import file…</button><input type="file" data-import-file accept="${IMPORT_ACCEPT}" hidden><button class="close" data-close title="Close (Esc)">×</button></div>
      <div class="pd-sources"></div>
      <form class="pd-search"><input class="mono" placeholder="NE555, 10k 0603, LM358…" spellcheck="false"><button class="btn" type="submit">Search</button></form>
      <div class="pd-filters" role="group" aria-label="Filters">
        <button type="button" class="pd-chip" data-filter="stock" aria-pressed="false" title="Only parts that are in stock">In stock</button>
        <button type="button" class="pd-chip" data-filter="basic" aria-pressed="false" title="Only JLCPCB basic parts (no extended-part fee)">Basic only</button>
        <input class="pd-filter mono" data-filter="package" placeholder="Package" aria-label="Package contains" spellcheck="false">
        <input class="pd-filter" data-filter="manufacturer" placeholder="Maker" aria-label="Manufacturer contains" spellcheck="false">
        <label class="pd-cat" hidden><span>Category</span><select data-filter="category" aria-label="Category"></select></label>
      </div>
      <div class="pd-status"><div class="pd-note sub"></div><span class="pd-count" role="status" aria-live="polite" hidden></span></div>
      <div class="pd-body"><div class="pd-results"></div><div class="pd-preview" hidden></div></div>`;
    this.$("[data-close]").addEventListener("click", () => this.close());
    const importer = new PartImportDialog(document.body, {
      toast: (t, bad) => host.toast(t, bad),
      added: (libIds) => {
        if (!libIds.length) return;
        // show the imported symbol in the list, ready to place
        this.source = "kicad";
        this.renderSources();
        this.$<HTMLInputElement>(".pd-search input").value = libIds[0].split(":")[1];
        void this.search();
      },
    });
    const picker = this.$<HTMLInputElement>("[data-import-file]");
    this.$("[data-import]").addEventListener("click", () => picker.click());
    picker.addEventListener("change", () => {
      const file = picker.files?.[0];
      picker.value = "";
      if (file) void importer.open(file);
    });
    this.$<HTMLFormElement>(".pd-search").addEventListener("submit", (e) => {
      e.preventDefault();
      void this.search();
    });
    const again = () => {
      if (this.$<HTMLInputElement>(".pd-search input").value.trim()) void this.search();
    };
    this.$(".pd-filters").addEventListener("click", (e) => {
      const chip = (e.target as HTMLElement).closest<HTMLButtonElement>(".pd-chip");
      if (!chip) return;
      chip.setAttribute("aria-pressed", String(chip.getAttribute("aria-pressed") !== "true"));
      again();
    });
    this.$(".pd-filters").addEventListener("change", (e) => {
      const sel = (e.target as HTMLElement).closest<HTMLSelectElement>("select[data-filter='category']");
      if (!sel) return again(); // a text filter, on Enter or blur
      this.setCategory(sel.value);
      if (this.$<HTMLInputElement>(".pd-search input").value.trim()) void this.search("category");
    });
    this.$(".pd-filters").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.target as HTMLElement).matches("input")) {
        e.preventDefault();
        again();
      }
    });
    // price ladder: a row from a catalogue without price breaks gets them from the detail call
    this.$(".pd-results").addEventListener("mouseover", (e) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>("[data-ladder]");
      if (!el || el.title) return;
      el.title = "loading price breaks…";
      this.detail(el.dataset.ladder!)
        .then((d) => (el.title = priceLadder(d.prices) || "no price breaks"))
        .catch(() => (el.title = "price breaks unavailable"));
    });
    this.$(".pd-sources").addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-src]");
      if (!b) return;
      this.source = b.dataset.src!;
      this.renderSources();
      if (this.$<HTMLInputElement>(".pd-search input").value.trim()) void this.search();
    });
    this.$(".pd-preview").addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const b = t.closest<HTMLButtonElement>("[data-add]");
      if (b) void this.add(Number(b.dataset.add), b);
      const th = t.closest<HTMLImageElement>("[data-photo]");
      if (th) (this.$(".pv-photo") as HTMLImageElement).src = th.dataset.photo!;
      const f = t.closest<HTMLButtonElement>("[data-find]");
      if (f) this.findOnLcsc(f.dataset.find!);
      const ds = t.closest<HTMLButtonElement>("[data-datasheet]");
      if (ds) this.host.datasheet?.(ds.dataset.datasheet!, { label: ds.dataset.dsLabel, url: ds.dataset.dsUrl });
    });
    this.$(".pd-preview").addEventListener("click", (e) => {
      const tab = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-view]");
      if (tab) this.setView(tab.dataset.view as PartView);
    });
    this.$(".pd-preview").addEventListener("keydown", (e) => {
      if (!(e.target as HTMLElement).closest(".pv-tabs")) return;
      const at = VIEWS.findIndex((v) => v.id === this.view);
      const to = e.key === "ArrowRight" ? (at + 1) % VIEWS.length : e.key === "ArrowLeft" ? (at + VIEWS.length - 1) % VIEWS.length : e.key === "Home" ? 0 : e.key === "End" ? VIEWS.length - 1 : -1;
      if (to < 0) return;
      e.preventDefault();
      this.setView(VIEWS[to].id);
      this.$<HTMLElement>(`.pv-tabs [data-view="${VIEWS[to].id}"]`)?.focus();
    });
    this.$(".pd-results").addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-add]");
      if (b) void this.add(Number(b.dataset.add), b);
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-row]");
      if (row && !(e.target as HTMLElement).closest("button, a")) this.preview(Number(row.dataset.row));
      const f = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-find]");
      if (f) this.findOnLcsc(f.dataset.find!);
      const ds = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-datasheet]");
      if (ds) this.host.datasheet?.(ds.dataset.datasheet!, { label: ds.dataset.dsLabel, url: ds.dataset.dsUrl });
    });
    this.$(".pd-results").addEventListener("keydown", (e) => {
      // ↑ / ↓ walk the results, ⏎ adds the selected one
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        this.preview(Math.min(Math.max(this.selected + (e.key === "ArrowDown" ? 1 : -1), 0), this.rows.length - 1));
        this.$(`[data-row="${this.selected}"]`)?.scrollIntoView({ block: "nearest" });
      }
    });
    void partSources().then((s) => {
      this.sources = s.sources;
      this.renderSources();
    }).catch(() => undefined);
  }

  private renderSources(): void {
    this.$(".pd-filters").hidden = this.source === "kicad";
    this.$(".pd-sources").innerHTML = this.sources
      .map((s) => `<button class="${s.id === this.source ? "sel" : ""}${s.ready ? "" : " off"}" data-src="${s.id}" title="${esc(s.note)}">${esc(s.label)}</button>`)
      .join("");
    const cur = this.sources.find((s) => s.id === this.source);
    this.$(".pd-note").textContent = cur && !cur.ready ? cur.note : cur?.id === "jlcpcb" ? "LCSC parts import symbol + footprint + 3D via EasyEDA" : "";
  }

  open(): void {
    this.view = "symbol";
    if (this.current && this.$(".pv-stage")) this.applyView(this.current);
    this.el.hidden = false;
    this.$<HTMLInputElement>(".pd-search input").focus();
  }

  close(): void {
    this.disposeViewer();
    this.viewSeq++;
    this.el.hidden = true;
  }

  private findOnLcsc(mpn: string): void {
    this.source = "jlcpcb";
    this.$<HTMLInputElement>(".pd-search input").value = mpn;
    this.renderSources();
    void this.search();
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /**
   * "fresh": a new query, source or other filter: the category is cleared and the options rebuilt.
   * "category": only the Category select changed, so the options stay and the list narrows at once.
   */
  private async search(mode: "fresh" | "category" = "fresh"): Promise<void> {
    const byCategory = mode === "category";
    const q = this.$<HTMLInputElement>(".pd-search input").value.trim();
    if (!q) return;
    const box = this.$(".pd-results");
    if (byCategory) this.showRows(this.narrow(this.all));
    else {
      this.setCategory("");
      box.innerHTML = '<div class="sub">searching…</div>';
    }
    const seq = ++this.searchSeq;
    try {
      const out = await searchParts(q, this.source, this.filters());
      if (seq !== this.searchSeq) return; // a newer search (or source) superseded this one
      // the server ignores the category, so every answer to a fresh or filter search carries the options
      if (!byCategory) {
        this.all = out.results;
        this.buildCategories();
      }
      this.showRows(this.narrow(out.results)); // the server may have ignored the category
    } catch (err) {
      if (seq === this.searchSeq) {
        box.innerHTML = `<div class="err">${esc(err instanceof Error ? err.message : err)}</div>`;
        this.$(".pd-count").hidden = true;
      }
    }
  }

  private narrow(rows: PartRow[]): PartRow[] {
    return this.category ? rows.filter((r) => r.category === this.category) : rows;
  }

  private showRows(rows: PartRow[]): void {
    this.disposeViewer();
    this.viewSeq++;
    this.rows = rows;
    const none = Object.keys(this.filters()).length ? "no part passes the filters" : "no results";
    this.$(".pd-results").innerHTML = rows.length ? rows.map((r, i) => this.row(r, i)).join("") : `<div class="sub">${none}</div>`;
    const count = this.$(".pd-count");
    count.hidden = false;
    count.textContent = `${rows.length} ${rows.length === 1 ? "result" : "results"}`;
    this.selected = -1;
    if (rows.length) this.preview(0);
    else this.$(".pd-preview").hidden = true;
  }

  private setCategory(value: string): void {
    this.category = value;
    const sel = this.$<HTMLSelectElement>("select[data-filter='category']");
    sel.value = value;
    sel.parentElement!.classList.toggle("on", !!value);
  }

  /** "Name (count)" options from the unfiltered rows, highest count first; hidden when no row has a category. */
  private buildCategories(): void {
    const counts = new Map<string, number>();
    for (const r of this.all) if (r.category) counts.set(r.category, (counts.get(r.category) || 0) + 1);
    const names = [...counts.keys()].sort((a, b) => counts.get(b)! - counts.get(a)! || a.localeCompare(b));
    const sel = this.$<HTMLSelectElement>("select[data-filter='category']");
    sel.innerHTML = [`<option value="">All categories</option>`, ...names.map((n) => `<option value="${esc(n)}">${esc(n)} (${counts.get(n)})</option>`)].join("");
    if (!names.includes(this.category)) this.setCategory(""); // the filters left no part of it
    sel.value = this.category;
    sel.parentElement!.hidden = !names.length;
  }

  /** The filters as set in the drawer; KiCad library symbols have no stock or package. */
  private filters(): PartFilters {
    if (this.source === "kicad") return {};
    const on = (name: string) => this.$(`.pd-chip[data-filter="${name}"]`).getAttribute("aria-pressed") === "true";
    const text = (name: string) => this.$<HTMLInputElement>(`.pd-filter[data-filter="${name}"]`).value.trim();
    return {
      ...(on("stock") ? { min_stock: 1 } : {}),
      ...(on("basic") ? { basic_only: true } : {}),
      ...(text("package") ? { package: text("package") } : {}),
      ...(text("manufacturer") ? { manufacturer: text("manufacturer") } : {}),
      ...(this.category ? { category: this.category } : {}),
    };
  }

  private row(r: PartRow, i: number): string {
    if (r.source === "kicad") {
      return `<div class="pd-row" data-row="${i}" tabindex="0"><div class="pd-main"><b>${esc(r.name)}</b> <span class="sub mono">${esc(r.lib_id)}</span>
        <div class="sub">${esc(r.desc)}</div>${r.footprint ? `<div class="sub mono">${esc(r.footprint)}</div>` : ""}</div>
        <button class="btn" data-add="${i}">Add</button></div>`;
    }
    const badge = r.library_type === "base" ? '<span class="badge ok">Basic</span>' : r.library_type ? '<span class="badge">Extended</span>' : "";
    const price = r.price != null ? `${r.source === "digikey" ? "€" : "$"}${Number(r.price).toFixed(r.price < 1 ? 4 : 2)}` : "";
    const action = r.importable
      ? `<button class="btn" data-add="${i}">Add</button>`
      : `<button class="btn" data-find="${esc(r.mpn)}" title="Search this MPN on LCSC for importable CAD">Find on LCSC</button>`;
    return `<div class="pd-row" data-row="${i}"${r.category ? ` data-category="${esc(r.category)}"` : ""} tabindex="0"><div class="pd-main"><b>${esc(r.mpn)}</b> <span class="sub">${esc(r.manufacturer)}</span>
      <span class="sub mono">${esc(r.lcsc || r.digikey || "")}</span>
      <div class="sub">${esc(r.desc)}</div>
      <div class="pd-meta">${badge}<span>${esc(r.package)}</span><span>stock ${(r.stock || 0).toLocaleString()}</span>${priceCell(r, price)}${r.category ? `<span class="pd-catname">${esc(r.category)}</span>` : ""}
      ${r.datasheet ? datasheetButton(r, "link", "datasheet") : ""}</div></div>${action}</div>`;
  }

  // ---- preview ----------------------------------------------------------- //

  private preview(i: number): void {
    const r = this.rows[i];
    if (!r) return;
    this.disposeViewer();
    this.viewSeq++;
    this.current = null;
    this.selected = i;
    this.el.querySelectorAll<HTMLElement>("[data-row]").forEach((x) => x.classList.toggle("sel", Number(x.dataset.row) === i));
    const box = this.$(".pd-preview");
    box.hidden = false;
    this.el.classList.add("with-preview");
    box.innerHTML = `<div class="sub">loading ${esc(r.lcsc || r.lib_id || r.mpn)}…</div>`;
    const show = (html: string) => {
      if (this.selected !== i) return;
      box.innerHTML = html;
      if (box.querySelector(".pv-stage")) this.applyView(r);
    };
    if (r.source === "kicad" && r.lib_id) {
      void symbolPreview(r.lib_id)
        .then((sym) => show(this.kicadPreview(r, i, symbolSvg(sym, { value: sym.value }))))
        .catch((err) => show(this.kicadPreview(r, i, `<div class="err">${esc(err instanceof Error ? err.message : err)}</div>`)));
    } else if (r.lcsc) {
      void this.detail(r.lcsc)
        .then((d) => show(this.lcscPreview(r, i, d)))
        .catch((err) => show(`${this.rowPreview(r, i)}<div class="err">LCSC details: ${esc(err instanceof Error ? err.message : err)}</div>`));
    } else show(this.rowPreview(r, i));
  }

  private detail(code: string): Promise<PartDetail> {
    const hit = this.details.get(code);
    if (hit) return Promise.resolve(hit);
    const p = partDetail(code).then((d) => {
      this.details.set(code, d);
      return d;
    });
    p.catch(() => this.details.delete(code));
    this.details.set(code, p);
    return p;
  }

  // ---- Symbol / Footprint / 3D stage ------------------------------------- //

  /** The view switch, the 220px view box and the caption; applyView() fills in the rest. */
  private stage(panes: { symbol: string; footprint: string }): string {
    const tabs = VIEWS.map((v) => `<button type="button" class="${v.id === this.view ? "sel" : ""}" role="tab" id="pv-tab-${v.id}" aria-selected="${v.id === this.view}" aria-controls="pv-box" tabindex="${v.id === this.view ? 0 : -1}" data-view="${v.id}">${v.label}</button>`).join("");
    return `<div class="pv-stage"><div class="seg pv-tabs" role="tablist" aria-label="Part view">${tabs}</div>
      <div class="pv-box" id="pv-box" role="tabpanel" data-shown="${this.view}">
        <div class="pv-pane" data-pane="symbol">${panes.symbol}</div>
        <div class="pv-pane" data-pane="footprint" hidden>${panes.footprint}</div>
        <div class="pv-pane pv-3d" data-pane="3d" hidden></div></div>
      <div class="pv-cap"><span class="pv-cap-t"></span><span class="pv-hint" hidden>Drag to orbit · scroll to zoom</span></div></div>`;
  }

  private disposeViewer(): void {
    this.viewer?.dispose();
    this.viewer = null;
  }

  private setView(v: PartView): void {
    if (v === this.view || !this.current) return;
    this.view = v;
    this.applyView(this.current);
  }

  /** Show the chosen view of the row: toggles tabs and panes, fetches what that view needs, drops the 3D viewer of the one before. */
  private applyView(r: PartRow): void {
    this.current = r;
    this.disposeViewer();
    const tok = ++this.viewSeq;
    const i = this.selected;
    const v = this.view;
    const kicad = r.source === "kicad";
    const box = this.$(".pv-box");
    box.dataset.shown = v; // not data-view: that name belongs to the tabs, and a shared name makes [data-view="3d"] match two elements
    this.$(".pv-tabs").querySelectorAll<HTMLButtonElement>("[data-view]").forEach((b) => {
      const on = b.dataset.view === v;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-selected", String(on));
      b.tabIndex = on ? 0 : -1;
    });
    box.querySelectorAll<HTMLElement>(".pv-pane").forEach((p) => (p.hidden = p.dataset.pane !== v));
    const src = kicad ? "KiCad library" : "EasyEDA";
    this.$(".pv-cap-t").innerHTML = v === "symbol" ? `Schematic symbol (${src})` : v === "3d" ? `3D model (${src})` : kicad ? `<span class="mono">${esc(r.footprint || "")}</span>` : "Footprint (EasyEDA)";
    this.$(".pv-hint").hidden = true;
    const live = () => this.selected === i && this.viewSeq === tok && this.view === v;
    const pane = this.$(`.pv-pane[data-pane="${v}"]`);
    const fail = (what: string, err: unknown) => {
      if (live()) pane.innerHTML = stateHtml("triangle-alert", `${what} failed: ${err instanceof Error ? err.message : err}`, true);
    };
    if (v === "footprint" && kicad && r.footprint) {
      const id = r.footprint;
      let p = this.fpCache.get(id);
      if (!p) {
        p = libraryFootprint(id).then((o) => o.footprint);
        p.catch(() => this.fpCache.delete(id));
        this.fpCache.set(id, p);
      }
      pane.classList.remove("pv-fp");
      pane.innerHTML = stateHtml(null, "Loading footprint…");
      p.then((fp) => { if (live()) { pane.innerHTML = footprintSvg(fp); pane.classList.add("pv-fp"); } }).catch((err) => fail("Footprint", err));
    } else if (v === "3d") {
      const by = kicad ? (r.footprint ? { fp: r.footprint } : null) : r.lcsc ? { lcsc: r.lcsc } : null;
      if (!by) {
        pane.innerHTML = stateHtml("box", "No 3D model");
        return;
      }
      const key = "fp" in by ? `fp:${by.fp}` : `lcsc:${by.lcsc}`;
      let p = this.modelCache.get(key);
      if (!p) {
        p = partModel(by);
        p.catch(() => this.modelCache.delete(key));
        this.modelCache.set(key, p);
      }
      pane.innerHTML = stateHtml(null, "Loading 3D model…");
      p.then((wrl) => {
        if (!live()) return;
        if (wrl === null) {
          pane.innerHTML = stateHtml("box", "No 3D model");
          return;
        }
        pane.innerHTML = "";
        const viewer = new PartModel3D(pane);
        this.viewer = viewer;
        viewer.setModel(wrl);
        if (viewer.status === "loaded") this.$(".pv-hint").hidden = false;
        else {
          this.disposeViewer();
          fail("3D model", "the model could not be read");
        }
      }).catch((err) => {
        if (live()) this.disposeViewer();
        fail("3D model", err);
      });
    }
  }

  private addButton(r: PartRow, i: number): string {
    return r.importable || r.source === "kicad"
      ? `<button class="btn primary" data-add="${i}">${r.source === "kicad" ? "Add to schematic" : "Import & add"}</button>`
      : `<button class="btn" data-find="${esc(r.mpn)}">Find on LCSC (for CAD)</button>`;
  }

  private lcscPreview(r: PartRow, i: number, d: PartDetail): string {
    const lib = d.library_type === "base" ? '<span class="badge ok">Basic</span>' : d.library_type ? `<span class="badge">Extended${d.preferred ? ", preferred" : ""}</span>` : "";
    const photos = d.images.length
      ? `<div class="pv-gallery"><img class="pv-photo" src="${esc(d.images[0])}" alt="${esc(d.mpn)}" referrerpolicy="no-referrer">
          ${d.images.length > 1 ? `<div class="pv-thumbs">${d.images.map((u) => `<img data-photo="${esc(u)}" src="${esc(u)}" alt="" referrerpolicy="no-referrer" loading="lazy">`).join("")}</div>` : ""}</div>`
      : "";
    // EasyEDA's drawings come through the viewer (served as real SVG images)
    const view = (url: string, kind: string, label: string) =>
      url ? `<img src="/api/v1/parts/svg?lcsc=${encodeURIComponent(d.lcsc)}&kind=${kind}" alt="${label}">` : "";
    const prices = d.prices.map((p, k) => {
      const jlc = d.jlc_prices?.find((x) => x.qty === p.qty) || d.jlc_prices?.[k];
      return `<tr><td>${p.qty}+</td><td>$${p.usd}</td><td>${jlc ? `$${jlc.usd}` : ""}</td></tr>`;
    }).join("");
    return `<div class="pv-head"><h3>${esc(d.mpn || r.mpn)}</h3>
        <div class="sub">${esc(d.manufacturer || r.manufacturer)}, <span class="mono">${esc(d.lcsc)}</span> ${lib}${d.rohs ? ' <span class="badge">RoHS</span>' : ""}</div>
        <div>${esc(d.desc || r.desc || d.title)}</div></div>
      ${photos}
      ${this.stage({ symbol: view(d.symbol_svg, "symbol", "Schematic symbol") || stateHtml("image-off", "No symbol from EasyEDA"), footprint: view(d.footprint_svg, "footprint", "Footprint") || stateHtml("image-off", "No footprint from EasyEDA") })}
      <div class="pv-actions">${this.addButton(r, i)}
        ${d.datasheet ? datasheetButton({ ...d, mpn: d.mpn || r.mpn }, "btn", "Datasheet") : ""}
        <a class="btn" href="${esc(d.url)}" target="_blank" rel="noreferrer">LCSC</a>
        <a class="btn" href="https://jlcpcb.com/partdetail/${esc(d.lcsc)}" target="_blank" rel="noreferrer">JLCPCB</a></div>
      <dl class="kv"><dt>Package</dt><dd>${esc(d.package || r.package)}</dd><dt>Category</dt><dd>${esc(d.category || r.category)}</dd>
        <dt>Stock</dt><dd>LCSC ${d.stock.toLocaleString()}${d.jlc_stock != null ? `, JLCPCB ${d.jlc_stock.toLocaleString()}` : ""}</dd>
        ${d.min_order ? `<dt>Min. order</dt><dd>${d.min_order}</dd>` : ""}</dl>
      ${prices ? `<h4>Price breaks</h4><table class="pins"><tr><th>qty</th><th>LCSC</th><th>JLCPCB</th></tr>${prices}</table>` : ""}
      ${d.attributes.length ? `<h4>Attributes</h4><table class="pins">${d.attributes.map((a) => `<tr><td>${esc(a.name)}</td><td>${esc(a.value)}</td></tr>`).join("")}</table>` : ""}`;
  }

  private kicadPreview(r: PartRow, i: number, svg: string): string {
    return `<div class="pv-head"><h3>${esc(r.name)}</h3><div class="sub mono">${esc(r.lib_id)}</div><div>${esc(r.desc)}</div></div>
      ${this.stage({ symbol: `<div class="pv-svg">${svg}</div>`, footprint: r.footprint ? stateHtml(null, "Loading footprint…") : stateHtml("square-dashed", "No footprint assigned") })}
      <div class="pv-actions">${this.addButton(r, i)}${r.datasheet && r.datasheet !== "~" ? datasheetButton(r, "btn", "Datasheet") : ""}</div>
      <dl class="kv">${r.value ? `<dt>Value</dt><dd>${esc(r.value)}</dd>` : ""}<dt>Footprint</dt><dd class="mono">${esc(r.footprint || "— (choose on the board)")}</dd>
        ${r.keywords ? `<dt>Keywords</dt><dd>${esc(r.keywords)}</dd>` : ""}</dl>`;
  }

  /** DigiKey (and LCSC without details): what the search row carries. */
  private rowPreview(r: PartRow, i: number): string {
    return `<div class="pv-head"><h3>${esc(r.mpn)}</h3><div class="sub">${esc(r.manufacturer)}, <span class="mono">${esc(r.lcsc || r.digikey || "")}</span></div><div>${esc(r.desc)}</div></div>
      ${r.image ? `<div class="pv-gallery"><img class="pv-photo" src="${esc(r.image)}" alt="${esc(r.mpn)}" referrerpolicy="no-referrer"></div>` : ""}
      <div class="pv-actions">${this.addButton(r, i)}${r.datasheet ? datasheetButton(r, "btn", "Datasheet") : ""}
        ${r.url ? `<a class="btn" href="${esc(r.url)}" target="_blank" rel="noreferrer">${r.source === "digikey" ? "DigiKey" : "Product page"}</a>` : ""}</div>
      <dl class="kv"><dt>Package</dt><dd>${esc(r.package)}</dd><dt>Category</dt><dd>${esc(r.category)}</dd><dt>Stock</dt><dd>${(r.stock || 0).toLocaleString()}</dd></dl>
      ${r.attributes?.length ? `<h4>Attributes</h4><table class="pins">${r.attributes.map((a) => `<tr><td>${esc(a.name)}</td><td>${esc(a.value)}</td></tr>`).join("")}</table>` : ""}`;
  }

  private async add(i: number, btn: HTMLButtonElement): Promise<void> {
    const r = this.rows[i];
    if (!r) return;
    btn.disabled = true;
    try {
      if (r.source === "kicad" && r.lib_id) {
        await this.host.place(r.lib_id, {});
      } else if (r.lcsc) {
        btn.textContent = "Importing…";
        const out = await importPart(r.lcsc);
        const extra: Record<string, unknown> = { properties: { LCSC: r.lcsc, MPN: r.mpn || "" } };
        if (r.mpn) extra.value = r.mpn;
        if (out.footprint) extra.footprint = out.footprint;
        await this.host.place(out.lib_id, extra);
        this.host.toast(`${r.lcsc}: symbol${out.footprint ? ", footprint" : ""}${out.model ? ", 3D model" : ", no 3D model from EasyEDA"}`, !out.model);
      }
      this.close();
    } catch (err) {
      this.host.toast(`add failed: ${err instanceof Error ? err.message : err}`, true);
    } finally {
      btn.disabled = false;
      btn.textContent = r.importable || r.source === "kicad" ? "Add" : "Find on LCSC";
    }
  }
}
