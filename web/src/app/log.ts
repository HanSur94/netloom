// Session log: every notice, error and agent edit the app showed, in order.
// Toasts vanish after a few seconds; this keeps them readable.

import type { BottomPanel } from "./bottomPanel";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface LogEntry {
  time: string;
  text: string;
  bad: boolean;
  /** the file an edit line belongs to */
  file?: string;
  /** this edit can be taken back (not an undo or a redo itself) */
  undoable?: boolean;
}

/** The lines that carry Undo: per file, the newest edit, as long as nothing came after it. */
export function undoRows(entries: LogEntry[]): Set<LogEntry> {
  const last = new Map<string, LogEntry>();
  for (const e of entries) if (e.file) last.set(e.file, e);
  return new Set([...last.values()].filter((e) => e.undoable));
}

const MAX = 200;

export class LogPanel {
  readonly entries: LogEntry[] = [];
  private unseenBad = false;

  /** Undo the newest edit of a file (set by the shell). */
  onUndo: (file: string) => void = () => undefined;

  constructor(private el: HTMLElement, private panel: BottomPanel) {
    el.addEventListener("click", (e) => {
      const undo = (e.target as HTMLElement).closest<HTMLElement>("[data-undo]");
      if (undo) return this.onUndo(undo.dataset.undo!);
      if ((e.target as HTMLElement).closest("[data-clear]")) {
        this.entries.length = 0;
        this.render();
      }
    });
    panel.onShow((tab) => {
      if (tab !== "log") return;
      this.unseenBad = false;
      this.render();
      this.el.scrollTop = this.el.scrollHeight; // the newest line is the last
    });
    this.render();
  }

  get isOpen(): boolean {
    return this.panel.isOpen && this.panel.tab === "log";
  }

  add(text: string, bad = false, edit?: { file: string; undoable: boolean }): void {
    const last = this.entries[this.entries.length - 1];
    if (last && last.text === text && last.bad === bad) return; // a repeated toast is one line
    this.entries.push({ time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }), text, bad, ...edit });
    if (this.entries.length > MAX) this.entries.splice(0, this.entries.length - MAX);
    if (bad && !this.isOpen) this.unseenBad = true;
    const atEnd = this.el.scrollHeight - this.el.scrollTop - this.el.clientHeight < 24;
    this.render();
    if (this.isOpen && atEnd) this.el.scrollTop = this.el.scrollHeight;
  }

  /** Any change to a file (the user's own included) ends the Undo of the lines before it. */
  invalidate(file: string): void {
    let any = false;
    for (const e of this.entries) if (e.file === file && e.undoable) { e.undoable = false; any = true; }
    if (any) this.render();
  }

  private render(): void {
    this.panel.setCount("log", this.entries.length, this.unseenBad ? "bad" : "");
    if (!this.isOpen) return;
    const undo = undoRows(this.entries);
    this.el.innerHTML = `<div class="log-head"><span class="sub">This session, oldest first</span><span class="spacer"></span>
      <button class="btn sm" data-clear type="button"${this.entries.length ? "" : " disabled"}>Clear</button></div>` +
      (this.entries.map((e) => `<div class="log-row${e.bad ? " bad" : ""}"><span class="t">${esc(e.time)}</span><span class="m">${e.bad ? "error: " : ""}${esc(e.text)}</span>${undo.has(e) ? `<button class="btn sm" type="button" data-undo="${esc(e.file)}" title="Take this edit back">Undo</button>` : ""}</div>`).join("") ||
        '<div class="sub bt-empty">Nothing yet. Notices, errors and agent edits are listed here.</div>');
  }
}
