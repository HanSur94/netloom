// Update PCB from Schematic (pcbnew's F8 dialog): the footprint assignments
// (CvPcb's table, each row opens the footprint browser), what the update
// would change on the board, the options, and the button that does it.

import { ApiError, BoardCreate, Command, SyncChange, SyncOptions, SyncPreview, SyncSymbol, createBoard, createPreview, syncPreview } from "../api/client";
import type { FootprintBrowser } from "./fpBrowser";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

type Kind = SyncChange["kind"];

const KINDS: [Kind, string, string][] = [
  ["add", "+", "Add"],
  ["replace", "⇄", "Replace footprint"],
  ["update", "✎", "Update"],
  ["net", "~", "Rename net"],
  ["remove", "−", "Remove"],
  ["unroute", "✕", "Routes that will be removed"],
];

export interface ChangeGroup {
  kind: Kind;
  icon: string;
  label: string;
  items: SyncChange[];
}

/** The preview's changes, one group per change type that has entries, in review order. */
export function groupChanges(changes: SyncChange[]): ChangeGroup[] {
  return KINDS.map(([kind, icon, label]) => ({ kind, icon, label, items: changes.filter((c) => c.kind === kind) })).filter((g) => g.items.length);
}

/** The review is complete when there is something to review and every shown group is ticked. */
export const allTicked = (groups: ChangeGroup[], ticked: Set<Kind>): boolean => groups.length > 0 && groups.every((g) => ticked.has(g.kind));

/** Ticks that survive a refresh: only those of groups still shown. */
export const keepTicks = (ticked: Set<Kind>, groups: ChangeGroup[]): Set<Kind> => new Set(groups.filter((g) => ticked.has(g.kind)).map((g) => g.kind));

/** The board a schematic without one gets: <stem>.kicad_pcb beside it. */
export const createTarget = (schematic: string): string => (schematic ? schematic.replace(/\.kicad_sch$/, "") + ".kicad_pcb" : "");

/** Symbols left off a new board, one line each: reference and reason. */
export const missingList = (skipped: BoardCreate["skipped"]): string[] => skipped.map((s) => `${s.ref}: ${s.reason}`);

export interface BoardSyncHost {
  /** Board file the update targets ("" when the project has none). */
  board(): string;
  /** Run the update through the PCB workspace (undoable); resolves with its result. */
  update(opts: SyncOptions): Promise<{ changes: SyncChange[]; warnings: string[] } | null>;
  /** The project's root schematic (what a new board is made from). */
  schematic(): string;
  /** A board was created: refresh the project and open it. */
  created(file: string): Promise<void>;
  /** Edit schematic symbols (footprint assignment) through the schematic workspace. */
  editSchematic(file: string, cmds: Command[], label: string): Promise<boolean>;
  toast(text: string, bad?: boolean): void;
}

export class BoardSyncDialog {
  private el: HTMLElement;
  private data: SyncPreview | null = null;
  private groups: ChangeGroup[] = [];
  private ticked = new Set<Kind>();
  private busy = false;
  private seq = 0;
  private create = false;
  private plan: BoardCreate | null = null;

