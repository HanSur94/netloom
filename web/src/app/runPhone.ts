// The phone page for the open board run (/?view=run): the stage strip, the open
// gate or agent question as big buttons, nothing of the editor. It uses the chat
// API and the "chat" event only; the viewer has no login, so the tailnet is the gate.

import { chatAnswer, chatRun, chatState, subscribe } from "../api/client";
import type { ChatState } from "../api/types";
import { type GateUi, OWN, gateInitial, gateTiles, isBoardRun, renderText, runStrip } from "./chat";

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const ICONS: Record<string, string> = {
  "arrow-up-right": "M7 7h10v10M7 17 17 7",
  loader: "M12 2v4M16.2 7.8l2.9-2.9M18 12h4M16.2 16.2l2.9 2.9M12 18v4M4.9 19.1l2.9-2.9M2 12h4M4.9 4.9l2.9 2.9",
  "list-checks": "m3 17 2 2 4-4M3 7l2 2 4-4M13 6h8M13 12h8M13 18h8",
  "wifi-off": "M12 20h.01M8.5 16.4a5 5 0 0 1 7 0M5 12.9a10 10 0 0 1 5.2-2.7M19 12.9a10 10 0 0 0-2-1.5M2 8.8a15 15 0 0 1 4.2-2.6M22 8.8a15 15 0 0 0-11.3-3.8M2 2l20 20",
};
const icon = (name: string, size = 16) =>
  `<svg class="ico" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"></path></svg>`;

/** This page's address without view=run: the full app, other parameters kept. */
export function fullAppUrl(href: string): string {
  const u = new URL(href);
  u.searchParams.delete("view");
  return u.pathname + u.search + u.hash;
}

export interface PhoneModel {
  st: ChatState | null; // null: not fetched yet
  error: string; // the fetch failed
  ui: GateUi | null;
  busy: boolean;
  hint: string; // an answer failed
  fullApp: string;
}

type Tile = ReturnType<typeof gateTiles>[number];

const header = (fullApp: string) =>
  `<header class="rp-head"><h1>Board run</h1><a class="rp-full" href="${esc(fullApp)}">Full app ${icon("arrow-up-right")}</a></header>`;

const emptyState = (ic: string, title: string, line: string, action: string) =>
  `<div class="rp-empty"><div class="rp-tile">${icon(ic, 22)}</div><h2>${title}</h2><p>${line}</p>${action}</div>`;

// approve/retry first, abort last, anything else between
const rank = (k: string) => (k === "approve" || k === "retry" || k === "ok" ? 0 : k === "abort" ? 2 : 1);

function gateHtml(g: NonNullable<ChatState["gate"]>, ui: GateUi, busy: boolean, hint: string): string {
  const agent = g.kind === "agent_question";
  const board = isBoardRun(g);
  const head = agent ? "Agent asks" : board ? g.stage! : `${g.stage || "workflow"} asks`;
  const title = (agent && g.asked) || g.question || "continue?";
  const dis = busy ? ` aria-disabled="true"` : "";
  const cls = busy ? " busy" : "";
  const tiles = gateTiles(g);
  let body: string;
  if (agent) {
    const tile = (t: Tile) =>
      `<button type="button" class="rp-opt${t.recommended ? " rec" : ""}${cls}"${dis} data-opt="${esc(t.key)}"><b>${esc(t.label)}</b>${t.recommended ? ' <span class="rp-badge">Recommended</span>' : ""}${t.why ? `<span class="rp-why">${esc(t.why)}</span>` : ""}</button>`;
    const own = `<button type="button" class="rp-opt${cls}"${dis} data-opt="${OWN}"><b>Own answer</b></button>`;
    const send = ui.sel === OWN
      ? `<input class="rp-field rp-own" aria-label="Your own answer" placeholder="Type your answer" value="${esc(ui.own)}"><button type="button" class="btn primary rp-btn${cls}"${dis}${ui.own.trim() ? "" : " disabled"} data-send>Send</button>`
      : "";
    body = `<div class="rp-opts">${tiles.map(tile).join("")}${own}${send}</div>`;
  } else {
    const comment = board
      ? `<label class="rp-label" for="rp-note">Comment for revise or retry</label><input id="rp-note" class="rp-field rp-note" placeholder="Optional" value="${esc(ui.note)}">`
      : "";
    const btn = (t: Tile) =>
      `<button type="button" class="btn rp-btn${rank(t.key) === 0 ? " primary" : t.key === "abort" ? " danger" : ""}${cls}"${dis} data-choice="${esc(t.key)}">${esc(t.label)}</button>`;
    body = `${comment}<div class="rp-btns">${[...tiles].sort((a, b) => rank(a.key) - rank(b.key)).map(btn).join("")}</div>`;
  }
  return `<section class="rp-gate" data-gate="${esc(g.id)}"><div class="rp-gate-head">${esc(head)}</div><div class="ch-q">${renderText(title)}</div>${body}${hint ? `<p class="hint bad">${esc(hint)}</p>` : ""}</section>`;
}

