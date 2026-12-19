// Project pane (left edge): the open project's schematics, boards and
// simulations, and the other KiCad projects under NETLOOM_ROOTS. Opening another
// project switches the viewer; every open tab reloads into it.

import { ApiError, boardRepoPreviewOpen, boardRepoSearch, deleteFile, deleteProject, fetchFiles, getSettings, listAssemblies, listProjects, openProject, renameFile, simDecks } from "../api/client";
import type { BoardRepoHit, BoardRepoShown, FilesTree, ProjectFile, ProjectRow } from "../api/types";
import type { Outline } from "./context";
import { netRowLabel, netSections,type OutlineNet } from "./netGroups";
import { BoardRepoSearch, IDLE_TEXT, type SearchState } from "./boardRepoSearch";
import { IDLE_HINT, boardOf, chooseHit, submitLink, versionLabel } from "./boardRepoPreview";
import type { FileNode } from "../api/types";
import { findNode, foldKey, groupFiles, moveSelection, viewerFor, visibleRows } from "./filesModel";
import type { FileRow, ViewerKind } from "./filesModel";

export interface NavHost {
  files(): ProjectFile[];
  project(): { name: string; path: string } | null;
  active(): { ws: string; file: string };
  /** Unsaved text in a workspace that a page reload would drop, else null. */
  unsaved?(): string | null;
  openFile(file: string): void;
  /** Show a file without an editor view in the PDF viewer, image viewer or details panel. */
  openViewer(node: FileNode, kind: Exclude<ViewerKind, "editor">): void;
  /** Parts and nets of the document in front (null: 3D, simulation, nothing loaded). */
  outline(): Outline | null;
  /** Select a part or highlight a net in the editor in front. */
  show(name: string): void;
  toast(text: string, bad?: boolean): void;
  /** Start the new-project flow (the same as Menu > New project). */
  newProject(): void;
  /** Open the Settings dialog (the BoardRepo field points at Settings › Web access). */
  openSettings?(): void;
  /** The pane's tab changed (History reads its data when it comes into view). */
  tabChanged?(tab: NavTab): void;
}

