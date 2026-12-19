// Comments in the design: threads anchored to schematic items. The file
// stores them as hidden text off the sheet (KiCad keeps it); here they show
// as numbered pins on the canvas and as threads in a side panel.

import type { Box, Pt } from "../api/types";
import type { Command } from "../api/client";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface CommentMessage { text: string; ts?: string; author?: string }
export interface DesignComment { id: string; anchors: string[]; bbox: Box; thread: CommentMessage[]; resolved: boolean }

export interface CommentPin { id: string; at: Pt; n: number; resolved: boolean; active: boolean }

/** Pins at the top-right corner of each thread's box; numbers follow file order. */
export function commentPins(comments: DesignComment[], active: string | null, showResolved: boolean): CommentPin[] {
  return comments
    .map((c, i) => ({ id: c.id, at: [c.bbox[2], c.bbox[1]] as Pt, n: i + 1, resolved: c.resolved, active: c.id === active }))
    .filter((p) => showResolved || !p.resolved || p.active);
}

/** The pin under a world point (pins are drawn 10 px above their anchor). */
export function pinAt(pins: CommentPin[], world: Pt, scale: number): CommentPin | null {
  const r = 11 / scale;
  return pins.find((p) => Math.hypot(world[0] - p.at[0], world[1] - (p.at[1] - 10 / scale)) <= r) ?? null;
}

/** "2 open, 1 resolved" */
export function commentCount(comments: DesignComment[]): string {
  const open = comments.filter((c) => !c.resolved).length;
  const done = comments.length - open;
  return `${open} open${done ? `, ${done} resolved` : ""}`;
}

const when = (ts?: string): string => (ts ? ts.replace("T", " ").replace(/:\d\dZ$/, "") : "");

export interface CommentsHost {
  comments(): DesignComment[];
  commit(cmds: Command[], label: string): Promise<Record<string, unknown>[] | null>;
  /** Show the thread's items (select and centre them). */
  reveal(c: DesignComment): void;
  /** Pins changed (active thread, resolved filter). */
  repaint(): void;
  /** Ids of the items selected in the editor. */
  selection(): string[];
  toast(text: string, bad?: boolean): void;
}

export class CommentsPanel {
  active: string | null = null;
  showResolved = false;

