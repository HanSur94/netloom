// Datasheet viewer: a part's cached datasheet beside its facts, with page
// search, outline and zoom. The pages are drawn with pdf.js (datasheetPdf.ts,
// loaded on first use) from the copy the local server cached, never from a
// third-party URL; search and outline come from the page text the server
// extracted once.
// Every datasheet opens in a tab of its own (datasheetTabs.ts); the open tabs
// are kept per project in localStorage.
// Opened from the parts drawer, from a datasheet:<mpn>#page=N link in an
// agent reply, or by the agent (parts.show-datasheet).

import { ApiError, datasheetFileUrl, datasheetInfo, datasheetSearch } from "../api/client";
import type { DatasheetInfo } from "../api/types";
import type { PdfPages } from "./datasheetPdf";
import {
  type DatasheetTabs, closeTab, deserializeTabs, emptyTabs, openTab, serializeTabs, switchTab, tabsStorageKey,
} from "./datasheetTabs";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface DatasheetRef {
  part: string;
  page: number;
}

/** `datasheet:<mpn>#page=N` (mpn percent-encoded where needed) -> {part, page}; null for anything else. */
export function parseDatasheetRef(ref: string): DatasheetRef | null {
  const m = /^datasheet:([A-Za-z0-9._+\-%/]{1,160})(?:#page=(\d{1,5}))?$/.exec(ref.trim());
  if (!m) return null;
  let part: string;
  try {
    part = decodeURIComponent(m[1]);
  } catch {
    return null;
  }
  // eslint-disable-next-line no-control-regex
  if (!part || part.length > 80 || /[\u0000-\u001f<>"'`\\]/.test(part)) return null;
  return { part, page: m[2] ? Math.max(1, Number(m[2])) : 1 };
}

/** The link an agent writes for a part and page. */
export const datasheetRef = (part: string, page = 1) => `datasheet:${encodeURIComponent(part)}#page=${page}`;

/** Page to show: 1 when missing or not a number, clamped to the document. */
export function clampPage(page: unknown, pages: number): number {
  const n = typeof page === "number" ? page : /^\s*\d+\s*$/.test(String(page ?? "")) ? Number(page) : 1;
  if (!Number.isFinite(n) || n < 1) return 1;
  return Math.min(Math.floor(n), Math.max(1, pages));
}

export const ZOOM_MIN = 50;
export const ZOOM_MAX = 400;
const ZOOM_STEPS = [50, 67, 80, 100, 125, 150, 200, 300, 400];

/** Next zoom percentage up (dir 1) or down (-1), within fixed bounds. */
export function zoomStep(zoom: number, dir: 1 | -1): number {
  const z = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoom));
  const next = dir > 0 ? ZOOM_STEPS.find((s) => s > z) : [...ZOOM_STEPS].reverse().find((s) => s < z);
  return next ?? z;
}

/** Index of the next / previous match, wrapping around; -1 when there are none. */
export function stepMatch(index: number, count: number, dir: 1 | -1): number {
  if (count <= 0) return -1;
  if (index < 0 || index >= count) return dir > 0 ? 0 : count - 1;
  return (index + dir + count) % count;
}

/** An activity row of the agent that asks to show a datasheet page (null: an ordinary row). */
export function datasheetFromActivity(row: { tool?: string | null; idle?: boolean; datasheet?: { part?: unknown; page?: unknown } }): DatasheetRef | null {
  const d = row.datasheet;
  if (row.idle || row.tool !== "parts.show-datasheet" || !d || typeof d.part !== "string" || !d.part.trim()) return null;
  return { part: d.part.trim(), page: clampPage(d.page, 99999) };
}

export function factsHtml(info: DatasheetInfo, page: number): string {
  const f = info.facts;
  const row = (k: string, v: string) => (v ? `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>` : "");
  const attrs = (f.attributes || []).map((a) => row(a.name, a.value)).join("");
  return `<div class="ds-page mono">page ${page} / ${info.pages}</div>
    <dl class="ds-facts">${row("MPN", f.mpn)}${row("Manufacturer", f.manufacturer)}${row("LCSC", f.lcsc)}${row("Package", f.package)}${row("Description", f.description)}${attrs}</dl>`;
}

export function outlineHtml(info: DatasheetInfo): string {
  if (!info.outline.length) return '<div class="sub">no outline in this PDF</div>';
  return info.outline
    .map((o) => `<button class="ds-jump" data-page="${o.page}" style="padding-left:${6 + 10 * Math.min(o.level || 0, 4)}px"><span>${esc(o.title)}</span><span class="sub mono">${o.page}</span></button>`)
    .join("");
}

/** The tab strip: one tab per open part with its own close button. */
export function tabStripHtml(s: DatasheetTabs): string {
  return s.tabs
    .map((t) => `<div class="ds-tab${t.part === s.active ? " on" : ""}"><button class="ds-tabbtn" data-tab="${esc(t.part)}" title="${esc(t.part)}">${esc(t.label)}</button><button class="ds-tabx" data-tabx="${esc(t.part)}" title="Close this tab" aria-label="Close ${esc(t.label)}">×</button></div>`)
    .join("");
}

/** Where the original datasheet lives: the caller's address, else the one the catalogue knows. http(s) only. */
export function originalUrl(callerUrl: string | undefined, source: string | undefined): string {
  const ok = (u: string | undefined) => (u && /^https?:\/\//i.test(u.trim()) ? u.trim() : "");
  return ok(callerUrl) || ok(source);
}

const originalLink = (url: string) =>
  `<a class="ds-orig" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="Open the original datasheet">Open original ↗</a>`;

/** What one tab remembers while another is in front. */
interface TabState {
  info: DatasheetInfo | null;
  failed: string; // why the datasheet cannot be shown ("" = fine)
  query: string;
  hits: { page: number; count: number; snippet: string }[];
  hit: number;
  zoom: number; // 0 = fit width
  scroll: number;
  searched: boolean;
}

const newState = (): TabState => ({ info: null, failed: "", query: "", hits: [], hit: -1, zoom: 0, scroll: 0, searched: false });

export class DatasheetView {
  private model: DatasheetTabs = emptyTabs();
  private states = new Map<string, TabState>();
  private identity = ""; // the project whose tabs are loaded
  private token = 0;
  private pdf: PdfPages | null = null;

  constructor(private el: HTMLElement, private host: { toast(text: string, bad?: boolean): void; project(): string }) {
    el.innerHTML = `
      <div class="ds-tabs" role="tablist" aria-label="Open datasheets"></div>
      <div class="ds-head">
        <b class="ds-title">Datasheet</b>
        <span class="ds-origin"></span>
        <form class="ds-find"><input class="mono" placeholder="Search the datasheet…" spellcheck="false" aria-label="Search the datasheet">
          <button class="ibtn sm" type="button" data-ds="prev" title="Previous match" aria-label="Previous match">‹</button>
          <button class="ibtn sm" type="button" data-ds="next" title="Next match" aria-label="Next match">›</button>
          <span class="ds-count sub mono"></span></form>
        <span class="spacer"></span>
        <button class="ibtn sm" data-ds="out" title="Zoom out" aria-label="Zoom out">−</button>
        <span class="ds-zoom sub mono">fit</span>
        <button class="ibtn sm" data-ds="in" title="Zoom in" aria-label="Zoom in">+</button>
        <button class="btn sm" data-ds="fit" title="Fit the page width">Fit</button>
        <button class="close" data-ds="close" title="Close (Esc)">×</button>
      </div>
      <div class="ds-body">
        <aside class="ds-side">
          <div class="ds-info"></div>
          <div class="ds-hits"></div>
          <div class="sub ds-label">Outline</div>
          <div class="ds-outline"></div>
          <div class="sub ds-label">Pages</div>
          <div class="ds-pages"></div>
        </aside>
        <div class="ds-doc"></div>
      </div>`;
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const x = t.closest<HTMLElement>("[data-tabx]");
      if (x) return this.closeTab(x.dataset.tabx!);
      const tab = t.closest<HTMLElement>("[data-tab]");
      if (tab) return this.switchTo(tab.dataset.tab!);
      const jump = t.closest<HTMLElement>("[data-page]");
      if (jump) return this.go(Number(jump.dataset.page), Number(jump.dataset.hit ?? -1));
      const act = t.closest<HTMLElement>("[data-ds]")?.dataset.ds;
      if (act === "close") this.close();
      else if (act === "in" || act === "out") this.setZoom(zoomStep(this.cur()?.zoom || 100, act === "in" ? 1 : -1));
      else if (act === "fit") this.setZoom(0);
      else if (act === "next" || act === "prev") this.step(act === "next" ? 1 : -1);
    });
    el.querySelector<HTMLFormElement>(".ds-find")!.addEventListener("submit", (e) => {
      e.preventDefault();
      void this.search();
    });
    el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      e.stopPropagation(); // the editors' single-key shortcuts stay out of the search box
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  private $<T extends HTMLElement>(sel: string): T {
    return this.el.querySelector<T>(sel)!;
  }

  private cur(): TabState | undefined {
    return this.model.active ? this.states.get(this.model.active) : undefined;
  }

  private activeTab() {
    return this.model.tabs.find((t) => t.part === this.model.active);
  }

  private save(): void {
    if (!this.identity) return;
    const key = tabsStorageKey(this.identity);
    try {
      localStorage.setItem(key, serializeTabs(this.model));
      localStorage.setItem(`${key}.open`, this.el.hidden ? "" : "1"); // was the viewer in front?
    } catch { /* storage full or blocked: the tabs just do not persist */ }
  }

  /** Load the saved tabs of the current project (once per project); show the viewer if it was open. */
  restore(): void {
    const id = this.host.project();
    if (id === this.identity) return;
    this.release();
    this.identity = id;
    this.states.clear();
    this.model = emptyTabs();
    this.el.hidden = true;
    if (id) {
      try {
        const key = tabsStorageKey(id);
        this.model = deserializeTabs(localStorage.getItem(key));
        if (this.model.tabs.length && localStorage.getItem(`${key}.open`) === "1") this.el.hidden = false;
      } catch { /* unreadable storage: start without tabs */ }
    }
    this.renderTabs();
    if (!this.el.hidden) void this.activate();
  }

  /** Hide the viewer; the tabs stay for the next time. */
  close(): void {
    this.el.hidden = true;
    this.release();
    this.save();
  }

  /** Open the datasheet of `part` (mpn or LCSC code) at `page` in its tab (a new one, or the one it has). */
  async open(part: string, page: unknown = 1, opts: { label?: string; url?: string } = {}): Promise<void> {
    this.restore(); // the project may have been loaded after the last restore
    this.release();
    this.model = openTab(this.model, part, clampPage(page, 99999), opts);
    for (const key of [...this.states.keys()]) if (!this.model.tabs.some((t) => t.part === key)) this.states.delete(key); // the evicted tab
    const st = this.states.get(part);
    if (st) st.scroll = 0; // asked for a page: not back to where the reader was
    this.el.hidden = false;
    this.renderTabs();
    await this.activate();
  }

  private switchTo(part: string): void {
    if (part === this.model.active) return;
    this.release();
    this.model = switchTab(this.model, part);
    this.renderTabs();
    void this.activate();
  }

  private closeTab(part: string): void {
    const wasActive = part === this.model.active;
    if (wasActive) this.release();
    this.model = closeTab(this.model, part);
    this.states.delete(part);
    if (!this.model.tabs.length) this.el.hidden = true;
    this.renderTabs();
    if (wasActive && this.model.active) void this.activate();
    else this.save();
  }

  private renderTabs(): void {
    this.$(".ds-tabs").innerHTML = tabStripHtml(this.model);
  }

  /** Let go of the PDF; the tab in front keeps its scroll position for when it comes back. */
  private release(): void {
    const st = this.cur();
    if (st && this.pdf) st.scroll = this.$(".ds-doc").scrollTop;
    this.token++; // answers still on their way belong to a tab that is no longer in front
    this.pdf?.destroy();
    this.pdf = null;
    this.$(".ds-doc").replaceChildren();
  }

  /** Show the active tab: its saved state, then (when needed) its info and PDF. */
  private async activate(): Promise<void> {
    const tab = this.activeTab();
    if (!tab) return;
    const part = tab.part;
    const token = ++this.token;
    let st = this.states.get(part);
    if (!st) this.states.set(part, (st = newState()));
    const doc = this.$(".ds-doc");
    this.$<HTMLInputElement>(".ds-find input").value = st.query;
    this.$(".ds-zoom").textContent = st.zoom ? `${st.zoom}%` : "fit";
    this.$(".ds-title").textContent = `Datasheet: ${st.info?.mpn || part}`;
    this.$(".ds-info").innerHTML = "";
    this.$(".ds-outline").innerHTML = "";
    this.$(".ds-pages").innerHTML = "";
    st.failed = "";
    this.renderHits(st);
    this.renderOrigin(tab.url, st);
    doc.innerHTML = '<div class="ds-msg sub">Loading the datasheet…</div>';
    try {
      if (!st.info) {
        const info = await datasheetInfo(part);
        if (token !== this.token) return;
        st.info = info;
        this.$(".ds-title").textContent = `Datasheet: ${info.mpn || part}`;
        this.renderOrigin(tab.url, st);
      }
    } catch (err) {
      if (token !== this.token) return;
      return this.fail(tab.url, st, err instanceof ApiError || err instanceof Error ? err.message : String(err));
    }
    const info = st.info;
    this.$(".ds-outline").innerHTML = outlineHtml(info);
    this.$(".ds-pages").innerHTML = Array.from({ length: info.pages }, (_, i) =>
      `<button class="ds-pg mono" data-page="${i + 1}">${i + 1}</button>`).join("");
    try {
      const { PdfPages } = await import("./datasheetPdf"); // pdf.js: its own chunk
      if (token !== this.token) return;
      doc.replaceChildren();
      const pdf = new PdfPages(doc, (n) => this.shown(n));
      this.pdf = pdf;
      pdf.setZoom(st.zoom);
      await pdf.load(datasheetFileUrl(info.mpn || part));
      if (token !== this.token) return;
    } catch (err) {
      if (token !== this.token) return;
      this.pdf?.destroy();
      this.pdf = null;
      st.info = null;
      return this.fail(tab.url, st, `the PDF could not be opened: ${err instanceof Error ? err.message : err}`);
    }
    this.go(clampPage(tab.page, info.pages));
    if (st.scroll) doc.scrollTop = st.scroll; // back where the reader left it
  }

  private fail(callerUrl: string | undefined, st: TabState, why: string): void {
    st.failed = why;
    const link = this.renderOrigin(callerUrl, st);
    this.$(".ds-doc").innerHTML = `<div class="ds-msg err"><div>This datasheet can't be shown in Netloom</div>${link}</div>`;
    this.host.toast(`datasheet: ${why}`, true);
  }

  /** The 'Open original' link: in the header, or (returned) inside the message when the datasheet cannot be shown. */
  private renderOrigin(callerUrl: string | undefined, st: TabState): string {
    const url = originalUrl(callerUrl, st.info?.facts.source);
    const link = url ? originalLink(url) : "";
    this.$(".ds-origin").innerHTML = st.failed ? "" : link;
    return st.failed ? link : "";
  }

  private go(page: number, hit = -1): void {
    const st = this.cur();
    if (!st?.info) return;
    if (hit >= 0) st.hit = hit;
    const n = clampPage(page, st.info.pages);
    this.pdf?.goTo(n);
    this.shown(n);
  }

  private setZoom(zoom: number): void {
    const st = this.cur();
    if (!st) return;
    st.zoom = zoom;
    this.pdf?.setZoom(zoom);
    this.$(".ds-zoom").textContent = zoom ? `${zoom}%` : "fit";
  }

  /** The page in view changed (a jump or the user's scrolling). */
  private shown(page: number): void {
    const st = this.cur();
    const tab = this.activeTab();
    if (!st?.info || !tab) return;
    tab.page = page;
    this.$(".ds-info").innerHTML = factsHtml(st.info, page);
    this.el.querySelectorAll<HTMLElement>(".ds-pg").forEach((b) => b.classList.toggle("on", Number(b.dataset.page) === page));
    this.renderHits(st);
    this.save();
  }

  private async search(): Promise<void> {
    const st = this.cur();
    const part = this.model.active;
    if (!st || !part) return;
    st.query = this.$<HTMLInputElement>(".ds-find input").value.trim();
    st.hits = [];
    st.hit = -1;
    st.searched = false;
    if (!st.info || !st.query) return this.renderHits(st);
    try {
      st.hits = (await datasheetSearch(st.info.mpn || part, st.query)).hits;
    } catch (err) {
      this.host.toast(`search failed: ${err instanceof Error ? err.message : err}`, true);
      return;
    }
    st.searched = true;
    if (this.model.active !== part) return; // the reader moved on; the matches wait in that tab
    if (st.hits.length) this.step(1);
    else this.renderHits(st);
  }

  private step(dir: 1 | -1): void {
    const st = this.cur();
    if (!st) return;
    const next = stepMatch(st.hit, st.hits.length, dir);
    if (next < 0) return;
    this.go(st.hits[next].page, next);
  }

  private renderHits(st: TabState): void {
    const count = this.$(".ds-count");
    const list = this.$(".ds-hits");
    count.textContent = st.hits.length ? `${st.hit + 1} / ${st.hits.length}` : st.searched ? "no matches" : "";
    list.innerHTML = st.hits.length
      ? `<div class="sub ds-label">Matches</div>` + st.hits.map((h, i) =>
          `<button class="ds-jump${i === st.hit ? " on" : ""}" data-page="${h.page}" data-hit="${i}"><span>${esc(h.snippet)}</span><span class="sub mono">${h.page}</span></button>`).join("")
      : st.searched ? '<div class="sub">no matches</div>' : "";
  }
}
