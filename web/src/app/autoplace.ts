// Autoplace in the PCB workspace: the command and its options popover (side,
// effort, spacing, decoupling caps, connectors, only the selection), and the
// offer to grow the board when parts do not fit.

import { ApiError, pcbAutoplace, outlineGrow } from "../api/client";
import type { AutoplaceResult, PcbDocument } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface AutoplaceOptions {
  side: "" | "front" | "back" | "both";
  effort: number;
  spacing: string;
  decoupling: boolean;
  connectors: boolean;
  onlySelected: boolean;
  /** Strip placement by schematic section; unset follows the board (sections present means on). */
  bySections?: boolean;
}

export const AUTOPLACE_DEFAULTS: AutoplaceOptions = { side: "", effort: 1, spacing: "", decoupling: true, connectors: true, onlySelected: false };

/** The request for the chosen options; defaults are left out so the server's apply. */
export function autoplaceBody(o: AutoplaceOptions, selected: string[], boardHasSections = false): { body: Record<string, unknown> } | { error: string } {
  const body: Record<string, unknown> = {};
  if (o.side) body.side = o.side;
  const effort = Math.round(o.effort);
  if (!isFinite(effort) || effort < 1 || effort > 12) return { error: "effort must be 1 to 12" };
  if (effort > 1) body.effort = effort;
  if (o.spacing.trim()) {
    const n = Number(o.spacing);
    if (!isFinite(n) || n < 0 || n > 20) return { error: "spacing must be 0 to 20 mm" };
    body.spacing = n;
  }
  if (o.bySections !== undefined && o.bySections !== boardHasSections) body.by_sections = o.bySections;
  if (!o.decoupling) body.decoupling = false;
  if (!o.connectors) body.connectors = false;
  if (o.onlySelected) {
    if (!selected.length) return { error: "select the parts to place first" };
    body.only = selected;
  }
  return { body };
}

/** What a run did, in one line per fact. */
export function autoplaceSummary(r: AutoplaceResult): string[] {
  const out: string[] = [];
  const n = r.placed.length;
  out.push(n ? `${n} part${n === 1 ? "" : "s"} placed` : r.note || "nothing to place");
  if (r.connectors?.length) out.push(`on the edge: ${r.connectors.map((c) => `${c.ref} (${c.edge})`).join(", ")}`);
  if (r.decoupled?.length) out.push(`at their IC pin: ${r.decoupled.map((d) => `${d.cap} → ${d.ic}.${d.pin} (${d.gap_mm.toFixed(2)} mm)`).join(", ")}`);
  if (r.decoupling_far?.length) out.push(`further than 3 mm from their pin: ${r.decoupling_far.join(", ")}`);
  if (r.sections_failed?.length) out.push(`whole board, did not fit their strip: ${r.sections_failed.join(", ")}`);
  if (r.skipped_locked?.length) out.push(`locked, left where they are: ${r.skipped_locked.join(", ")}`);
  if (r.not_placed?.length) out.push(`no room for: ${r.not_placed.join(", ")}`);
  return out;
}

export interface AutoplaceHost {
  file(): string;
  selectedRefs(): string[];
  adopt(doc: PcbDocument, label: string): void;
  /** Number of schematic sections of the loaded board (0 when none or no board). */
  sectionCount(): number;
}

const why = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));

export class AutoplacePopover {
  private opts: AutoplaceOptions = { ...AUTOPLACE_DEFAULTS };
  private busy = false;
  /** The user's choice for By sections, valid only for the board and default it was made on. */
  private override: { file: string; def: boolean; value: boolean } | null = null;

