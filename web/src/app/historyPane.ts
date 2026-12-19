// History pane (left edge): the versions of the open design file, each
// marked as the user's or the agent's change, with a read-only preview and
// restore; and the project's git state: changed files, commit, branches,
// merge, and the visual diff of a commit drawn on the schematic or board.

import { keepInput } from "../ui/keepInput";
import {
  ApiError, fetchBoard, fetchSchematic, fileHistory, fileVersion, gitAnswerVersions, gitBranches, gitCommitFiles, gitDiff, gitDocumentAt, gitDo, gitFetch, gitIncoming, gitLog, gitPull, gitPush, gitRemotes, gitStatus, normalizeBoard, normalizeSchematic,
  restoreVersion,
} from "../api/client";
import type { FileVersion, GitCommit, GitCommitFile, GitFile, GitIncoming, GitStatus } from "../api/client";
import { branchNameFor, branchOf, countLabel, fileChange, filterCommits, filtersActive, hiddenLabel, layout, onBranch, whenLabel } from "./historyGraph";
import type { GraphRow } from "./historyGraph";
import type { PcbDocument, SchDocument } from "../api/types";
import { aheadBehindLabel, commitProblem, fileRows, gitSignature, hasRepo, incomingRows, noRepoView, remoteControls, shouldAskVersions } from "./gitPanelModel";
import type { FileRow } from "./gitPanelModel";
import { diffBoard, diffSchematic } from "./diff";
import type { DocDiff } from "./diff";
import { diffMarks, emptyDocument } from "./gitDiff";
import type { DiffKind, DiffMarks } from "./gitDiff";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

type Doc = SchDocument | PcbDocument;

/** "20261126T125052_653Z" -> a Date (UTC). */
export function stampDate(stamp: string): Date | null {
  const m = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})_(\d{3})Z$/.exec(stamp);
  return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6], +m[7])) : null;
}

