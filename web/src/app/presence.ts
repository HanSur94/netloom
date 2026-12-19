// Agent presence: named cursors over the canvas (pen.dev style) and an
// activity feed of what each actor changed. Cursors come from two sources:
// explicit presence posts (POST /api/v1/presence — "I'm working here") and
// change fly-tos, when a document changed and the diff gives a location.

import type { Pt } from "../api/types";

export interface CursorTarget {
  actor: string;
  file: string;
  at: Pt;
  note: string;
  until: number; // performance.now() ms
  presence?: boolean; // from a presence post (vs. a change fly-to)
  cur?: Pt; // displayed position, glides toward `at` in world space
}

const PRESENCE_TTL_MS = 20000; // matches the server; agents re-post while working

const COLORS = ["#ff7ad9", "#7ad0ff", "#ffb84d", "#8cff8a", "#c79bff", "#ff8a7a"];

export function actorColor(actor: string): string {
  let h = 0;
  for (const ch of actor) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return COLORS[h % COLORS.length];
}

/** A stage-relative point in window coordinates, given the stage's current offset. */
export function stageToWindow(p: Pt, stage: { left: number; top: number }): Pt {
  return [p[0] + stage.left, p[1] + stage.top];
}

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const FEED_WINDOW_MS = 12000; // a burst: same actor within this window shares a row
const FEED_MAX_ROWS = 100; // rows the Agent activity tab keeps
const ACTOR_LABELS: Record<string, string> = { agent: "Agent", you: "You", external: "KiCad / outside" };

export function actorLabel(actor: string): string {
  return ACTOR_LABELS[actor] ?? actor;
}

interface FeedRow {
  actor: string;
  summary: string;
  at: number;
  el: HTMLElement;
  onClick?: () => void;
}

/** "added J1, C1 (a.kicad_sch)" + "added C2; 5 wires (a.kicad_sch)" -> "added J1, C1, C2; 5 wires (a.kicad_sch)". */
export function mergeSummary(a: string, b: string): string {
  const files: string[] = [];
  const parts: { verb?: string; names: string[]; noun?: string; n: number; counted?: boolean; on: string[] }[] = [];
  for (const text of [a, b]) {
    const m = /\s\(([^()]+)\)$/.exec(text);
    if (m && !files.includes(m[1])) files.push(m[1]);
    for (const raw of (m ? text.slice(0, m.index) : text).split("; ")) {
      // "drew 5 wires", "routed 2 tracks on GND": verb + count + noun, counts add up
      const vc = /^(\S+) (\d+) (\S+?)s?(?: on (.+))?$/.exec(raw);
      if (vc) {
        const on = vc[4] ? vc[4].split(", ") : [];
        const h = parts.find((p) => p.counted && p.verb === vc[1] && p.noun === vc[3]);
        if (h) {
          h.n += +vc[2];
          for (const o of on) if (!h.on.includes(o)) h.on.push(o);
        } else parts.push({ verb: vc[1], names: [], noun: vc[3], n: +vc[2], counted: true, on });
        continue;
      }
      const c = /^(\d+) (.+)$/.exec(raw);
      const v = /^(\S+) (.+)$/.exec(raw);
      const hit = c ? parts.find((p) => !p.counted && p.noun === c[2]) : v ? parts.find((p) => !p.counted && p.verb === v[1]) : parts.find((p) => !p.verb && !p.noun && p.names[0] === raw);
      if (c) {
        if (hit) hit.n += +c[1];
        else parts.push({ names: [], noun: c[2], n: +c[1], on: [] });
      } else if (v) {
        const names = v[2].split(", ");
        if (hit) for (const n of names) { if (!hit.names.includes(n)) hit.names.push(n); }
        else parts.push({ verb: v[1], names, n: 0, on: [] });
      } else if (!hit) parts.push({ names: [raw], n: 0, on: [] });
    }
  }
  const body = parts.map((p) => (p.counted ? `${p.verb} ${p.n} ${p.noun}${p.n === 1 ? "" : "s"}${p.on.length ? ` on ${p.on.join(", ")}` : ""}` : p.noun ? `${p.n} ${p.noun}` : p.verb ? `${p.verb} ${p.names.join(", ")}` : p.names[0])).join("; ");
  return files.length ? `${body} (${files.join(", ")})` : body;
}

type Rect = { left: number; top: number; width: number; height: number };

/** Where the in-app agent's pointer goes: a canvas point (stage coordinates, re-read every
 *  frame so it follows pan and zoom) or the rectangle of a control (window coordinates). */
export interface AgentSpot {
  at?: () => Pt | null;
  el?: () => Rect | null;
}

const AGENT_TURN_MS = 14000; // the shell's 12 s inactivity timeout plus the 2 s grace
const AGENT_GRACE_MS = 2000; // the pointer stays this long after the idle event
const AGENT_FADE_MS = 300;
const GLIDE = 0.18;