  constructor(parent: HTMLElement, private host: BoardSyncHost, private browser: FootprintBrowser) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "board-sync";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg bsync" role="dialog" aria-modal="true" aria-label="Update PCB from schematic" tabindex="-1">
      <div class="dlg-head"><b>Update PCB from schematic</b><span class="sub bs-files"></span><button class="close" data-close title="Close (Esc)">×</button></div>
      <div class="bs-body"></div>
      <div class="dlg-foot">
        <label class="bs-opt"><input type="checkbox" data-opt="delete_extra" checked> Delete footprints not in the schematic</label>
        <label class="bs-opt"><input type="checkbox" data-opt="replace" checked> Replace footprints the schematic changed</label>
        <span class="spacer"></span>
        <button class="btn" data-close>Close</button><button class="btn primary" data-apply disabled>Update PCB</button>
      </div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      if (t.closest("[data-apply]")) return void this.apply();
      const pick = t.closest<HTMLElement>("[data-assign]");
      if (pick) void this.assign(Number(pick.dataset.assign));
    });
    this.el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (t.matches("[data-opt]")) void this.refresh();
      else if (t.matches("[data-tick]")) {
        if (t.checked) this.ticked.add(t.dataset.tick as Kind);
        else this.ticked.delete(t.dataset.tick as Kind);
        this.gate();
      }
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !this.browser.isOpen) {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    this.create = !this.host.board();
    this.plan = null;
    this.el.querySelectorAll<HTMLElement>(".bs-opt").forEach((o) => (o.hidden = this.create));
    const cancel = this.el.querySelector<HTMLElement>(".dlg-foot [data-close]")!;
    cancel.textContent = this.create ? "Cancel" : "Close";
    this.el.querySelector("[data-apply]")!.textContent = this.create ? "Create board" : "Update PCB";
    this.el.hidden = false;
    this.ticked.clear();
    if (this.create) {
      this.el.querySelector(".bs-files")!.textContent = createTarget(this.host.schematic());
      cancel.focus(); // Cancel is the default action
      void this.preview();
      return;
    }
    (this.el.querySelector(".dlg") as HTMLElement).focus();
    void this.refresh();
  }

  /** Create mode: what the new board would hold (nothing is written yet). */
  private async preview(): Promise<void> {
    const seq = ++this.seq;
    const body = this.el.querySelector(".bs-body") as HTMLElement;
    body.innerHTML = '<div class="sub">reading the schematic netlist…</div>';
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = true;
    try {
      const plan = await createPreview();
      if (seq !== this.seq) return;
      this.plan = plan;
      this.renderCreate();
    } catch (err) {
      if (seq === this.seq) body.innerHTML = `<div class="err">${esc(err instanceof ApiError ? err.message : err)}</div>`;
    }
  }

  private renderCreate(error = ""): void {
    const p = this.plan!;
    this.el.querySelector(".bs-files")!.textContent = p.target;
    const adds = p.changes.filter((c) => c.kind === "add").length;
    const missing = missingList(p.skipped);
    (this.el.querySelector(".bs-body") as HTMLElement).innerHTML = `
      <h3 class="bs-summary">Create <span class="mono bs-target">${esc(p.target)}</span> from ${esc(p.schematic)}?</h3>
      <div class="sub">This project has no board yet. ${adds} footprint${adds === 1 ? "" : "s"} and ${p.nets.length} net${p.nets.length === 1 ? "" : "s"} will be placed on a new board. Nothing is written until you confirm.</div>
      ${missing.length ? `<div class="bs-warnings bs-missing"><h3>${missing.length} symbol${missing.length === 1 ? "" : "s"} without a footprint (left off the board)</h3><ul>${missing.map((m) => `<li class="warn">${esc(m)}</li>`).join("")}</ul></div>` : ""}
      ${p.warnings.length ? `<div class="bs-warnings"><h3>Warnings</h3><ul>${p.warnings.map((w) => `<li class="warn">${esc(w)}</li>`).join("")}</ul></div>` : ""}
      ${error ? `<div class="err bs-error">${esc(error)}</div>` : ""}`;
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = false;
  }

  close(): void {
    this.el.hidden = true;
  }

  private opts(): SyncOptions {
    const on = (k: string) => (this.el.querySelector(`[data-opt="${k}"]`) as HTMLInputElement).checked;
    return { delete_extra: on("delete_extra"), replace: on("replace") };
  }

  private async refresh(): Promise<void> {
    const seq = ++this.seq;
    const body = this.el.querySelector(".bs-body") as HTMLElement;
    if (!this.data) body.innerHTML = '<div class="sub">reading the schematic netlist…</div>';
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = true;
    try {
      const data = await syncPreview(this.host.board(), this.opts());
      if (seq !== this.seq) return;
      this.data = data;
      this.render();
    } catch (err) {
      if (seq === this.seq) body.innerHTML = `<div class="err">${esc(err instanceof ApiError ? err.message : err)}</div>`;
    }
  }

  private render(): void {
    const d = this.data!;
    this.el.querySelector(".bs-files")!.textContent = `${d.schematic} → ${this.host.board()}`;
    const missing = d.symbols.filter((s) => !s.footprint).length;
    const rows = d.symbols.map((s, i) => `<tr class="${s.footprint ? "" : "missing"}"><td class="mono">${esc(s.ref)}</td><td>${esc(s.value)}</td>
      <td class="mono fp">${s.footprint ? esc(s.footprint) : '<span class="warn">none assigned</span>'}</td>
      <td><button class="btn small" data-assign="${i}" title="Choose a footprint for ${esc(s.ref)}">${s.footprint ? "Change…" : "Assign…"}</button></td></tr>`);
    this.groups = groupChanges(d.changes);
    this.ticked = keepTicks(this.ticked, this.groups);
    const groups = this.groups
      .map(
        (g) => `<div class="bs-group bs-${g.kind}"><h3><label><input type="checkbox" data-tick="${g.kind}"${this.ticked.has(g.kind) ? " checked" : ""} title="Confirm you reviewed: ${esc(g.label)}"><span class="bs-icon">${g.icon}</span>${g.label} <span class="sub">${g.items.length}</span></label></h3>
        <ul>${g.items.map((c) => `<li>${esc(c.text)}</li>`).join("")}</ul></div>`,
      )
      .join("");
    (this.el.querySelector(".bs-body") as HTMLElement).innerHTML = `
      <details class="bs-assign"${missing ? " open" : ""}><summary><b>Footprint assignments</b> <span class="sub">${d.symbols.length} symbols${missing ? `, <span class="warn">${missing} without a footprint</span>` : ""}</span></summary>
        <table class="bs-table">${rows.join("")}</table></details>
      <h3 class="bs-summary">${d.changes.length ? `${d.changes.length} change${d.changes.length === 1 ? "" : "s"} to the board` : "The board matches the schematic."}</h3>
      ${groups}
      ${d.warnings.length ? `<div class="bs-warnings"><h3>Warnings</h3><ul>${d.warnings.map((w) => `<li class="warn">${esc(w)}</li>`).join("")}</ul></div>` : ""}`;
    this.gate();
  }

  /** Update PCB is enabled once every shown group is ticked. */
  private gate(): void {
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = !allTicked(this.groups, this.ticked) || this.busy;
  }

  private async assign(i: number): Promise<void> {
    const sym: SyncSymbol | undefined = this.data?.symbols[i];
    if (!sym) return;
    const id = await this.browser.pick({ title: `${sym.ref}, ${sym.value}`, current: sym.footprint, filters: sym.filters, pins: sym.pins });
    if (!id || id === sym.footprint) return;
    // every unit of the symbol carries the field
    const cmds = sym.uuids.map((uuid) => ({ op: "set-fields", uuid, fields: { Footprint: id } }));
    if (await this.host.editSchematic(sym.file, cmds, `${sym.ref}: footprint ${id}`)) await this.refresh();
  }

  private async applyCreate(): Promise<void> {
    if (!this.plan) return;
    this.busy = true;
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = true;
    try {
      const out = await createBoard();
      this.close();
      this.plan = null;
      await this.host.created(out.target);
      if (out.history_warning) this.host.toast(out.history_warning, true);
    } catch (err) {
      if (this.plan) this.renderCreate(`could not create the board: ${err instanceof ApiError ? err.message : err}`);
      else this.host.toast(`board created, but opening it failed: ${err instanceof Error ? err.message : err}`, true);
    } finally {
      this.busy = false;
    }
  }

  private async apply(): Promise<void> {
    if (this.busy) return;
    if (this.create) return this.applyCreate();
    this.busy = true;
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = true;
    try {
      const out = await this.host.update(this.opts());
      if (out) {
        this.close();
        this.data = null;
        this.ticked.clear();
        if (out.warnings.length) this.host.toast(`updated with ${out.warnings.length} warning${out.warnings.length === 1 ? "" : "s"}: ${out.warnings[0]}`);
      }
    } finally {
      this.busy = false;
      if (this.isOpen && this.data) this.render();
    }
  }
}