  constructor(private el: HTMLElement, private host: AutoplaceHost) {
    el.classList.add("autoplace");
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-label", "Autoplace options");
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-close]")) this.close();
      else if (t.closest("[data-run]")) void this.run();
      else if (t.closest("[data-grow]")) void this.grow(t.closest<HTMLElement>("[data-grow]")!);
    });
    el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      e.stopPropagation();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  /** By sections as it stands: the user's choice on this board, else the board default. */
  private bySections(): boolean {
    const def = this.host.sectionCount() > 0;
    const ov = this.override;
    return ov && ov.file === this.host.file() && ov.def === def ? ov.value : def;
  }

  open(): void {
    const o = this.opts;
    const sections = this.host.sectionCount();
    const caption = sections ? `${sections} in the schematic` : "none in the schematic";
    const n = this.host.selectedRefs().length;
    this.el.innerHTML = `<div class="ap-head"><b>Autoplace</b><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <label class="ap-row">Side<select data-opt="side"><option value="">as each part is</option><option value="front">front</option><option value="back">back</option><option value="both">front, then back</option></select></label>
      <label class="ap-row">Effort<input type="number" data-opt="effort" min="1" max="12" step="1" value="${o.effort}" class="mono" title="Packing attempts from random starts; the shortest ratsnest wins"></label>
      <label class="ap-row">Spacing mm<input data-opt="spacing" inputmode="decimal" class="mono" placeholder="1.5" value="${esc(o.spacing)}" spellcheck="false"></label>
      <label class="ap-check" title="Place each schematic section in its own strip of the board"><input type="checkbox" data-opt="bySections"${this.bySections() ? " checked" : ""}> By sections <span class="sub">(${caption})</span></label>
      <label class="ap-check"><input type="checkbox" data-opt="decoupling"${o.decoupling ? " checked" : ""}> Decoupling capacitors at their IC pin</label>
      <label class="ap-check"><input type="checkbox" data-opt="connectors"${o.connectors ? " checked" : ""}> Connectors on the nearest edge</label>
      <label class="ap-check"><input type="checkbox" data-opt="onlySelected"${o.onlySelected && n ? " checked" : ""}${n ? "" : " disabled"}> Only the selected parts <span class="sub">(${n} selected)</span></label>
      <div class="ap-out" role="status" aria-live="polite"></div>
      <div class="ap-foot"><span class="sub">One undo step</span><span class="spacer"></span><button class="btn primary" data-run>Place parts</button></div>`;
    (this.el.querySelector("[data-opt=side]") as HTMLSelectElement).value = o.side;
    this.el.hidden = false;
    (this.el.querySelector("[data-run]") as HTMLElement).focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private read(): void {
    const v = (name: string) => this.el.querySelector<HTMLInputElement>(`[data-opt=${name}]`)!;
    this.opts = {
      side: v("side").value as AutoplaceOptions["side"],
      effort: Number(v("effort").value),
      spacing: v("spacing").value,
      decoupling: v("decoupling").checked,
      connectors: v("connectors").checked,
      onlySelected: v("onlySelected").checked,
    };
    const def = this.host.sectionCount() > 0;
    const value = v("bySections").checked;
    this.override = value === def ? null : { file: this.host.file(), def, value };
  }

  private out(html: string, bad = false): void {
    const el = this.el.querySelector(".ap-out") as HTMLElement;
    el.innerHTML = html;
    el.classList.toggle("bad", bad);
  }

  private setBusy(busy: boolean): void {
    this.busy = busy;
    this.el.querySelectorAll<HTMLButtonElement>("[data-run],[data-grow]").forEach((b) => (b.disabled = busy));
  }

  async run(): Promise<void> {
    if (this.busy) return;
    if (this.isOpen) this.read();
    const made = autoplaceBody({ ...this.opts, bySections: this.bySections() }, this.host.selectedRefs(), this.host.sectionCount() > 0);
    if ("error" in made) {
      if (!this.isOpen) this.open();
      return this.out(esc(made.error), true);
    }
    this.setBusy(true);
    try {
      const res = await pcbAutoplace(this.host.file(), made.body);
      const r = res.result;
      const lines = autoplaceSummary(r);
      this.host.adopt(res.document, lines[0]);
      if (!this.isOpen && (r.not_placed?.length || lines.length > 1)) this.open();
      if (this.isOpen) {
        const grow = r.not_placed?.length && r.suggested_size
          ? `<button class="btn" data-grow data-w="${r.suggested_size[0]}" data-h="${r.suggested_size[1]}">Grow board to ${r.suggested_size[0]} × ${r.suggested_size[1]} mm</button>`
          : "";
        this.out(lines.map((l) => `<div>${esc(l)}</div>`).join("") + grow, !!r.not_placed?.length);
      }
    } catch (err) {
      if (!this.isOpen) this.open();
      this.out(esc(why(err)), true);
    } finally {
      this.setBusy(false);
    }
  }

  /** Enlarge the outline to the suggested size, then place what was left. */
  private async grow(btn: HTMLElement): Promise<void> {
    if (this.busy) return;
    this.setBusy(true);
    try {
      const res = await outlineGrow(this.host.file(), Number(btn.dataset.w), Number(btn.dataset.h));
      this.host.adopt(res.document, `board grown to ${btn.dataset.w} × ${btn.dataset.h} mm`);
    } catch (err) {
      this.setBusy(false);
      return this.out(esc(why(err)), true);
    }
    this.setBusy(false);
    await this.run();
  }
}