/** The whole page for a model: pure, so a test can read it without a browser. */
export function phoneHtml(m: PhoneModel): string {
  const top = header(m.fullApp);
  const fullBtn = `<a class="btn primary rp-btn" href="${esc(m.fullApp)}">Open the full app</a>`;
  if (m.error)
    return `${top}<main class="rp-main">${emptyState("wifi-off", "Can't reach netloom", "Check that this phone is on your tailnet and netloom is running on the computer.", `<button type="button" class="btn primary rp-btn" data-retry>Try again</button>`)}</main>`;
  if (!m.st) return `${top}<main class="rp-main"></main>`;
  const run = m.st.run;
  if (!run)
    return `${top}<main class="rp-main">${emptyState("list-checks", "No board run is open", "Start a board run from the chat in the full app. It shows up here while it runs.", fullBtn)}</main>`;
  const gate = m.st.gate && !m.st.gate.answered ? m.st.gate : null;
  const open = run.status === "running" || run.status === "waiting";
  const strip = `<div class="ch-run${gate && isBoardRun(gate) ? " gated" : ""}">${runStrip(run)}</div>`;
  if (!open)
    return `${top}<main class="rp-main">${strip}<p class="rp-ended">The run has ended. Start a new one from the chat in the full app.</p>${fullBtn}</main>`;
  const at = run.stages[run.stage]?.title ?? "this stage";
  const card = gate && m.ui
    ? gateHtml(gate, m.ui, m.busy, m.hint)
    : `<section class="rp-idle"><div class="rp-idle-head">${icon("loader")}<b>Nothing to answer right now</b></div><p>The next question shows up here when ${esc(at)} is done.</p></section>`;
  return `${top}<main class="rp-main">${strip}${card}<p class="rp-live">Updates by itself when the run moves on.</p></main>`;
}

export class RunPhone {
  private m: PhoneModel;
  private gateId = "";

  constructor(private root: HTMLElement) {
    this.m = { st: null, error: "", ui: null, busy: false, hint: "", fullApp: fullAppUrl(location.href) };
    root.addEventListener("click", (e) => void this.click(e.target as HTMLElement));
    root.addEventListener("input", (e) => this.typed(e.target as HTMLElement));
  }

  async start(): Promise<void> {
    this.draw();
    // a locked phone drops the push channel and misses events: refetch when it comes back
    subscribe({ onChange() {}, onPresence() {}, onState: (live) => { if (live) void this.refresh(); }, onChat: () => void this.refresh() });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") void this.refresh(); });
    await this.refresh();
  }

  async refresh(): Promise<void> {
    try {
      let st = await chatState("main");
      // the run's gate belongs to the run's thread
      if (st.run?.channel && st.run.channel !== "main") st = await chatState(st.run.channel);
      this.m.st = st;
      this.m.error = "";
      const g = st.gate && !st.gate.answered ? st.gate : null;
      if (!g) {
        this.gateId = "";
        this.m.ui = null;
      } else if (this.gateId !== g.id || !this.m.ui) {
        this.gateId = g.id; // a new gate: fresh state, the typed comment of the old one is dropped
        this.m.ui = gateInitial(g);
        this.m.ui.sel = null;
      }
    } catch (err) {
      this.m.error = err instanceof Error ? err.message : String(err);
    }
    this.draw();
  }

  private draw(): void {
    const active = document.activeElement as HTMLInputElement | null;
    const field = active && this.root.contains(active) && active.matches("input") ? active : null;
    const sel = field?.classList.contains("rp-own") ? ".rp-own" : field?.classList.contains("rp-note") ? ".rp-note" : "";
    const caret = field?.selectionStart ?? null;
    this.root.innerHTML = phoneHtml(this.m);
    if (sel) {
      const again = this.root.querySelector<HTMLInputElement>(sel);
      again?.focus();
      if (again && caret !== null) again.setSelectionRange(caret, caret);
    }
  }

  private typed(el: HTMLElement): void {
    const ui = this.m.ui;
    if (!ui) return;
    if (el.matches(".rp-note")) ui.note = (el as HTMLInputElement).value;
    else if (el.matches(".rp-own")) {
      ui.own = (el as HTMLInputElement).value;
      const send = this.root.querySelector<HTMLButtonElement>("[data-send]");
      if (send) send.disabled = !ui.own.trim();
    }
  }

  private async click(t: HTMLElement): Promise<void> {
    const b = t.closest<HTMLElement>("button");
    if (!b) return;
    if (b.hasAttribute("data-retry")) return void (await this.refresh());
    if (this.m.busy || b.hasAttribute("disabled")) return;
    if (b.dataset.runAct === "abort") return this.send(() => chatRun("abort"));
    if (b.dataset.runAct === "resume") return this.send(() => chatRun("resume"));
    const gate = this.m.st?.gate;
    const ui = this.m.ui;
    if (!gate || gate.answered || !ui) return;
    const choice = b.dataset.choice;
    if (choice === "abort") return this.send(() => chatRun("abort"));
    if (choice !== undefined) return this.send(() => chatAnswer(gate.id, choice, isBoardRun(gate) ? ui.note.trim() : ""));
    const opt = b.dataset.opt;
    if (opt === OWN) {
      ui.sel = OWN;
      this.draw();
      this.root.querySelector<HTMLInputElement>(".rp-own")?.focus();
    } else if (opt !== undefined) return this.send(() => chatAnswer(gate.id, opt, ""));
    else if (b.hasAttribute("data-send") && ui.own.trim()) return this.send(() => chatAnswer(gate.id, "", ui.own.trim()));
  }

  /** One request at a time: the gate buttons are disabled while it is in flight; the page refetches after. */
  private async send(call: () => Promise<unknown>): Promise<void> {
    this.m.busy = true;
    this.m.hint = "";
    this.draw();
    try {
      await call();
    } catch (err) {
      this.m.hint = err instanceof Error ? err.message : String(err);
    }
    this.m.busy = false;
    await this.refresh();
  }
}

export function startRunPhone(): Promise<void> {
  document.body.classList.add("rp-body");
  document.title = "Board run – Netloom";
  document.body.innerHTML = `<div class="rp" id="rp"></div>`;
  return new RunPhone(document.getElementById("rp")!).start();
}
