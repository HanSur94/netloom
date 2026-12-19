// Agent chat: the project's chat transcript (.netloom/chat.jsonl and threads),
// sent either to Hermes (inbox -> kanban dispatch, Hermes answers in the
// transcript) or to the in-app agent (needs an LLM key on the server).
// Workflow gate questions are answered here and the in-app agent's pending
// edits come back as Apply / Dismiss cards. Updates arrive over the push
// channel ("chat" events); the panel refetches its state on each.

import { ApiError, type ChatGhostBatch, type ChatView, attachmentUrl, chatAnswer, chatArchive, chatDelete, chatRename, chatAttach, chatDeclineProject, datasheetFileUrl, chatGhost, chatGhostBatch, chatResume, chatRewind, chatDequeue, chatRun, chatSend, chatSkills, chatState, chatSummarize, chatStop, chatSwitchVersion, chatThread, getSettings } from "../api/client";
import { isToolRow, toolGroups } from "./toolCalls";
import { hydratePartGenCards, partGenCard, partGenOpening } from "./partGenCard";
import type { DraftOrigin } from "./partGenModel";
import { toolIconSvg } from "../ui/toolIcons";
import type { BoardRun, ToolCall, ToolCallStatus, ToolGroup, ChatAttachment, ChatChannel, ChatGate, ChatGhost, ChatMention, ChatRewind, ChatRow, ChatState, ChatThreadSettings, DesignPlan, PartDraft } from "../api/types";
import { createFailed, proposalCard, turnRunning } from "./projectCard";
import { ProjectCardView } from "./projectCardView";
import { createAndOpen } from "./welcome";
import { parseDatasheetRef } from "./datasheet";
import type { Outline } from "./context";
import { diagramHtml, mermaid, type Diagram } from "./mermaid";
import { mountChatPlot, parsePlotBlock, type ChatPlot, type PlotSpec } from "./chatPlot";
import { onThemeChange } from "../ui/themeMode";
import { COMPACT, applySkill, composeSend, isCompact, matchCommands, pickable, skillKey, skillQuery, skillRows, type Skill } from "./skills";
import { filterMentions, mentionChip, mentionChips, mentionQuery, resolveMentions } from "./mentions";

export interface ChatHost {
  /** Design file of the active workspace, sent along as the message scope. */
  context(): { file: string; items: string[] } | null;
  /** The schematic, PCB or 3D view in front (null: none), sent with every message. */
  view(): ChatView | null;
  /** Parts and nets of the open document (null: no schematic or board in front). */
  outline(): Outline | null;
  /** Item ids behind a part or net of the open document; null when it is not there. */
  mentionIds(kind: ChatMention["kind"], name: string): string[] | null;
  open(file: string): void;
  toast(text: string, bad?: boolean): void;
  edited(): void; // an applied ghost changed a design file
  /** Show a part's datasheet at a page (a datasheet: link in a reply). */
  datasheet?(part: string, page: number): void;
  /** Open a parts.generate draft in the library's part generator, with the banner. */
  openPartGen?(draft: PartDraft, origin: DraftOrigin): void;
  /** Save a chat diagram's source as a new docs/diagrams file and show it in the diagram view. */
  openDiagram?(source: string): void;
  /** Errors and warnings the Checks panel lists for the open file (null: no check has run). */
  findings?(): { errors: number; warnings: number } | null;
  /** Show a stored simulation result (a chat plot's Open in Simulation) in the Simulation workspace. */
  openSimResult?(id: string): void;
  /** An agent turn runs in some thread, or none does (the top bar says which). */
  agentBusy?(busy: boolean): void;
}

/** What a message asks of the agent: edit the design, only answer, or only plan. */
export type Mode = "agent" | "ask" | "plan";
/** Hermes is no mode of the panel: it is the backend when the settings name it. */
/** The picker adds the Board run: it is chosen for one message and never stored. */
export type PanelMode = Mode | "run";
export type SendMode = PanelMode | "hermes";
export const cleanMode = (v: string): Mode => (v === "ask" || v === "plan" ? v : "agent");
export type ApplyMode = "review" | "small" | "all";
export const APPLY_MODES: { value: ApplyMode; label: string; title: string }[] = [
  { value: "review", label: "review every edit", title: "In-app agent: every edit waits for your Apply" },
  { value: "small", label: "auto-apply small edits", title: "In-app agent: apply small edits without asking" },
  { value: "all", label: "apply all edits", title: "In-app agent: edits are applied without asking (locked parts still wait); undo reverts them" },
];
/** A saved or typed value as a mode; anything unknown is the safe one. */
export const applyMode = (v: string | null | undefined): ApplyMode =>
  APPLY_MODES.find((m) => m.value === v)?.value ?? "review";
/** The composer's content: typed text and picked mention tokens, in order. */
type Piece = string | ChatMention;
const STORE = "netloom.chat.";
const FOLD_MS = 180; // matches the .ch-fold animation

/** Blocks folding by themselves (turn ended): a re-render inside the fold window must keep them folding, not cut the animation. */
export class FoldWindow {
  private until = new Map<string, number>();
  /** Keys whose fold window is still running at `now`, plus `open` (what was open in the previous DOM). */
  folding(open: Set<string>, now: number): Set<string> {
    for (const [k, t] of this.until) if (t <= now) this.until.delete(k);
    return new Set([...open, ...this.until.keys()]);
  }
  /** A block shown with .ch-fold: starts its window on first sight; returns the ms left until it may hide. */
  start(key: string, now: number): number {
    const t = this.until.get(key) ?? now + FOLD_MS;
    this.until.set(key, t);
    return Math.max(0, t - now);
  }
}
/** Negative animation-delay that makes a re-rendered .ch-fold panel continue where the fold was, given the ms `left` of its window. */
export function foldResumeDelay(left: number): string {
  return `${Math.min(0, left - FOLD_MS)}ms`;
}
/** The resume delay belongs to the automatic fold only: drop it before the panel animates again. */
export function clearFoldDelay(panel: { style: { animationDelay: string } }): void {
  panel.style.animationDelay = "";
}
export const ASK_PLACEHOLDER = "Ask the agent… (/ skill, @ part or net, ⏎ send, ⇧⏎ new line)";
const CHIPS = ".ch-mention, .ch-skill-chip";

/** The chat/send request for the selected mode; Ask is read-only, so it never applies anything. */
export function sendBody(
  mode: SendMode,
  msg: { text: string; channel: string; scope: string[]; items: string[]; mentions?: ChatMention[]; attachments?: string[]; resend_of?: string; steer?: boolean; skill?: string; view?: ChatView },
  apply: ApplyMode,
): Parameters<typeof chatSend>[0] {
  return { ...msg, mode, apply_mode: mode === "ask" || mode === "plan" || mode === "run" ? "review" : apply }; // Ask and Plan change nothing; a run asks at every stage
}

/** Stop replaces Send while the open channel's own turn runs (never another channel's). */
export function composerMode(st: Pick<ChatState, "channel" | "turns"> | null | undefined, channel: string): "stop" | "send" {
  return st && st.channel === channel && st.turns?.[channel] === "running" ? "stop" : "send";
}

export const QUEUE_CHIP_MAX = 40;

/** One chip per message queued behind the running turn of `channel`, in server order. */
export function queueChips(st: Pick<ChatState, "channel" | "queue"> | null | undefined, channel: string): string {
  const waiting = st?.queue?.filter((q) => !q.steer);
  if (!st || st.channel !== channel || !waiting?.length) return "";
  return waiting.map((q) => {
    const short = q.text.length > QUEUE_CHIP_MAX ? `${q.text.slice(0, QUEUE_CHIP_MAX)}…` : q.text;
    return `<span class="ch-qchip" title="${esc(q.text)}"><span class="ch-qtext">${esc(short)}</span><button type="button" class="ch-qx" data-dequeue="${esc(q.id)}" aria-label="Cancel queued message" title="Cancel">×</button></span>`;
  }).join("");
}

/** Queued rows wait in the chips, not in the transcript. */
export const queuedFree = (rows: ChatRow[]): ChatRow[] => rows.filter((r) => r.status !== "queued" || r.steer);

/** Ctrl/Cmd+Enter sends the text as a steer of the running turn. */
export const isSteerKey = (e: { key: string; ctrlKey: boolean; metaKey: boolean }): boolean => e.key === "Enter" && (e.ctrlKey || e.metaKey);

const RUN_MARK: Record<string, string> = { pending: "", running: "…", passed: "?", approved: "✓", failed: "!" };
const RUN_WORD: Record<string, string> = { pending: "not started", running: "running", passed: "passed, waits for your approval", approved: "approved", failed: "did not pass" };

/** A thread whose run stopped at the usage limit or the tool-call cap: the note and the button that continues it. */
export function pausedLine(paused: string | undefined): string {
  const why = paused === "limit" ? "is paused at limit" : paused === "calls" ? "paused after many tool calls" : "";
  return why
    ? `<span>This run ${why} — the handoff notes are in the plan.</span><button class="btn sm" data-resume>Resume</button>`
    : "";
}

/** A run that still works or waits: no second one may start. */
const runOpen = (run: BoardRun | null | undefined): boolean => run?.status === "running" || run?.status === "waiting";
const RUN_TITLE = "Board run: the agent builds a board in stages (Plan to Outputs) and waits for your approval at each one";
const RUN_OPEN_TITLE = "A board run is already open: approve or abort it above.";

/** The staged board run as a strip: one chip per stage, then what the run waits for. Empty when there is no run. */
export function runStrip(run: BoardRun | null | undefined): string {
  if (!run) return "";
  const chips = run.stages.map((s, i) =>
    `<li class="${s.status}${i === run.stage && (run.status === "running" || run.status === "waiting") ? " now" : ""}" title="${esc(`${s.title}: ${RUN_WORD[s.status] ?? s.status}${s.detail ? ` — ${s.detail}` : ""}`)}"><span aria-hidden="true">${RUN_MARK[s.status] ?? ""}</span>${esc(s.title)}</li>`).join("");
  const at = run.stages[run.stage];
  const open = run.status === "running" || run.status === "waiting";
  const line = run.status === "done" ? "Board run finished: all stages approved."
    : run.status === "aborted" ? `Board run aborted at ${at?.title ?? "a stage"}.`
    : run.stalled ? `${at.title} was interrupted. Resume runs the stage again.`
    : run.status === "running" ? `${at.title} is running (stage ${run.stage + 1} of ${run.stages.length}).`
    : `${at.title} waits for your answer (stage ${run.stage + 1} of ${run.stages.length}).`;
  const buttons = (run.stalled ? `<button class="btn sm" data-run-act="resume">Resume</button>` : "") + (open ? `<button class="btn sm" data-run-act="abort">Abort run</button>` : "");
  return `<div class="sub">Board run</div><ol>${chips}</ol><div class="ch-run-line"><span>${esc(line)}</span>${buttons}</div>`;
}

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

function remember(key: string, value: string): void {
  try {
    localStorage.setItem(STORE + key, value);
  } catch {
    // not remembered
  }
}
function recall(key: string, fallback: string): string {
  try {
    return localStorage.getItem(STORE + key) || fallback;
  } catch {
    return fallback;
  }
}

/** One line: escaped, then `code`, **bold** and links (never inside code). */
function inline(line: string): string {
  return esc(line)
    .split(/(`[^`\n]+`)/)
    .map((part, i) =>
      i % 2
        ? `<code class="mono">${part.slice(1, -1)}</code>`
        : part
            .replace(/\[([^\]\n]+)\]\((datasheet:[^\s)]+)\)/g, (all, label: string, ref: string) => datasheetLink(ref, label) || all)
            .replace(/(^|[\s(])(datasheet:[A-Za-z0-9._+\-%/]+(?:#page=\d+)?)/g, (all, pre: string, ref: string) => {
              const link = datasheetLink(ref, ref);
              return link ? pre + link : all;
            })
            .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
            .replace(/\[([^\]\n]+)\]\(([^\s)]+)\)|\bhttps?:\/\/[^\s<]+[^\s<.,;:!?)\]]/g, (u, label?: string, url?: string) => {
              if (label === undefined) return webLink(u, u);
              if (url!.startsWith("datasheet:")) return u;
              return isWebUrl(url!) ? webLink(url!, label) : label;
            }),
    )
    .join("");
}

/** Only http(s) URLs may become anchors. `url` may be HTML-escaped text. */
function isWebUrl(url: string): boolean {
  return /^https?:\/\//i.test(url);
}

/** An external link; `url` and `label` are already HTML-escaped. */
function webLink(url: string, label: string): string {
  return `<a class="link" href="${url}" target="_blank" rel="noreferrer">${label}</a>`;
}

/** A datasheet:<mpn>#page=N reference as a link that opens the viewer ("" = not one).
 *  `ref` and `label` are already HTML-escaped text of the message. */
function datasheetLink(ref: string, label: string): string {
  const got = parseDatasheetRef(ref.replace(/&amp;/g, "&"));
  if (!got) return "";
  // a real address (the PDF at its page) so a copied or middle-clicked link leads somewhere;
  // a plain click opens the viewer in the app instead
  return `<a class="link ds-link" href="${esc(datasheetFileUrl(got.part))}#page=${got.page}" data-datasheet="${esc(got.part)}" data-page="${got.page}" title="Open the datasheet of ${esc(got.part)} at page ${got.page}">${label}</a>`;
}

/** A mermaid block: the finished diagram if it was drawn before, else a placeholder that hydrateDiagrams fills. */
export function diagramBlock(id: string, src: string): string {
  const got = mermaid.peek(id, src);
  return `<div class="ch-mermaid" data-mm-id="${esc(id)}" data-mm-src="${esc(src)}"${got ? "" : ' data-mm-wait=""'}>${got ? diagramView(got, src) : '<span class="sub">Loading the diagram…</span>'}</div>`;
}

/** A finished block as shown in the chat: a drawn diagram also offers to open it as a tab. */
export function diagramView(d: Diagram, src: string): string {
  return diagramHtml(d, src) + ("svg" in d ? '<button class="ch-mm-open" data-mm-open title="Save as docs/diagrams/&lt;name&gt;.mmd and open it">Open as a tab</button>' : "");
}

/** Draw the placeholders of a transcript; the result is remembered, so later renders show it at once. */
function hydrateDiagrams(root: HTMLElement): void {
  for (const el of root.querySelectorAll<HTMLElement>(".ch-mermaid[data-mm-wait]")) {
    const id = el.dataset.mmId!;
    const src = el.dataset.mmSrc!;
    void mermaid.render(id, src).then((d) => {
      // the transcript may have been rebuilt meanwhile: fill whatever placeholders show this block now
      for (const t of root.querySelectorAll<HTMLElement>(".ch-mermaid[data-mm-wait]")) {
        if (t.dataset.mmId === id && t.dataset.mmSrc === src) {
          t.innerHTML = diagramView(d, src);
          t.removeAttribute("data-mm-wait");
        }
      }
    });
  }
}

/** One piece of a transcript row: text, a mermaid block or a netloom-plot block. */
type RowPiece = { id?: string; src?: string; text?: string; plot?: unknown; plot_error?: string };

const PLOT_FENCE = /```netloom-plot[ \t]*\r?\n([\s\S]*?)\r?\n```[ \t]*(?=\r?\n|$)/g;

/** A row without server segments but with plot fences (a live row): the same split the server makes. */
function plotPieces(text: string): RowPiece[] {
  const out: RowPiece[] = [];
  let pos = 0;
  for (const m of text.matchAll(PLOT_FENCE)) {
    if (m.index! > pos) out.push({ text: text.slice(pos, m.index) });
    out.push({ text: m[0], plot: true });
    pos = m.index! + m[0].length;
  }
  if (pos < text.length) out.push({ text: text.slice(pos) });
  return out;
}

const fenceBody = (fence: string) => fence.replace(/^```netloom-plot[ \t]*\r?\n/, "").replace(/\r?\n```[ \t]*$/, "");

/** A plot block: a placeholder that hydratePlots fills, or the reason it cannot be drawn. */
function plotBlock(key: string, fence: string): string {
  const got = parsePlotBlock(fenceBody(fence));
  if ("error" in got) return plotError(got.error);
  return `<div class="ch-plot" data-plot-key="${esc(key)}" data-plot-spec="${esc(JSON.stringify(got.spec))}"></div>`;
}

const plotError = (msg: string) => `<div class="chat-plot"><div class="chat-plot-error" role="alert">${esc(msg)}</div></div>`;

/** The body of a transcript row: text, mermaid placeholders and plot placeholders in order. */
export function rowBody(r: Pick<ChatRow, "id" | "text" | "seg">): string {
  const pieces: RowPiece[] | undefined = (r.seg as RowPiece[] | undefined) ?? (r.text.includes("```netloom-plot") ? plotPieces(r.text) : undefined);
  if (!pieces) return renderText(r.text);
  let n = 0;
  return pieces
    .map((s) => {
      if (s.src !== undefined) return diagramBlock(s.id!, s.src);
      if (s.plot_error !== undefined) return plotError(s.plot_error);
      if (s.plot) return plotBlock(`${r.id}:${n++}`, s.text ?? "");
      return renderText(s.text ?? "");
    })
    .join("");
}

/** The drawn plots of the transcript by block key; re-renders move them into the new placeholders. */
const livePlots = new Map<string, { spec: string; plot: ChatPlot }>();

onThemeChange(() => livePlots.forEach((e) => e.plot.redraw()));

/** Fill the plot placeholders of a transcript; a plot seen before is moved back, not fetched again. */
function hydratePlots(root: HTMLElement, openInSim?: (resultId: string) => void): void {
  const seen = new Set<string>();
  for (const el of root.querySelectorAll<HTMLElement>(".ch-plot[data-plot-key]")) {
    const key = el.dataset.plotKey!;
    const specText = el.dataset.plotSpec!;
    seen.add(key);
    let entry = livePlots.get(key);
    if (entry && entry.spec !== specText) {
      entry.plot.dispose();
      entry = undefined;
    }
    if (!entry) {
      entry = { spec: specText, plot: mountChatPlot(JSON.parse(specText) as PlotSpec, { openInSim }) };
      livePlots.set(key, entry);
    }
    el.replaceChildren(entry.plot.el);
    entry.plot.redraw();
  }
  for (const [key, entry] of livePlots) {
    if (!seen.has(key)) {
      entry.plot.dispose();
      livePlots.delete(key);
    }
  }
}

const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const LIST_ITEM = /^(\s*)([-*]|\d+[.)])\s+(.*)$/;
const HEADING = /^#{1,4}\s+(.+)$/;