interface AgentPointer {
  el: HTMLElement;
  tag: HTMLElement;
  spot: AgentSpot;
  onClick?: () => void;
  cur: Pt | null;
  fade: number;
  end: number;
}

const center = (r: Rect | null): Pt | null => (r ? [r.left + r.width / 2, r.top + r.height / 2] : null);

export class PresenceLayer {
  private ptr: AgentPointer | null = null;
  private targets = new Map<string, CursorTarget>();
  private els = new Map<string, HTMLElement>();
  private frame = 0;
  private rows: FeedRow[] = [];

  constructor(
    private layer: HTMLElement,
    private feed: HTMLElement,
    private stage: () => { left: number; top: number },
    private project: () => { file: string; toScreen: (p: Pt) => Pt | null } | null,
    private onLog: () => void = () => undefined, // a row was added to the feed
    /** The header agent strip: where the in-app agent's pointer starts a turn. */
    private anchor: () => Rect | null = () => null,
  ) {
    feed.title = "What the agent, you and other tools changed in the open files, newest first. Click a row to jump there.";
  }

  /** The people of a shared session (presence entries with a role): each keeps a cursor. */
  private people = new Set<string>();
  /** A turn of the in-app agent runs right now (told by the shell, from the chat state). */
  private turnRunning = false;
  /** What each agent actor last posted: a repeated list must not move the pointer again. */
  private posted = new Map<string, string>();

  setAgentRunning(running: boolean): void {
    this.turnRunning = running;
  }

  /** There is one agent, so one cursor shows all it does: its own pointer. A change or a
   *  presence post is the agent's unless a person made it (you, or someone of a shared
   *  session), or it came from outside (KiCad saving the file) while no agent turn runs. */
  private isAgent(actor: string): boolean {
    if (actor === "you" || this.people.has(actor)) return false;
    return actor !== "external" || this.turnRunning;
  }

  /** Move the agent's pointer to a place in a file (shown while that file is the open one).
   *  What a click on the tag does stays as the turn set it. */
  private agentAt(file: string, at: Pt, note: string): void {
    this.agentPointer({ at: () => { const v = this.project(); return v && v.file === file ? v.toScreen(at) : null; } }, note || "working", this.ptr?.onClick);
  }

  /** Replace the presence-driven cursors (server list). */
  setPresence(list: { actor: string; role?: string; file?: string; at?: Pt; note?: string }[]): void {
    this.people = new Set(list.filter((p) => p.role).map((p) => p.actor));
    const keep = new Set<string>();
    const agents = new Set<string>();
    for (const p of list) {
      if (!p.at || !p.file) continue;
      if (this.isAgent(p.actor)) {
        agents.add(p.actor);
        const key = `${p.file}|${p.at[0]},${p.at[1]}|${p.note || ""}`;
        if (this.posted.get(p.actor) !== key) {
          this.posted.set(p.actor, key); // only a new post moves the pointer
          this.agentAt(p.file, p.at, p.note || "");
        }
        continue;
      }
      keep.add(p.actor);
      const prev = this.targets.get(p.actor);
      this.targets.set(p.actor, { actor: p.actor, file: p.file, at: p.at, note: p.note || "", until: performance.now() + PRESENCE_TTL_MS, cur: prev?.cur, presence: true });
    }
    for (const actor of this.posted.keys()) if (!agents.has(actor)) this.posted.delete(actor);
    for (const [actor, t] of this.targets) if (t.presence && !keep.has(actor)) this.targets.delete(actor);
    this.tick();
  }

  /** A change by `actor`: fly the cursor there for a few seconds. */
  flyTo(actor: string, file: string, at: Pt, note: string): void {
    if (this.isAgent(actor)) return this.agentAt(file, at, note);
    const cur = this.targets.get(actor);
    const until = Math.max(performance.now() + 5000, cur?.presence ? cur.until : 0);
    this.targets.set(actor, { actor, file, at, note, cur: cur?.cur, until, presence: cur?.presence });
    this.tick();
  }

  /** The in-app agent is acting: show its pointer (one for the whole turn) at `spot` with a
   *  tag. Without a spot the pointer keeps its place and only the tag changes. `onClick` is
   *  what a click on the tag does; nothing else ever navigates. */
  agentPointer(spot: AgentSpot | null, tag: string, onClick?: () => void): void {
    let p = this.ptr;
    if (!p) {
      const el = document.createElement("div");
      el.className = "agent-cursor agent-pointer";
      el.setAttribute("aria-hidden", "true");
      el.style.setProperty("--c", actorColor("agent"));
      el.innerHTML = `<svg width="18" height="20" viewBox="0 0 18 20"><path d="M1 1 L16 9 L9 11 L6 18 Z" fill="var(--c)" stroke="rgba(0,0,0,.45)" stroke-width="1"/></svg>`;
      const label = document.createElement("span");
      label.className = "agent-tag";
      label.addEventListener("click", () => this.ptr?.onClick?.());
      el.appendChild(label);
      this.layer.appendChild(el);
      const start = center(this.anchor());
      if (start) el.style.transform = `translate(${start[0]}px, ${start[1]}px)`;
      p = this.ptr = { el, tag: label, spot: { el: this.anchor }, cur: start, fade: 0, end: 0 };
    }
    if (spot) p.spot = spot;
    p.onClick = onClick;
    p.tag.textContent = tag;
    p.tag.className = onClick ? "agent-tag link" : "agent-tag";
    p.el.style.opacity = "1";
    this.armAgent(AGENT_TURN_MS);
    this.tick();
  }