/** "today 13:50:52" / "25 Nov 09:12" in local time. */
export function stampLabel(stamp: string, now = new Date()): string {
  const d = stampDate(stamp);
  if (!d) return stamp;
  const pad = (n: number) => String(n).padStart(2, "0");
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay ? `today ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` : `${d.getDate()} ${months[d.getMonth()]} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** What differs between two states of one file (schematic or board). */
export function diffDocs(kind: "sch" | "pcb", from: Doc, to: Doc): DocDiff {
  return kind === "sch" ? diffSchematic(from as SchDocument, to as SchDocument) : diffBoard(from as PcbDocument, to as PcbDocument);
}

const ROW_H = 44;
const LANE_W = 14;
const laneX = (lane: number) => 9 + lane * LANE_W;

/** The graph column of one row: its lines and the commit's dot (a ring where HEAD is). */
export function rowSvg(row: GraphRow, head: boolean, dashed = false): string {
  const mid = ROW_H / 2;
  const paths = row.lines.map((l) => {
    const [y0, y1] = l.half === "top" ? [0, mid] : [mid, ROW_H];
    const [x0, x1] = [laneX(l.from), laneX(l.to)];
    const d = x0 === x1 ? `M${x0} ${y0}V${y1}` : `M${x0} ${y0}C${x0} ${(y0 + y1) / 2} ${x1} ${(y0 + y1) / 2} ${x1} ${y1}`;
    return `<path class="hg-l hg-c${l.lane % 5}" d="${d}"${dashed ? ' stroke-dasharray="3 3"' : ""}/>`;
  }).join("");
  const x = laneX(row.lane);
  const dot = dashed
    ? `<circle class="hg-ring hg-c${row.lane % 5}" cx="${x}" cy="${mid}" r="4.5" stroke-dasharray="2.5 2.5"/>`
    : head
      ? `<circle class="hg-ring hg-c${row.lane % 5}" cx="${x}" cy="${mid}" r="5"/><circle class="hg-dot hg-c${row.lane % 5}" cx="${x}" cy="${mid}" r="2"/>`
      : `<circle class="hg-dot hg-c${row.lane % 5}" cx="${x}" cy="${mid}" r="4"/>`;
  const w = laneX(row.width - 1) + 9;
  return `<svg class="hg-g" width="${w}" height="${ROW_H}" viewBox="0 0 ${w} ${ROW_H}" aria-hidden="true">${paths}${dot}</svg>`;
}

/** Files of a status in panel order: conflicts, staged, then the rest. */
export function sortFiles(files: GitFile[]): GitFile[] {
  const rank = (f: GitFile) => (f.state === "conflict" ? 0 : f.staged ? 1 : 2);
  return [...files].sort((a, b) => rank(a) - rank(b) || a.path.localeCompare(b.path));
}

export { commitProblem };

export interface HistoryHost {
  active(): { ws: string; file: string };
  /** The working copy of the open file (null: nothing loaded, or not an editor). */
  document(): { kind: "sch" | "pcb"; doc: Doc } | null;
  /** Show another state of the open file read-only; null goes back. */
  preview(doc: Doc | null, marks: string[] | DiffMarks, label: string, restore?: () => void): void;
  /** Open the workspace of `file` and show `doc` read-only with the diff marks drawn on it. */
  showDiff(file: string, doc: Doc, marks: DiffMarks, label: string): Promise<void>;
  /** Files or branches changed underneath: re-read the project and the open file. */
  reload(): Promise<void>;
  toast(text: string, bad?: boolean): void;
}

export class HistoryPane {
  private versions: FileVersion[] = [];
  private status: GitStatus | null = null;
  private commits: GitCommit[] = [];
  private branchList: string[] = [];
  private busy = false;
  private seq = 0;
  private message = "";
  private newBranch = "";
  private mergePick = "";
  /** Inline notes: a refusal or pre-check problem, and the report of the last success. */
  private problem = "";
  private info = "";
  private lastError = "";
  /** The commit graph: search, the three filters, and the commit picked for its files. */
  private query = "";
  private fAi = false;
  private fYou = false;
  private fFile = false;
  private picked = "";
  private pickedFiles: GitCommitFile[] | null = null;
  /** What the picked commit changed in each schematic or board, in words. */
  private pickedChanges: Record<string, string> = {};
  /** "" shows every branch; a name only what that branch contains. */
  private branchView = "";
  private legend = false;
  /** The first parent of the picked commit (null: a root commit). */
  private pickedParent: string | null = null;
  /** The remote: its names and the current one, what the last fetch brought (and its SHA, the one Merge incoming merges). */
  private remotes: { remotes: string[]; current: string } | null = null;
  private incoming: GitIncoming | null = null;
  private counts: { behind: number; ahead: number } | null = null;
  /** "Fetching…", "Merging…" or "Pushing…" while one of them runs. */
  private working = "";
  /** The note belongs under the Remote buttons (the last action was fetch, pull or push), not under the commit box. */
  private remoteNote = false;

  constructor(private el: HTMLElement, private host: HistoryHost) {
    el.addEventListener("click", (e) => void this.onClick(e));
    el.addEventListener("change", (e) => void this.onChange(e));
    el.addEventListener("input", (e) => {
      const t = e.target as HTMLTextAreaElement | HTMLInputElement;
      if (t.name === "message") this.message = t.value;
      else if (t.name === "newbranch") this.newBranch = t.value;
      else if (t.name === "hq") {
        this.query = t.value;
        this.renderGraph();
      }
    });
    el.addEventListener("keydown", (e) => {
      const row = (e.target as HTMLElement).closest?.<HTMLElement>(".hg-row[data-commit]");
      const inc = (e.target as HTMLElement).closest?.<HTMLElement>(".git-file[data-incoming]");
      const target = row ?? inc;
      if (target && e.target === target && (e.key === "Enter" || e.key === " ")) {
        e.preventDefault();
        target.click();
      }
      e.stopPropagation();
    });
    // the server commits snapshots and files change behind the panel: re-read while it is on screen
    if (typeof setInterval === "function") setInterval(() => void this.poll(), 3000);
    if (typeof document !== "undefined") void this.askVersions();
  }

  private asking = false;

  /** Once per opened project: ask whether to keep a version history, if the server says the question is open. */
  private async askVersions(): Promise<void> {
    if (this.asking || document.getElementById("versions-ask")) return; // the nav tab and the dock tab hold one pane each: ask once
    const st = await gitStatus().catch(() => null);
    if (!shouldAskVersions(st) || this.asking) return;
    this.asking = true;
    const back = document.createElement("div");
    back.className = "dlg-back";
    back.id = "versions-ask";
    back.innerHTML = `<div class="dlg" role="dialog" aria-modal="true" aria-label="Keep a version history?" tabindex="-1" style="width:min(460px,100%)">
      <div class="dlg-head"><b>Keep a version history?</b></div>
      <div style="padding:14px 16px" class="sub">Yes creates a git repository in the project folder and saves snapshots of your changes automatically. No leaves the folder as it is. You can change this later with the snapshot switch in the History view.</div>
      <div class="err" data-ask-error role="alert" hidden style="margin:0 16px 12px"></div>
      <div class="dlg-foot"><button class="btn small" data-answer="later" hidden>Ask me later</button><button class="btn small" data-answer="no">No</button><button class="btn small primary" data-answer="yes">Yes, create a repository</button></div></div>`;
    document.body.appendChild(back);
    // Esc and "Ask me later" close without an answer: the question comes back with the next visit
    back.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") back.remove();
    });
    back.addEventListener("click", async (e) => {
      const answer = (e.target as HTMLElement).closest<HTMLElement>("[data-answer]")?.dataset.answer;
      if (answer === "later") return back.remove();
      if (answer !== "yes" && answer !== "no") return;
      back.querySelectorAll("button").forEach((b) => ((b as HTMLButtonElement).disabled = true));
      try {
        await gitAnswerVersions(answer);
        back.remove();
        await this.refresh();
      } catch (err) {
        // the answer could not be saved: say why in the dialog and offer a way out of it
        back.querySelectorAll("button").forEach((b) => ((b as HTMLButtonElement).disabled = false));
        const note = back.querySelector<HTMLElement>("[data-ask-error]")!;
        note.textContent = `That did not work: ${err instanceof Error ? err.message : err}`;
        note.hidden = false;
        back.querySelector<HTMLElement>("[data-answer=later]")!.hidden = false;
      }
    });
    back.querySelector<HTMLElement>("button.primary")?.focus();
  }

  private sig = "";

  /** Re-read git state in the background; redraw only if it changed and the user is not typing in the panel. */
  private async poll(): Promise<void> {
    if (this.busy || typeof document === "undefined" || document.hidden || !this.el.offsetParent) return;
    const seq = this.seq;
    const status = await gitStatus().catch(() => null);
    let commits: GitCommit[] = [];
    let branches: string[] = [];
    if (status?.repo) {
      [commits, branches] = await Promise.all([gitLog().then((r) => r.commits).catch(() => []), gitBranches().then((r) => r.branches).catch(() => [])]);
    }
    if (seq !== this.seq || this.busy) return;
    if (gitSignature(status, commits, branches) === this.sig) return;
    const a = document.activeElement;
    if (a && this.el.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return;
    await this.refresh();
  }

  /** Re-read versions and git state and draw the pane. */
  async refresh(): Promise<void> {
    const seq = ++this.seq;
    const file = this.host.active().file;
    const [versions, status] = await Promise.all([
      /\.kicad_(sch|pcb)$/.test(file) ? fileHistory(file).then((r) => r.versions).catch(() => [] as FileVersion[]) : Promise.resolve([] as FileVersion[]),
      gitStatus().catch(() => null),
    ]);
    let commits: GitCommit[] = [];
    let branches: string[] = [];
    let remotes: { remotes: string[]; current: string } | null = null;
    if (status?.repo) {
      [commits, branches, remotes] = await Promise.all([gitLog().then((r) => r.commits).catch(() => []), gitBranches().then((r) => r.branches).catch(() => []), gitRemotes().catch(() => null)]);
    }
    if (seq !== this.seq) return;
    this.remotes = remotes;
    this.versions = versions;
    this.status = status;
    this.commits = commits;
    this.branchList = branches;
    this.sig = gitSignature(status, commits, branches);
    this.render();
  }

  private render(): void {
    const file = this.host.active().file;
    const name = file.split("/").pop() || "";
    const versions = this.versions.length
      ? this.versions
          .map((v) => `<div class="hv-row${v.current ? " current" : ""}" data-ts="${esc(v.timestamp)}">
            <span class="hv-who ${v.author}" title="${v.author === "agent" ? `Changed by the agent${v.thread ? ` (thread ${esc(v.thread)})` : ""}` : "Changed by you"}">${v.author === "agent" ? "AI" : "You"}</span>
            <span class="nav-name">${esc(v.summary.replace(/\d{8}T\d{6}_\d{3}Z/g, (st) => `of ${stampLabel(st)}`))}</span><span class="sub mono">${esc(stampLabel(v.timestamp))}</span>
            ${v.current ? '<span class="sub">current</span>' : `<span class="hv-acts"><button class="btn small" data-hv="preview" title="Show this version read-only; what differs from the current file is marked">Preview</button><button class="btn small" data-hv="restore" title="Make this version the file again. The current state stays in the list">Restore</button></span>`}
          </div>`)
          .join("")
      : `<div class="sub nav-empty">${/\.kicad_(sch|pcb)$/.test(file) ? "No versions yet. Every save of this file adds one." : "Open a schematic or a board to see its versions."}</div>`;
    // the pane repaints by itself (a save, a commit, the git state read again): whoever is typing
    // a commit message or a search keeps the focus and the caret
    keepInput(this.el, () => {
      this.el.innerHTML = `<div class="nav-sec"><span>Versions${name ? `: ${esc(name)}` : ""}</span><span class="sub">${this.versions.length || ""}</span></div>${versions}
      <div class="nav-sec"><span>Git</span><button class="nav-refresh" data-git="refresh" title="Read the git state again" aria-label="Refresh git">↻</button></div>${this.gitHtml()}`;
      this.renderGraph();
    });
  }

  private graphFilter() {
    return { query: this.query, ai: this.fAi, you: this.fYou, file: this.fFile ? this.host.active().file : "" };
  }

  /** The commit graph, the count beside its heading and the picked commit's files. Search redraws only this. */
  private renderGraph(): void {
    const body = this.el.querySelector<HTMLElement>(".hg-body");
    if (!body) return;
    const f = this.graphFilter();
    const active = filtersActive(f);
    if (this.branchView && !this.branchList.includes(this.branchView)) this.branchView = "";
    const base = this.branchView ? onBranch(this.commits, this.branchView) : this.commits;
    const { shown, hidden } = filterCommits(base, f);
    const count = this.el.querySelector("[data-hg-count]");
    if (count) count.textContent = base.length ? countLabel(shown.length, base.length, active) : "";
    const view = this.el.querySelector<HTMLSelectElement>("select[name=hbranch]");
    if (view) view.innerHTML = `<option value="">All branches</option>${this.branchList.map((b) => `<option${b === this.branchView ? " selected" : ""}>${esc(b)}</option>`).join("")}`;
    this.el.querySelector("[data-hlegend]")?.setAttribute("aria-expanded", String(this.legend));
    this.el.querySelectorAll<HTMLElement>("[data-hf]").forEach((b) => {
      const on = b.dataset.hf === "ai" ? this.fAi : b.dataset.hf === "you" ? this.fYou : this.fFile;
      if (b.dataset.hf !== "clear") b.setAttribute("aria-pressed", String(on));
    });
    if (!this.commits.length) {
      body.innerHTML = '<div class="sub nav-empty">No commits yet.</div>';
      return;
    }
    // filtered: the matches on one line, the commits between them folded away
    const rows: GraphRow[] = active
      ? shown.map((c, i) => ({ hash: c.hash, lane: 0, width: 1, lines: [
          ...(i > 0 ? [{ from: 0, to: 0, half: "top" as const, lane: 0 }] : []),
          ...(i < shown.length - 1 ? [{ from: 0, to: 0, half: "bottom" as const, lane: 0 }] : [])] }))
      : layout(base);
    const width = Math.max(1, ...rows.map((r) => r.width));
    const by = new Map(shown.map((c) => [c.hash, c]));
    const changed = this.status?.files?.length ?? 0;
    const first = rows[0];
    const uncommitted = !active && changed && first && by.get(first.hash)?.head
      ? `<div class="hg-row hg-wip" title="Changes that are not committed yet">${rowSvg({ hash: "", lane: first.lane, width, lines: [{ from: first.lane, to: first.lane, half: "bottom", lane: first.lane }] }, false, true)}
          <div class="hg-text"><div class="hg-l1"><span class="nav-name">Uncommitted changes</span></div>
          <div class="hg-l2"><span class="sub mono">${changed} file${changed === 1 ? "" : "s"}</span><span class="spacer"></span><span class="sub mono">now</span></div></div></div>`
      : "";
    const list = rows.map((r) => {
      const c = by.get(r.hash)!;
      const top = uncommitted && r === first ? [{ from: r.lane, to: r.lane, half: "top" as const, lane: r.lane }] : [];
      const refs = (c.refs ?? []).map((ref) => `<span class="hg-ref ${ref.kind}" title="${ref.kind === "tag" ? "Tag" : "Branch"} ${esc(ref.name)}">${esc(ref.name)}</span>`).join("");
      return `<div class="hg-row${c.hash === this.picked ? " sel" : ""}" data-commit="${esc(c.hash)}" role="button" tabindex="0" aria-pressed="${c.hash === this.picked}" title="${esc(c.hash)}, ${esc(c.author)}, ${esc(c.date)}">
        ${rowSvg({ ...r, width, lines: [...top, ...r.lines] }, !!c.head)}
        <div class="hg-text"><div class="hg-l1"><span class="hv-who ${c.who === "ai" ? "agent" : "user"}" title="${c.who === "ai" ? "Made by the agent" : "Made by you"}">${c.who === "ai" ? "AI" : "You"}</span><span class="nav-name">${esc(c.subject)}</span></div>
        <div class="hg-l2"><span class="sub mono">${esc(c.short)}</span>${refs}<span class="spacer"></span><span class="sub mono">${esc(whenLabel(c.date))}</span></div></div></div>`;
    }).join("");
    const fold = active
      ? `<div class="hg-fold">${shown.length ? "" : '<span class="sub">No commit matches.</span>'}${hidden ? `<span class="sub" data-hg-hidden>${hiddenLabel(hidden)}</span>` : ""}<span class="spacer"></span><button class="btn small" data-hf="clear">Clear filters</button></div>`
      : "";
    const key = (svg: string, text: string) => `<div class="hg-key">${svg}<span>${esc(text)}</span></div>`;
    const sample = (inner: string) => `<svg class="hg-g" width="18" height="16" viewBox="0 0 18 16" aria-hidden="true">${inner}</svg>`;
    const legend = this.legend
      ? `<div class="hg-legend" data-legend><div class="nav-sec"><span>Reading the graph</span></div>
          ${key(sample('<circle class="hg-dot hg-c0" cx="9" cy="8" r="4"/>'), `${this.status?.branch || "the first line"}, where the history starts on the left`)}
          ${key(sample('<circle class="hg-dot hg-c1" cx="9" cy="8" r="4"/>'), "another branch, in its own colour")}
          ${key(sample('<circle class="hg-ring hg-c0" cx="9" cy="8" r="5"/><circle class="hg-dot hg-c0" cx="9" cy="8" r="2"/>'), "where you are now")}
          ${key(sample('<circle class="hg-ring hg-wipc" cx="9" cy="8" r="4.5" stroke-dasharray="2.5 2.5"/>'), "not committed yet")}</div>`
      : "";
    body.innerHTML = `${legend}<div class="hg-list">${uncommitted}${list}</div>${fold}${this.detailHtml()}`;
  }

  /** The picked commit: who and where, its files, and what can be done with it. */
  private detailHtml(): string {
    const c = this.commits.find((x) => x.hash === this.picked);
    if (!c) return "";
    const on = branchOf(this.commits, c.hash);
    const files: GitCommitFile[] = this.pickedFiles ?? c.files.map((path) => ({ path, state: "" }));
    const design = (p: string) => c.design.includes(p);
    const rows = files.length
      ? files.map((f) => `<div class="git-file" title="${esc(f.path)}${f.state ? `, ${esc(f.state)}` : ""}"><span class="nav-name mono">${esc(f.path)}</span><span class="sub git-state" data-change>${esc(fileChange(f.state, this.pickedChanges[f.path]))}</span>${
          design(f.path) && f.state !== "deleted" ? `<button class="btn small" data-diff="${esc(c.hash)}" data-file="${esc(f.path)}" title="Draw what this commit changed in ${esc(f.path)}" aria-label="Diff ${esc(f.path.split("/").pop())}">Diff</button>` : ""}</div>`).join("")
      : '<div class="sub nav-empty">This commit changed no file of the project.</div>';
    const open = this.host.active().file;
    const target = c.design.includes(open) ? open : c.design[0] ?? "";
    return `<div class="hg-detail" data-detail="${esc(c.hash)}">
      <div class="nav-sec"><span>Commit</span><span class="sub mono">${esc(c.short)}</span></div>
      <div class="hg-subject">${esc(c.subject)}</div>
      <div class="hg-meta"><span class="hv-who ${c.who === "ai" ? "agent" : "user"}">${c.who === "ai" ? "AI" : "You"}</span>${on ? `<span class="sub">on ${esc(on)}</span>` : ""}<span class="spacer"></span><span class="sub mono">${esc(whenLabel(c.date))}</span></div>
      ${rows}
      <div class="git-row hg-acts"><button class="btn small primary" data-hc="diff" data-file="${esc(target)}" title="${target ? `Draw what this commit changed in ${esc(target)}` : "This commit changed no schematic or board"}"${target ? "" : " disabled"}>Diff</button>
        <button class="btn small" data-hc="restore" title="Bring the files of this commit back as they were then. Nothing is committed."${files.length ? "" : " disabled"}>Restore</button>
        <button class="btn small" data-hc="branch" title="Start a new branch at this commit and switch to it">Branch from here</button></div></div>`;
  }

  private async pick(hash: string): Promise<void> {
    this.picked = this.picked === hash ? "" : hash;
    this.pickedFiles = null;
    this.pickedChanges = {};
    this.renderGraph();
    if (!this.picked) return;
    const out = await gitCommitFiles(hash).catch(() => null);
    if (this.picked !== hash || !out) return;
    this.pickedFiles = out.files;
    this.pickedParent = out.parent;
    this.renderGraph();
    // what changed in each schematic or board, read from the two documents (a few files at most)
    const design = out.files.filter((f) => f.state === "modified" && /\.kicad_(sch|pcb)$/.test(f.path)).slice(0, 6);
    for (const f of design) {
      const d = await gitDiff(hash, f.path).catch(() => null);
      if (this.picked !== hash) return;
      if (!d?.before) continue;
      const norm = (doc: Doc) => (d.kind === "sch" ? normalizeSchematic(doc as SchDocument) : normalizeBoard(doc as PcbDocument));
      this.pickedChanges[f.path] = diffDocs(d.kind, norm(d.before), norm(d.after)).summary;
      this.renderGraph();
    }
  }

  /** The first parent of a commit, from the log: known at once, unlike the file list of the picked commit. */
  private parentOf(hash: string): string | null {
    return this.commits.find((x) => x.hash === hash)?.parents[0] ?? this.pickedParent;
  }

  private async commitAct(act: string, file: string): Promise<void> {
    const c = this.commits.find((x) => x.hash === this.picked);
    if (!c) return;
    if (act === "diff") {
      if (file) await this.commitDiff(c.hash, this.parentOf(c.hash), file);
    } else if (act === "restore") {
      const n = (this.pickedFiles ?? c.files).length;
      if (!window.confirm(`Restore ${n} file${n === 1 ? "" : "s"} to "${c.subject}" (${c.short})?\n\nThe files get the content they had in this commit. Nothing is committed, and every commit stays in the history.`)) return;
      const out = await this.git("restore", "restore", { rev: c.hash }, true);
      if (out) {
        const done = (out as GitStatus & { restored?: string[] }).restored?.length ?? n;
        this.info = `Restored ${done} file${done === 1 ? "" : "s"} from ${c.short}. Nothing is committed yet.`;
        this.host.toast(`restored ${done} file${done === 1 ? "" : "s"} from ${c.short}`);
        await this.refresh();
      }
    } else if (act === "branch") {
      const name = window.prompt("Name of the new branch", branchNameFor(c, this.branchList))?.trim();
      if (!name) return;
      const out = await this.git("branch from here", "branch", { name, from: c.hash }, true);
      if (out) {
        this.info = `Created ${name} at ${c.short} and switched to it`;
        this.host.toast(`on branch ${name}`);
        await this.refresh();
      }
    }
  }

  private gitHtml(): string {
    const st = this.status;
    if (!st) return '<div class="sub nav-empty">The git state could not be read.</div>';
    if (!st.git) return `<div class="sub nav-empty">${esc(st.reason || "git is not installed on this machine")}</div>`;
    if (!hasRepo(st)) {
      const v = noRepoView(st);
      const sw = v.switch ? `<label class="git-auto" title="On: creates a git repository in the project folder and the viewer commits every change a few seconds later"><input type="checkbox" name="auto"> Automatic snapshots: off</label>` : "";
      return `<div class="sub nav-empty" data-git-off="${v.kind === "off"}">${esc(v.text)}</div>${sw}
        <div class="git-row"><button class="btn small primary" data-git="init">Initialise repository</button><button class="btn small" data-git="clone" title="Clone a repository into a new project folder next to this one">Clone…</button></div>${this.noteHtml()}`;
    }
    const rows = fileRows(st);
    const manual = !(st.auto && !st.merging); // snapshots on: the viewer stages and commits by itself
    const others = this.branchList.filter((b) => b !== st.branch);
    const mergePick = others.includes(this.mergePick) ? this.mergePick : others[0] ?? "";
    const head = `<div class="git-row"><span class="sub">Branch</span><select name="branch" class="mono" title="Switch branch" aria-label="Branch">${[...new Set([st.branch || "", ...this.branchList])].filter(Boolean).map((b) => `<option${b === st.branch ? " selected" : ""}>${esc(b)}</option>`).join("")}</select></div>
      <div class="git-row"><input type="text" name="newbranch" class="mono" placeholder="New branch name" aria-label="New branch name" value="${esc(this.newBranch)}"><button class="btn small" data-git="new-branch" title="Create a branch from here and switch to it">Create</button></div>
      <div class="git-row"><select name="mergepick" class="mono" aria-label="Branch to merge" title="Branch to merge into ${esc(st.branch)}"${others.length ? "" : " disabled"}>${others.map((b) => `<option${b === mergePick ? " selected" : ""}>${esc(b)}</option>`).join("")}</select>
        <button class="btn small" data-git="merge" title="Merge the picked branch into ${esc(st.branch)}"${others.length ? "" : " disabled"}>Merge</button></div>
      <label class="git-auto" title="On: the viewer commits every change a few seconds later (snapshots). Off: you choose what to commit and write the message"><input type="checkbox" name="auto"${st.auto ? " checked" : ""}${st.nested ? " disabled" : ""}> Automatic snapshots: ${st.auto ? "on" : "off"}</label>
      ${st.auto ? '<div class="sub git-note">Changes are committed automatically within seconds. Turn this off to stage files and write your own commit messages.</div>' : ""}
      ${st.nested ? '<div class="sub">This project sits inside a larger repository: only its own folder is shown.</div>' : ""}`;
    const conflicts = rows.unstaged.filter((r) => r.conflicted).length;
    const merging = st.merging
      ? `<div class="git-merge warn">A merge is in progress${conflicts ? `: ${conflicts} file${conflicts === 1 ? "" : "s"} in conflict` : ""}. KiCad files are not merged automatically: fix them, stage them and commit, or <button class="link" data-git="merge-abort">abort the merge</button>.</div>`
      : "";
    const resolve = rows.resolveNote ? '<div class="git-merge warn" data-git-resolve>Conflicted files must be resolved by hand.</div>' : "";
    const fileRow = (r: FileRow) => `<div class="git-file${r.conflicted ? " conflict" : ""}" title="${esc(r.path)}, ${esc(r.state)}"><span class="nav-name">${esc(r.path)}</span><span class="sub git-state">${esc(r.state)}</span>${
      r.diffable ? `<button class="btn small" data-wc-diff="${esc(r.path)}" data-state="${esc(r.state)}" title="Draw what changed in ${esc(r.path)} since the last commit">Diff</button>` : ""}${
      r.action && manual ? `<button class="btn small" data-git="${r.action}" data-path="${esc(r.path)}">${r.action === "stage" ? "Stage" : "Unstage"}</button>` : ""}</div>`;
    const group = (name: string, list: FileRow[]) =>
      `<div data-group="${name.toLowerCase()}"><div class="nav-sec"><span>${name}</span><span class="sub">${list.length || ""}</span></div>${list.length ? list.map(fileRow).join("") : `<div class="sub nav-empty">No ${name.toLowerCase()} files.</div>`}</div>`;
    const box = manual
      ? `<textarea name="message" rows="2" placeholder="Commit message" aria-label="Commit message">${esc(this.message)}</textarea>
         <div class="git-row"><button class="btn small primary" data-git="commit">Commit</button></div>`
      : "";
    return `${head}${this.remoteHtml(st)}${merging}${resolve}<div class="nav-sec"><span>Changes</span><span class="sub">${rows.staged.length + rows.unstaged.length || ""}</span></div>
      ${group("Staged", rows.staged)}${group("Unstaged", rows.unstaged)}${box}${this.remoteNote ? "" : this.noteHtml()}
      <div class="nav-sec"><span>Project history</span><span class="sub mono" data-hg-count></span><button class="nav-refresh" data-hlegend type="button" title="Reading the graph" aria-label="Reading the graph" aria-expanded="false">?</button></div>
      <div class="hg-tools"><select name="hbranch" class="mono" aria-label="Branches shown" title="Show every branch, or only what one branch contains"></select><input type="search" name="hq" placeholder="Search commits" aria-label="Search commits" spellcheck="false" value="${esc(this.query)}">
        <div class="hg-chips" role="group" aria-label="Filters"><button type="button" class="hg-chip" data-hf="ai" title="Only the agent's commits">AI</button><button type="button" class="hg-chip" data-hf="you" title="Only your commits">You</button><button type="button" class="hg-chip" data-hf="file" title="Only commits that changed the open file">this file</button></div></div>
      <div class="hg-body"></div>`;
  }

  /** Fetch, Merge incoming and Push, what the last fetch brought, and the note of the last remote action. */
  private remoteHtml(st: GitStatus): string {
    const inc = this.incoming;
    const sha = inc?.sha ?? "";
    const ctl = remoteControls(this.remotes?.remotes, this.remotes?.current, sha);
    const has = ctl.fetch.enabled;
    const upstream = inc?.upstream || (has ? `${this.remotes!.current}/${st.branch ?? ""}` : "");
    const busy = this.working ? ' aria-disabled="true"' : "";
    const btn = (act: string, label: string, c: { enabled: boolean; tooltip: string }, primary = false) =>
      `<button class="btn small${primary && c.enabled ? " primary" : ""}${this.working ? " busy" : ""}" data-git="${act}" title="${esc(c.tooltip)}"${c.enabled ? busy : " disabled"}>${label}</button>`;
    const arrow = (d: string) => `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
    const count = (n: number, d: string, text: string) => `<span class="git-ab-n${n ? " nz" : ""}">${arrow(d)}${text}</span>`;
    let counts = "";
    if (this.counts) {
      const [behind, ahead] = aheadBehindLabel(this.counts.behind, this.counts.ahead).split(" · ");
      counts = `<div class="git-ab" data-git-counts>${count(this.counts.behind, "M12 5v14M19 12l-7 7-7-7", behind)}${count(this.counts.ahead, "M12 19V5M5 12l7-7 7 7", ahead)}<span class="spacer"></span>${
        sha ? `<span class="sub mono" title="Fetched ${esc(upstream)} at ${esc(sha)}">${esc(sha.slice(0, 7))}</span>` : ""}</div>`;
    }
    const hint = has && !sha && !this.counts && !this.working ? '<div class="sub git-hint">Fetch to see what comes in before you merge it.</div>' : "";
    const row = (r: { path: string; state: string; diffable: boolean }) => r.diffable
      ? `<div class="git-file" data-incoming="${esc(r.path)}" data-state="${esc(r.state)}" role="button" tabindex="0" title="Draw what comes in to ${esc(r.path)}"><span class="nav-name">${esc(r.path)}</span><span class="sub git-state">${esc(r.state)}</span><button class="btn small" tabindex="-1" type="button">Diff</button></div>`
      : `<div class="git-file" title="${esc(r.path)}, ${esc(r.state)}"><span class="nav-name">${esc(r.path)}</span><span class="sub git-state">${esc(r.state)}</span></div>`;
    const list = inc
      ? `<div class="nav-sec"><span>Incoming</span><span class="sub">${inc.files.length || ""}</span></div>${inc.files.length ? incomingRows(inc.files).map(row).join("") : '<div class="sub nav-empty">Nothing incoming.</div>'}`
      : "";
    return `<div class="nav-sec"><span>Remote</span><span class="sub mono">${esc(upstream || "none")}</span></div>
      <div class="git-row">${btn("fetch", "Fetch", ctl.fetch)}${btn("pull", "Merge incoming", ctl.merge, true)}${btn("push", "Push", ctl.push)}</div>${hint}${
      this.working ? `<div class="sub git-hint" role="status">${esc(this.working)}</div>` : ""}${counts}${this.remoteNote ? this.noteHtml() : ""}${list}`;
  }

  /** Fetch, merge the fetched commit, or push: one remote action, then the panel is read again. */
  private async remoteAct(act: "fetch" | "pull" | "push"): Promise<void> {
    if (this.busy) return;
    const sha = this.incoming?.sha ?? "";
    if (act === "pull" && !sha) return;
    this.remoteNote = true;
    this.problem = "";
    this.info = "";
    this.lastError = "";
    this.working = act === "fetch" ? "Fetching…" : act === "pull" ? "Merging…" : "Pushing…";
    this.render();
    const branch = this.status?.branch ?? "this branch";
    const upstream = this.incoming?.upstream || `${this.remotes?.current ?? "origin"}/${branch}`;
    let ok = false;
    let out: GitStatus | null = null;
    if (act === "fetch") {
      const fetched = await this.run("fetch", async () => {
        await gitFetch();
        return gitIncoming();
      });
      if (fetched) {
        ok = true;
        this.incoming = fetched;
        this.counts = { behind: fetched.behind, ahead: fetched.ahead };
      }
    } else {
      out = await this.run(act, () => (act === "pull" ? gitPull(sha) : gitPush()));
      ok = !!out;
    }
    this.working = "";
    if (!ok) this.problem = this.lastError;
    else if (act === "pull") {
      this.incoming = null;
      await this.host.reload().catch(() => undefined);
      if (out?.note && !out.merging) this.problem = out.note;
      else if (!out?.merging) this.info = `Merged ${upstream} at ${sha.slice(0, 8)} into ${branch}.`;
    } else if (act === "push") this.info = `Pushed ${branch} to ${upstream}.`;
    await this.refresh();
    if (ok && act !== "fetch") {
      const st = this.status;
      this.counts = { behind: st?.behind ?? this.counts?.behind ?? 0, ahead: act === "push" ? 0 : st?.ahead ?? 0 };
      this.render();
    }
  }

  /** Inline result of the last action: a git error or pre-check problem, or a success report. */
  private noteHtml(): string {
    if (this.problem) return `<div class="git-problem" role="alert" data-git-note>${esc(this.problem)}</div>`;
    if (this.info) return `<div class="sub git-info" data-git-info>${esc(this.info)}</div>`;
    return "";
  }

  private diffSeq = 0;

  /** The two documents of a diff. Reading changes nothing, so it does not wait for (or get
   *  dropped by) whatever else the pane is busy with; of several clicks the newest wins. */
  private async readDiff<T>(fn: () => Promise<T>): Promise<T | "stale" | null> {
    const mine = ++this.diffSeq;
    try {
      const out = await fn();
      return mine === this.diffSeq ? out : "stale";
    } catch (err) {
      if (mine !== this.diffSeq) return "stale";
      this.lastError = `diff: ${err instanceof ApiError ? err.message : err instanceof Error ? err.message : err}`;
      this.host.toast(this.lastError, true);
      return null;
    }
  }

  private async run<T>(what: string, fn: () => Promise<T>): Promise<T | null> {
    if (this.busy) return null;
    this.busy = true;
    try {
      return await fn();
    } catch (err) {
      this.lastError = `${what}: ${err instanceof ApiError ? err.message : err instanceof Error ? err.message : err}`;
      this.host.toast(this.lastError, true);
      return null;
    } finally {
      this.busy = false;
    }
  }

  /** One git action. The panel re-reads the state afterwards, whether it worked or not. */
  private async git(what: string, action: Parameters<typeof gitDo>[0], body: Record<string, unknown> = {}, reload = false): Promise<GitStatus | null> {
    if (this.busy) return null;
    this.problem = "";
    this.info = "";
    this.lastError = "";
    const out = await this.run(what, () => gitDo(action, body));
    if (!out) this.problem = this.lastError;
    else if (reload) await this.host.reload().catch(() => undefined);
    await this.refresh();
    return out;
  }

  private async onChange(e: Event): Promise<void> {
    const t = e.target as HTMLInputElement | HTMLSelectElement;
    if (t.name === "branch") {
      this.incoming = null;
      this.counts = null;
      await this.git("switch branch", "checkout", { name: t.value }, true);
    }
    else if (t.name === "auto") await this.git("snapshots", "auto", { on: (t as HTMLInputElement).checked });
    else if (t.name === "mergepick") this.mergePick = t.value;
    else if (t.name === "hbranch") {
      this.branchView = t.value;
      this.renderGraph();
    }
  }

  private async onClick(e: Event): Promise<void> {
    const t = e.target as HTMLElement;
    const hv = t.closest<HTMLElement>("[data-hv]");
    if (hv) {
      const ts = hv.closest<HTMLElement>("[data-ts]")!.dataset.ts!;
      if (hv.dataset.hv === "preview") await this.previewVersion(ts);
      else await this.restore(ts);
      return;
    }
    const inc = t.closest<HTMLElement>("[data-incoming]");
    if (inc) return void (await this.incomingDiff(inc.dataset.incoming!, inc.dataset.state ?? ""));
    const diff = t.closest<HTMLElement>("[data-diff]");
    if (diff) return void (await this.commitDiff(diff.dataset.diff!, this.parentOf(diff.dataset.diff!), diff.dataset.file!));
    const wc = t.closest<HTMLElement>("[data-wc-diff]");
    if (wc) return void (await this.workingDiff(wc.dataset.wcDiff!, wc.dataset.state === "deleted"));
    if (t.closest("[data-hlegend]")) {
      this.legend = !this.legend;
      return this.renderGraph();
    }
    const hf = t.closest<HTMLElement>("[data-hf]")?.dataset.hf;
    if (hf) {
      if (hf === "ai") this.fAi = !this.fAi;
      else if (hf === "you") this.fYou = !this.fYou;
      else if (hf === "file") this.fFile = !this.fFile;
      else {
        this.query = "";
        this.fAi = this.fYou = this.fFile = false;
        const q = this.el.querySelector<HTMLInputElement>("input[name=hq]");
        if (q) q.value = "";
      }
      return this.renderGraph();
    }
    const hc = t.closest<HTMLElement>("[data-hc]");
    if (hc) return void (await this.commitAct(hc.dataset.hc!, hc.dataset.file ?? ""));
    const row = t.closest<HTMLElement>(".hg-row[data-commit]");
    if (row) return void (await this.pick(row.dataset.commit!));
    const act = t.closest<HTMLElement>("[data-git]")?.dataset.git;
    if (!act) return;
    this.remoteNote = false;
    if (act === "fetch" || act === "pull" || act === "push") return this.remoteAct(act);
    const path = t.closest<HTMLElement>("[data-path]")?.dataset.path;
    if (act === "refresh") await this.refresh();
    else if (act === "init") await this.git("initialise repository", "init");
    else if (act === "stage" || act === "unstage") await this.git(act, act, { paths: [path] });
    else if (act === "commit") {
      const problem = commitProblem(this.status, this.message);
      if (problem) {
        this.problem = problem;
        this.info = "";
        return this.render();
      }
      const out = await this.git("commit", "commit", { message: this.message });
      if (out?.committed) {
        this.message = "";
        this.info = `Committed ${out.committed.slice(0, 8)}`;
        this.host.toast(`committed ${out.committed.slice(0, 8)}`);
        await this.refresh();
      }
    } else if (act === "new-branch") {
      const name = this.newBranch.trim();
      if (!name) {
        this.problem = "type a name for the new branch";
        return this.render();
      }
      const out = await this.git("new branch", "branch", { name });
      if (out) {
        this.newBranch = "";
        this.info = `Created and switched to ${name}`;
        await this.refresh();
      }
    } else if (act === "merge") {
      const name = this.mergePick || this.el.querySelector<HTMLSelectElement>("select[name=mergepick]")?.value || "";
      if (!name) return;
      const out = await this.git("merge", "merge", { name }, true);
      if (out?.note) {
        this.problem = out.note;
        this.host.toast(out.note, true);
      } else if (out?.merged) {
        this.info = `Merged ${name} into ${out.branch ?? this.status?.branch ?? "this branch"}`;
        this.host.toast(`merged ${name}`);
      }
      await this.refresh();
    } else if (act === "merge-abort") await this.git("abort merge", "merge", { abort: true }, true);
    else if (act === "clone") {
      const url = window.prompt("Address of the repository (https://…, ssh://… or git@host:…)")?.trim();
      if (!url) return;
      const { gitClone, openProject } = await import("../api/client");
      const out = await this.run("clone", () => gitClone(url, ""));
      if (!out) return;
      await openProject(out.path);
      location.reload();
    }
  }

  private async previewVersion(ts: string): Promise<void> {
    const file = this.host.active().file;
    const cur = this.host.document();
    if (!cur) return this.host.toast("open the file in the schematic or board editor to preview a version", true);
    const out = await this.run("preview", () => fileVersion(file, ts));
    if (!out) return;
    const doc = out.kind === "sch" ? normalizeSchematic(out.document as SchDocument) : normalizeBoard(out.document as PcbDocument);
    const d = diffDocs(out.kind, cur.doc, doc);
    // the diff runs from the current file to the version: it says what a restore would do
    this.host.preview(doc, [...d.added, ...d.changed], `Version of ${stampLabel(ts)}: ${d.summary ? `restoring it would change: ${d.summary}` : "same as the current file"}`, () => void this.restore(ts));
  }

  private async restore(ts: string): Promise<void> {
    const file = this.host.active().file;
    if (!window.confirm(`Restore the version of ${stampLabel(ts)}?\n\nThe file gets that content again. The current state stays in the version list, so you can come back to it. Undo does not reach past a restore.`)) return;
    const out = await this.run("restore", () => restoreVersion(file, ts));
    if (!out) return;
    this.host.preview(null, [], "");
    await this.host.reload();
    this.host.toast(`restored the version of ${stampLabel(ts)}`);
    await this.refresh();
  }

  private async fetchDoc(rev: string, file: string): Promise<Doc> {
    const out = await gitDocumentAt(rev, file);
    return out.kind === "sch" ? normalizeSchematic(out.document) : normalizeBoard(out.document);
  }

  /** The commit's file against its first parent; the root commit's older side is the empty document. */
  private async commitDiff(rev: string, parent: string | null, file: string): Promise<void> {
    this.problem = "";
    const kind: DiffKind = file.endsWith(".kicad_pcb") ? "pcb" : "sch";
    const docs = await this.readDiff(async () => [parent ? await this.fetchDoc(parent, file) : null, await this.fetchDoc(rev, file)] as const);
    if (docs === "stale") return;
    if (!docs) {
      this.problem = this.lastError;
      return this.render();
    }
    await this.show(file, kind, docs[0], docs[1], `Commit ${rev.slice(0, 8)}`);
  }

  /** HEAD against the fetched commit; a file missing on one side has the empty document there. */
  private async incomingDiff(file: string, state: string): Promise<void> {
    const sha = this.incoming?.sha;
    if (!sha) return;
    this.problem = "";
    this.remoteNote = true;
    const kind: DiffKind = file.endsWith(".kicad_pcb") ? "pcb" : "sch";
    const docs = await this.readDiff(async () => [state === "added" ? null : await this.fetchDoc("HEAD", file), state === "deleted" ? null : await this.fetchDoc(sha, file)] as const);
    if (docs === "stale") return;
    if (!docs) {
      this.problem = this.lastError;
      return this.render();
    }
    await this.show(file, kind, docs[0], docs[1], `Incoming ${sha.slice(0, 8)}`);
  }

  /** HEAD against the working copy of a changed file; a deleted file has the empty document as working copy. */
  private async workingDiff(file: string, deleted: boolean): Promise<void> {
    this.problem = "";
    const kind: DiffKind = file.endsWith(".kicad_pcb") ? "pcb" : "sch";
    const docs = await this.readDiff(async () => {
      // a repository without a commit has no HEAD: the older side is then the empty document
      const head = await this.fetchDoc("HEAD", file).catch((e) => {
        if (e instanceof ApiError && /no such commit/.test(e.message)) return null;
        throw e;
      });
      const now = deleted ? null : kind === "sch" ? await fetchSchematic(file) : await fetchBoard(file);
      return [head, now] as const;
    });
    if (docs === "stale") return;
    if (!docs) {
      this.problem = this.lastError;
      return this.render();
    }
    await this.show(file, kind, docs[0], docs[1], "Working copy against the last commit");
  }

  private async show(file: string, kind: DiffKind, older: Doc | null, newer: Doc | null, what: string): Promise<void> {
    const marks = diffMarks(kind, older as never, newer as never);
    const parts = (["added", "changed", "removed"] as const).filter((k) => marks[k].length).map((k) => `${marks[k].length} ${k}`);
    await this.host.showDiff(file, newer ?? emptyDocument(kind, file), marks, `${what}, ${file}: ${parts.length ? parts.join(", ") : "no change in this file"}`);
  }
}

/** What History needs of the left pane it lives in. */
export interface HistoryTabNav {
  readonly shown: string | null;
  readonly historyEl: HTMLElement;
  setOpen(open: boolean): void;
  setTab(tab: "project" | "history"): void;
}

/** History as a tab of the left pane, next to Project, Design and Files. */
export class HistoryDrawer {
  private pane: HistoryPane;

  constructor(private nav: HistoryTabNav, host: HistoryHost) {
    this.pane = new HistoryPane(nav.historyEl, host);
  }

  get isOpen(): boolean {
    return this.nav.shown === "history";
  }

  open(): void {
    this.nav.setOpen(true);
    if (this.isOpen) void this.pane.refresh(); // the tab was selected already (the pane was folded)
    else this.nav.setTab("history"); // the tab change refreshes, through the pane's tabChanged
  }

  close(): void {
    if (this.isOpen) this.nav.setTab("project");
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  /** Another file came to the front, the project changed or the tab came into view: re-read while in view. */
  changed(): void {
    if (this.isOpen) void this.pane.refresh();
  }
}