/** `| a | b |` -> cells; a pipe inside `code` stays in its cell. */
function cells(row: string): string[] {
  const body = row.trim().replace(/^\|/, "").replace(/\|$/, "");
  return (body.match(/(?:`[^`]*`|[^|])+/g) || []).map((c) => inline(c.trim()));
}

/** The markdown an agent actually writes: headings, lists, tables, the rest as lines. */
function blocks(text: string): string {
  const lines = text.split("\n");
  const out: string[] = [];
  let plain: string[] = []; // consecutive ordinary lines, joined with <br>
  let afterBlock = false; // a block brings its own spacing: skip blank lines around it
  const flush = (beforeBlock: boolean) => {
    if (beforeBlock) while (plain.length && plain[plain.length - 1] === "") plain.pop();
    if (plain.length) out.push(plain.join("<br>"));
    plain = [];
  };
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    const head = HEADING.exec(line);
    if (head) {
      flush(true);
      out.push(`<div class="md-h">${inline(head[1])}</div>`);
      i++;
    } else if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1]) && lines[i + 1].includes("-")) {
      flush(true);
      const rows: string[] = [];
      let j = i + 2;
      for (; j < lines.length && TABLE_ROW.test(lines[j]); j++) rows.push(`<tr>${cells(lines[j]).map((c) => `<td>${c}</td>`).join("")}</tr>`);
      out.push(`<div class="md-scroll"><table class="md-table"><thead><tr>${cells(line).map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`);
      i = j;
    } else if (LIST_ITEM.test(line)) {
      flush(true);
      const ordered = /^\s*\d/.test(line);
      const items: string[] = [];
      let j = i;
      for (; j < lines.length; j++) {
        const item = LIST_ITEM.exec(lines[j]);
        if (item) items.push(`<li${item[1].length >= 2 ? ' class="md-sub"' : ""}>${inline(item[3])}`);
        else if (items.length && /^\s{2,}\S/.test(lines[j])) items[items.length - 1] += `<br>${inline(lines[j].trim())}`; // wrapped item text
        else break;
      }
      out.push(`<${ordered ? "ol" : "ul"} class="md-list">${items.map((it) => `${it}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
      i = j;
    } else {
      if (!(afterBlock && line.trim() === "" && !plain.length)) plain.push(inline(line));
      afterBlock = false;
      i++;
      continue;
    }
    afterBlock = true;
  }
  flush(false);
  return out.join("");
}

/** Chat text: links, `code`, ```fenced``` blocks and light markdown (bold,
    headings, lists, tables); everything escaped first. */
export function renderText(text: string): string {
  const parts = text.split(/```(?:\w+)?\n?([\s\S]*?)```/g);
  return parts
    .map((p, i) =>
      i % 2
        ? `<pre class="mono">${esc(p.replace(/\n$/, ""))}</pre>`
        : blocks((i ? p.replace(/^\n/, "") : p).replace(/\n$/, "")), // the fence's own line breaks
    )
    .join("");
}

/** Where the current request stands: 0 asked, 1 the agent works, 2 it waits
 *  for you (a question or staged edits), 3 done. -1: nothing asked yet. */
// ---- gate card: one choice card for agent questions and board-run gates ---------------

export const OWN = "__own";
export interface GateUi {
  sel: string | null; // selected tile key (OWN = own answer)
  own: string; // typed own answer
  note: string; // comment for revise / retry
  more: string[]; // tiles whose "why" is expanded
}
export interface GateTile {
  key: string;
  label: string;
  why: string;
  recommended: boolean;
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);
export const isBoardRun =(g: ChatGate): boolean => (g.stage || "").startsWith("Board run");

/** The tiles in display order: the recommended option first, "Own answer" last (agent questions only). */
export function gateTiles(g: ChatGate): GateTile[] {
  const opts = g.options ?? [];
  if (opts.length) {
    const rec = opts.findIndex((o) => o.id === g.recommended);
    const sorted = rec > 0 ? [opts[rec]!, ...opts.filter((_, i) => i !== rec)] : opts;
    return sorted.map((o) => ({ key: o.id, label: o.label || o.id, why: o.why || "", recommended: o.id === g.recommended }));
  }
  const board = isBoardRun(g);
  const choices = g.choices.length ? g.choices : ["ok"];
  return choices.map((c) => ({ key: c, label: board ? cap(c) : c, why: "", recommended: false }));
}

const hasOwn = (g: ChatGate): boolean => g.kind === "agent_question";

/** The one-line summary of an answered gate, from the recorded answer. */
export function gateChose(g: ChatGate): string {
  const a = g.answer;
  if (!a) return "";
  if (!a.choice) return a.comment;
  return gateTiles(g).find((t) => t.key === a.choice)?.label ?? a.choice;
}

export function gateInitial(g: ChatGate): GateUi {
  return { sel: gateTiles(g)[0]?.key ?? null, own: "", note: "", more: [] };
}

export function gateCard(g: ChatGate, ui: GateUi): string {
  if (g.answered) return `<div class="ch-gate-done">You chose: <b>${esc(gateChose(g))}</b></div>`;
  const agent = g.kind === "agent_question";
  const head = agent ? "Agent asks" : isBoardRun(g) ? g.stage! : `${g.stage || "workflow"} asks`;
  const title = (agent && g.asked) || g.question || "continue?";
  const tiles = gateTiles(g);
  const tile = (t: GateTile, i: number): string => {
    const long = t.why.length > 150 || t.why.split("\n").length > 3;
    const open = ui.more.includes(t.key);
    return `<div class="ch-tile${t.recommended ? " rec" : ""}${ui.sel === t.key ? " sel" : ""}" role="radio" aria-checked="${ui.sel === t.key}" tabindex="-1" data-tile="${esc(t.key)}">
      <span class="ch-tile-n">${i < 4 ? i + 1 : ""}</span>
      <span class="ch-tile-body"><b class="ch-tile-label">${esc(t.label)}</b>${t.recommended ? ' <span class="ch-badge">Recommended</span>' : ""}
      ${t.why ? `<span class="ch-tile-why${long && !open ? " clamp" : ""}">${esc(t.why)}</span>${long ? `<button type="button" class="ch-more" data-more="${esc(t.key)}">${open ? "less" : "more"}</button>` : ""}` : ""}</span></div>`;
  };
  const own = hasOwn(g)
    ? `<div class="ch-tile${ui.sel === OWN ? " sel" : ""}" role="radio" aria-checked="${ui.sel === OWN}" tabindex="-1" data-tile="${OWN}"><span class="ch-tile-n"></span><span class="ch-tile-body"><b class="ch-tile-label">Own answer</b></span></div>
       ${ui.sel === OWN ? `<input class="ch-gate-own" aria-label="Your own answer" placeholder="Type your answer" value="${esc(ui.own)}">` : ""}`
    : "";
  return `<div class="sub ch-gate-head">${esc(head)}</div><div class="ch-q">${renderText(title)}</div>
    <div class="ch-tiles" role="radiogroup" aria-label="Options">${tiles.map(tile).join("")}${own}</div>
    ${isBoardRun(g) ? `<input class="ch-gate-note" aria-label="Comment for revise or retry" placeholder="Comment for revise or retry (optional)" value="${esc(ui.note)}">` : ""}
    <div class="ch-gate-actions"><button type="button" class="btn primary" data-confirm ${ui.sel === null ? "disabled" : ""}>Confirm</button><span class="sub">↑↓ select, ⏎ confirm, 1–4 choose</span></div>`;
}

// Dictation: the browser's Web Speech API types the recognised text into the
// composer. It never sends; interim words are shown and replaced by the final.
interface Recognition {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((e: any) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
}
type RecognitionCtor = new () => Recognition;

export function speechCtor(w: { SpeechRecognition?: unknown; webkitSpeechRecognition?: unknown }): RecognitionCtor | null {
  return ((w.SpeechRecognition || w.webkitSpeechRecognition) as RecognitionCtor | undefined) ?? null;
}

interface DictationBox {
  value: string;
  selectionStart: number;
  selectionEnd: number;
  setSelectionRange(start: number, end: number): void;
}
interface DictationButton {
  classList: { toggle(name: string, on: boolean): void };
  setAttribute(name: string, value: string): void;
}

/** Where text offset `at` lies in a run of text nodes (`len` = its length, `chip` =
    it is the text of an @mention chip). Chips are atomic: an offset in or at the
    end of a chip is "after" that chip, at its start "before" it, never inside. */
export function textSpot(nodes: { len: number; chip: boolean }[], at: number): { index: number; offset: number; side: "in" | "before" | "after" } | null {
  let left = Math.max(0, at);
  for (let i = 0; i < nodes.length; i++) {
    const { len, chip } = nodes[i];
    if (left <= len) {
      if (!chip) return { index: i, offset: left, side: "in" };
      // the start of a chip that follows plain text is the end of that text (handled above)
      return { index: i, offset: 0, side: left === 0 ? "before" : "after" };
    }
    left -= len;
  }
  if (!nodes.length) return null;
  const last = nodes.length - 1;
  return nodes[last].chip ? { index: last, offset: 0, side: "after" } : { index: last, offset: nodes[last].len, side: "in" };
}

/** The composer's text before the caret as plain text (mention chips as @name, line breaks as newlines). */
export function textBeforeCaret(root: HTMLElement, node: Text, offset: number): string {
  let out = "";
  let found = false;
  // Chrome wraps a Shift+Enter line in <div>: walk the tree, a block starts a new line
  const walk = (parent: Node): void => {
    for (const n of parent.childNodes) {
      if (found) return;
      if (n === node) {
        out += node.data.slice(0, offset);
        found = true;
        return;
      }
      const el = n as HTMLElement;
      if (n.nodeName === "BR") out += "\n";
      else if (el.classList?.contains("ch-mention")) out += `@${el.dataset.name}`;
      else if (n.nodeType === 1 && /^(DIV|P)$/.test(n.nodeName)) {
        if (out && !out.endsWith("\n")) out += "\n";
        walk(n);
      } else if (n.nodeType === 1) walk(n);
      else out += n.textContent || "";
    }
  };
  walk(root);
  return out;
}

/** The contenteditable composer seen as a text box for Dictation. Edits touch
    only the changed text range, and @mention chips are atomic: text goes before
    or after a chip, never into it. */
export function editableBox(el: HTMLElement): DictationBox {
  const offset = (node: Node, off: number): number => {
    const r = document.createRange();
    r.selectNodeContents(el);
    r.setEnd(node, off);
    return r.toString().length;
  };
  const chipOf = (n: Node): Element | null => {
    const chip = n.parentElement?.closest(CHIPS) ?? null;
    return chip && el.contains(chip) && chip !== el ? chip : null;
  };
  const locate = (at: number): [Node, number] => {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const texts: Text[] = [];
    for (let n = w.nextNode(); n; n = w.nextNode()) texts.push(n as Text);
    const spot = textSpot(texts.map((t) => ({ len: t.data.length, chip: !!chipOf(t) })), at);
    if (!spot) return [el, 0];
    if (spot.side === "in") return [texts[spot.index], spot.offset];
    const chip = chipOf(texts[spot.index])!;
    const parent = chip.parentNode!;
    const i = Array.prototype.indexOf.call(parent.childNodes, chip);
    return [parent, spot.side === "before" ? i : i + 1];
  };
  const sel = (end: boolean): number => {
    const s = window.getSelection();
    if (!s || !s.rangeCount || !el.contains(s.anchorNode)) return (el.textContent || "").length;
    const r = s.getRangeAt(0);
    return end ? offset(r.endContainer, r.endOffset) : offset(r.startContainer, r.startOffset);
  };
  return {
    get value() {
      return el.textContent || "";
    },
    set value(v: string) {
      const old = el.textContent || "";
      if (v === old) return;
      let a = 0;
      while (a < old.length && a < v.length && old[a] === v[a]) a++;
      let b = 0;
      while (b < old.length - a && b < v.length - a && old[old.length - 1 - b] === v[v.length - 1 - b]) b++;
      const r = document.createRange();
      const [sn, so] = locate(a);
      const [en, eo] = locate(old.length - b);
      r.setStart(sn, so);
      r.setEnd(en, eo);
      r.deleteContents();
      const ins = v.slice(a, v.length - b);
      if (ins) {
        const t = document.createTextNode(ins);
        r.insertNode(t);
      }
      el.normalize();
    },
    get selectionStart() {
      return sel(false);
    },
    get selectionEnd() {
      return sel(true);
    },
    setSelectionRange(start: number, end: number) {
      const s = window.getSelection();
      if (!s) return;
      const r = document.createRange();
      const [sn, so] = locate(start);
      const [en, eo] = locate(end);
      r.setStart(sn, so);
      r.setEnd(en, eo);
      s.removeAllRanges();
      s.addRange(r);
    },
  };
}

export class Dictation {
  private rec: Recognition | null = null; // the session whose results are accepted
  private stopping = false; // stopped by the user; its last results still arrive until onend
  private at = 0; // where the next dictated text goes
  private interim = 0; // length of the interim text currently shown at `at`
  private selected = 0; // selected text at `at` that the first dictated text replaces

  constructor(
    private ctor: RecognitionCtor,
    private box: DictationBox,
    private hasFocus: () => boolean,
    private button: DictationButton,
    private toast: (text: string, bad?: boolean) => void,
    private lang: string,
  ) {}

  get listening(): boolean {
    return this.rec !== null && !this.stopping;
  }

  toggle(): void {
    if (this.listening) this.stop();
    else this.start();
  }

  /** Stop listening. The button goes idle at once, but the words already spoken
      stay: the session's last results are taken until it ends, and text that is
      still interim then is kept, not deleted. */
  stop(): void {
    const rec = this.rec;
    if (!rec || this.stopping) return;
    this.stopping = true;
    this.active(false);
    rec.stop();
  }

  /** End the session now and keep the text as it stands in the box. Results that
      arrive later are ignored, so nothing comes back after the composer is cleared (send). */
  reset(): void {
    const rec = this.rec;
    if (!rec) return;
    const stopped = this.stopping;
    this.finish(true);
    if (!stopped) rec.stop();
  }

  private start(): void {
    if (this.rec) this.finish(true); // a stopped session that has not ended yet: its text stays
    const rec = new this.ctor();
    rec.lang = this.lang;
    rec.interimResults = true;
    rec.continuous = true;
    rec.onresult = (e) => {
      if (this.rec === rec) this.result(e);
    };
    rec.onerror = (e) => {
      if (this.rec !== rec) return;
      this.finish(this.stopping);
      if (e.error !== "aborted" && e.error !== "no-speech") this.toast(`dictation failed: ${e.error}`, true);
    };
    rec.onend = () => {
      if (this.rec === rec) this.finish(this.stopping);
    };
    this.rec = rec;
    const focused = this.hasFocus();
    this.at = focused ? this.box.selectionStart : this.box.value.length;
    this.selected = focused ? this.box.selectionEnd - this.box.selectionStart : 0;
    this.interim = 0;
    this.active(true);
    try {
      rec.start();
    } catch (err) {
      this.finish(false);
      this.toast(`dictation failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** End the session, button back to idle. Interim text is removed, or with
      `keep` (the user stopped or sent) it stays as it is shown. */
  private finish(keep: boolean): void {
    if (keep) {
      this.at = Math.min(this.at, this.box.value.length) + this.interim;
      this.interim = 0;
    } else this.put("");
    this.rec = null;
    this.stopping = false;
    this.active(false);
  }

  private active(on: boolean): void {
    this.button.classList.toggle("listening", on);
    this.button.setAttribute("aria-pressed", String(on));
  }

  private result(e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }): void {
    let final = "";
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      if (r.isFinal) final += r[0].transcript;
      else interim += r[0].transcript;
    }
    this.put(final.trim(), true);
    this.put(interim.trim(), false);
  }

  /** Replace the interim text at `at` by `text` (spaced from its neighbours).
      Final text stays and `at` moves past it; interim text is replaced next time. */
  private put(text: string, final = false): void {
    if (!text && !this.interim) return;
    const v = this.box.value;
    const at = Math.min(this.at, v.length);
    const before = v.slice(0, at);
    const after = v.slice(at + this.interim + this.selected); // a selection goes with the first text
    if (text) this.selected = 0;
    const lead = text && before && !/\s$/.test(before) ? " " : "";
    const trail = text && after && !/^\s/.test(after) ? " " : "";
    const ins = lead + text + trail;
    this.box.value = before + ins + after;
    this.at = final ? at + ins.length : at;
    this.interim = final ? 0 : ins.length;
    if (this.hasFocus()) this.box.setSelectionRange(at + ins.length, at + ins.length);
  }
}

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const count = (n: number) => n.toLocaleString("en-US");

/** A cost as plain decimals: no exponent ("4e-7") and no float noise ("0.30000000000000004"). */
export function costText(cost: number): string {
  const fixed = cost.toFixed(10);
  return fixed.replace(/\.?0+$/, "");
}

/** "1,545 tokens" plus the cost ("0.0123 USD") when there is one. */
function usageText(tokens: number, u: { cost?: unknown; currency?: unknown }): string {
  const cost = isNum(u.cost) ? `, ${costText(u.cost)} ${esc(u.currency || "USD")}` : "";
  return `${count(tokens)} tokens${cost}`;
}

/** Footer under a row that closes an agent turn; "" without usable usage. */
export function usageFooter(usage: unknown): string {
  const u = usage as { input_tokens?: unknown; output_tokens?: unknown; cost?: unknown; currency?: unknown } | null | undefined;
  if (!u || typeof u !== "object" || !isNum(u.input_tokens) || !isNum(u.output_tokens)) return "";
  return `<div class="ch-usage sub">${usageText(u.input_tokens + u.output_tokens, u)}</div>`;
}

/** Thread total for the chat header, as served; "" when none is served. */
export function usageTotal(total: unknown): string {
  const t = total as { tokens?: unknown; cost?: unknown; currency?: unknown } | null | undefined;
  if (!t || typeof t !== "object" || !isNum(t.tokens)) return "";
  return usageText(t.tokens, t);
}

const QUOTA_LABEL: Record<string, string> = { five_hour: "5 h", seven_day: "week" };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const two = (n: number) => String(n).padStart(2, "0");
const clock = (d: Date) => `${two(d.getHours())}:${two(d.getMinutes())}`;

/** "today 16:40", or "Fri 18 Dec 09:00" on another day (local time). */
function resetText(epoch: number, now: number): string {
  const d = new Date(epoch * 1000);
  const n = new Date(now * 1000);
  if (d.toDateString() === n.toDateString()) return `today ${clock(d)}`;
  return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]} ${clock(d)}`;
}

/** Subscription-limit gauge for the chat header: markup plus tooltip; null when no usable reading is left.
 *  Entries without a numeric `used` or with a `resets_at` in the past (epoch s, against `now`) are dropped. */
export function quotaGauge(quota: unknown, now: number = Date.now() / 1000): { html: string; title: string } | null {
  if (!Array.isArray(quota)) return null;
  const items = quota
    .filter((q) => q && typeof q === "object" && QUOTA_LABEL[q.window] && typeof q.used === "number" && Number.isFinite(q.used))
    .filter((q) => !(typeof q.resets_at === "number" && q.resets_at <= now));
  if (!items.length) return null;
  const wins = items.map((q) => {
    const used = Math.min(100, Math.max(0, Math.round(q.used)));
    const level = used >= 90 ? " bad" : used >= 75 ? " warn" : "";
    return `<span class="ch-qwin${level}">${QUOTA_LABEL[q.window]} <i class="ch-qbar" aria-hidden="true"><i style="width:${used}%"></i></i>${used}%</span>`;
  });
  const lines = items.map((q) => {
    const reset = typeof q.resets_at === "number" ? `resets ${resetText(q.resets_at, now)}` : "reset time unknown";
    return `${QUOTA_LABEL[q.window]}: ${Math.round(q.used)}% used, ${reset}`;
  });
  const taken = Math.max(...items.map((q) => (typeof q.read_at === "number" ? q.read_at : 0)));
  const title = ["Subscription limits", ...lines, ...(taken > 0 ? [`Reading taken ${clock(new Date(taken * 1000))}`] : [])].join("\n");
  return { html: wins.join('<span class="ch-qsep"> · </span>'), title };
}

export class ChatPanel {
  private $ = <T extends HTMLElement>(sel: string) => this.el.querySelector(sel) as T;
  private state: ChatState | null = null;
  private channel = recall("channel", "main");
  // the in-app agent is the default when a key is configured; Hermes is the fallback
  private mode: PanelMode = cleanMode(recall("mode", "agent"));
  /** Hermes answers this chat: only when the settings panel names it as the backend. */
  private get hermes(): boolean {
    return this.state?.modes.backend === "hermes";
  }
  private seen = Number(recall("seen", "0"));
  private pending: ChatRow[] = []; // sent, not yet in the transcript
  private loading = false;
  private again = false;
  private toolOpen = new Map<string, boolean>(); // cards and blocks the user opened or closed, by key
  private foldTimers = new WeakMap<HTMLElement, number>();
  private autoFold = new FoldWindow();
  private toolSeen: Map<string, ToolCallStatus> | null = null; // call statuses of the last render (null: none yet for this thread)
  private toolSeenChannel = "";
  private toolSaid = new Set<string>(); // announced to the live region: call:<id>, end:<id>
  private toBottom = false; // next render ends at the newest message
  private dictation: Dictation | null = null; // only where the browser has speech recognition
  private batchAsk: BatchAsk = null; // the open Apply all / Dismiss all prompt
  private ghosts: ChatGhost[] = [];
  private planStarting = false; // the build button was clicked and the send has not returned
  private planOpen = recall("plan-open", "1") === "1"; // in the transcript the plan starts open
  private files: ChatAttachment[] = []; // uploaded to this thread, not sent yet
  private resendOf: string | null = null; // the composer holds a rewound message
  private proposalView!: ProjectCardView; // the agent's new-project proposal as the welcome card
  private proposalId: string | null = null; // the proposal the card shows (kept while the user edits it)
  private acceptWaiting = false; // Accept was clicked while a turn runs: create once it ends
  private conflict: ((choice: "keep" | "include") => Promise<void>) | null = null;
  private offered: Suggestion[] = []; // the cards of the empty thread, as drawn

  constructor(private el: HTMLElement, private badge: HTMLElement, private host: ChatHost) {
    el.innerHTML = `
      <div class="ch-head">
        <b>Agent</b>
        <div class="ch-threads">
          <button class="ch-channel mono" type="button" aria-haspopup="listbox" aria-expanded="false" title="Threads"><span class="ch-channel-name">New chat</span><span class="ch-caret" aria-hidden="true">▾</span></button>
          <div class="ch-tpop" hidden>
            <input class="ch-tsearch" type="search" placeholder="Search threads" aria-label="Search threads" autocomplete="off">
            <div class="ch-tlist" role="listbox" aria-label="Threads"></div>
          </div>
        </div>
        <button class="ibtn sm ch-new" type="button" title="${newChatLabel(isMacPlatform())}" aria-label="${newChatLabel(isMacPlatform())}"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"></path></svg></button>
        <select class="ch-model mono" aria-label="Model of this thread" title="Model of this thread"></select>
        <select class="ch-effort mono" aria-label="Effort of this thread" title="Effort of this thread"></select>
        <span class="ch-total sub" title="Tokens (and cost) used by this thread" hidden></span>
        <span class="ch-quota sub" hidden></span>
        <button class="close" data-close title="Close (Esc)">×</button>
      </div>
      <div class="ch-run" role="status" aria-label="Board run" hidden></div>
      <div class="ch-run-line ch-paused" role="status" aria-label="Run paused" hidden></div>
      <div class="ch-notice sub" hidden></div>
      <div class="ch-long sub" hidden></div>
      <div class="ch-conflict" hidden></div>
      <div class="ch-proposal welcome-card" hidden></div>
      <div class="ch-gate" tabindex="0" hidden></div>
      <div class="ch-ghosts"></div>
      <div class="ch-log"></div>
      <div class="ch-working" hidden>${WORKING}</div>
      <div class="ch-live sr-only" role="status" aria-live="polite" aria-atomic="true"></div>
      <form class="ch-send">
        <div class="ch-ctx sub"></div>
        <div class="ch-resend sub" hidden></div>
        <div class="ch-queue" hidden></div>
        <div class="ch-files"></div>
        <div class="ch-refusal" role="alert" hidden></div>
        <div class="ch-pop" role="listbox" hidden></div>
        <div class="ch-text" contenteditable="true" role="textbox" aria-multiline="true" data-placeholder="${ASK_PLACEHOLDER}"></div>
        <div class="ch-row ch-bar ch-modebar">
          <div class="seg ch-mode">
            <button type="button" data-mode="agent" title="Edit: the agent changes the design; edits come back as Apply cards">Edit</button>
            <button type="button" data-mode="ask" title="Ask: the agent only reads and checks the design and answers; it never changes it">Ask</button>
            <button type="button" data-mode="plan" title="Plan: the agent works out a plan with its steps and changes nothing; you start the plan in Edit mode">Plan</button>
            <button type="button" data-mode="run"title="${RUN_TITLE}">Board run</button>
          </div>
          <label class="sub ch-auto"><span class="sr-only">Edits </span><select class="ch-apply" aria-label="Agent edit permission">${APPLY_MODES.map((m) => `<option value="${m.value}" title="${esc(m.title)}">${m.label}</option>`).join("")}</select></label>
        </div>
        <div class="ch-row ch-bar">
          <input type="file" class="ch-file" accept=".png,.jpg,.jpeg,.pdf,image/png,image/jpeg,application/pdf" multiple hidden>
          <button class="ibtn sm ch-clip" type="button" title="Attach an image or PDF (png, jpg, pdf, up to 10 MB); or drop files here" aria-label="Attach files"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 12.5l6.2-6.2a3 3 0 0 1 4.3 4.3l-8 8a5 5 0 0 1-7-7l7.500-7.500"></path></svg></button>
          <label class="sub ch-scope-label" title="Send the open file and selection with the message"><input type="checkbox" class="ch-scope" checked> Context</label>
          <span class="spacer"></span>
          <button class="btn ch-steer" type="button" title="Send now: steer the running turn with this text (Ctrl/Cmd+⏎)" hidden>Send now</button>
          <button class="btn primary ch-submit" type="submit">Send</button>
        </div>
      </form>`;
    this.proposalView = new ProjectCardView(this.$(".ch-proposal"), {
      accept: () => this.acceptProposal(),
      decline: () => void this.declineProposal(),
    });
    this.$("[data-close]").addEventListener("click", () => this.close());
    this.$(".ch-new").addEventListener("click", () => this.newChat());
    const apply = this.$<HTMLSelectElement>(".ch-apply");
    const showApply = () => { this.$(".ch-auto").title = APPLY_MODES.find((m) => m.value === apply.value)!.title; };
    apply.value = applyMode(recall("apply-mode", ""));
    showApply();
    apply.addEventListener("change", () => { remember("apply-mode", apply.value); showApply(); });
    this.$(".ch-channel").addEventListener("click", () => (this.threadsOpen ? this.closeThreads() : this.openThreads()));
    const search = this.$<HTMLInputElement>(".ch-tsearch");
    search.addEventListener("input", () => this.renderThreadList());
    search.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const first = this.el.querySelector<HTMLElement>(".ch-tlist .ch-titem");
      if (first) this.pickThread(first.dataset.thread!);
    });
    this.$(".ch-tlist").addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      const item = target.closest<HTMLElement>(".ch-titem");
      if (!item || target.closest(".ch-trename")) return;
      const id = item.dataset.thread!;
      const act = target.closest<HTMLElement>("[data-act]")?.dataset.act;
      if (act === "rename") this.startRename(id);
      else if (act === "archive") void this.archiveThread(id);
      else if (act === "delete") void this.deleteThread(id);
      else {
        // a double click on the name renames; wait it out before picking the thread
        clearTimeout(this.pickTimer);
        this.pickTimer = window.setTimeout(() => this.pickThread(id), 250);
      }
    });
    this.$(".ch-tlist").addEventListener("dblclick", (e) => {
      const name = (e.target as HTMLElement).closest<HTMLElement>(".ch-tname");
      if (!name) return;
      clearTimeout(this.pickTimer);
      this.startRename(name.closest<HTMLElement>(".ch-titem")!.dataset.thread!);
    });
    document.addEventListener("mousedown", (e) => {
      if (this.threadsOpen && !this.$(".ch-threads").contains(e.target as Node)) this.closeThreads();
    });
    document.addEventListener("keydown", (e) => {
      if (!this.threadsOpen || e.key !== "Escape") return;
      e.stopPropagation(); // closes the popover, not the panel
      if (this.renaming !== null) { this.renaming = null; this.renderThreadList(); return; } // Esc cancels the rename only
      this.closeThreads();
      this.$(".ch-channel").focus();
    }, true);
    this.$<HTMLSelectElement>(".ch-model").addEventListener("change", (e) => void this.setThread("model", (e.target as HTMLSelectElement).value));
    this.$<HTMLSelectElement>(".ch-effort").addEventListener("change", (e) => void this.setThread("effort", (e.target as HTMLSelectElement).value));
    this.el.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((b) =>
      b.addEventListener("click", () => this.setMode(b.dataset.mode as PanelMode, true)),
    );
    const text = this.$(".ch-text");
    this.$(".ch-gate").addEventListener("keydown", (e) => this.gateKey(e as KeyboardEvent));
    text.addEventListener("keydown", (e) => {
      if (!e.isComposing && this.popKey(e)) {
        e.preventDefault();
      } else if (e.key === "Backspace" && !e.isComposing && this.chipBackspace()) {
        e.preventDefault();
      } else if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        if (isSteerKey(e)) void this.send(this.running());
        else if (e.shiftKey) document.execCommand("insertText", false, "\n");
        else void this.send();
      } else if (e.key === "Escape") this.close();
      e.stopPropagation();
    });
    text.addEventListener("input", () => {
      if (!text.textContent && !text.querySelector(CHIPS)) {
        text.replaceChildren(); // placeholder again
        this.setResend(null); // the rewound draft was cleared: the next send is a new message
      }
      this.context();
      this.hideRefusal();
      this.popUpdate();
      this.controls();
    });
    text.addEventListener("click", () => this.popUpdate());
    text.addEventListener("blur", () => this.popClose());
    text.addEventListener("paste", (e) => {
      e.preventDefault();
      document.execCommand("insertText", false, e.clipboardData?.getData("text/plain") ?? "");
    });
    this.$(".ch-pop").addEventListener("mousedown", (e) => {
      e.preventDefault(); // keep the caret in the composer
      const item = (e.target as HTMLElement).closest<HTMLElement>("[data-pick]");
      if (item) this.popPick(Number(item.dataset.pick));
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-i]");
      if (row) this.skillPick(Number(row.dataset.i));
    });
    const picker = this.$<HTMLInputElement>(".ch-file");
    this.$(".ch-clip").addEventListener("click", () => picker.click());
    picker.addEventListener("change", () => {
      void this.attach([...(picker.files || [])]);
      picker.value = "";
    });
    const form = this.$<HTMLFormElement>(".ch-send");
    form.addEventListener("dragover", (e) => {
      if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
    });
    form.addEventListener("drop", (e) => {
      if (!e.dataTransfer?.files.length) return;
      e.preventDefault();
      void this.attach([...e.dataTransfer.files]);
    });
    const speech = speechCtor(window as unknown as Parameters<typeof speechCtor>[0]);
    if (speech) {
      // the microphone sits in the composer's bar, next to the paper clip; its note is the tooltip
      const row = document.createElement("span");
      row.className = "ch-dictate";
      row.innerHTML = `<button type="button" class="ibtn sm ch-mic" aria-pressed="false" aria-label="Dictate" title="Dictate: click to start, click again to stop. Speech recognition may not run on-device in every browser and may send audio to a speech service."><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"></rect><path d="M5 11a7 7 0 0 0 14 0M12 18v3"></path><rect class="ch-mic-stop" x="10" y="6" width="4" height="5" rx="0.5"></rect></svg></button><span class="sr-only ch-mic-note">Dictation may send audio to a speech service.</span>`;
      this.$(".ch-clip").after(row);
      const mic = row.querySelector<HTMLButtonElement>(".ch-mic")!;
      mic.addEventListener("mousedown", (e) => e.preventDefault()); // keep the cursor in the composer
      this.dictation = new Dictation(speech, editableBox(text), () => document.activeElement === text, mic, (t, bad) => this.host.toast(t, bad), navigator.language);
      mic.addEventListener("click", () => this.dictation!.toggle());
    }
    this.$<HTMLFormElement>(".ch-send").addEventListener("submit", (e) => {
      e.preventDefault();
      if (this.running()) void this.stop();
      else void this.send();
    });
    this.$(".ch-steer").addEventListener("click", () => void this.send(true));
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const dq = t.closest<HTMLElement>("[data-dequeue]");
      if (dq) {
        void this.dequeue(dq.dataset.dequeue!);
        return;
      }
      const runAct = t.closest<HTMLElement>("[data-run-act]")?.dataset.runAct as "resume" | "abort" | undefined;
      if (runAct) {
        void chatRun(runAct)
          .then(() => this.refresh())
          .catch((err) => this.host.toast(`board run: ${err instanceof Error ? err.message : err}`, true));
        return;
      }
      if (t.closest("[data-resume]")) {
        void chatResume(this.channel, applyMode(this.$<HTMLSelectElement>(".ch-apply").value))
          .then(() => this.refresh())
          .catch((err) => this.host.toast(`resume: ${err instanceof Error ? err.message : err}`, true));
        return;
      }
      const more = t.closest<HTMLElement>("[data-more]");
      if (more && this.gateUi) {
        const k = more.dataset.more!;
        this.gateUi.more = this.gateUi.more.includes(k) ? this.gateUi.more.filter((x) => x !== k) : [...this.gateUi.more, k];
        this.renderGate(this.state?.gate ?? null);
        return;
      }
      const tile = t.closest<HTMLElement>("[data-tile]");
      if (tile) this.gateSelect(tile.dataset.tile!);
      if (t.closest("[data-confirm]")) void this.gateConfirm();
      const batch = t.closest<HTMLElement>("[data-batch]");
      if (batch) void this.batch(batch.dataset.batch!);
      const g = t.closest<HTMLElement>("[data-ghost]");
      if (g) void this.ghost(g.dataset.ghost!, g.dataset.action as "apply" | "dismiss" | "rerun");
      const ds = t.closest<HTMLElement>("[data-datasheet]");
      if (ds) {
        e.preventDefault();
        this.host.datasheet?.(ds.dataset.datasheet!, Number(ds.dataset.page) || 1);
      }
      const mm = t.closest<HTMLElement>("[data-mm-open]");
      if (mm) this.host.openDiagram?.(mm.closest<HTMLElement>(".ch-mermaid")!.dataset.mmSrc!);
      const drop = t.closest<HTMLElement>("[data-unattach]");
      if (drop) {
        this.files = this.files.filter((f) => f.name !== drop.dataset.unattach);
        this.renderFiles();
      }
      const rw = t.closest<HTMLElement>("[data-rewind]");
      if (rw) void this.rewind(rw.dataset.rewind!);
      const ver = t.closest<HTMLElement>("[data-version]");
      if (ver) void this.switchVersion(ver.dataset.message!, Number(ver.dataset.version));
      const pick = t.closest<HTMLElement>("[data-conflict]");
      if (pick) void this.resolveConflict(pick.dataset.conflict as "keep" | "include" | "cancel");
      if (t.closest("[data-resend-cancel]")) this.setResend(null);
      const tog = t.closest<HTMLElement>("[data-tool-toggle]");
      if (tog) this.toggleTool(tog);
      const all = t.closest<HTMLElement>("[data-tool-all]");
      if (all) {
        this.toolOpen.set(all.dataset.toolAll!, true); // the user's choice: every step of this block
        this.render();
      }
      const cp = t.closest<HTMLElement>("[data-tool-copy]");
      if (cp) void copyToolText(cp);
      const pg = t.closest<HTMLElement>("[data-pg-open]");
      if (pg) this.openPartGen(pg.dataset.pgOpen!);
      const f = t.closest<HTMLElement>("[data-file]");
      if (f) this.host.open(f.dataset.file!);
      const p = t.closest<HTMLElement>("[data-plan]");
      if (p) this.planAction(p.dataset.plan!);
      const card = t.closest<HTMLElement>("[data-suggest]");
      if (card) this.suggest(this.offered[Number(card.dataset.suggest)]);
      // the Recent threads buttons only: a row of the thread list has its own handler
      // (rename, archive and delete there must not switch to that thread)
      const thread = t.closest<HTMLElement>(".ch-recent[data-thread]");
      if (thread) {
        this.setChannel(thread.dataset.thread!);
        this.toBottom = true;
        void this.refresh();
      }
    });
    this.setMode(this.mode);
    void this.loadSkills();
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    this.el.hidden = false;
    this.toBottom = true; // a hidden log cannot scroll: do it once it is visible
    hydrateDiagrams(this.$(".ch-log")); // placeholders left by renders while closed
    hydratePlots(this.$(".ch-log"), (id) => this.host.openSimResult?.(id));
    this.context();
    void this.loadSkills();
    void this.refresh().then(() => this.$(".ch-text").focus());
  }

  private skills: Skill[] = [];

  /** The composer's skill list; the project is fixed per page load, so opening is when it can have changed. */
  private async loadSkills(): Promise<void> {
    this.skills = await chatSkills();
  }

  close(): void {
    this.dictation?.stop();
    this.popClose();
    this.closeThreads();
    this.el.hidden = true;
  }

  toggle(): void {
    void this.syncMode();
    if (this.isOpen) this.close();
    else this.open();
  }

  /** A fresh local thread, composer focused. Other threads and their turns stay untouched. */
  newChat(): void {
    this.setChannel(newThreadId());
    this.toBottom = true;
    if (!this.isOpen) {
      this.open(); // refreshes and focuses the composer
      return;
    }
    this.$(".ch-text").focus();
    void this.refresh().then(() => this.$(".ch-text").focus());
  }

  private longTokens: number | "off" | null = null;

  private compacting = false;
  private compactError = "";
  private compactShown = "";

  /** `/compact`: the summary of the current thread goes into a new, empty thread's composer (unsent).
      A failure stays in this thread and says why. */
  private async compact(): Promise<void> {
    if (this.compacting) return;
    this.compacting = true;
    this.compactError = "";
    if (this.state) this.render();
    const from = this.channel;
    const err = await summaryChat(from, (summary) => {
      if (this.channel !== from) return; // the user moved on while the summary was written
      this.newChat();
      this.setPieces([summary]);
    });
    this.compacting = false;
    // the line above the composer belongs to the chat that was compacted
    this.compactError = this.channel === from ? err ?? "" : "";
    if (err !== null && this.channel !== from) this.host.toast(`not compacted: ${err}`, true);
    if (this.state) this.render();
  }

  private threadsOpen = false;

  private openThreads(): void {
    this.threadsOpen = true;
    this.$(".ch-tpop").hidden = false;
    this.$(".ch-channel").setAttribute("aria-expanded", "true");
    const search = this.$<HTMLInputElement>(".ch-tsearch");
    search.value = "";
    this.renderThreadList();
    search.focus();
  }

  private closeThreads(): void {
    this.el.querySelector<HTMLInputElement>(".ch-trename")?.blur(); // confirms a rename in progress
    this.threadsOpen = false;
    this.renaming = null;
    clearTimeout(this.pickTimer);
    this.$(".ch-tpop").hidden = true;
    this.$(".ch-channel").setAttribute("aria-expanded", "false");
  }

  private renaming: string | null = null; // id of the thread being renamed in the popover
  private pickTimer = 0;

  private startRename(id: string): void {
    this.renaming = id;
    this.renderThreadList();
    const input = this.el.querySelector<HTMLInputElement>(".ch-trename");
    if (!input) return;
    input.focus();
    input.select();
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      input.blur(); // the blur saves
    });
    input.addEventListener("blur", () => {
      if (this.renaming !== id) return; // cancelled or already saved
      this.renaming = null;
      void this.renameThread(id, input.value);
    });
  }

  private async renameThread(id: string, value: string): Promise<void> {
    const name = value.trim();
    const current = this.state?.channels.find((c) => c.id === id);
    if (name && name !== current?.name) {
      try {
        await chatRename(id, name);
        await this.refresh();
      } catch (err) {
        this.host.toast(`rename: ${err instanceof Error ? err.message : err}`, true);
      }
    }
    if (this.threadsOpen) this.renderThreadList();
  }

  /** The thread is gone from the list (archived or deleted): the open one falls back to main. */
  private async afterRemoved(id: string): Promise<void> {
    if (id === this.channel) {
      this.setChannel("main");
      this.toBottom = true;
    }
    await this.refresh();
  }

  private async archiveThread(id: string): Promise<void> {
    try {
      await chatArchive(id, true);
      await this.afterRemoved(id);
    } catch (err) {
      this.host.toast(`archive: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private async deleteThread(id: string): Promise<void> {
    const name = threadName(this.state?.channels ?? [], id);
    if (!window.confirm(`Delete the thread "${name}" and all its messages? This cannot be undone.`)) return;
    try {
      await chatDelete(id);
      await this.afterRemoved(id);
    } catch (err) {
      this.host.toast(`delete: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private pickThread(id: string): void {
    this.closeThreads();
    if (id !== this.channel) {
      this.setChannel(id);
      this.toBottom = true;
    }
    void this.refresh(); // also for the open thread: a manual reload
  }

  /** The popover's entries for the current search; re-run with every state update while it is open. */
  private renderThreadList(): void {
    const st = this.state;
    const entries = st ? threadEntries(st.channels, this.channel, st.turns, this.$<HTMLInputElement>(".ch-tsearch").value) : [];
    this.$(".ch-tlist").innerHTML = entries.length
      ? entries.map((e) => {
          const mark = e.state === "running" ? `<span class="ch-tdot run" title="Working" aria-label="Working"></span>`
            : e.state === "queued" ? `<span class="ch-tdot queued" title="Queued" aria-label="Queued"></span>` : `<span class="ch-tdot"></span>`;
          const meta = [e.when, `${count(e.messages)} msg`, `${count(e.tokens)} tokens`].filter(Boolean).join(" · ");
          const can = threadActions(e.id);
          const btn = (act: string, label: string, glyph: string) => `<button class="ch-tact" type="button" data-act="${act}" title="${label}" aria-label="${label}">${glyph}</button>`;
          const name = this.renaming === e.id
            ? `<input class="ch-trename" type="text" aria-label="Thread name" value="${esc(e.name)}" maxlength="80">`
            : `<span class="ch-tname" title="Double-click to rename">${esc(e.name)}</span>`;
          return `<div class="ch-titem${e.current ? " cur" : ""}" role="option" aria-selected="${e.current}" data-thread="${esc(e.id)}">${mark}<span class="ch-tbody">${name}<span class="ch-tmeta sub">${esc(meta)}</span></span>${e.current ? `<span class="ch-tcur" title="Current thread" aria-label="Current thread">✓</span>` : ""}<span class="ch-tacts">${btn("rename", "Rename thread", "✎")}${can.archive ? btn("archive", "Archive thread", "▤") : ""}${can.delete ? btn("delete", "Delete thread", "✕") : ""}</span></div>`;
        }).join("")
      : `<div class="ch-tempty sub">No threads found</div>`;
  }

  private setChannel(channel: string): void {
    // the messages on screen belong to the thread that is left: whatever is drawn before the
    // new thread has loaded (a message sent at once) must not sit under them
    if (channel !== this.channel && this.state) this.state = { ...this.state, rows: [] };
    this.channel = channel;
    remember("channel", channel);
    this.files = []; // attachments belong to the thread they were uploaded to
    this.renderFiles();
    this.setResend(null);
    this.setConflict(null);
  }

  /** Send `text` to the in-app agent from elsewhere in the app (a review finding).
   *  `newThread` starts a fresh thread and leaves the current one as it is.
   *  `files` are uploaded to the thread the request goes to first and `skill` names the
   *  skill that runs it; if a file cannot be attached, it is toasted and nothing is sent.
   *  `onSent` runs once the request has actually been handed to send() (never when an attach failed).
   *  Returns false only when the agent is not set up. */
  ask(text: string, opts: { newThread?: boolean; files?: File[]; skill?: string; onSent?: () => void } = {}): boolean {
    if (this.state && !this.state.modes.agent) {
      this.host.toast("The in-app agent needs a key: set one in ⚙ Settings", true);
      return false;
    }
    if (opts.newThread) this.setChannel(newThreadId());
    if (this.mode !== "agent") this.setMode("agent", false); // a request from the app is one to edit
    this.el.hidden = false;
    this.toBottom = true;
    const go = () => {
      this.setPieces([text], opts.skill);
      void this.send();
      opts.onSent?.();
    };
    if (opts.files?.length) void this.attach(opts.files).then((ok) => ok && go());
    else go();
    return true;
  }

  private renderFiles(): void {
    this.$(".ch-files").innerHTML = this.files
      .map((f) => `<span class="chip ch-file-chip" title="${esc(f.type)}">${esc(fileKind(f))}: ${esc(f.name)}<button type="button" class="ch-x" data-unattach="${esc(f.name)}" aria-label="Remove ${esc(f.name)}">×</button></span>`)
      .join("");
  }

  /** Upload picked or dropped files to the current thread; each becomes a pending chip.
   *  True when every file is attached. */
  private async attach(files: File[]): Promise<boolean> {
    const channel = this.channel;
    let ok = true;
    for (const file of files) {
      const problem = attachProblem(file);
      if (problem) {
        this.host.toast(`${file.name}: ${problem}`, true);
        ok = false;
        continue;
      }
      try {
        const out = await chatAttach(channel, file.name, await base64Of(file));
        if (channel === this.channel) this.files.push(out.attachment);
        else ok = false; // the thread was left meanwhile
      } catch (err) {
        this.host.toast(`${file.name}: ${err instanceof Error ? err.message : err}`, true);
        ok = false;
      }
    }
    this.renderFiles();
    return ok;
  }

  private setResend(id: string | null): void {
    this.resendOf = id;
    const el = this.$(".ch-resend");
    el.hidden = !id;
    el.innerHTML = id ? 'Editing an earlier message: sending makes a new version of it. <button type="button" class="link" data-resend-cancel>send as a new message instead</button>' : "";
  }

  private setConflict(card: ChatRewind["conflict"] | null, retry?: (choice: "keep" | "include") => Promise<void>): void {
    this.conflict = card && retry ? retry : null;
    const el = this.$(".ch-conflict");
    el.hidden = !this.conflict;
    el.innerHTML = card && retry ? conflictCard(card) : "";
  }

  private async resolveConflict(choice: "keep" | "include" | "cancel"): Promise<void> {
    const retry = this.conflict;
    this.setConflict(null);
    if (retry && choice !== "cancel") await retry(choice);
  }

  /** Undo the AI changes since a message of yours and put it back into the composer. */
  private async rewind(id: string, choice?: "keep" | "include"): Promise<void> {
    try {
      const out = await chatRewind(this.channel, id, choice);
      if (!out.done) return this.setConflict(out.conflict, (c) => this.rewind(id, c));
      this.setPieces([out.text || ""]);
      this.setResend(id);
      this.host.edited();
      await this.refresh();
      this.$(".ch-text").focus();
    } catch (err) {
      this.host.toast(err instanceof Error ? err.message : String(err), true);
    }
  }

  private async switchVersion(message: string, version: number, choice?: "keep" | "include"): Promise<void> {
    try {
      const out = await chatSwitchVersion(this.channel, message, version, choice);
      if (!out.done) return this.setConflict(out.conflict, (c) => this.switchVersion(message, version, c));
      this.setResend(null);
      this.host.edited();
      await this.refresh();
    } catch (err) {
      this.host.toast(err instanceof Error ? err.message : String(err), true);
    }
  }

  /** A card of the empty thread: send its request, fill the composer, or switch the mode. */
  private suggest(s: Suggestion | undefined): void {
    if (!s) return;
    if (s.prompt) {
      this.setPieces([s.prompt]);
      if (s.send) return void this.send();
    }
    if (this.state) this.render(); // another mode offers other cards
    const text = this.$(".ch-text");
    text.focus();
    getSelection()?.selectAllChildren(text);
    getSelection()?.collapseToEnd();
  }

  /** Start a conversation from the welcome workbench. */
  start(text: string): void {
    this.open();
    this.setPieces([text]);
    void this.send();
  }

  /** Open the panel on the main thread (a new project's first message lives there). */
  openMain(): void {
    this.channel = "main";
    remember("channel", "main");
    this.open();
  }

  /** Push channel: something chat-related changed on disk. */
  changed(): void {
    void this.refresh();
  }

  /** Another file or other check results: the cards of an empty thread follow them. */
  contextChanged(): void {
    if (this.isOpen && this.state && !this.$(".ch-log .ch-msg")) this.render();
  }

  private setMode(mode: PanelMode, rememberIt = true): void {
    if (mode === "run" && runOpen(this.state?.run)) return; // one run at a time
    if (rememberIt && this.state && !this.state.modes.agent && !this.hermes) {
      this.host.toast("The agent has no key yet: set one in Settings (agent, model, API key), or pick the Claude Code harness there", true);
    }
    this.mode = mode;
    if (rememberIt && mode !== "run") { // a Board run is for one message: never the sticky mode
      remember("mode", mode);
      remember("mode-override", "1");   // only an explicit click pins the mode
    }
    this.el.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((b) => b.classList.toggle("sel", b.dataset.mode === mode));
    this.renderThreadSelects();
    this.$(".ch-auto").hidden = mode !== "agent"; // Ask, Plan and Board run apply nothing by themselves
    this.$(".ch-text").dataset.placeholder = mode === "plan"
      ? "Describe what to plan; the agent changes nothing (⏎ send)"
      : mode === "run" ? "Describe the board to build"
      : ASK_PLACEHOLDER;
  }

  private pop: { start: number; node: Text; caret: number; items: ReturnType<typeof filterMentions>; sel: number } | null = null;

  /** Typed text and tokens of the composer, in order. */
  private pieces(): Piece[] {
    const out: Piece[] = [];
    const add = (t: string) => (typeof out[out.length - 1] === "string" ? (out[out.length - 1] += t) : out.push(t));
    const endsLine = () => !out.length || (typeof out[out.length - 1] === "string" && (out[out.length - 1] as string).endsWith("\n"));
    // Chrome wraps a Shift+Enter or pasted line in <div>: walk the tree, a block starts a new line
    const walk = (parent: Node): void => {
      for (const n of parent.childNodes) {
        const el = n as HTMLElement;
        if (el.classList?.contains("ch-skill-chip")) continue;
        if (el.classList?.contains("ch-mention")) out.push({ kind: el.dataset.kind as ChatMention["kind"], name: el.dataset.name! });
        else if (el.nodeName === "BR") add("\n");
        else if (n.nodeType === 1 && /^(DIV|P)$/.test(n.nodeName)) {
          if (!endsLine()) add("\n");
          walk(n);
        } else if (n.nodeType === 1) walk(n);
        else add((n.textContent || "").replace(/ /g, " "));
      }
    };
    walk(this.$(".ch-text"));
    return out;
  }

  private token(m: ChatMention): HTMLElement {
    const tpl = document.createElement("template");
    tpl.innerHTML = mentionChip(m);
    const tok = tpl.content.firstElementChild as HTMLElement;
    Object.assign(tok.dataset, { kind: m.kind, name: m.name });
    tok.contentEditable = "false";
    return tok;
  }

  private setPieces(pieces: Piece[], skill?: string | null): void {
    const chip = skill ? [this.skillChip(skill)] : [];
    this.$(".ch-text").replaceChildren(...chip, ...pieces.map((p) => (typeof p === "string" ? document.createTextNode(p) : this.token(p))));
    this.popClose();
  }

  private skillChip(name: string): HTMLElement {
    const chip = document.createElement("span");
    chip.className = "ch-skill-chip";
    chip.contentEditable = "false";
    chip.dataset.skill = name;
    chip.textContent = `/${name}`;
    return chip;
  }

  private chipNode(): HTMLElement | null {
    return this.$(".ch-text").querySelector<HTMLElement>(".ch-skill-chip");
  }

  private showRefusal(msg: string): void {
    const el = this.$(".ch-refusal");
    el.textContent = msg;
    el.hidden = false;
  }

  private hideRefusal(): void {
    this.$(".ch-refusal").hidden = true;
  }

  /** The composer's text before the caret as plain text. */
  private textBefore(node: Text, offset: number): string {
    return textBeforeCaret(this.$(".ch-text"), node, offset);
  }

  private skillPop: { node: Text; start: number; query: string; matches: Skill[]; sel: number } | null = null;

  /** Open or refresh the `/` list for the caret; true when it shows. */
  private skillUpdate(node: Text, caret: number): boolean {
    const text = this.textBefore(node, caret);
    const q = skillQuery(text, text.length, !!this.chipNode());
    const matches = q ? matchCommands(this.skills, q.query) : [];
    if (!q || !matches.length) return false;
    const prev = this.skillPop;
    const sel = prev && prev.query === q.query ? Math.min(prev.sel, matches.length - 1) : 0;
    this.skillPop = { node, start: caret - q.query.length - 1, query: q.query, matches, sel };
    this.pop = null;
    this.skillRender();
    return true;
  }

  private skillRender(): void {
    const p = this.skillPop!;
    const el = this.$(".ch-pop");
    el.hidden = false;
    el.innerHTML = skillRows(p.matches, p.sel);
    el.querySelector(".sel")?.scrollIntoView?.({ block: "nearest" });
  }

  /** Replace the picked `/word` by the chip at the start of the message. */
  private skillPick(i: number): void {
    const p = this.skillPop;
    const s = p?.matches[i];
    if (!p || !s || !pickable(s)) return;
    const node = p.node;
    node.data = applySkill(node.data, { start: p.start, query: p.query });
    if (s === COMPACT) { // a command, not a skill: it runs now
      if (!node.data) node.remove();
      this.popClose();
      void this.compact();
      return;
    }
    const chip = this.skillChip(s.name);
    this.$(".ch-text").prepend(chip);
    if (!node.data) node.remove();
    this.popClose();
    const r = document.createRange();
    r.setStartAfter(chip);
    r.collapse(true);
    const sel = getSelection();
    sel?.removeAllRanges();
    sel?.addRange(r);
    this.context();
  }

  /** Backspace straight after the chip removes it whole. */
  private chipBackspace(): boolean {
    const sel = getSelection();
    const chip = this.chipNode();
    if (!chip || !sel || !sel.isCollapsed || !sel.anchorNode) return false;
    const text = this.$(".ch-text");
    const { anchorNode: a, anchorOffset: o } = sel;
    const prev = a === text ? text.childNodes[o - 1] : a.nodeType === Node.TEXT_NODE && o === 0 ? a.previousSibling : null;
    if (prev !== chip) return false;
    chip.remove();
    this.context();
    return true;
  }

  /** Show the popover for the @word at the caret, or hide it. */
  private popUpdate(): void {
    const sel = getSelection();
    const node = sel?.anchorNode;
    if (node && node.nodeType === Node.TEXT_NODE && this.$(".ch-text").contains(node) && this.skillUpdate(node as Text, sel!.anchorOffset)) return;
    this.skillPop = null;
    const outline = this.host.outline();
    const q = node && node.nodeType === Node.TEXT_NODE && this.$(".ch-text").contains(node) && outline ? mentionQuery((node as Text).data, sel!.anchorOffset) : null;
    const items = q && outline ? filterMentions(outline, q.query) : [];
    if (!q || !items.length) return this.popClose();
    this.pop = { start: q.start, node: node as Text, caret: sel!.anchorOffset, items, sel: 0 };
    this.popRender();
  }

  private popRender(): void {
    const p = this.pop!;
    const el = this.$(".ch-pop");
    el.hidden = false;
    el.innerHTML = p.items
      .map((m, i) => `<div class="ch-pop-item${i === p.sel ? " sel" : ""}" role="option" data-pick="${i}">${mentionChip(m)}<span class="sub">${m.kind}${m.detail ? `, ${esc(m.detail)}` : ""}</span></div>`)
      .join("");
    el.querySelector(".sel")?.scrollIntoView?.({ block: "nearest" });
  }

  private popClose(): void {
    this.pop = null;
    this.skillPop = null;
    this.$(".ch-pop").hidden = true;
  }

  /** Keys while the popover is open; true when one was used. */
  private popKey(e: KeyboardEvent): boolean {
    const sp = this.skillPop;
    if (sp) {
      const r = skillKey({ matches: sp.matches, query: sp.query, selected: sp.sel }, e.key);
      if (r.pick) this.skillPick(sp.matches.indexOf(r.pick));
      else if (r.close) this.popClose();
      else if (r.query != null && r.query !== sp.query) {
        const old = sp.node.data;
        sp.node.data = old.slice(0, sp.start + 1) + r.query + old.slice(sp.start + 1 + sp.query.length);
        const range = document.createRange();
        range.setStart(sp.node, sp.start + 1 + r.query.length);
        range.collapse(true);
        getSelection()?.removeAllRanges();
        getSelection()?.addRange(range);
        this.popUpdate();
      } else {
        if (r.selected != null) sp.sel = r.selected;
        this.skillRender();
      }
      return r.consumed;
    }
    const p = this.pop;
    if (!p) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      p.sel = (p.sel + (e.key === "ArrowDown" ? 1 : p.items.length - 1)) % p.items.length;
      this.popRender();
    } else if (e.key === "Enter" || e.key === "Tab") this.popPick(p.sel);
    else if (e.key === "Escape") this.popClose();
    else return false;
    return true;
  }

  /** Replace the @word with a token. */
  private popPick(i: number): void {
    const p = this.pop;
    const m = p?.items[i];
    if (!p || !m) return;
    const range = document.createRange();
    range.setStart(p.node, p.start);
    range.setEnd(p.node, p.caret);
    range.deleteContents();
    const gap = document.createTextNode(" ");
    const frag = document.createDocumentFragment();
    frag.append(this.token(m), gap);
    range.insertNode(frag);
    range.setStartAfter(gap);
    range.collapse(true);
    getSelection()?.removeAllRanges();
    getSelection()?.addRange(range);
    this.popClose();
    this.context();
  }

  private context(): void {
    const ctx = this.host.context();
    const on = this.$<HTMLInputElement>(".ch-scope").checked;
    this.$(".ch-ctx").textContent = ctx && on ? `context: ${ctx.file}${ctx.items.length ? `, ${ctx.items.length} selected` : ""}` : "";
  }

  /** The settings page owns the backend; localStorage only holds a manual
      override for this session. */
  private async syncMode(): Promise<void> {
    try {
      const st = await getSettings();
      this.longTokens = st.long_thread_tokens ?? null;
    } catch {
      /* settings unavailable: keep whatever mode we have */
    }
  }

  async refresh(): Promise<void> {
    if (this.loading) {
      this.again = true;
      return;
    }
    this.loading = true;
    try {
      const asked = this.channel;
      const { state, longTokens } = await loadPanel(asked, this.longTokens);
      this.longTokens = longTokens; // known before the first render, and re-read after Settings saved
      if (asked !== this.channel) {
        // the thread was switched while this answer was on its way: it must not be painted
        // into the new thread; read that one instead
        this.again = true;
      } else {
        this.state = state;
        this.render();
      }
    } catch (err) {
      if (this.isOpen) this.$(".ch-log").innerHTML = `<div class="err">${esc(err instanceof Error ? err.message : err)}</div>`;
    } finally {
      this.loading = false;
      if (this.again) {
        this.again = false;
        void this.refresh();
      }
    }
  }

  private render(): void {
    const st = this.state!;
    this.host.agentBusy?.(Object.values(st.turns ?? {}).includes("running"));
    // threads
    this.$(".ch-channel-name").textContent = threadName(st.channels, this.channel);
    if (this.threadsOpen && this.renaming === null) this.renderThreadList(); // an open rename input keeps its text
    const total = this.$(".ch-total");
    total.innerHTML = usageTotal(st.usage_total);
    total.hidden = !total.innerHTML;
    const gauge = quotaGauge(st.thread?.quota);
    const quotaEl = this.$(".ch-quota");
    quotaEl.innerHTML = gauge?.html ?? "";
    quotaEl.title = gauge?.title ?? "";
    quotaEl.hidden = !gauge;
    this.$(".ch-modebar").hidden = this.hermes; // Hermes takes every message as it is
    this.renderThreadSelects();
    (this.el.querySelector('[data-mode="agent"]') as HTMLButtonElement).title = st.modes.agent
      ? `Edit: the agent (${st.modes.agent_model}) changes the design; edits come back as Apply cards`
      : "Edit: the agent needs a key, set one in Settings";
    this.syncProposal(st);
    // gate question
    this.renderGate(st.gate);
    const open = runOpen(st.run);
    if (open && this.mode === "run") this.setMode("agent", false); // a run opened elsewhere
    const runBtn = this.$<HTMLButtonElement>('[data-mode="run"]');
    runBtn.classList.toggle("busy", open);
    runBtn.setAttribute("aria-disabled", String(open));
    runBtn.title = open ? RUN_OPEN_TITLE : RUN_TITLE;
    const runEl = this.$(".ch-run");
    const strip = runStrip(st.run);
    runEl.hidden = !strip;
    if (runEl.innerHTML !== strip) runEl.innerHTML = strip;
    const pausedEl = this.$(".ch-paused");
    const paused = pausedLine(st.paused);
    pausedEl.hidden = !paused;
    if (pausedEl.innerHTML !== paused) pausedEl.innerHTML = paused;
    const shown = visibleRows(st.rows);
    this.$(".ch-working").hidden = !(this.running() || this.pending.length > 0);
    this.controls();
    const notice = this.$(".ch-notice");
    notice.textContent = turnNotice(st.turns, this.channel);
    notice.hidden = !notice.textContent;
    const long = this.$(".ch-long");
    const isLong = longThread(st.channels.find((c) => c.id === this.channel), this.longTokens);
    if (this.compactShown !== this.channel) this.compactError = ""; // a failure is not carried into another chat
    this.compactShown = this.channel;
    long.hidden = !(isLong || this.compacting || this.compactError);
    long.innerHTML = compactLine(this.compacting, this.compactError, isLong);
    // in-app agent edits waiting for a decision
    this.ghosts = st.ghosts;
    if (st.ghosts.length < 2) this.batchAsk = null;
    this.showGhosts();
    // transcript (+ messages still on their way)
    const ids = new Set(st.rows.map((r) => r.id));
    this.pending = this.pending.filter((p) => !ids.has(p.id));
    const rows = [...shown, ...this.pending];
    const log = this.$(".ch-log");
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    if (this.toolSeenChannel !== this.channel) {
      this.toolSeen = null; // another thread: its history appears without motion or announcements
      this.toolSaid.clear();
      this.toolSeenChannel = this.channel;
    }
    const wasOpen = new Set<string>();
    log.querySelectorAll<HTMLElement>(".ch-steps.open > [data-tool-toggle]").forEach((h) => wasOpen.add(h.dataset.toolToggle!));
    const foldKeys = this.autoFold.folding(wasOpen, Date.now());
    const plan = { live: st.plan, open: this.planOpen, error: st.plan_error, run: { canRun: !open, mtime: st.plan_mtime, busy: this.planStarting } };
    log.innerHTML = rows.length
      ? logHtml(rows, this.running(), this.toolOpen, (r) => this.row(r, st.dispatch[r.id]), this.toolSeen ?? undefined, foldKeys, plan)
      : this.emptyView(st); // a chat without messages is the start view alone: the project's plan belongs to the chat that works on it
    // a block that folded by itself (turn ended) was emitted visible with .ch-fold: hide it once the animation has run
    log.querySelectorAll<HTMLElement>(".ch-steps-body.ch-fold").forEach((panel) => {
      const key = panel.parentElement?.querySelector<HTMLElement>(":scope > [data-tool-toggle]")?.dataset.toolToggle;
      const left = key ? this.autoFold.start(key, Date.now()) : FOLD_MS;
      panel.style.animationDelay = foldResumeDelay(left); // the new element restarts the keyframes: resume at the elapsed time
      this.foldTimers.set(panel, window.setTimeout(() => {
        panel.hidden = true;
        panel.classList.remove("ch-fold");
        clearFoldDelay(panel);
      }, left));
    });
    const said = toolAnnouncements(rows, this.toolSaid, this.toolSeen === null);
    if (said.length) this.$(".ch-live").textContent = said.join(". ");
    this.toolSeen = toolStatuses(rows);
    if (this.isOpen) {
      hydrateDiagrams(log); // a closed panel loads no diagram library; open() re-renders
      hydratePlots(log, (id) => this.host.openSimResult?.(id));
      void hydratePartGenCards(log, toolGroups(rows).flatMap((g) => g.calls));
    }
    if (atBottom || this.toBottom) log.scrollTop = log.scrollHeight;
    if (this.isOpen) this.toBottom = false;
    // unread: agent rows on main + threads, counted while the panel is closed
    const latest = shown.filter((r) => r.role !== "user").length + st.ghosts.length + (st.gate && !st.gate.answered ? 1 : 0);
    if (this.isOpen) {
      this.seen = latest;
      remember("seen", String(latest));
    }
    const unread = Math.max(0, latest - this.seen);
    this.badge.hidden = unread === 0;
    this.badge.textContent = unread > 9 ? "9+" : String(unread);
  }

  /** Draw the open proposal as a card; a refresh keeps what the user typed into it. */
  private syncProposal(st: ChatState): void {
    const p = st.proposal;
    if (!p) {
      if (this.proposalId !== null) this.proposalView.show(null);
      this.proposalId = null;
      this.acceptWaiting = false;
    } else if (p.id !== this.proposalId) {
      this.proposalId = p.id;
      this.acceptWaiting = false;
      this.proposalView.show(proposalCard(p));
    }
    if (this.acceptWaiting && !turnRunning(st)) void this.createProposed();
  }

  private acceptProposal(): void {
    if (this.state && turnRunning(this.state)) {
      this.acceptWaiting = true;
      this.proposalView.setBusy(true);
      this.proposalView.setWaiting("Accepted — waiting for the current turn to end, then the project is created.");
    } else void this.createProposed();
  }

  private async createProposed(): Promise<void> {
    const card = this.proposalView.current;
    const id = this.proposalId;
    if (!card || !id) return;
    this.acceptWaiting = false;
    this.proposalView.setWaiting("");
    this.proposalView.setBusy(true);
    try {
      await createAndOpen(card, { id, channel: this.channel });
    } catch (err) {
      this.proposalView.update(createFailed(card, err instanceof Error ? err.message : String(err)));
      this.proposalView.setBusy(false);
    }
  }

  private async declineProposal(): Promise<void> {
    const id = this.proposalId;
    if (!id) return;
    this.acceptWaiting = false;
    try {
      await chatDeclineProject(this.channel, id);
      this.proposalView.show(null);
    } catch (err) {
      this.host.toast(`decline project: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** The empty thread: cards that follow the open file, mode and last check, and the other threads. */
  private emptyView(st: ChatState): string {
    const file = this.host.context()?.file || "";
    this.offered = suggestions({ file, mode: this.hermes ? "hermes" : this.mode, findings: this.host.findings?.() ?? null });
    return emptyThread({ file, mode: this.hermes ? "hermes" : this.mode, cards: this.offered, threads: recentThreads(st.channels, this.channel) });
  }

  /** Model and effort selects show the open thread's effective values (last known server state). */
  private renderThreadSelects(): void {
    const t = this.state?.thread;
    const hermes = this.hermes;
    const fill = (sel: HTMLSelectElement, options: ThreadOption[]) => {
      sel.replaceChildren(...options.map((o) => new Option(o.label, o.value, false, o.selected)));
      sel.value = options.find((o) => o.selected)?.value ?? "";
    };
    const model = this.$<HTMLSelectElement>(".ch-model");
    const effort = this.$<HTMLSelectElement>(".ch-effort");
    model.hidden = effort.hidden = !t || hermes;
    if (!t) return;
    fill(model, threadOptions(t.model, t.model_source, t.models, t.model_default));
    const e = effortSelect(t);
    fill(effort, e.options);
    effort.disabled = e.disabled;
    effort.title = e.title;
  }

  private async setThread(field: "model" | "effort", value: string): Promise<void> {
    try {
      const r = await chatThread({ channel: this.channel, [field]: value } as { channel: string; model: string });
      if (this.state) this.state.thread = r.thread;
    } catch (err) {
      this.host.toast(`${field}: ${err instanceof Error ? err.message : err}`, true);
    }
    this.renderThreadSelects(); // success: the new value; failure: back to the last known state
  }

  /** The plan is the agent's: the user only folds it open or shut. */
  private planAction(action: string): void {
    if (action === "run") {
      void this.buildFromPlan();
      return;
    }
    if (action !== "toggle" || !this.state) return;
    this.planOpen = !this.planOpen;
    remember("plan-open", this.planOpen ? "1" : "0");
    this.render(); // the card is part of the transcript
  }

  /** Start a board run from the plan card: no text, the server builds the prompt from the plan. */
  private async buildFromPlan(): Promise<void> {
    if (this.planStarting || !this.state) return;
    this.planStarting = true;
    this.hideRefusal();
    this.render();
    try {
      await chatSend({ text: "", channel: this.channel, mode: "run", from_plan: true, scope: [], items: [], apply_mode: "review" });
      this.planStarting = false;
      await this.refresh();
    } catch (err) {
      this.planStarting = false;
      const why = err instanceof ApiError || err instanceof Error ? err.message : String(err);
      this.showRefusal(`Not sent: ${why}`);
      this.host.toast(`not sent: ${why}`, true);
      if (this.state) this.render();
    }
  }

  private row(r: ChatRow, dispatch?: string): string {
    const who = r.role === "user" ? "you" : r.role === "agent" ? (this.hermes ? "Hermes" : "agent") : r.role;
    const scope = (r.scope || []).map((f) => `<button class="chip mono" data-file="${esc(f)}" title="Open">${esc(f)}</button>`).join("");
    const state = r.role === "user" && dispatch
      ? `<span class="ch-state ${dispatch === "dispatched" ? "ok" : ""}" title="inbox status">${dispatch === "dispatched" ? "✓ with Hermes" : "queued"}</span>`
      : r.id.startsWith("pending") ? '<span class="ch-state">sending…</span>' : "";
    const body = rowBody(r);
    const mine = r.role === "user" && !this.hermes && !r.id.startsWith("pending");
    const rewind = mine && r.status !== "superseded"
      ? `<button type="button" class="ch-rewind" data-rewind="${esc(r.id)}" title="Undo the AI changes made since this message and edit it">Rewind</button>`
      : "";
    return `<div class="ch-msg ${r.role === "user" ? "me" : "them"}${r.status === "superseded" ? " rewound" : ""}">
      <div class="ch-meta"><b>${esc(who)}</b><span class="sub">${esc(r.ts || "")}</span>${r.role === "agent" ? metaModel(r.model) : ""}${state}${mine ? versionControl(r) : ""}${rewind}</div>
      <div class="ch-body">${skillChipHtml(r)}${body}</div>${attachmentChips(r.attachments, this.channel)}${mentionChips(r.mentions)}${usageFooter(r.usage)}${scope ? `<div class="ch-scope-row">${scope}</div>` : ""}</div>`;
  }

  /** Open or fold a card or step block; the choice is remembered across renders. */
  /** The draft of one parts.generate call into the part generator. */
  private openPartGen(callId: string): void {
    const open = partGenOpening(toolGroups(this.state?.rows ?? []).flatMap((g) => g.calls), callId);
    if (open) this.host.openPartGen?.(open.draft, open.origin);
  }

  private toggleTool(head: HTMLElement): void {
    const open = head.getAttribute("aria-expanded") !== "true";
    this.toolOpen.set(head.dataset.toolToggle!, open);
    head.setAttribute("aria-expanded", String(open));
    head.parentElement?.classList.toggle("open", open);
    const panel = head.parentElement?.querySelector<HTMLElement>(":scope > [data-tool-panel]");
    if (!panel) return;
    // height animation: unfold plays at once, fold plays, then hides (timer, so reduced motion needs no animationend)
    clearTimeout(this.foldTimers.get(panel));
    panel.classList.remove("ch-unfold", "ch-fold");
    clearFoldDelay(panel);
    if (open) {
      panel.hidden = false;
      panel.classList.add("ch-unfold");
    } else {
      panel.classList.add("ch-fold");
      this.foldTimers.set(panel, window.setTimeout(() => {
        panel.hidden = true;
        panel.classList.remove("ch-fold");
      }, FOLD_MS));
    }
  }

  /** The open channel's turn runs (taken from the state of that channel only). */
  private running(): boolean {
    return composerMode(this.state, this.channel) === "stop";
  }

  /** Stop replaces Send while a turn runs; Send now needs text to steer with; chips follow the queue. */
  private controls(): void {
    const running = this.running();
    this.$(".ch-submit").textContent = running ? "Stop" : "Send";
    this.$(".ch-steer").hidden = !(running && this.pieces().some((p) => typeof p !== "string" || p.trim()));
    const queue = this.$(".ch-queue");
    const chips = queueChips(this.state, this.channel);
    queue.hidden = !chips;
    if (queue.innerHTML !== chips) queue.innerHTML = chips;
  }

  private async stop(): Promise<void> {
    try {
      await chatStop(this.channel);
    } catch (err) {
      this.host.toast(`stop: ${err instanceof Error ? err.message : err}`, true);
    }
    await this.refresh();
  }

  private async dequeue(id: string): Promise<void> {
    const st = this.state;
    if (st?.queue) {
      st.queue = st.queue.filter((q) => q.id !== id); // gone at once; a failure re-fetches the truth
      this.controls();
    }
    try {
      await chatDequeue(this.channel, id);
    } catch (err) {
      this.host.toast(`cancel failed: ${err instanceof Error ? err.message : err}`, true);
    }
    await this.refresh();
  }

  private async send(steer = false): Promise<void> {
    this.dictation?.reset(); // what is shown is sent; a late result must not refill the cleared composer
    const pieces = this.pieces();
    const { text, skill } = composeSend(this.chipNode()?.dataset.skill, pieces.map((p) => (typeof p === "string" ? p : `@${p.name}`)).join(""));
    if (!text) return;
    if (!skill && isCompact(text)) { // typed out and sent: the command, never a message to the agent
      this.setPieces([]);
      void this.compact();
      return;
    }
    this.hideRefusal();
    const ctx = this.$<HTMLInputElement>(".ch-scope").checked ? this.host.context() : null;
    const view = this.host.view();
    // picked mentions that still exist in the open document travel as names + ids
    const picked = !this.hermes ? resolveMentions(pieces.filter((p): p is ChatMention => typeof p !== "string"), ctx?.items || [], this.host.mentionIds) : null;
    const mentions = picked?.mentions.length ? picked.mentions : undefined;
    const items = mentions ? picked!.items : ctx?.items || [];
    const files = this.files;
    const resendOf = !this.hermes ? this.resendOf : null;
    const temp: ChatRow = { id: `pending-${Date.now()}`, ts: "", role: "user", text, scope: ctx ? [ctx.file] : [], ...(mentions && { mentions }), ...(files.length && { attachments: files }) };
    this.pending.push(temp);
    this.setPieces([]);
    this.files = [];
    this.renderFiles();
    this.setResend(null);
    this.toBottom = true; // follow your own message and the answer to it
    if (this.state) this.render();
    try {
      const out = await chatSend(sendBody(
        this.hermes ? "hermes" : this.mode,
        { text, channel: this.channel, scope: ctx ? [ctx.file] : [], items, ...(view && { view }), ...(mentions && { mentions }), ...(skill && { skill }), ...(files.length && { attachments: files.map((f) => f.name) }), ...(resendOf && { resend_of: resendOf }), ...(steer && { steer: true }) },
        applyMode(this.$<HTMLSelectElement>(".ch-apply").value),
      ));
      temp.id = out.id;
      if (this.mode === "run") this.setMode("agent", false); // the run is started: back to Edit
      await this.refresh();
    } catch (err) {
      this.pending = this.pending.filter((p) => p !== temp);
      this.setPieces(pieces, skill);
      this.files = files;
      this.renderFiles();
      this.setResend(resendOf);
      const why = err instanceof ApiError || err instanceof Error ? err.message : String(err);
      this.showRefusal(`Not sent: ${why}`);
      this.host.toast(`not sent: ${why}`, true);
      if (this.state) this.render();
      if (steer) await this.refresh();
    }
  }

  private gateId = "";
  private gateUi: GateUi | null = null;

  /** Draw the gate card (open question or the collapsed "You chose" line), keeping selection and typed text across polls. */
  private renderGate(g: ChatGate | null): void {
    const el = this.$(".ch-gate");
    el.hidden = !g;
    if (!g) {
      this.gateId = "";
      this.gateUi = null;
      return;
    }
    if (this.gateId !== g.id || !this.gateUi) {
      this.gateId = g.id;
      this.gateUi = gateInitial(g);
    }
    const ui = this.gateUi;
    const own = el.querySelector<HTMLInputElement>(".ch-gate-own");
    if (own) ui.own = own.value;
    const note = el.querySelector<HTMLInputElement>(".ch-gate-note");
    if (note) ui.note = note.value;
    const active = document.activeElement as HTMLElement | null;
    const field = active && el.contains(active) && active.matches("input") ? active : null;
    const cls = field?.className;
    const caret = (field as HTMLInputElement | null)?.selectionStart ?? null;
    const html = gateCard(g, ui);
    if (el.innerHTML === html) return;
    const hadFocus = !!active && el.contains(active);
    el.innerHTML = html;
    if (cls) {
      const again = el.querySelector<HTMLInputElement>("." + cls.split(" ")[0]);
      again?.focus();
      if (again && caret !== null) again.setSelectionRange(caret, caret);
    } else if (hadFocus) el.focus();
    if (ui.sel === OWN && !cls && !g.answered) el.querySelector<HTMLInputElement>(".ch-gate-own")?.focus();
  }

  private gateSelect(key: string): void {
    const g = this.state?.gate;
    if (!g || g.answered || !this.gateUi) return;
    this.gateUi.sel = key;
    this.renderGate(g);
  }

  private gateKey(e: KeyboardEvent): void {
    const g = this.state?.gate;
    const ui = this.gateUi;
    if (!g || g.answered || !ui) return;
    const inField = (e.target as HTMLElement).matches("input");
    if (e.key === "Enter") {
      if ((e.target as HTMLElement).closest("button")) return; // the button's own click handles it
      e.preventDefault();
      void this.gateConfirm();
      return;
    }
    if (inField) return;
    const keys = [...gateTiles(g).map((t) => t.key), ...(g.kind === "agent_question" ? [OWN] : [])];
    const i = ui.sel === null ? -1 : keys.indexOf(ui.sel);
    if (e.key === "ArrowDown" || e.key === "ArrowRight") this.gateSelect(keys[Math.min(keys.length - 1, i + 1)]!);
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") this.gateSelect(keys[Math.max(0, i - 1)]!);
    else if (/^[1-4]$/.test(e.key) && gateTiles(g)[Number(e.key) - 1]) this.gateSelect(gateTiles(g)[Number(e.key) - 1]!.key);
    else return;
    e.preventDefault();
  }

  private async gateConfirm(): Promise<void> {
    const g = this.state?.gate;
    const ui = this.gateUi;
    if (!g || g.answered || !ui || ui.sel === null) return;
    const el = this.$(".ch-gate");
    const own = el.querySelector<HTMLInputElement>(".ch-gate-own");
    if (own) ui.own = own.value;
    const note = el.querySelector<HTMLInputElement>(".ch-gate-note");
    if (note) ui.note = note.value;
    if (ui.sel === OWN) {
      if (!ui.own.trim()) return;
      await this.answer("", ui.own.trim());
    } else await this.answer(ui.sel, isBoardRun(g) ? ui.note.trim() : "");
  }

  private async answer(choice: string, note: string): Promise<void> {
    const gate = this.state?.gate;
    if (!gate) return;
    try {
      await chatAnswer(gate.id, choice, note);
      this.host.toast(`answered: ${choice || "own answer"}`);
      await this.refresh();
    } catch (err) {
      this.host.toast(`answer failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private showGhosts(): void {
    this.$(".ch-ghosts").innerHTML = ghostBatchBar(this.ghosts, this.batchAsk) + this.ghosts.map((g) => ghostCard(g)).join("");
  }

  /** The batch buttons: Apply all / Dismiss all may open a prompt first, the prompt's buttons run it. */
  private async batch(what: string): Promise<void> {
    const ask = (a: BatchAsk) => {
      this.batchAsk = a;
      this.showGhosts();
    };
    if (what === "cancel") return ask(null);
    if (what === "dismiss-all") return ask("dismiss-all");
    if (what === "apply-all") {
      if (this.ghosts.some((g) => g.class === "destructive" && g.status !== "stale")) return ask("apply-all");
      return this.runBatch("apply-all", false);
    }
    ask(null);
    if (what === "apply-yes") await this.runBatch("apply-all", false);
    else if (what === "apply-small") await this.runBatch("apply-all", true);
    else if (what === "dismiss-yes") await this.runBatch("dismiss-all", false);
  }

  private async runBatch(action: "apply-all" | "dismiss-all", onlySmall: boolean): Promise<void> {
    try {
      const ids = this.ghosts.map((g) => g.id); // only what was staged when the user clicked
      const out = await chatGhostBatch(action, { ids, only_small: onlySmall });
      const done = out.applied?.length ?? 0;
      if (done) this.host.edited();
      const note = action === "apply-all" ? batchToast(out) : "";
      if (note) this.host.toast(note, !!out.failed);
      await this.refresh();
    } catch (err) {
      this.host.toast(`${action === "apply-all" ? "apply all" : "dismiss all"} failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private async ghost(id: string, action: "apply" | "dismiss" | "rerun"): Promise<void> {
    try {
      const out = await chatGhost(id, action);
      if (action === "apply" && out.status === "stale") this.host.toast(`This edit no longer fits the file${out.reason ? ` (${out.reason})` : ""}: re-run it or dismiss it`, true);
      else if (action === "apply" && out.status === "error") this.host.toast(`Not applied: ${out.reason || "the edit was refused"}. It stays staged: apply it again or dismiss it`, true);
      else if (action === "apply") this.host.edited();
      await this.refresh();
    } catch (err) {
      // already applied or dismissed (another window, the agent, a click before the list caught up)
      if (err instanceof Error && err.message === "unknown ghost") return void this.refresh();
      this.host.toast(`${action} failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }
}

/** What an Apply all left behind, as one line; "" when everything landed. */
export function batchToast(out: ChatGhostBatch): string {
  const n = (k: number) => `${k} edit${k === 1 ? "" : "s"}`;
  const held = out.held?.length ?? 0;
  const bad = out.left.length - held + (out.failed ? 1 : 0);
  if (!bad && !held) return "";
  let line = `Applied ${n(out.applied?.length ?? 0)}`;
  if (bad) line += `, ${n(bad)} did not fit${out.failed?.reason ? `: ${out.failed.reason}` : ""}`;
  if (held) line += `. ${n(held)} from the same request wait${held === 1 ? "s" : ""}: re-run or dismiss what did not fit, or Apply all again to apply the rest without it`;
  return line;
}

/** One entry of a plan list as text: a string, or an object's name-like field. */
export type StepState = "waiting" | "doing" | "done";
export interface PlanStepView { text: string; status: StepState }

/** The steps the user follows: the agent's steps, or the older "next" list as waiting steps. */
export function planSteps(plan: DesignPlan): PlanStepView[] {
  const raw = Array.isArray(plan.steps) ? (plan.steps as unknown[]) : [];
  const steps = raw.flatMap((s): PlanStepView[] => {
    const o = (s && typeof s === "object" ? s : {}) as Record<string, unknown>;
    if (typeof o.text !== "string" || !o.text.trim()) return [];
    return [{ text: o.text, status: o.status === "done" || o.status === "doing" ? o.status : "waiting" }];
  });
  return steps.length ? steps : plan.next.map((text) => ({ text: String(text), status: "waiting" as const }));
}

/** The collapsed card's one line. */
export function planSummary(plan: DesignPlan): string {
  const steps = planSteps(plan);
  if (!steps.length) return "no steps";
  const done = steps.filter((s) => s.status === "done").length;
  const doing = steps.find((s) => s.status === "doing");
  return `${done} of ${steps.length} step${steps.length === 1 ? "" : "s"} done${doing ? `, now: ${doing.text}` : ""}`;
}

const STEP_LABEL: Record<StepState, string> = { done: "done", doing: "in progress", waiting: "waiting" };

export interface PlanRunOffer { canRun?: boolean; mtime?: number; busy?: boolean; now?: number }

/** "Plan from 12 minutes ago": the tooltip of the build button, from the plan's mtime (epoch seconds). */
export function planAgeTitle(mtime: number | undefined, busy = false, now = Date.now()): string {
  if (busy) return "Starting the board run…";
  if (typeof mtime !== "number" || !Number.isFinite(mtime)) return "Start a board run from this plan";
  const sec = Math.max(0, Math.round(now / 1000 - mtime));
  if (sec < 60) return "Plan from just now";
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  const [n, unit]: [number, Intl.RelativeTimeFormatUnit] = sec < 3600 ? [Math.floor(sec / 60), "minute"] : sec < 86400 ? [Math.floor(sec / 3600), "hour"] : [Math.floor(sec / 86400), "day"];
  return `Plan from ${rtf.format(-n, unit)}`;
}

const PLAY_ICON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="6 3 20 12 6 21 6 3"/></svg>';

/**
 * The pinned plan card. The agent writes the plan; the user reads its steps, each with its
 * state. Blocks, parts, decisions and notes are the agent's own record and are not shown.
 * Empty when the plan has no steps. `run.canRun` (no open run) adds the build button.
 */
export function planCard(plan: DesignPlan, open: boolean, error?: string, run?: PlanRunOffer): string {
  const steps = planSteps(plan);
  if (!steps.length && !error) return "";
  const body = open && steps.length
    ? `<div class="ch-plan-body"><ol class="ch-plan-steps">${steps.map((s) => `<li class="ch-step ${s.status}"><span class="ch-step-mark" aria-hidden="true"></span><span class="ch-step-text">${esc(s.text)}</span><span class="sr-only"> (${STEP_LABEL[s.status]})</span></li>`).join("")}</ol></div>`
    : "";
  const build = steps.length && run?.canRun
    ? `<button type="button" class="btn sm ch-plan-run${run.busy ? " busy" : ""}" data-plan="run"${run.busy ? ' aria-disabled="true"' : ""} title="${esc(planAgeTitle(run.mtime, run.busy, run.now))}">${PLAY_ICON}Build as a board run</button>`
    : "";
  return `<div class="ch-plan-head">
      <button class="ch-plan-toggle" data-plan="toggle" aria-expanded="${open}">${open ? "▾" : "▸"} Plan <span class="sub">${esc(planSummary(plan))}</span></button>${build}
    </div>${error ? `<div class="err ch-plan-warn">${esc(error)}</div>` : ""}${body}`;
}

/** Shown under the transcript while the agent works: a signal running along a board trace. */
export const WORKING = `<svg class="ch-working-art" viewBox="0 0 64 20" aria-hidden="true">
    <path class="ch-working-trace" d="M3 14h12l6-8h14l6 8h20"></path>
    <path class="ch-working-signal" d="M3 14h12l6-8h14l6 8h20" pathLength="100"></path>
    <circle class="ch-working-pad" cx="3" cy="14" r="2.2"></circle><circle class="ch-working-pad" cx="61" cy="14" r="2.2"></circle>
  </svg><span class="ch-working-text" role="status">Agent is working<span class="ch-working-dots" aria-hidden="true"><i></i><i></i><i></i></span></span>`;

export type BatchAsk = "apply-all" | "dismiss-all" | null;

/** Apply all / Dismiss all above the cards (two or more staged edits), or the prompt one of them opened. */
export function ghostBatchBar(ghosts: ChatGhost[], ask: BatchAsk = null): string {
  const n = ghosts.length;
  if (n < 2) return "";
  const bad = ghosts.filter((g) => g.class === "destructive" && g.status !== "stale").length;
  if (ask === "apply-all" && bad)
    return `<div class="ch-batch"><div>${bad} destructive edit${bad === 1 ? " is" : "s are"} included. Apply ${bad === 1 ? "it" : "them"} too?</div>
    <div class="ch-choices"><button class="btn primary" data-batch="apply-yes">Apply all ${n}</button>
    <button class="btn" data-batch="apply-small">Only the non-destructive</button>
    <button class="btn" data-batch="cancel">Cancel</button></div></div>`;
  if (ask === "dismiss-all")
    return `<div class="ch-batch"><div>Dismiss all ${n} staged edits?</div>
    <div class="ch-choices"><button class="btn primary" data-batch="dismiss-yes">Dismiss all</button>
    <button class="btn" data-batch="cancel">Cancel</button></div></div>`;
  return `<div class="ch-batch"><div class="ch-choices"><button class="btn primary" data-batch="apply-all">Apply all (${n})</button>
    <button class="btn" data-batch="dismiss-all">Dismiss all (${n})</button></div></div>`;
}

export function ghostCard(g: ChatGhost): string {
  const n = (k: "added" | "changed" | "removed") => (g.ghost?.[k] || []).length;
  const oos = g.out_of_scope
    ? `\n    <div class="ch-oos"><b>out of scope</b> — ${esc(g.scope_reason || "not named in this request")}</div>`
    : "";
  const stale = g.status === "stale";
  const note = stale
    ? `\n    <div class="ch-stale"><b>stale</b> — ${esc(g.stale_reason || "the file changed since this edit was proposed")}</div>`
    : "";
  const failed = g.error_reason ? `\n    <div class="ch-stale"><b>failed</b> — ${esc(g.error_reason)}</div>` : "";
  const first = stale
    ? `<button class="btn primary" data-ghost="${esc(g.id)}" data-action="rerun" title="Ask the agent for this edit again, on the current file">Re-run</button>`
    : `<button class="btn primary" data-ghost="${esc(g.id)}" data-action="apply">Apply</button>`;
  return `<div class="ch-ghost ${g.class === "destructive" ? "bad" : ""}${g.out_of_scope ? " oos" : ""}${stale ? " stale" : ""}">
    <div><b>${esc(g.op)}</b> <span class="sub mono">${esc(g.file)}</span></div>${oos}${note}${failed}
    <div class="sub">${esc(g.class)} — ${esc(g.reason)}, +${n("added")} ~${n("changed")} −${n("removed")}</div>
    <div class="ch-choices">${first}
    <button class="btn" data-ghost="${esc(g.id)}" data-action="dismiss">Dismiss</button></div></div>`;
}

// ---- attachments ---------------------------------------------------------- //

export const ATTACH_MAX = 10 * 1024 * 1024;
const fileKind = (f: { name: string; type?: string }) =>
  /\.pdf$/i.test(f.name) || f.type === "application/pdf" ? "pdf" : "image";

/** Why a picked file cannot be attached (null: it can). */
export function attachProblem(file: { name: string; size: number }): string | null {
  if (!/\.(png|jpe?g|pdf)$/i.test(file.name)) return "only png, jpg and pdf files can be attached";
  if (file.size > ATTACH_MAX) return "larger than 10 MB";
  if (!file.size) return "the file is empty";
  return null;
}

/** Chips under a sent message: one per attachment; an image opens in a new tab. */
export function attachmentChips(list: ChatAttachment[] | undefined, channel: string): string {
  if (!list?.length) return "";
  return `<div class="ch-files">${list
    .map((f) => fileKind(f) === "image"
      ? `<a class="chip ch-file-chip" href="${esc(attachmentUrl(channel, f.name))}" target="_blank" rel="noreferrer" title="Open the image">image: ${esc(f.name)}</a>`
      : `<span class="chip ch-file-chip" title="The agent reads it page by page">pdf: ${esc(f.name)}</span>`)
    .join("")}</div>`;
}

function base64Of(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(new Error("cannot read the file"));
    reader.readAsDataURL(file);
  });
}

// ---- rewind, versions, parallel threads ------------------------------------ //

/** The active conversation: rewound turns are hidden, except the newest version
 *  of a message that has no active version (so it can be brought back). */
export function visibleRows(rows: ChatRow[]): ChatRow[] {
  const hasActive = new Set(rows.filter((r) => r.role === "user" && r.group && r.active).map((r) => r.group));
  return queuedFree(rows).filter((r) => r.status !== "superseded"
    || (r.role === "user" && !!r.group && !hasActive.has(r.group) && r.version === r.versions));
}

/** `‹ 2 / 3 ›` under a message with several versions ("" for a single one). */
export function versionControl(r: ChatRow): string {
  const n = r.versions || 1;
  const v = r.version || 1;
  if (n < 2 && r.status !== "superseded") return "";
  const btn = (to: number, label: string, name: string) =>
    `<button type="button" class="ch-ver-btn" data-message="${esc(r.id)}" data-version="${to}"${to < 1 || to > n ? " disabled" : ""} aria-label="${name} version">${label}</button>`;
  const restore = r.status === "superseded"
    ? `<button type="button" class="ch-ver-btn" data-message="${esc(r.id)}" data-version="${v}" title="Apply this version's changes again">restore</button>`
    : "";
  return `<span class="ch-ver mono">${n > 1 ? `${btn(v - 1, "‹", "Previous")}<span>${v} / ${n}</span>${btn(v + 1, "›", "Next")}` : ""}${r.status === "superseded" ? "<span>rewound</span>" : ""}${restore}</span>`;
}

export interface ThreadOption { value: string; label: string; selected: boolean }

/** Options of the model / effort select: "default" (with the global value while the thread has none), the known choices, and an unknown thread value as its own entry. */
export function threadOptions(value: string | null, source: "thread" | "default", choices: string[], globalDefault = ""): ThreadOption[] {
  const own = source === "thread" && !!value;
  const values = own && !choices.includes(value!) ? [...choices, value!] : choices;
  return [
    { value: "", label: (() => { const g = source === "default" ? value : globalDefault; return g ? `default (${g})` : "default"; })(), selected: !own },
    ...values.map((v) => ({ value: v, label: v, selected: own && v === value })),
  ];
}

/** The effort select: off, with the reason, when the agent / provider has no effort levels. */
export function effortSelect(t: Pick<ChatThreadSettings, "effort" | "effort_source" | "efforts" | "effort_default">): { options: ThreadOption[]; disabled: boolean; title: string } {
  const disabled = t.efforts.length === 0;
  return {
    options: threadOptions(t.effort, t.effort_source, t.efforts, t.effort_default),
    disabled,
    title: disabled ? "The selected agent / provider has no effort levels" : "Effort of this thread",
  };
}

/** The model of an agent row, for its meta line (empty without one). */
export function metaModel(model?: string): string {
  return model ? `<span class="sub ch-model-tag mono" title="Model that answered">${esc(model)}</span>` : "";
}

/** Compact last-activity text: "just now", "5 min ago", "3 h ago", "2 d ago"; "" when unknown. `ts` is the server's local ISO text or epoch seconds. */
export function relativeTime(ts: string | number | null | undefined, now = Date.now() / 1000): string {
  if (ts == null || ts === "") return "";
  let at = typeof ts === "number" ? ts : /^\d+(\.\d+)?$/.test(ts) ? Number(ts) : Date.parse(ts) / 1000;
  const clock = typeof ts === "string" ? /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(ts) : null; // the server's row stamp is a bare local clock time
  if (clock) {
    const d = new Date(now * 1000);
    d.setHours(Number(clock[1]), Number(clock[2]), Number(clock[3] ?? 0), 0);
    at = d.getTime() / 1000;
    if (at > now) at -= 86400; // a time still to come today was yesterday's
  }
  if (!Number.isFinite(at)) return "";
  const s = Math.max(0, now - at);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** Readable name of a thread: the server's name, else a neutral one. Never the thread id. */
function channelName(c: Pick<ChatChannel, "id" | "name">): string {
  return c.name || (c.id === "main" ? "Main chat" : "New chat");
}

/** Name of the open thread; a thread not yet saved (not in the list) is "New chat". */
export function threadName(channels: ChatChannel[], channel: string): string {
  return channelName(channels.find((x) => x.id === channel) ?? { id: channel });
}

/** What the popover offers for a thread: the server rejects archiving or deleting the main thread. */
export function threadActions(id: string): { rename: boolean; archive: boolean; delete: boolean } {
  return { rename: true, archive: id !== "main", delete: id !== "main" };
}

export interface ThreadEntry {
  id: string; name: string; when: string; messages: number; tokens: number;
  state: "running" | "queued" | null; current: boolean;
}

/** Popover entries: non-archived threads whose name contains the query (case-insensitive), each with its running / queued mark. */
export function threadEntries(channels: ChatChannel[], channel: string, turns: Record<string, string> | undefined, query: string, now = Date.now() / 1000): ThreadEntry[] {
  const q = query.trim().toLowerCase();
  return channels
    .filter((c) => !c.archived && channelName(c).toLowerCase().includes(q))
    .map((c) => {
      const st = turns?.[c.id];
      return {
        id: c.id, name: channelName(c), when: relativeTime(c.last_activity ?? c.updated, now),
        messages: c.messages ?? c.count, tokens: c.tokens ?? 0,
        state: st === "running" || st === "queued" ? st : null, current: c.id === channel,
      };
    });
}

/** What the panel says while this thread's turn waits for a free slot. */
/** A thread longer than this many messages gets the "start a new chat" hint. */
export const LONG_THREAD_MESSAGES = 100;
export const LONG_THREAD_HINT = "This chat is long: a new chat is faster and cheaper. Type /compact to continue in a new chat with a summary.";
export const COMPACT_WORKING = "Compacting: writing a summary of this chat";

/** Whether a thread is long enough for the hint: more than 100 messages, or more tokens than the
    Settings threshold (unset/"off"/non-positive: only the message rule applies). */
export function longThread(thread: { messages?: number; count?: number; tokens?: number } | null | undefined, threshold: number | "off" | null | undefined): boolean {
  if (!thread) return false;
  if ((thread.messages ?? thread.count ?? 0) > LONG_THREAD_MESSAGES) return true;
  return typeof threshold === "number" && threshold > 0 && (thread.tokens ?? 0) > threshold;
}

export function longThreadHint(): string {
  return `<span class="ch-long-text">${LONG_THREAD_HINT}</span>`;
}

/** The line above the composer for `/compact`: working, the failure, or the long-chat hint. */
export function compactLine(working: boolean, error: string, isLong: boolean): string {
  if (working) return `<span class="ch-long-text" role="status">${COMPACT_WORKING}</span>`;
  return (error ? `<div class="err" role="alert">Not compacted: ${esc(error)}</div>` : "") + (isLong ? longThreadHint() : "");
}

/** Fetch the summary of a thread; only when it succeeds is a new thread opened with it. Reads the old thread, never writes it. */
/** Thread state plus the long-thread token threshold, fetched together so the
    hint rule has its threshold on every render. Settings unavailable: keep `prev`. */
export async function loadPanel(channel: string, prev: number | "off" | null): Promise<{ state: Awaited<ReturnType<typeof chatState>>; longTokens: number | "off" | null }> {
  const [state, longTokens] = await Promise.all([
    chatState(channel),
    getSettings().then((st) => st.long_thread_tokens ?? null, () => prev),
  ]);
  return { state, longTokens };
}

export async function summaryChat(channel: string, open: (summary: string) => void, summarize: (channel: string) => Promise<{ summary: string }> = chatSummarize): Promise<string | null> {
  try {
    const out = await summarize(channel);
    open(out.summary);
    return null;
  } catch (err) {
    return err instanceof Error ? err.message : String(err);
  }
}

export function turnNotice(turns: Record<string, string> | undefined, channel: string): string {
  return turns?.[channel] === "queued"
    ? "Queued: three agent turns are already running in this project. This one starts when a slot frees."
    : "";
}

/** The user's decision when other edits were made after the message to rewind. */
export function conflictCard(c: NonNullable<ChatRewind["conflict"]>): string {
  const edits = c.edits.slice(0, 6).map((e) => `<li class="mono">${esc(e.op)}: ${esc(e.file)}</li>`).join("");
  return `<div><b>Other edits were made since then</b></div>
    <div class="sub">${esc(c.message)}</div><ul class="ch-edits">${edits}${c.edits.length > 6 ? `<li class="sub">and ${c.edits.length - 6} more</li>` : ""}</ul>
    <div class="ch-choices">${c.choices.map((x) => `<button class="btn" data-conflict="${esc(x.id)}">${esc(x.label)}</button>`).join("")}
    <button class="btn" data-conflict="cancel">Cancel</button></div>`;
}

/** Apple platforms use ⌘, everything else Ctrl. */
export const isMacPlatform = (): boolean => /Mac|iPhone|iPad/.test(navigator.platform);

/** Label (title and aria-label) of the New chat button, with the shortcut. */
export function newChatLabel(mac: boolean): string {
  return `New chat (${mac ? "⌘⇧O" : "Ctrl+Shift+O"})`;
}

/** Whether a key press is the New chat shortcut (⌘⇧O on macOS, Ctrl+Shift+O elsewhere). */
export function isNewChatKey(e: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey">, mac: boolean): boolean {
  return e.key.toLowerCase() === "o" && e.shiftKey && !e.altKey && (mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey);
}

function newThreadId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
}


// ---- the empty thread: what the agent can do here, one click away ----------- //

export interface Suggestion {
  icon: "check" | "review" | "explain" | "flow";
  title: string;
  sub: string;
  /** The request. */
  prompt?: string;
  /** Sent at once (true) or put into the composer for the user to finish. */
  send?: boolean;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The cards an empty thread offers: they follow the open file and the last check. */
export function suggestions(ctx: { file: string; mode: SendMode; findings: { errors: number; warnings: number } | null }): Suggestion[] {
  const kind = ctx.file.endsWith(".kicad_sch") ? "sch" : ctx.file.endsWith(".kicad_pcb") ? "pcb" : "";
  if (!kind) {
    return [
      { icon: "explain", title: "Explain this project", sub: "its files and what is in them", prompt: "Explain this project: which files it has and what is in them.", send: true },
    ];
  }
  if (ctx.mode === "run") return []; // the prompt describes the board
  const edits = ctx.mode !== "ask" && ctx.mode !== "plan"; // Ask and Plan never change the design
  const check = kind === "sch" ? "ERC" : "DRC";
  const what = kind === "sch" ? "schematic" : "board";
  const n = ctx.findings ? ctx.findings.errors + ctx.findings.warnings : 0;
  const counts = ctx.findings ? `${plural(ctx.findings.errors, "error")}, ${plural(ctx.findings.warnings, "warning")} in the Checks panel` : "";
  const first: Suggestion = n
    ? edits
      ? { icon: "check", title: `Fix the ${plural(n, "finding")}`, sub: counts, prompt: `Run ${check} on ${ctx.file} and fix the findings. Tell me what you changed and what is left.`, send: true }
      : { icon: "check", title: `Explain the ${plural(n, "finding")}`, sub: counts, prompt: `Run ${check} on ${ctx.file} and explain each finding: what it means and how I would fix it.`, send: true }
    : edits
      ? { icon: "check", title: `Check this ${what}`, sub: `run ${check} and fix what it finds`, prompt: `Run ${check} on ${ctx.file}, fix the findings you can and list what is left.`, send: true }
      : { icon: "check", title: `Check this ${what}`, sub: `run ${check} and explain the findings`, prompt: `Run ${check} on ${ctx.file} and explain each finding: what it means and how I would fix it.`, send: true };
  const review: Suggestion = kind === "sch"
    ? { icon: "review", title: "Review the schematic", sub: "decoupling, pull-ups, odd values, open pins", prompt: `Review ${ctx.file} part by part: missing decoupling, missing pull-ups, odd values, unconnected pins. List the findings first and change nothing yet.`, send: true }
    : { icon: "review", title: "Review the placement", sub: "connectors at the edge, decoupling at the pins", prompt: `Review the placement in ${ctx.file}: connectors at the edge, decoupling close to the pins, short critical nets. List the findings first and change nothing yet.`, send: true };
  const explain: Suggestion = kind === "sch"
    ? { icon: "explain", title: "Explain this circuit", sub: "what each block does, step by step", prompt: `Explain the circuit in ${ctx.file} step by step: what each block does and how the parts work together.`, send: true }
    : { icon: "explain", title: "Explain this board", sub: "layers, net classes, what is routed", prompt: `Explain the board in ${ctx.file}: layers, net classes, what is routed and what is still open.`, send: true };
  return [first, review, explain];
}

/** "2026-12-04 21:15:02" -> "14:02" today, "yesterday", "Mon" within a week, else "4 Dec". */
export function whenText(ts: string | null | undefined, now = new Date()): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(ts || "");
  if (!m) return "";
  const day = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const days = Math.round((today.getTime() - day.getTime()) / 86_400_000);
  if (days === 0) return `${m[4]}:${m[5]}`;
  if (days === 1) return "yesterday";
  if (days > 1 && days < 7) return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][day.getDay()];
  return `${Number(m[3])} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(m[2]) - 1]}`;
}

/** The other threads that hold messages, newest first, at most `max`. */
export function recentThreads(channels: ChatState["channels"], current: string, max = 4): ChatState["channels"] {
  return channels
    .filter((c) => c.id !== current && c.count > 0)
    .sort((a, b) => (b.updated || "").localeCompare(a.updated || ""))
    .slice(0, max);
}

const CARD_ICON: Record<Suggestion["icon"], string> = {
  check: "M12 4.5l8.5 14.5h-17zM12 10v4.5M12 17h.01",
  review: "M9 4h6v3H9zM9 5.5H6V20h12V5.5h-3M9 12l2 2 4-4",
  explain: "M5 5.5A2.5 2.5 0 0 1 7.5 3H19v15H7.5A2.5 2.5 0 0 0 5 20.5zM5 20.5A2.5 2.5 0 0 0 7.5 21H19",
  flow: "M4 4h7v5H4zM13 15h7v5h-7zM7.5 9v6a2.5 2.5 0 0 0 2.5 2.5h3",
};
const svg = (d: string, cls = "ico") => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"></path></svg>`;

const EMPTY_HEAD: Record<SendMode, (file: string) => [string, string]> = {
  agent: (f) => ["What should we work on?", f ? `The agent reads ${f} and your selection. Every edit comes back as a preview you apply.` : "The agent reads the open file and your selection. Every edit comes back as a preview you apply."],
  ask: (f) => ["What do you want to know?", f ? `Ask reads ${f} and your selection. It checks and explains, and changes nothing.` : "Ask reads the open file and your selection. It checks and explains, and changes nothing."],
  plan: (f) => ["What should we plan?", f ? `The agent reads ${f} and your selection and writes a plan with its steps. It changes nothing; you start the plan in Edit mode.` : "The agent writes a plan with its steps and changes nothing. You start the plan in Edit mode."],
  run: () => ["What board should we build?", "The run goes through Plan, Parts, Schematic, ERC, Board, DRC and Outputs. You approve each stage before the next one starts."],
  hermes: (f) => ["What should Hermes work on?", f ? `Hermes gets ${f} and your selection, works on it in the background and answers here.` : "Hermes works on your request in the background and answers here."],
};

/** The log of a thread without messages: a heading, the cards and the other threads. */
export function emptyThread(o: { file: string; mode: SendMode; cards: Suggestion[]; threads: ChatState["channels"]; now?: Date }): string {
  const [title, sub] = EMPTY_HEAD[o.mode](o.file);
  const cards = o.cards
    .map((c, i) => `<button type="button" class="ch-card" data-suggest="${i}" title="${esc(c.send ? "Sends this request" : "Puts this into the message box")}">
        ${svg(CARD_ICON[c.icon])}<span class="ch-card-text"><b>${esc(c.title)}</b><span class="sub">${esc(c.sub)}</span></span>${svg("M5 12h14M13 6l6 6-6 6", "ico ch-card-go")}</button>`)
    .join("");
  const threads = o.threads.length
    ? `<div class="ch-recent-head">Recent threads</div>` + o.threads
        .map((c) => `<button type="button" class="ch-recent" data-thread="${esc(c.id)}" title="Open this thread">
          ${svg("M5 5h14v10H10l-4 4v-4H5z")}<span class="ch-recent-text"><b>${esc(channelName(c))}</b><span class="sub">${esc(c.last)}</span></span>
          <span class="sub ch-recent-meta">${plural(c.count, "message")}${whenText(c.updated, o.now) ? `, ${whenText(c.updated, o.now)}` : ""}</span></button>`)
        .join("")
    : "";
  return `<div class="ch-empty ch-start"><span class="ch-empty-mark">${svg("M11 4l1.9 5.1L18 11l-5.1 1.9L11 18l-1.9-5.1L4 11l5.1-1.9zM19 15v4M17 17h4")}</span>
    <h3>${esc(title)}</h3><p class="sub">${esc(sub)}</p>
    <div class="ch-cards">${cards}</div>${threads}</div>`;
}

const START_PROMPTS = [
  "Check this design for problems and tell me what to fix first.",
  "Explain what the open schematic does, block by block.",
  "Which parts are still missing a footprint or a value?",
];

/** What an empty thread shows: what the agent can do, and example prompts to start from. */
export function startView(): string {
  return `<div class="ch-start ch-empty">
    <div class="ch-start-title">What can the agent do here?</div>
    <p class="sub">It reads this project: the open file and your selection. It can check the design (ERC, DRC), explain it, and propose edits that come back as Apply cards.</p>
    <div class="ch-start-prompts">${START_PROMPTS.map((p) => `<button type="button" class="btn" data-prompt="${esc(p)}">${esc(p)}</button>`).join("")}</div>
  </div>`;
}

// ---- tool calls as cards ---------------------------------------------------- //

const CHECK = '<svg class="ch-mark ok" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l4 4 10-10"></path></svg>';
const CROSS = '<svg class="ch-mark err" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>';

/** Pretty JSON for objects; plain text for strings (a result that is not JSON). */
function pretty(v: unknown): string {
  return typeof v === "string" ? v : (JSON.stringify(v, null, 2) ?? "");
}

/** What the panel shows (and the copy button copies): arguments, then the result. */
export function toolPanelText(c: ToolCall): string {
  const result = c.result === undefined ? "(no result yet)" : pretty(c.result);
  return `Arguments\n${pretty(c.args ?? {})}\n\nResult\n${result}`;
}

async function copyToolText(btn: HTMLElement): Promise<void> {
  const text = btn.closest(".ch-tool")?.querySelector(".ch-tool-text")?.textContent ?? "";
  try {
    await navigator.clipboard.writeText(text);
    btn.textContent = "Copied";
  } catch {
    btn.textContent = "Copy failed";
  }
  setTimeout(() => (btn.textContent = "Copy"), 1500);
}

function stateHtml(c: ToolCall): string {
  const [mark, label] = c.status === "running" ? ['<span class="ch-spin" aria-hidden="true"></span>', "running"]
    : c.status === "error" ? [CROSS, "error"] : [CHECK, "ok"];
  return `<span class="ch-tool-state ${c.status}" data-state="${c.status}">${mark}<span class="ch-tool-label">${label}</span></span>`;
}

/** Motion for a card: new since the last render slides in; running → done/error scales its mark in. No `prev` (first render): none. */
function motionClass(c: ToolCall, prev?: Map<string, ToolCallStatus>): string {
  if (!prev) return "";
  const was = prev.get(c.id);
  if (was === undefined) return " ch-enter";
  return was === "running" && c.status !== "running" ? " ch-settle" : "";
}

/** The status of every call in these rows, by call id. */
export function toolStatuses(rows: ChatRow[]): Map<string, ToolCallStatus> {
  return new Map(toolGroups(rows).flatMap((g) => g.calls.map((c) => [c.id, c.status] as const)));
}

/** What a screen reader should hear that it has not heard yet: each call once, each completion once. `said` is updated. */
export function toolAnnouncements(rows: ChatRow[], said: Set<string>, quiet = false): string[] {
  const out: string[] = [];
  for (const c of toolGroups(rows).flatMap((g) => g.calls)) {
    if (!said.has(`call:${c.id}`)) {
      said.add(`call:${c.id}`);
      if (!quiet) out.push(`Tool call: ${c.title}`);
    }
    if (c.status !== "running" && !said.has(`end:${c.id}`)) {
      said.add(`end:${c.id}`);
      if (!quiet) out.push(c.status === "error" ? `${c.title} failed${c.error ? `: ${c.error}` : ""}` : `${c.title} finished`);
    }
  }
  return out;
}

function textOf(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function objOf(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

/** Links of a web.search / web.fetch call ("" for any other tool). Unsafe schemes stay escaped text. */
function webLinks(c: ToolCall): string {
  const args = objOf(c.args);
  const result = objOf(c.result);
  const link = (url: string, label: string) => (isWebUrl(url) ? webLink(esc(url), esc(label)) : esc(label));
  if (c.name === "web.search") {
    const query = textOf(args.query);
    const list = Array.isArray(result.results) ? result.results : [];
    const items = list
      .map(objOf)
      .filter((r) => textOf(r.url))
      .map((r) => `<li>${link(textOf(r.url), textOf(r.title) || textOf(r.url))}</li>`)
      .join("");
    return `<div class="ch-web">${query ? `<div class="ch-web-query">${esc(query)}</div>` : ""}${items ? `<ul class="ch-web-list">${items}</ul>` : ""}</div>`;
  }
  if (c.name === "web.fetch") {
    const url = textOf(args.url) || textOf(result.url);
    if (!url) return "";
    let host = url;
    try {
      host = new URL(url).host || url;
    } catch { /* keep the raw text */ }
    return `<div class="ch-web">${link(url, host)}</div>`;
  }
  return "";
}

/** One tool call: a header button that opens the panel, file links, the panel. */
export function toolCard(c: ToolCall, open: boolean, prev?: Map<string, ToolCallStatus>): string {
  const paths = c.paths.map((f) => `<button type="button" class="chip mono" data-file="${esc(f)}" title="Open">${esc(f)}</button>`).join("");
  const dur = c.durationMs !== null ? `<span class="ch-tool-dur sub">${(c.durationMs / 1000).toFixed(1)} s</span>` : "";
  const err = c.status === "error" && c.error ? `<div class="ch-tool-error">${esc(c.error)}</div>` : "";
  return `<div class="ch-tool ${c.status}${motionClass(c, prev)}" data-call="${esc(c.id)}">
    <button type="button" class="ch-tool-head" data-tool-toggle="${esc(`c:${c.id}`)}" aria-expanded="${open}">
      ${toolIconSvg(c.family)}<span class="ch-tool-title">${esc(c.title)}</span>${c.title !== c.name ? `<span class="ch-tool-raw sub">${esc(c.name)}</span>` : ""}
      <span class="ch-tool-sum">${esc(c.summary)}</span>${dur}${stateHtml(c)}
    </button>${err}${partGenCard(c)}${webLinks(c)}${paths ? `<div class="ch-scope-row">${paths}</div>` : ""}
    <div class="ch-tool-panel" data-tool-panel${open ? "" : " hidden"}><button type="button" class="btn ch-tool-copy" data-tool-copy>Copy</button><pre class="ch-tool-text">${esc(toolPanelText(c))}</pre></div>
  </div>`;
}

/** Steps a running block shows until the user opens it. */
export const RUNNING_STEPS = 4;

/** A block of consecutive calls: open while running, one folded line when done. */
export function toolBlock(g: ToolGroup, running: boolean, open: Map<string, boolean>, prev?: Map<string, ToolCallStatus>, wasOpen?: Set<string>): string {
  const key = `g:${g.calls[0].id}`;
  const isOpen = open.get(key) ?? running;
  // folded on its own since the last render (no user choice): keep the body visible and let it fold with the animation
  const folding = !isOpen && !open.has(key) && !!wasOpen?.has(key);
  const head = `${g.count} ${g.count === 1 ? "step" : "steps"} · ${(g.totalMs / 1000).toFixed(1)} s`;
  // a running block the user has not opened shows its latest steps only: the request above it stays in sight
  const brief = running && !open.has(key) && g.calls.length > RUNNING_STEPS;
  const calls = brief ? g.calls.slice(-RUNNING_STEPS) : g.calls;
  const earlier = brief
    ? `<button type="button" class="ch-steps-earlier sub" data-tool-all="${esc(key)}">${g.calls.length - RUNNING_STEPS} earlier ${g.calls.length - RUNNING_STEPS === 1 ? "step" : "steps"}: show all</button>`
    : "";
  return `<div class="ch-steps${isOpen ? " open" : ""}">
    <button type="button" class="ch-steps-head" data-tool-toggle="${esc(key)}" aria-expanded="${isOpen}">${head}</button>
    <div class="ch-steps-body${folding ? " ch-fold" : ""}" data-tool-panel${isOpen || folding ? "" : " hidden"}>${earlier}${calls.map((c) => toolCard(c, open.get(`c:${c.id}`) ?? false, prev)).join("")}</div>
  </div>`;
}

/** The skill a message was sent with, as the chip the composer showed ("" without one). */
export function skillChipHtml(r: Pick<ChatRow, "role" | "skill">): string {
  return r.role === "user" && r.skill ? `<span class="ch-skill-chip" title="Sent with the skill ${esc(r.skill)}">/${esc(r.skill)}</span> ` : "";
}

/** The current plan as a card of the transcript: it folds, and shows a plan that cannot be read. */
export function runPlan(plan: DesignPlan, open: boolean, error?: string, run?: PlanRunOffer): string {
  const html = planCard(plan, open, error, run);
  return html ? `<div class="ch-plan ch-plan-now">${html}</div>` : "";
}

/** The plan as an earlier run left it: a line that unfolds, and nothing to act on. */
export function pastPlan(plan: DesignPlan): string {
  const steps = planSteps(plan);
  if (!steps.length) return "";
  return `<details class="ch-plan ch-plan-past"><summary>Plan <span class="sub">${esc(planSummary(plan))}</span></summary><ol class="ch-plan-steps">${steps.map((s) => `<li class="ch-step ${s.status}"><span class="ch-step-mark" aria-hidden="true"></span><span class="ch-step-text">${esc(s.text)}</span><span class="sr-only"> (${s.status})</span></li>`).join("")}</ol></details>`;
}

/** The plan a run wrote: what its last plan.update returned (null: the run wrote none). */
function planOfRun(rows: ChatRow[]): DesignPlan | null {
  for (let i = rows.length - 1; i >= 0; i--) {
    const t = rows[i].tool;
    const plan = t?.phase === "result" && t.name === "plan.update" ? (t.result as { plan?: DesignPlan } | undefined)?.plan : undefined;
    if (plan && Array.isArray(plan.steps) && plan.steps.length) return plan;
  }
  return null;
}

/** The transcript: each run of tool rows becomes one step block; other rows go through `other`. */
export function logHtml(rows: ChatRow[], turnRunning: boolean, open: Map<string, boolean>, other: (r: ChatRow) => string, prev?: Map<string, ToolCallStatus>, wasOpen?: Set<string>, plan?: { live: DesignPlan; open: boolean; error?: string; run?: PlanRunOffer }): string {
  // Rows are told apart by what they are, never by their id: every row of one agent turn
  // (the request, its tool calls, the answer) carries the same id.
  // A run is a request of the user with everything the agent did for it. The plan sits on top
  // of the run that wrote it: the newest of them shows the plan as it is now, earlier ones
  // show the plan as that run left it.
  const runs: ChatRow[][] = [];
  for (const r of rows) {
    if (r.role === "user" || !runs.length) runs.push([]);
    runs[runs.length - 1].push(r);
  }
  const plans = runs.map((run) => (plan ? planOfRun(run) || (run[0].plan_mode ? plan.live : null) : null));
  let now = -1; // the run that carries the current plan: the newest that wrote one, else the newest
  if (plan) {
    for (let i = runs.length - 1; i >= 0 && now < 0; i--) if (plans[i]) now = i;
    if (now < 0) now = runs.length - 1;
  }
  const out: string[] = [];
  let pending: ChatRow[] = [];
  const flush = (endsLog: boolean) => {
    for (const g of toolGroups(pending)) out.push(toolBlock(g, g.running || (turnRunning && endsLog), open, prev, wasOpen));
    pending = [];
  };
  runs.forEach((run, i) => {
    const card = !plan ? "" : i === now ? runPlan(plan.live, plan.open, plan.error, plan.run) : plans[i] ? pastPlan(plans[i]!) : "";
    let placed = !card;
    for (const r of run) {
      if (isToolRow(r)) {
        if (!placed) { out.push(card); placed = true; } // on top of what the agent did
        pending.push(r);
        continue;
      }
      flush(false);
      if (!placed && r.role !== "user") { out.push(card); placed = true; }
      out.push(other(r));
    }
    if (!placed) { flush(false); out.push(card); }
  });
  flush(true);
  return out.join("");
}