  /** The agent is done: the pointer fades out and goes about two seconds later. */
  agentIdle(): void {
    if (this.ptr) this.armAgent(AGENT_GRACE_MS);
  }

  private armAgent(ms: number): void {
    const p = this.ptr!;
    clearTimeout(p.fade);
    clearTimeout(p.end);
    p.fade = window.setTimeout(() => (p.el.style.opacity = "0"), ms - AGENT_FADE_MS);
    p.end = window.setTimeout(() => {
      p.el.remove();
      if (this.ptr === p) this.ptr = null;
    }, ms);
  }

  private moveAgent(p: AgentPointer): void {
    const at = p.spot.at?.();
    const to = at ? stageToWindow(at, this.stage()) : center(p.spot.el?.() ?? null);
    p.cur ??= center(this.anchor()) ?? to;
    if (!p.cur) return;
    if (to) {
      const jump = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || Math.hypot(to[0] - p.cur[0], to[1] - p.cur[1]) < 0.5;
      p.cur = jump ? to : [p.cur[0] + (to[0] - p.cur[0]) * GLIDE, p.cur[1] + (to[1] - p.cur[1]) * GLIDE];
    }
    p.el.style.transform = `translate(${p.cur[0]}px, ${p.cur[1]}px)`;
  }

  /** One line per burst: same actor within the display window merges into one row. */
  log(actor: string, text: string, onClick?: () => void): void {
    const now = Date.now();
    const last = this.rows[0];
    let row: FeedRow;
    if (last && last.actor === actor && now - last.at < FEED_WINDOW_MS) {
      row = last;
      row.summary = mergeSummary(row.summary, text);
      row.at = now;
    } else {
      const el = document.createElement("div");
      el.className = "act-row";
      row = { actor, summary: text, at: now, el, onClick: undefined };
      el.addEventListener("click", () => row.onClick?.());
      this.rows.unshift(row);
      while (this.rows.length > FEED_MAX_ROWS) this.rows.pop()!.el.remove();
    }
    row.onClick = onClick;
    if (onClick) row.el.classList.add("link-row");
    const time = new Date(now).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    row.el.innerHTML = `<span class="act-dot" style="background:${actorColor(actor)}"></span><b>${esc(actorLabel(actor))}</b> ${esc(row.summary)}<span class="act-time">${time}</span>`;
    this.feed.prepend(row.el);
    if (row !== last) this.onLog();
  }

  tick = (): void => {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      if (this.render()) this.tick();
    });
  };

  private render(): boolean {
    const now = performance.now();
    const view = this.project();
    let alive = false;
    for (const [actor, t] of this.targets) {
      if (t.until < now) {
        this.targets.delete(actor);
        continue;
      }
      alive = true;
    }
    for (const [actor, el] of this.els) {
      if (!this.targets.has(actor)) {
        el.remove();
        this.els.delete(actor);
      }
    }
    for (const t of this.targets.values()) {
      let el = this.els.get(t.actor);
      if (!el) {
        el = document.createElement("div");
        el.className = "agent-cursor";
        el.setAttribute("aria-hidden", "true");
        el.style.setProperty("--c", actorColor(t.actor));
        el.innerHTML = `<svg width="18" height="20" viewBox="0 0 18 20"><path d="M1 1 L16 9 L9 11 L6 18 Z" fill="var(--c)" stroke="rgba(0,0,0,.45)" stroke-width="1"/></svg><span class="agent-tag"></span>`;
        this.layer.appendChild(el);
        this.els.set(t.actor, el);
      }
      const tag = el.querySelector(".agent-tag") as HTMLElement;
      tag.textContent = t.note ? `${t.actor}: ${t.note}` : t.actor;
      const c = t.cur || t.at;
      t.cur = [c[0] + (t.at[0] - c[0]) * 0.18, c[1] + (t.at[1] - c[1]) * 0.18];
      const pos = view && view.file === t.file ? view.toScreen(t.cur) : null;
      el.style.opacity = pos ? String(Math.min(1, (t.until - now) / 800)) : "0";
      if (pos) {
        const w = stageToWindow(pos, this.stage());
        el.style.transform = `translate(${w[0]}px, ${w[1]}px)`;
      }
    }
    if (this.ptr) {
      this.moveAgent(this.ptr);
      alive = true;
    }
    return alive;
  }
}
