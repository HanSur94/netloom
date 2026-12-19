// Autosave of unsaved work and its recovery after a crash or restart.
//
// Schematic and board edits are written to their file with every command, so
// they are never unsaved. Text and drawings still being edited before Save -
// a simulation deck, a symbol or footprint in the library editor - are sent
// to the server as drafts shortly after each change and kept under
// .netloom/autosave/. On start the app offers the drafts that are newer than
// their saved file: Restore opens the editor with the draft, Discard deletes it.

import { clearDraft, getDraft, listDrafts, putDraft } from "../api/client";
import type { Draft } from "../api/client";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type DraftKind = "sim" | "symbol" | "footprint";

export const DRAFT_DELAY = 2500; // ms after the last change
export const DRAFT_LABEL: Record<string, string> = { sim: "Simulation deck", symbol: "Symbol", footprint: "Footprint", partgen: "Part draft" };

/** "12 lines, 3 differ from the saved file" */
export function textSummary(text: string, saved: string): string {
  const a = text.split("\n");
  const b = saved.split("\n");
  let differ = Math.abs(a.length - b.length);
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) differ++;
  return `${a.length} line${a.length === 1 ? "" : "s"}, ${differ} differ${differ === 1 ? "s" : ""} from the saved file`;
}

/** "3 minutes ago" for a unix time in seconds. */
export function ago(ts: number, now = Date.now() / 1000): string {
  const s = Math.max(0, Math.round(now - ts));
  if (s < 90) return "a moment ago";
  if (s < 3600) return `${Math.round(s / 60)} minutes ago`;
  if (s < 86400) return `${Math.round(s / 3600)} hour${Math.round(s / 3600) === 1 ? "" : "s"} ago`;
  return `${Math.round(s / 86400)} day${Math.round(s / 86400) === 1 ? "" : "s"} ago`;
}

/** One draft slot of an editor: change() after every edit, saved() after a normal save. */
// While a BoardRepo preview is open nothing may be written into the project, drafts included.
let draftsPaused = false;
export const setDraftsPaused = (paused: boolean): void => {
  draftsPaused = paused;
};

export class DraftSlot {
  private timer = 0;
  private name = "";

  constructor(private kind: DraftKind, private delay = DRAFT_DELAY) {}

  /** Something changed: write the draft soon. `get` is read when the write happens. */
  change(name: string, get: () => { data: unknown; file?: string; summary?: string }): void {
    if (!name) return;
    if (this.name && this.name !== name) this.flushOld();
    this.name = name;
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => {
      this.timer = 0;
      if (draftsPaused) return;
      void putDraft({ kind: this.kind, name, ...get() }).catch(() => undefined);
    }, this.delay);
  }

  /** The work was saved (or thrown away): remove the draft. */
  saved(name = this.name): void {
    clearTimeout(this.timer);
    this.timer = 0;
    if (name && !draftsPaused) void clearDraft(this.kind, name).catch(() => undefined);
    if (name === this.name) this.name = "";
  }

  private flushOld(): void {
    clearTimeout(this.timer);
    this.timer = 0;
  }
}

export interface RecoveryHost {
  /** Open the editor of this draft with its data; false when it could not be shown. */
  restore(draft: Draft): Promise<boolean>;
  toast(text: string, bad?: boolean): void;
}

/** The dialog that offers drafts found on start. */
export class RecoveryDialog {
  private el: HTMLElement;
  private drafts: Draft[] = [];

  constructor(parent: HTMLElement, private host: RecoveryHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "recovery";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg recov" role="dialog" aria-modal="true" aria-label="Recover unsaved work" tabindex="-1">
      <div class="dlg-head"><b>Recover unsaved work</b><button class="close" data-close title="Decide later (Esc)">×</button></div>
      <div class="rc-body"></div>
      <div class="dlg-foot"><span class="sub">Found in .netloom/autosave. Your saved files are untouched.</span><span class="spacer"></span><button class="btn" data-close>Later</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      const row = t.closest<HTMLElement>("[data-draft]");
      const act = t.closest<HTMLElement>("[data-rc]")?.dataset.rc;
      if (row && act) void this.act(Number(row.dataset.draft), act);
    });
    this.el.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") this.close();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /** Ask the server for drafts; show the dialog when there are any. */
  async check(): Promise<number> {
    try {
      this.drafts = (await listDrafts()).drafts.filter((d) => d.kind in DRAFT_LABEL);
    } catch {
      this.drafts = [];
    }
    if (this.drafts.length) {
      this.el.hidden = false;
      this.render();
      (this.el.querySelector(".dlg") as HTMLElement).focus();
    }
    return this.drafts.length;
  }

  close(): void {
    this.el.hidden = true;
  }

  private render(): void {
    (this.el.querySelector(".rc-body") as HTMLElement).innerHTML = this.drafts.length
      ? this.drafts
          .map((d, i) => `<div class="rc-row" data-draft="${i}"><div><b>${esc(DRAFT_LABEL[d.kind] ?? d.kind)}</b> <span class="mono">${esc(d.name)}</span>
            <div class="sub">autosaved ${esc(ago(d.ts))}${d.saved === null ? ", never saved" : ", newer than the saved file"}${d.summary ? `, ${esc(d.summary)}` : ""}</div></div>
            <span class="rc-acts"><button class="btn small" data-rc="discard">Discard</button><button class="btn small primary" data-rc="restore">Restore</button></span></div>`)
          .join("")
      : '<p class="sub">Nothing left to recover.</p>';
  }

  private async act(i: number, what: string): Promise<void> {
    const d = this.drafts[i];
    if (!d) return;
    if (what === "restore") {
      try {
        const full = await getDraft(d.kind, d.name);
        if (!(await this.host.restore(full))) return this.host.toast(`could not open ${d.name}`, true);
        this.host.toast(`restored the unsaved ${(DRAFT_LABEL[d.kind] ?? d.kind).toLowerCase()} ${d.name}: Save keeps it`);
        this.drafts.splice(i, 1);
        this.close();
        return;
      } catch (err) {
        return this.host.toast(`recovery: ${err instanceof Error ? err.message : err}`, true);
      }
    }
    await clearDraft(d.kind, d.name).catch(() => undefined);
    this.drafts.splice(i, 1);
    if (!this.drafts.length) this.close();
    else this.render();
  }
}