  constructor(private el: HTMLElement, private host: CommentsHost) {
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-close]")) return this.close();
      const act = t.closest<HTMLElement>("[data-cm]");
      const id = t.closest<HTMLElement>("[data-thread]")?.dataset.thread;
      if (act?.dataset.cm === "new") return void this.add();
      if (!id) return;
      if (act?.dataset.cm === "reply") return void this.reply(id);
      if (act?.dataset.cm === "resolve") return void this.resolve(id, true);
      if (act?.dataset.cm === "reopen") return void this.resolve(id, false);
      if (!t.closest("textarea, button")) this.open(id, true);
    });
    el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (t.dataset.cm === "show-resolved") {
        this.showResolved = t.checked;
        this.render();
        this.host.repaint();
      }
    });
    el.addEventListener("keydown", (e) => {
      const t = e.target as HTMLElement;
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && t.matches("textarea")) {
        e.preventDefault();
        const id = t.closest<HTMLElement>("[data-thread]")?.dataset.thread;
        if (id) void this.reply(id);
        else void this.add();
      }
      e.stopPropagation(); // typing must not reach the editor's tool keys
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  pins(): CommentPin[] {
    return this.isOpen ? commentPins(this.host.comments(), this.active, this.showResolved) : commentPins(this.host.comments(), null, false);
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open(null, false);
  }

  /** Show the panel, optionally on one thread. */
  open(id: string | null, reveal: boolean): void {
    this.el.hidden = false;
    this.active = id;
    const c = id ? this.host.comments().find((x) => x.id === id) : undefined;
    if (c?.resolved) this.showResolved = true;
    this.render();
    if (c && reveal) this.host.reveal(c);
    this.host.repaint();
    if (!id) (this.el.querySelector("textarea[data-new]") as HTMLElement | null)?.focus();
  }

  close(): void {
    this.el.hidden = true;
    this.active = null;
    this.host.repaint();
  }

  /** The document changed: redraw the threads (a deleted active thread closes). */
  refresh(): void {
    if (!this.isOpen) return;
    if (this.active && !this.host.comments().some((c) => c.id === this.active)) this.active = null;
    this.render();
  }

  private render(): void {
    const all = this.host.comments();
    const drafts = new Map<string, string>();
    this.el.querySelectorAll<HTMLTextAreaElement>("textarea").forEach((t) => drafts.set(t.closest<HTMLElement>("[data-thread]")?.dataset.thread ?? "", t.value));
    const shown = all.map((c, i) => ({ c, n: i + 1 })).filter(({ c }) => this.showResolved || !c.resolved || c.id === this.active);
    const sel = this.host.selection().length;
    this.el.innerHTML = `<div class="ck-head"><b>Comments</b> <span class="sub">${esc(commentCount(all))}</span>
        <label class="cm-filter"><input type="checkbox" data-cm="show-resolved"${this.showResolved ? " checked" : ""}> show resolved</label>
        <button class="close" data-close title="Close" aria-label="Close">×</button></div>
      <div class="cm-new"><textarea data-new rows="2" placeholder="${sel ? `Comment on the ${sel} selected item${sel === 1 ? "" : "s"}…` : "Select items on the sheet, then write a comment…"}" aria-label="New comment"></textarea>
        <button class="btn small primary" data-cm="new">Comment</button></div>
      ${shown.length ? "" : `<p class="sub">${all.length ? "Every thread is resolved." : "No comments yet."}</p>`}
      ${shown
        .map(
          ({ c, n }) => `<div class="cm-thread${c.id === this.active ? " on" : ""}${c.resolved ? " done" : ""}" data-thread="${esc(c.id)}">
          <div class="cm-top"><span class="cm-n">${n}</span><span class="sub">${c.anchors.length} item${c.anchors.length === 1 ? "" : "s"}${c.resolved ? ", resolved" : ""}</span>
            <button class="btn small" data-cm="${c.resolved ? "reopen" : "resolve"}">${c.resolved ? "Reopen" : "Resolve"}</button></div>
          ${c.thread.map((m) => `<div class="cm-msg${m.author === "agent" ? " agent" : ""}"><span class="sub">${esc(m.author === "agent" ? "Agent" : "You")}${m.ts ? `, ${esc(when(m.ts))}` : ""}</span><p>${esc(m.text)}</p></div>`).join("")}
          ${c.id === this.active && !c.resolved ? `<div class="cm-reply"><textarea rows="2" placeholder="Reply… (⌘⏎ sends)" aria-label="Reply"></textarea><button class="btn small" data-cm="reply">Reply</button></div>` : ""}
        </div>`,
        )
        .join("")}`;
    this.el.querySelectorAll<HTMLTextAreaElement>("textarea").forEach((t) => {
      const v = drafts.get(t.closest<HTMLElement>("[data-thread]")?.dataset.thread ?? "");
      if (v) t.value = v;
    });
  }

  private async add(): Promise<void> {
    const box = this.el.querySelector("textarea[data-new]") as HTMLTextAreaElement;
    const text = box.value.trim();
    const anchors = this.host.selection();
    if (!anchors.length) return this.host.toast("select the items the comment is about first", true);
    if (!text) return box.focus();
    box.value = "";                     // the commit redraws the panel: clear first, put back on failure
    const res = await this.host.commit([{ op: "add-comment", anchors, text }], "comment added");
    if (!res) {
      const again = this.el.querySelector("textarea[data-new]") as HTMLTextAreaElement | null;
      if (again) again.value = text;
      return;
    }
    this.active = (res[0]?.id as string) ?? null;
    this.render();
    this.host.repaint();
  }

  private async reply(id: string): Promise<void> {
    const box = this.el.querySelector(`[data-thread="${CSS.escape(id)}"] textarea`) as HTMLTextAreaElement | null;
    const text = box?.value.trim();
    if (!box || !text) return box?.focus();
    box.value = "";
    if (!(await this.host.commit([{ op: "comment-reply", id, text }], "reply added"))) box.value = text;
  }

  private async resolve(id: string, done: boolean): Promise<void> {
    await this.host.commit([{ op: done ? "comment-resolve" : "comment-reopen", id }], done ? "thread resolved" : "thread reopened");
    this.host.repaint();
  }
}
