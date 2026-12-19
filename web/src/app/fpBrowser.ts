// Footprint browser (KiCad's CvPcb / footprint chooser): search every
// footprint library, narrowed by the symbol's footprint filters and pin count,
// with a drawing of the selected footprint. pick() resolves with a lib id.

import { ApiError, FootprintRow, footprintLibs, libraryFootprint, searchFootprints } from "../api/client";
import type { Footprint, Pt } from "../api/types";
import { pcbTheme } from "../pcb/theme";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface PickOptions {
  /** What the footprint is for, e.g. "R1, 10k". */
  title: string;
  current?: string;
  filters?: string[];
  pins?: number;
  /** Several parts get the footprint: their references. On Assign it holds the ticked ones. */
  targets?: string[];
}

/** The "Assign to" row: one ticked box per part. */
export function targetsHtml(refs: string[]): string {
  return `<span class="sub">Assign to</span>${refs.map((r) => `<label class="chip"><input type="checkbox" data-target="${esc(r)}" checked> ${esc(r)}</label>`).join("")}`;
}

/** A library footprint as SVG (pads, silk / fab / courtyard), y down like the board. */
export function footprintSvg(fp: Footprint): string {
  const t = pcbTheme();
  const [x0, y0, x1, y1] = fp.bbox;
  const m = Math.max(x1 - x0, y1 - y0) * 0.08 + 0.5;
  const vb = [x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m];
  const pts = (ps: Pt[]) => ps.map((p) => `${p[0]},${p[1]}`).join(" ");
  const shown = (layer: string) => /^F\.(SilkS|Silkscreen|Fab|CrtYd|Courtyard)$/.test(layer);
  const parts: string[] = [];
  for (const g of fp.graphics.filter((g) => shown(g.layer))) {
    const c = t.layer(g.layer);
    const w = Math.max(g.w, 0.05);
    if (g.t === "circle" && g.c) parts.push(`<circle cx="${g.c[0]}" cy="${g.c[1]}" r="${g.r}" fill="${g.filled ? c : "none"}" stroke="${c}" stroke-width="${w}"/>`);
    else if (g.pts) {
      const tag = g.t === "polygon" ? "polygon" : "polyline";
      parts.push(`<${tag} points="${pts(g.pts)}" fill="${g.filled ? c : "none"}" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`);
    }
  }
  for (const p of fp.pads) {
    const copper = p.type === "np_thru_hole" ? "none" : p.type === "thru_hole" ? t.pth : t.layer(p.layers.find((l) => l.endsWith(".Cu") && !l.startsWith("*")) || "F.Cu");
    if (p.circle) parts.push(`<circle cx="${p.circle[0][0]}" cy="${p.circle[0][1]}" r="${p.circle[1]}" fill="${copper}"/>`);
    for (const poly of p.polys) parts.push(`<polygon points="${pts(poly)}" fill="${copper}"/>`);
    if (p.drill) parts.push(`<circle cx="${p.at[0]}" cy="${p.at[1]}" r="${Math.min(p.drill[0], p.drill[1]) / 2}" fill="${t.hole}" stroke="${p.type === "np_thru_hole" ? t.layer("F.Fab") : "none"}" stroke-width="0.05"/>`);
    if (p.number) {
      const size = Math.max(0.3, Math.min(p.size[0], p.size[1]) * 0.5);
      parts.push(`<text x="${p.at[0]}" y="${p.at[1]}" font-size="${size}" text-anchor="middle" dominant-baseline="central" fill="${t.dark ? "#fff" : "#000"}" font-family="ui-monospace, monospace">${esc(p.number)}</text>`);
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${vb.join(" ")}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="${esc(fp.lib)}">${parts.join("")}</svg>`;
}

export class FootprintBrowser {
  private el: HTMLElement;
  private rows: FootprintRow[] = [];
  private active = 0;
  private resolve: ((id: string | null) => void) | null = null;
  private opts: PickOptions = { title: "" };
  private timer = 0;
  private seq = 0;
  private libsLoaded = false;

  constructor(parent: HTMLElement) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "fp-browser";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg fpb" role="dialog" aria-modal="true" aria-label="Choose footprint">
      <div class="dlg-head"><b>Choose footprint</b><span class="sub fpb-for"></span><button class="close" data-cancel title="Cancel (Esc)">×</button></div>
      <div class="fpb-bar">
        <input class="mono fpb-q" type="search" placeholder="Search footprints (name, size, package…)" spellcheck="false" aria-label="Search footprints">
        <select class="fpb-lib" aria-label="Library"><option value="">All libraries</option></select>
        <label class="chip fpb-filt"><input type="checkbox" checked> <span></span></label>
        <label class="chip fpb-pins"><input type="checkbox" checked> <span></span></label>
      </div>
      <div class="fpb-body">
        <div class="fpb-list" role="listbox" tabindex="-1"></div>
        <div class="fpb-preview"><div class="fpb-svg"></div><div class="fpb-info"></div></div>
      </div>
      <div class="fpb-targets" hidden></div>
      <div class="dlg-foot"><span class="sub fpb-current"></span><span class="spacer"></span>
        <button class="btn" data-cancel>Cancel</button><button class="btn primary" data-assign disabled>Assign</button></div>
    </div>`;
    parent.appendChild(this.el);
    const q = this.$<HTMLInputElement>(".fpb-q");
    q.addEventListener("input", () => this.schedule());
    this.$<HTMLSelectElement>(".fpb-lib").addEventListener("change", () => this.schedule(0));
    this.el.querySelectorAll(".fpb-filt input, .fpb-pins input").forEach((i) => i.addEventListener("change", () => this.schedule(0)));
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-cancel]")) return this.close(null);
      if (t.closest("[data-assign]")) return this.assign(this.rows[this.active]?.lib_id ?? null);
      const row = t.closest<HTMLElement>("[data-i]");
      if (row) this.choose(Number(row.dataset.i));
    });
    this.el.addEventListener("dblclick", (e) => {
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-i]");
      if (row) this.assign(this.rows[Number(row.dataset.i)]?.lib_id ?? null);
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        this.close(null);
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        this.choose(Math.max(0, Math.min(this.rows.length - 1, this.active + (e.key === "ArrowDown" ? 1 : -1))));
      } else if (e.key === "Enter" && this.rows[this.active]) {
        e.preventDefault();
        this.assign(this.rows[this.active].lib_id);
      }
    });
  }

  /** Choose a footprint by any path: the ticked parts are the targets; none ticked refuses. */
  private assign(id: string | null): void {
    if (this.opts.targets) {
      const ticked = [...this.el.querySelectorAll<HTMLInputElement>("[data-target]:checked")].map((b) => b.dataset.target!);
      if (!ticked.length) return;
      this.opts.targets.splice(0, this.opts.targets.length, ...ticked);
    }
    this.close(id);
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  private $<T extends HTMLElement>(sel: string): T {
    return this.el.querySelector(sel) as T;
  }

  /** Open the browser; resolves with the chosen lib id, or null on cancel. */
  pick(opts: PickOptions): Promise<string | null> {
    this.resolve?.(null);
    this.opts = opts;
    this.$(".fpb-for").textContent = opts.title;
    const targets = this.$(".fpb-targets");
    targets.hidden = !((opts.targets?.length ?? 0) > 1);
    targets.innerHTML = targets.hidden ? "" : targetsHtml(opts.targets!);
    this.$(".fpb-current").textContent = opts.current ? `current: ${opts.current}` : "no footprint assigned";
    const filt = this.$<HTMLLabelElement>(".fpb-filt");
    filt.hidden = !opts.filters?.length;
    filt.querySelector("span")!.textContent = `symbol filters: ${(opts.filters || []).join(" ")}`;
    (filt.querySelector("input") as HTMLInputElement).checked = true;
    const pins = this.$<HTMLLabelElement>(".fpb-pins");
    pins.hidden = !opts.pins;
    pins.querySelector("span")!.textContent = `${opts.pins} pads`;
    (pins.querySelector("input") as HTMLInputElement).checked = true;
    const q = this.$<HTMLInputElement>(".fpb-q");
    // start from the current footprint's name, else the filters do the narrowing
    q.value = opts.current && !opts.filters?.length ? opts.current.split(":").pop() || "" : "";
    this.$<HTMLSelectElement>(".fpb-lib").value = "";
    this.el.hidden = false;
    q.focus();
    void this.loadLibs();
    this.schedule(0);
    return new Promise((res) => (this.resolve = res));
  }

  cancel(): void {
    this.close(null);
  }

  private close(id: string | null): void {
    this.el.hidden = true;
    const r = this.resolve;
    this.resolve = null;
    r?.(id);
  }

  private async loadLibs(): Promise<void> {
    if (this.libsLoaded) return;
    try {
      const { libs } = await footprintLibs();
      this.$<HTMLSelectElement>(".fpb-lib").insertAdjacentHTML("beforeend", libs.map((l) => `<option>${esc(l)}</option>`).join(""));
      this.libsLoaded = true;
    } catch {
      /* the search still works across all libraries */
    }
  }

  private schedule(ms = 160): void {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.search(), ms);
  }

  private async search(): Promise<void> {
    const seq = ++this.seq;
    const list = this.$(".fpb-list");
    const useFilters = (this.$(".fpb-filt input") as HTMLInputElement).checked && !this.$(".fpb-filt").hidden;
    const usePins = (this.$(".fpb-pins input") as HTMLInputElement).checked && !this.$(".fpb-pins").hidden;
    const lib = this.$<HTMLSelectElement>(".fpb-lib").value;
    const query = this.$<HTMLInputElement>(".fpb-q").value.trim();
    if (!query && !lib && !useFilters) {
      this.rows = [];
      list.innerHTML = '<div class="sub fpb-empty">Type to search, or pick a library.</div>';
      this.preview(null);
      return;
    }
    list.innerHTML = '<div class="sub fpb-empty">searching…</div>';
    try {
      const { results } = await searchFootprints(query, {
        lib: lib || undefined,
        filters: useFilters ? this.opts.filters : undefined,
        pins: usePins ? this.opts.pins : undefined,
        limit: 200,
      });
      if (seq !== this.seq) return;
      this.rows = results;
      const cur = results.findIndex((r) => r.lib_id === this.opts.current);
      this.active = cur >= 0 ? cur : 0;
      list.innerHTML = results.length
        ? results.map((r, i) => `<div class="fpb-row" data-i="${i}" role="option" title="${esc(r.desc)}"><span class="mono">${esc(r.name)}</span><span class="sub">${esc(r.lib)}, ${r.pads} pads</span></div>`).join("")
        : '<div class="sub fpb-empty">No footprints match. Clear a filter or change the search.</div>';
      this.choose(this.active);
    } catch (err) {
      if (seq === this.seq) list.innerHTML = `<div class="err">${esc(err instanceof ApiError ? err.message : err)}</div>`;
    }
  }

  private choose(i: number): void {
    this.active = i;
    this.el.querySelectorAll(".fpb-row").forEach((r, j) => {
      r.classList.toggle("sel", j === i);
      r.setAttribute("aria-selected", String(j === i));
    });
    this.el.querySelector(`.fpb-row[data-i="${i}"]`)?.scrollIntoView({ block: "nearest" });
    this.preview(this.rows[i] || null);
  }

  private async preview(row: FootprintRow | null): Promise<void> {
    (this.$("[data-assign]") as HTMLButtonElement).disabled = !row;
    const svg = this.$(".fpb-svg");
    const info = this.$(".fpb-info");
    if (!row) {
      svg.innerHTML = "";
      info.innerHTML = "";
      return;
    }
    info.innerHTML = `<div class="mono"><b>${esc(row.lib_id)}</b></div><div class="sub">${esc(row.desc)}</div>${row.tags ? `<div class="sub">tags: ${esc(row.tags)}</div>` : ""}`;
    try {
      const { footprint } = await libraryFootprint(row.lib_id);
      if (this.rows[this.active]?.lib_id !== row.lib_id) return;
      svg.innerHTML = footprintSvg(footprint);
    } catch {
      svg.innerHTML = '<div class="sub">no preview</div>';
    }
  }
}