type BrState = { kind: "idle" } | { kind: "opening"; board: string } | { kind: "error"; text: string } | { kind: "opened" };
const BR_ICONS: Record<string, string> = {
  loader: '<path d="M21 12a9 9 0 1 1-6.2-8.56"></path>',
  alert: '<circle cx="12" cy="12" r="10"></circle><path d="M12 8v4M12 16h.01"></path>',
  search: '<circle cx="11" cy="11" r="8"></circle><path d="m21 21-4.3-4.3"></path>',
  searchx: '<path d="m13.5 8.5-5 5M8.5 8.5l5 5"></path><circle cx="11" cy="11" r="8"></circle><path d="m21 21-4.3-4.3"></path>',
  wifioff: '<path d="M12 20h.01M8.5 16.4a5 5 0 0 1 7 0M2 8.8a15 15 0 0 1 4.2-2.6M5 12.9a10 10 0 0 1 5.2-2.7M22 2L2 22"></path>',
};
const KEY = "netloom.nav";
const FROM_SEARCH_KEY = "netloom.nav.br-from-search";
const TAB_KEY ="netloom.nav.tab";
export type NavTab = "project" | "design" | "files" | "history";
/** "2026-11-20 10:31:05 +0100" -> "today 10:31" / "20 Nov 10:31". */
export function shortDate(iso: string, now = new Date()): string {
  const m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(iso);
  if (!m) return iso;
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${`${m[1]}-${m[2]}-${m[3]}` === today ? "today" : `${Number(m[3])} ${months[Number(m[2]) - 1]}`} ${m[4]}:${m[5]}`;
}
const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const home = (p: string) => p.replace(/^\/Users\/[^/]+/, "~");

export class ProjectNav {
  private projects: ProjectRow[] = [];
  private decks: string[] = [];
  private filter = "";
  private tab: NavTab = "project";
  private picked = "";
  private busyTimer = 0;
  private busy: string | null = null;
  // Files tab: view state lives in memory only
  private tree: FilesTree | null = null;
  private fileFilter = "";
  private showHidden = false;
  private selected: string | null = null;
  private folded = new Set<string>();
  private openGroups = new Set<string>();
  private treeStale = false;

  constructor(private el: HTMLElement, private host: NavHost) {
    el.innerHTML = `<div class="seg nav-tabs" role="group" aria-label="Left pane">
        <button type="button" data-nav="project" title="Files of this project and the other projects">Project</button>
        <button type="button" data-nav="design" title="Parts and nets of the open document">Design</button>
        <button type="button" data-nav="files" title="Every file of the project folder, grouped">Files</button>
        <button type="button" data-nav="history" title="Versions of the open file (yours and the agent's) and the project's git state">History</button></div>
      <div class="nav-pane" data-pane="project"><div class="nav-files"></div>
      <div class="nav-sec nav-proj-head"><span>Projects</span><span class="nav-proj-btns"><button type="button" class="nav-new" title="Create a new project" aria-label="Create a new project">+ New</button><button class="nav-refresh" title="Rescan NETLOOM_ROOTS" aria-label="Rescan projects">↻</button></span></div>
      <input class="nav-filter mono" placeholder="filter projects" aria-label="Filter projects" spellcheck="false">
      <div class="nav-projects"></div>
      <div class="nav-boardrepo"><div class="nav-sec"><span>Open from BoardRepo</span></div>
        <label class="nav-brs-field"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${BR_ICONS.search}</svg><input class="nav-brs-input" type="search" placeholder="Search BoardRepo by name" aria-label="Search BoardRepo" spellcheck="false"></label>
        <div class="nav-brs-status" aria-live="polite"></div>
        <div class="nav-br-row"><input class="nav-br-input" placeholder="owner/board or link" aria-label="BoardRepo link" spellcheck="false">
          <button type="button" class="btn nav-br-go">Preview</button></div>
        <p class="nav-br-hint" aria-live="polite"></p></div></div>
      <div class="nav-pane nav-design" data-pane="design" hidden></div>
      <div class="nav-pane nav-files-tab" data-pane="files" hidden>
        <input class="files-filter mono" placeholder="filter files" aria-label="Filter files" spellcheck="false">
        <label class="files-hidden sub"><input type="checkbox" class="files-hidden-box"> Show hidden files</label>
        <div class="files-groups"></div>
        <div class="files-tree" role="tree" tabindex="0" aria-label="Project files"></div></div>
      <div class="nav-pane nav-history-tab" data-pane="history" aria-label="History" hidden><div class="nav-history"></div></div>`;
    try {
      const saved = localStorage.getItem(TAB_KEY);
      if (saved === "design" || saved === "files" || saved === "history") this.tab = saved;
    } catch {
      // storage blocked: start on the project
    }
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const op = t.closest<HTMLElement>("[data-file-op]");
      if (op) return void this.fileOp(op.dataset.fileOp as "rename" | "delete", op.dataset.target!);
      const f = t.closest<HTMLElement>("[data-file]");
      if (f) this.host.openFile(f.dataset.file!);
      const del = t.closest<HTMLElement>("[data-delete]");
      if (del) void this.remove(del.dataset.delete!);
      const p = t.closest<HTMLElement>("[data-project]");
      if (p) void this.switchTo(p.dataset.project!);
      const nw = t.closest<HTMLElement>(".nav-new, .nav-empty-new");
      if (nw && nw.getAttribute("aria-disabled") !== "true") this.host.newProject();
      if (t.closest(".nav-empty-open")) {
        this.setTab("project");
        this.el.querySelector<HTMLElement>('[data-nav="project"]')!.focus();
      }
      if (t.closest(".nav-refresh")) void this.load(true);
      const tab = t.closest<HTMLElement>("[data-nav]");
      if (tab) this.setTab(tab.dataset.nav as NavTab);
      const show = t.closest<HTMLElement>("[data-show]");
      if (show) {
        this.picked = show.dataset.show!;
        this.host.show(this.picked);
        this.renderDesign();
      }
    });
    el.querySelector(".nav-tabs")!.addEventListener("keydown", (e) => {
      const key = (e as KeyboardEvent).key;
      const tabs = [...el.querySelectorAll<HTMLElement>("[data-nav]")];
      const at = tabs.indexOf(document.activeElement as HTMLElement);
      const to = key === "ArrowRight" ? at + 1 : key === "ArrowLeft" ? at - 1 : key === "Home" ? 0 : key === "End" ? tabs.length - 1 : -1;
      if (at < 0 || to < 0 || to >= tabs.length) return;
      e.preventDefault();
      e.stopPropagation();
      this.setTab(tabs[to].dataset.nav as NavTab);
      tabs[to].focus();
    });
    el.querySelector(".nav-filter")!.addEventListener("input", (e) => {
      this.filter = (e.target as HTMLInputElement).value.trim().toLowerCase();
      this.renderProjects();
    });
    el.querySelector(".nav-filter")!.addEventListener("keydown", (e) => (e as KeyboardEvent).stopPropagation());
    const brInput = el.querySelector<HTMLInputElement>(".nav-br-input")!;
    brInput.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if ((e as KeyboardEvent).key === "Enter") void this.openBoardRepo();
    });
    brInput.addEventListener("input", () => {
      if (this.br.kind === "error") this.setBr({ kind: "idle" });
    });
    this.wireSearch();
    el.querySelector(".nav-br-go")!.addEventListener("click", () => void this.openBoardRepo());
    el.querySelector(".nav-br-hint")!.addEventListener("click", (e) => {
      if ((e.target as HTMLElement).closest("[data-br-settings]")) this.host.openSettings?.();
    });
    this.renderBr();
    this.wireFiles();
    this.setOpen(this.remembered());
  }

  private wireFiles(): void {
    const pane = this.el.querySelector<HTMLElement>(".nav-files-tab")!;
    // nothing typed or navigated in the Files pane reaches the shell's shortcuts
    pane.addEventListener("keydown", (e) => e.stopPropagation());
    pane.querySelector(".files-filter")!.addEventListener("input", (e) => {
      this.fileFilter = (e.target as HTMLInputElement).value;
      this.renderTree();
    });
    pane.querySelector(".files-hidden-box")!.addEventListener("change", (e) => {
      this.showHidden = (e.target as HTMLInputElement).checked;
      this.renderFiles();
    });
    pane.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const g = t.closest<HTMLElement>("[data-group]");
      if (g) {
        const id = g.dataset.group!;
        if (!this.openGroups.delete(id)) this.openGroups.add(id);
        return this.renderGroups();
      }
      const gf = t.closest<HTMLElement>("[data-gfile]");
      if (gf) return this.openPath(gf.dataset.gfile!);
      const row = t.closest<HTMLElement>("[data-tpath]");
      if (!row || row.dataset.more !== undefined) return;
      this.selected = row.dataset.tpath!;
      if (row.dataset.folder) this.toggleFolder(this.selected);
      else this.openPath(this.selected);
      this.renderTree();
    });
    pane.querySelector(".files-tree")!.addEventListener("keydown", (e) => {
      const key = (e as KeyboardEvent).key;
      if (!this.tree) return;
      if (key === "ArrowUp" || key === "ArrowDown") {
        this.selected = moveSelection(this.rows(), this.selected, key);
      } else if (key === "ArrowLeft" || key === "ArrowRight") {
        this.folded = foldKey(this.selected, key, this.folded, this.tree);
      } else if (key === "Enter" && this.selected) {
        const row = this.rows().find((r) => r.path === this.selected);
        if (row?.isFolder) this.toggleFolder(row.path);
        else if (row) this.openPath(row.path);
      } else return;
      e.preventDefault();
      this.renderTree();
    });
  }

  private rows(): FileRow[] {
    return this.tree ? visibleRows(this.tree, { showHidden: this.showHidden, filter: this.fileFilter, folded: this.folded }) : [];
  }

  private toggleFolder(path: string): void {
    if (!this.folded.delete(path)) this.folded.add(path);
  }

  /** Open a file in its view: the editor, the PDF or image viewer, or the details panel. */
  private openPath(path: string): void {
    this.selected = path;
    const kind = viewerFor(path);
    if (kind === "editor") return this.host.openFile(path);
    const node = this.tree ? findNode(this.tree, path) : null;
    if (node) this.host.openViewer(node, kind);
  }

  /** The server reported file changes: reload the tree now, or when the tab is next shown. */
  filesChanged(): void {
    if (this.tab === "files") void this.loadFiles();
    else this.treeStale = true;
  }

  private async loadFiles(): Promise<void> {
    this.treeStale = false;
    try {
      this.tree = await fetchFiles();
    } catch (err) {
      this.host.toast(`files: ${err instanceof ApiError ? err.message : err}`, true);
      return;
    }
    this.renderFiles();
  }

  private renderFiles(): void {
    this.renderGroups();
    this.renderTree();
  }

  private renderGroups(): void {
    const el = this.el.querySelector<HTMLElement>(".files-groups")!;
    if (!this.tree) return void (el.innerHTML = "");
    el.innerHTML = groupFiles(this.tree, this.showHidden)
      .map((g) => {
        const open = this.openGroups.has(g.id);
        const list = open
          ? g.files.map((f) => `<button type="button" class="nav-item files-gitem${f.path === this.selected ? " sel" : ""}" data-gfile="${esc(f.path)}" title="${esc(f.path)}"><span class="nav-ic fk-${esc(f.kind)}"></span><span class="nav-name">${esc(f.path)}</span></button>`).join("")
          : "";
        return `<button type="button" class="nav-sec files-group" data-group="${g.id}" aria-expanded="${open}"><span>${open ? "▾" : "▸"} ${g.label}</span><span class="sub">${g.count}</span></button>${list}`;
      })
      .join("");
  }

  private renderTree(): void {
    const el = this.el.querySelector<HTMLElement>(".files-tree")!;
    if (!this.tree) return void (el.innerHTML = "");
    const rows = this.rows();
    const row = (r: FileRow) => {
      const pad = `style="padding-left:${8 + r.depth * 12}px"`;
      if (r.more !== undefined) return `<div class="nav-item files-row files-more sub" data-tpath="${esc(r.path)}" data-more="${r.more}" ${pad}>more... (${r.more})</div>`;
      const icon = r.isFolder ? (r.folded ? "folder" : "folder-open") : r.node.kind;
      return `<div class="nav-item files-row${r.path === this.selected ? " sel" : ""}" role="treeitem" data-tpath="${esc(r.path)}"${r.isFolder ? ` data-folder="1" aria-expanded="${!r.folded}"` : ""} title="${esc(r.path)}" ${pad}><span class="nav-ic fk-${esc(icon)}"></span><span class="nav-name">${esc(r.name)}</span></div>`;
    };
    el.innerHTML = rows.length ? rows.map(row).join("") : '<div class="sub nav-empty">no files</div>';
  }

  private remembered(): boolean {
    try {
      return localStorage.getItem(KEY) !== "closed";
    } catch {
      return true;
    }
  }

  setOpen(open: boolean): void {
    document.body.classList.toggle("nav-closed", !open);
    try {
      localStorage.setItem(KEY, open ? "open" : "closed");
    } catch {
      // not remembered
    }
    window.dispatchEvent(new Event("resize")); // canvases refit to the new width
  }

  /** The tab in view; null while the pane is folded away. */
  get shown(): NavTab | null {
    return document.body.classList.contains("nav-closed") ? null : this.tab;
  }

  /** Where the History pane draws itself. */
  get historyEl(): HTMLElement {
    return this.el.querySelector<HTMLElement>(".nav-history")!;
  }

  setTab(tab: NavTab): void {
    const was = this.tab;
    this.tab = tab;
    try {
      localStorage.setItem(TAB_KEY, tab);
    } catch {
      // not remembered
    }
    this.render();
    if (was !== tab) this.host.tabChanged?.(tab);
  }

  private renderDesign(): void {
    const pane = this.el.querySelector<HTMLElement>(".nav-design")!;
    const o = this.host.outline();
    if (!o) {
      pane.innerHTML = `<div class="nav-design-empty">
        <div class="nav-empty-ic" aria-hidden="true"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/></svg></div>
        <div class="nav-empty-title">Nothing open yet</div>
        <div class="nav-empty-line">Parts and nets of the open schematic or board appear here.</div>
        <div class="nav-empty-actions"><button type="button" class="btn primary nav-empty-open">Open a file</button><button type="button" class="btn nav-empty-new">New project</button></div></div>`;
      // Enter and Space on these buttons must not reach the shell's shortcuts
      pane.querySelector(".nav-design-empty")!.addEventListener("keydown", (e) => e.stopPropagation());
      this.showBusy(this.busy);
      return;
    }
    const row = (name: string, detail: string, cls: string, extra = "", label = name) =>
      `<button class="nav-item${name === this.picked ? " sel" : ""}" data-show="${esc(name)}" title="${esc(label)}"${label !== name ? ` aria-label="${esc(label)}"` : ""}>
        <span class="nav-ic ${cls}"></span><span class="nav-name mono">${esc(name)}</span>${extra}<span class="sub nav-count mono">${esc(detail)}</span></button>`;
    const netRow = (n: OutlineNet) =>
      row(
        n.name,
        n.pins === null ? "" : `${n.pins} pin${n.pins === 1 ? "" : "s"}`,
        "ic-net",
        (n.cls ? `<span class="nav-cls mono" title="${esc(n.cls)}">${esc(n.cls)}</span>` : "") +
          (n.drc > 0
            ? `<span class="nav-drc mono" title="${n.drc} DRC error${n.drc === 1 ? "" : "s"}"><svg viewBox="0 0 24 24" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/></svg>${n.drc}</span>`
            : ""),
        netRowLabel(n),
      );
    const nets = netSections(o.nets)
      .map((s) => `<div class="nav-grp"><span class="nav-grp-name">${s.title}</span><span class="nav-grp-rule"></span><span class="nav-grp-count mono">${s.nets.length}</span></div>${s.nets.map(netRow).join("")}`)
      .join("");
    pane.innerHTML =
      `<div class="nav-sec"><span>Components</span><span class="sub">${o.parts.length}</span></div>` +
      (o.parts.map((p) => row(p.ref, p.value, "ic-part")).join("") || '<div class="sub nav-empty">no parts</div>') +
      `<div class="nav-sec"><span>Nets</span><span class="sub">${o.nets.length}</span></div>` +
      (nets || '<div class="sub nav-empty">no named nets</div>');
  }

  toggle(): void {
    this.setOpen(document.body.classList.contains("nav-closed"));
  }

  // ---- BoardRepo link field ---- //
  private br: BrState = { kind: "idle" };
  private webOn: boolean | null = null;
  private previewShown: BoardRepoShown | null = null;

  /** The open project is (or is no longer) a BoardRepo preview: the field says so. */
  setPreview(shown: BoardRepoShown | null): void {
    this.previewShown = shown;
    const input = this.el.querySelector<HTMLInputElement>(".nav-br-input")!;
    // a board chosen from the search leaves the link field empty (the flag is set just before the reload)
    let fromSearch = false;
    try {
      if (shown) {
        fromSearch = sessionStorage.getItem(FROM_SEARCH_KEY) !== null;
        sessionStorage.removeItem(FROM_SEARCH_KEY);
      }
    } catch {
      // storage blocked: the field is filled as for a pasted link
    }
    if (shown && !input.value && !fromSearch) input.value = `${shown.owner}/${shown.board}${shown.version ? `@${versionLabel(shown.version)}` : ""}`;
    if (!shown && this.br.kind === "opened") this.br = { kind: "idle" };
    this.renderBr();
  }

  private setBr(s: BrState): void {
    this.br = s;
    this.renderBr();
  }

  private renderBr(): void {
    const input = this.el.querySelector<HTMLInputElement>(".nav-br-input")!;
    const go = this.el.querySelector<HTMLElement>(".nav-br-go")!;
    const hint = this.el.querySelector<HTMLElement>(".nav-br-hint")!;
    const opening = this.br.kind === "opening";
    const webOff = this.webOn === false;
    this.el.querySelectorAll(".nav-brs-hit").forEach((b) => b.setAttribute("aria-disabled", String(opening)));
    go.textContent = opening ? "Opening…" : "Preview";
    go.setAttribute("aria-disabled", String(opening || webOff));
    go.classList.toggle("busy", opening || webOff);
    input.classList.toggle("bad", this.br.kind === "error");
    const icon = (name: string) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${BR_ICONS[name]}</svg>`;
    const shown = this.previewShown;
    if (this.br.kind === "opening") hint.innerHTML = `${icon("loader")}<span>Opening ${esc(this.br.board)}…</span>`;
    else if (this.br.kind === "error") hint.innerHTML = `${icon("alert")}<span>${esc(this.br.text)}</span>`;
    else if (webOff) hint.innerHTML = `${icon("wifioff")}<span>Opening a BoardRepo board needs web access. Turn it on in <button type="button" data-br-settings>Settings › Web access</button>.</span>`;
    else if (shown) hint.textContent = `Showing ${[`${shown.owner}/${shown.board}`, versionLabel(shown.version)].filter(Boolean).join(" ")} as a preview.`;
    else hint.textContent = IDLE_HINT;
    hint.classList.toggle("bad", this.br.kind === "error");
  }

  /** Open the link field's text, or `link` (the link of a chosen search hit, unchanged) as the read-only preview. */
  private async openBoardRepo(chosen?: BoardRepoHit): Promise<void> {
    if (this.br.kind === "opening") return;
    const text = chosen ? chosen.link : this.el.querySelector<HTMLInputElement>(".nav-br-input")!.value;
    if (!text.trim()) return;
    // the setting may have changed since the pane loaded; an unreadable setting leaves the decision to the server
    this.webOn = await getSettings().then((s) => s.web?.enabled === true, () => true);
    this.searcher.setWeb(this.webOn);
    this.setBr({ kind: "opening", board: boardOf(text) });
    const r = chosen ? await chooseHit(chosen, this.webOn, boardRepoPreviewOpen) : await submitLink(text, this.webOn, boardRepoPreviewOpen);
    if (r.kind === "opened") {
      this.setBr({ kind: "opened" });
      if (chosen) {
        try { sessionStorage.setItem(FROM_SEARCH_KEY, "1"); } catch { /* storage blocked */ }
      }
      // every open tab reloads into the project the server switched to
      location.href = `${location.pathname}?view=${encodeURIComponent(this.host.active().ws)}`;
    } else this.setBr(r.kind === "error" ? { kind: "error", text: r.text } : { kind: "idle" });
  }

  // ---- BoardRepo search ---- //
  private hits: BoardRepoHit[] = [];
  private searcher = new BoardRepoSearch(boardRepoSearch, (st) => this.renderSearch(st));

  private wireSearch(): void {
    const input = this.el.querySelector<HTMLInputElement>(".nav-brs-input")!;
    const status = this.el.querySelector<HTMLElement>(".nav-brs-status")!;
    input.addEventListener("input", () => this.searcher.input(input.value));
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      const k = (e as KeyboardEvent).key;
      if (k === "Enter") this.searcher.submit(input.value);
      else if (k === "ArrowDown") {
        const first = status.querySelector<HTMLElement>(".nav-brs-hit");
        if (first) { e.preventDefault(); first.focus(); }
      }
    });
    status.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-br-settings]")) this.host.openSettings?.();
      const hit = t.closest<HTMLElement>(".nav-brs-hit");
      if (hit && hit.getAttribute("aria-disabled") !== "true") { const h = this.hits[Number(hit.dataset.i)]; if (h) void this.openBoardRepo(h); }
    });
    status.addEventListener("keydown", (e) => {
      e.stopPropagation();
      const k = (e as KeyboardEvent).key;
      const hits = [...status.querySelectorAll<HTMLElement>(".nav-brs-hit")];
      const i = hits.indexOf(document.activeElement as HTMLElement);
      if (i < 0) return;
      if (k === "ArrowDown" && i < hits.length - 1) { e.preventDefault(); hits[i + 1].focus(); }
      else if (k === "ArrowUp") { e.preventDefault(); (i > 0 ? hits[i - 1] : input).focus(); }
      else if (k === "Escape") input.focus();
    });
    this.renderSearch(this.searcher.state);
  }

  private renderSearch(st: SearchState): void {
    const input = this.el.querySelector<HTMLInputElement>(".nav-brs-input")!;
    const box = this.el.querySelector<HTMLElement>(".nav-brs-status")!;
    const off = st.kind === "web_off";
    input.setAttribute("aria-disabled", String(off));
    input.readOnly = off;
    this.el.querySelector(".nav-brs-field")!.classList.toggle("off", off);
    const icon = (name: string) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${BR_ICONS[name]}</svg>`;
    const line = (cls: string, ic: string, html: string) => { box.innerHTML = `<p class="nav-brs-line ${cls}">${ic ? icon(ic) : ""}<span>${html}</span></p>`; };
    const hadFocus = box.contains(document.activeElement);
    if (st.kind === "idle") line("", "", IDLE_TEXT);
    else if (st.kind === "searching") line("", "loader", "Searching BoardRepo…");
    else if (st.kind === "error") line("bad", "alert", esc(st.text));
    else if (off) line("", "wifioff", 'Searching BoardRepo needs web access. Turn it on in <button type="button" data-br-settings>Settings › Web access</button>.');
    else if (st.kind === "empty") {
      box.innerHTML = `<div class="nav-brs-empty">${icon("searchx")}<b>No boards found</b><span>Check the spelling, or paste a link below.</span></div>`;
    } else {
      box.innerHTML = `<p class="nav-brs-line">${st.hits.length === 1 ? "1 board found" : `${st.hits.length} boards found`}</p>`;
      const list = document.createElement("div");
      list.className = "nav-brs-hits";
      list.setAttribute("role", "listbox");
      list.setAttribute("aria-label", "BoardRepo boards");
      this.hits = st.hits;
      for (const [i, h] of st.hits.entries()) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "nav-brs-hit";
        b.setAttribute("role", "option");
        b.setAttribute("aria-disabled", String(this.br.kind === "opening"));
        b.dataset.i = String(i);
        const parts: [string, string][] = [["nav-brs-name", `${h.owner}/${h.board}`], ["nav-brs-title", h.title],
          ["nav-brs-desc", h.description], ["nav-brs-ver", h.version ? `Version ${h.version}` : ""]];
        for (const [cls, text] of parts) {
          if (!text) continue;
          const d = document.createElement("span");
          d.className = cls;
          d.textContent = text;
          b.append(d);
        }
        list.append(b);
      }
      box.append(list);
    }
    if (hadFocus && !box.contains(document.activeElement)) input.focus();
  }

  async load(fresh = false): Promise<void> {
    void getSettings().then((s) => { this.webOn = s.web?.enabled === true; this.searcher.setWeb(this.webOn); this.renderBr(); }, () => undefined);
    try {
      const [p, d, a] = await Promise.all([listProjects(fresh), simDecks().catch(() => ({ decks: [] as string[] })),
        listAssemblies().catch(() => ({ files: [] as string[] }))]);
      this.projects = p.projects;
      this.decks = d.decks;
      this.assemblies = a.files;
      this.showBusy(p.busy);
    } catch (err) {
      this.host.toast(`projects: ${err instanceof ApiError ? err.message : err}`, true);
    }
    this.render();
  }

  /** The server's reason a new project is refused now (null: free), on the header button and the Design tab's. */
  private showBusy(reason?: string | null): void {
    this.busy = reason || null;
    this.el.querySelectorAll<HTMLElement>(".nav-new, .nav-empty-new").forEach((b) => {
      b.setAttribute("aria-disabled", String(!!reason));
      b.classList.toggle("busy", !!reason);
      b.title = reason || "Create a new project";
      if (reason) b.setAttribute("aria-description", reason);
      else b.removeAttribute("aria-description");
    });
  }

  /** An agent turn or board run started or ended: re-read the busy reason, not the list. */
  refreshBusy(): void {
    clearTimeout(this.busyTimer);
    this.busyTimer = window.setTimeout(() => {
      listProjects().then((p) => this.showBusy(p.busy), () => undefined);
    }, 400);
  }

  render(): void {
    this.el.querySelectorAll<HTMLElement>("[data-nav]").forEach((b) => {
      b.classList.toggle("sel", b.dataset.nav === this.tab);
      b.setAttribute("aria-pressed", String(b.dataset.nav === this.tab));
      // roving tabindex: one Tab leaves the strip for the pane (arrow keys move between the tabs)
      b.tabIndex = b.dataset.nav === this.tab ? 0 : -1;
    });
    this.el.querySelectorAll<HTMLElement>("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== this.tab));
    if (this.tab === "design") this.renderDesign();
    if (this.tab === "files" && (!this.tree || this.treeStale)) void this.loadFiles();
    const files = this.host.files().map((f) => f.path);
    const proj = this.host.project();
    const act = this.host.active();
    const item = (f: string, icon: string) => {
      const name = f.split("/").pop()!;
      const dir = f.includes("/") ? f.slice(0, f.lastIndexOf("/") + 1) : "";
      return `<div class="nav-frow"><button class="nav-item${f === act.file ? " sel" : ""}" data-file="${esc(f)}" title="${esc(f)}">
        <span class="nav-ic ${icon}"></span><span class="nav-name">${dir ? `<span class="sub">${esc(dir)}</span>` : ""}${esc(name)}</span></button><button type="button" class="nav-op" data-file-op="rename" data-target="${esc(f)}" title="Rename" aria-label="Rename ${esc(name)}">✎</button><button type="button" class="nav-op nav-op-del" data-file-op="delete" data-target="${esc(f)}" title="Delete" aria-label="Delete ${esc(name)}">×</button></div>`;
    };
    const section = (title: string, list: string[], icon: string) =>
      list.length ? `<div class="nav-sec"><span>${title}</span><span class="sub">${list.length}</span></div>${list.map((f) => item(f, icon)).join("")}` : "";
    const sim = (f: string) => f.startsWith("sim/");
    this.el.querySelector(".nav-files")!.innerHTML =
      `<div class="nav-head"><b>${esc(proj?.name || "—")}</b><div class="sub mono" title="${esc(proj?.path)}">${esc(home(proj?.path || ""))}</div></div>` +
      section("Schematics", files.filter((f) => f.endsWith(".kicad_sch") && !sim(f)), "ic-sch") +
      section("Boards", files.filter((f) => f.endsWith(".kicad_pcb")), "ic-pcb") +
      section("Simulation", [...files.filter((f) => f.endsWith(".kicad_sch") && sim(f)), ...this.decks], "ic-sim") +
      section("Assemblies", this.assemblies, "ic-asm") +
      (files.length ? "" : '<div class="sub nav-empty">no KiCad files yet</div>');
    this.renderProjects();
  }

  private renderProjects(): void {
    const current = this.host.project()?.path || "";
    const list = this.projects.filter((p) => !this.filter || `${p.name} ${p.path}`.toLowerCase().includes(this.filter));
    this.el.querySelector(".nav-projects")!.innerHTML = list.length
      ? list.map((p) => `<div class="nav-prow"><button class="nav-item nav-project${p.path === current ? " sel" : ""}" data-project="${esc(p.path)}" title="${esc(p.path)}">
          <span class="nav-ic ic-proj"></span><span class="nav-name">${esc(p.name)}<span class="sub mono nav-where">${esc(home(folderOf(p.path)))}</span></span>
          <span class="sub nav-count">${p.sch ? `${p.sch} sch` : ""}${p.sch && p.pcb ? ", " : ""}${p.pcb ? `${p.pcb} pcb` : ""}</span></button>${p.outside ? "" : `<button type="button" class="nav-del" data-delete="${esc(p.path)}" title="Delete this project" aria-label="Delete project ${esc(p.name)}">×</button>`}</div>`).join("")
      : `<div class="sub nav-empty">${this.projects.length ? "no match" : "no projects under NETLOOM_ROOTS"}</div>`;
  }

  /** Delete a project after a confirmation that names it. The folder is moved to a trash folder, not erased. */
  private async remove(path: string): Promise<void> {
    const p = this.projects.find((x) => x.path === path);
    if (!p || !window.confirm(deleteQuestion(p.name, path === this.host.project()?.path))) return;
    if (path === this.host.project()?.path && !this.mayReload()) return;
    try {
      const out = await deleteProject(path, p.name);
      if (out.opened) { // the open project is gone: load the one the server opened
        location.href = `${location.pathname}?view=${encodeURIComponent(this.host.active().ws)}`;
        return;
      }
      this.host.toast(`${p.name} deleted (moved to ${home(out.trash)})`);
      await this.load();
    } catch (err) {
      this.host.toast(`delete project: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private assemblies: string[] = [];

  /** Rename or delete a schematic, board, simulation or assembly of the open project. */
  private async fileOp(op: "rename" | "delete", file: string): Promise<void> {
    const parts = fileParts(file);
    let moved: Record<string, string> = {};
    try {
      if (op === "rename") {
        const name = window.prompt(renameQuestion(file), parts.stem)?.trim();
        if (!name || name === parts.stem || !this.mayReload()) return;
        moved = (await renameFile(file, name)).moved || {};
      } else {
        if (!window.confirm(deleteFileQuestion(file)) || !this.mayReload()) return;
        await deleteFile(file);
        moved = { [file]: "" };
      }
      // every list and open view that named the file is stale: start again from the server's state,
      // on the file that was open (under its new name; a deleted one falls back to the first)
      const act = this.host.active();
      const open = fileAfterOp(act.file, moved);
      location.href = `${location.pathname}?view=${encodeURIComponent(act.ws)}${open ? `&file=${encodeURIComponent(open)}` : ""}`;
    } catch (err) {
      this.host.toast(`${op}: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** These actions reload the page: ask before unsaved text in a workspace is dropped. */
  private mayReload(): boolean {
    const what = this.host.unsaved?.();
    return !what || window.confirm(`${what} has unsaved changes. Discard them?`);
  }

  private async switchTo(path: string): Promise<void> {
    if (path === this.host.project()?.path || !this.mayReload()) return;
    try {
      await openProject(path);
      location.href = `${location.pathname}?view=${encodeURIComponent(this.host.active().ws)}`;
    } catch (err) {
      this.host.toast(`open project: ${err instanceof Error ? err.message : err}`, true);
    }
  }
}

/** What the user confirms before a project is deleted. */
/** The file to show after a rename or delete: the open one under its new name, "" when it is gone. */
export function fileAfterOp(open: string, moved: Record<string, string>): string {
  return open in moved ? moved[open] : open;
}

/** The folder a project sits in. Its name is the .kicad_pro's, which need not be the folder's. */
export function folderOf(path: string): string {
  return path.slice(0, Math.max(0, path.lastIndexOf("/")));
}

export function deleteQuestion(name: string, isOpen: boolean): string {
  return `Delete the project "${name}"?\n\nIts folder is moved to the trash folder .netloom-trash next to your projects and can be moved back from there.`
    + (isOpen ? "\n\nThis project is open: another project opens afterwards." : "");
}

const FILE_EXTS = [".assembly.json", ".kicad_sch", ".kicad_pcb", ".spice", ".cir", ".sp", ".net"];

/** Folder, name without extension, and extension of a design file. */
export function fileParts(file: string): { dir: string; stem: string; ext: string } {
  const dir = file.includes("/") ? file.slice(0, file.lastIndexOf("/") + 1) : "";
  const base = file.slice(dir.length);
  const ext = FILE_EXTS.find((e) => base.toLowerCase().endsWith(e)) ?? "";
  return { dir, stem: ext ? base.slice(0, base.length - ext.length) : base, ext };
}

/** A top-level schematic or board shares its name with the rest of its design. */
export function isDesignFile(file: string): boolean {
  return !file.includes("/") && /\.kicad_(sch|pcb)$/.test(file);
}

export function renameQuestion(file: string): string {
  const { stem } = fileParts(file);
  return isDesignFile(file)
    ? `New name for the design "${stem}" (without extension).\n\nIts schematic, board and project file share this name and are renamed together.`
    : `New name for ${file} (without extension).`;
}

export function deleteFileQuestion(file: string): string {
  return `Delete ${file}?\n\nThe file is moved to the trash folder .netloom/trash inside the project and can be moved back from there.`;
}
