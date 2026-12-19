// ERC / DRC results panel: kicad-cli violations, click to jump to one.

import type { CheckResult, Pt, ReturnPathResponse, Violation } from "../api/types";
import { announce } from "./bottomPanel";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type FindingAct = "flag" | "route" | "agent";

/** The one action a finding offers: a direct fix where there is one, else the agent. */
export function findingAction(kind: string, v: Violation): { act: FindingAct; label: string; title: string } {
  if (kind === "ERC" && v.type === "power_pin_not_driven")
    return { act: "flag", label: "Add power flag", title: "Place a PWR_FLAG on this pin (one undo step)" };
  if (kind === "DRC" && v.type === "unconnected_items")
    return { act: "route", label: "Route", title: "Go there with the Route tool" };
  return { act: "agent", label: "Fix with agent", title: "Send this finding to the agent" };
}

/** What the agent is asked for one finding. */
export function findingPrompt(kind: string, file: string, v: Violation): string {
  const where = v.items.map((i) => i.description).filter(Boolean).join("; ");
  return `Fix this ${kind} ${v.severity} in ${file}: ${v.description}${where ? ` (${where})` : ""}. Tell me what you changed.`;
}

/** Error count per net name for a DRC result: every error whose text names the net in [brackets]; a net counts once per violation. */
export function netsWithErrors(last: { res: CheckResult; kind: string } | null): Map<string, number> {
  const out = new Map<string, number>();
  if (!last || last.kind !== "DRC") return out;
  for (const v of last.res.violations) {
    if (v.severity !== "error") continue;
    const names = new Set<string>();
    for (const text of [v.description, ...v.items.map((i) => i.description)])
      for (const m of String(text ?? "").matchAll(/\[([^\]]+)\]/g)) names.add(m[1]!);
    for (const n of names) out.set(n, (out.get(n) ?? 0) + 1);
  }
  return out;
}

/** The return-path response in the shape the panel draws (pos {x,y} becomes [x,y]). */
export function returnPathResult(r: ReturnPathResponse): CheckResult {
  return {
    violations: r.violations.map((v) => ({
      group: "", type: v.type, severity: v.severity, description: v.description,
      items: v.items.map((i) => ({ description: i.description, pos: i.pos ? [i.pos.x, i.pos.y] as [number, number] : [null, null] as [null, null] })),
    })),
    errors: r.counts.error, warnings: r.counts.warning, message: r.message,
  };
}

const RETURN_PATH = "Return path";
const NOTE_ICON = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4a8 8 0 1 0 0 16a8 8 0 0 0 0-16zM12 11v5M12 8h.01"/></svg>';

export class ChecksPanel {
  private shown: Violation[] = [];
  private markers: { at: Pt; severity: string }[] = [];
  private last: { res: CheckResult; kind: string } | null = null; // what × hid, so the agent tag can bring it back

  constructor(
    private el: HTMLElement,
    private onFocus: (at: Pt | null, markers: { at: Pt; severity: string }[]) => void,
    private onParity?: () => void, // board vs schematic issues: offer Update PCB
    private onAct?: (act: FindingAct, v: Violation, at: Pt | null) => void,
  ) {
    el.addEventListener("click", (e) => {
      const act = (e.target as HTMLElement).closest<HTMLElement>("[data-act]");
      if (act) {
        const row = act.closest<HTMLElement>("[data-i]")!;
        const v = this.shown[Number(row.dataset.i)];
        if (v) this.onAct?.(act.dataset.act as FindingAct, v, row.dataset.x ? [Number(row.dataset.x), Number(row.dataset.y)] : null);
        return;
      }
      if ((e.target as HTMLElement).closest("[data-parity]")) {
        this.onParity?.();
        return;
      }
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-x]");
      if ((e.target as HTMLElement).closest("[data-close]")) {
        this.close();
        return;
      }
      if (t) this.onFocus([Number(t.dataset.x), Number(t.dataset.y)], this.markers);
    });
  }

  /** Called whenever the result on show changes (a run starts, ends, is closed or reopened). */
  onChange?: () => void;

  /** Error counts per net of the result on show (empty for ERC, none, or a closed pane). */
  netErrors(): Map<string, number> {
    return this.el.hidden ? new Map() : netsWithErrors(this.last);
  }

  running(kind: string, what = "running kicad-cli…"): void {
    this.last = null;
    this.el.hidden = false;
    this.el.innerHTML = `<div class="ck-head"><b>${kind}</b> ${kind === RETURN_PATH ? "running return-path check…" : what}</div>`;
    announce(this.el, true);
    this.onChange?.();
  }

  fail(message: string): void {
    this.last = null;
    this.el.hidden = false;
    this.el.innerHTML = `<div class="ck-head bad"><b>check failed</b><button class="btn sm ck-clear" data-close type="button">Clear</button></div><div class="sub">${esc(message)}</div>`;
    announce(this.el, true);
    this.onChange?.();
  }

  /** Hide the pane and drop its results (a different file, a competing panel). */
  clear(): void {
    this.last = null;
    this.close();
  }

  /** Hide the pane but keep the results for reopen(). */
  private close(): void {
    const was = !this.el.hidden;
    this.el.hidden = true;
    this.markers = [];
    this.shown = [];
    delete this.el.dataset.ran;
    this.onFocus(null, []);
    if (was) announce(this.el, false);
    this.onChange?.();
  }

  /** Show the pane again with its last results; no-op when it is open or holds none. Never runs a check. */
  reopen(): void {
    if (this.el.hidden && this.last) this.show(this.last.res, this.last.kind);
  }

  show(res: CheckResult, kind: string): void {
    this.last = { res, kind };
    this.markers = [];
    this.shown = res.violations;
    Object.assign(this.el.dataset, { kind, ran: String(Date.now()), errors: String(res.errors), warnings: String(res.warnings) });
    const rows = res.violations.map((v, i) => {
      const pos = v.items.find((i) => i.pos[0] !== null && i.pos[1] !== null)?.pos;
      if (pos && v.severity !== "info") this.markers.push({ at: [pos[0]!, pos[1]!], severity: v.severity });
      const where = pos ? `data-x="${pos[0]}" data-y="${pos[1]}"` : "";
      const a = this.onAct ? findingAction(kind, v) : null;
      return `<div class="ck-row ${esc(v.severity)}" data-i="${i}" ${where}><span class="sev">${esc(v.severity)}</span>
        <div><div>${esc(v.description)}</div><div class="sub">${v.items.map((i) => esc(i.description)).join("<br>")}</div></div>
        ${a ? `<button class="btn sm ck-act" type="button" data-act="${a.act}" title="${esc(a.title)}">${esc(a.label)}</button>` : ""}</div>`;
    });
    if (kind === RETURN_PATH && !rows.length) {
      // nothing was analysed (no fast nets, no zones...): say so, never "clean"
      this.el.hidden = false;
      this.el.innerHTML = `<div class="ck-head info"><b>${kind}</b> <span class="sub">nothing checked</span>
        <button class="btn sm ck-clear" data-close type="button" title="Remove this result">Clear</button></div>
        <div class="ck-note">${NOTE_ICON}<span>${esc(res.message || "The return-path check found nothing to analyse on this board.")}</span></div>`;
      this.onFocus(null, this.markers);
      announce(this.el, true);
      return;
    }
    const parity = res.violations.filter((v) => v.group === "schematic_parity").length;
    this.el.hidden = false;
    this.el.innerHTML = `<div class="ck-head ${res.errors ? "bad" : "ok"}"><b>${kind}</b> ${res.errors} errors, ${res.warnings} warnings
      <button class="btn sm ck-clear" data-close type="button" title="Remove this result and its markers">Clear</button></div>
      ${res.message ? `<div class="ck-note"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg><span>${esc(res.message)}</span></div>` : ""}
      ${parity && this.onParity ? `<div class="ck-parity"><span>${parity} difference${parity === 1 ? "" : "s"} from the schematic</span><button class="btn small" data-parity>Update PCB from schematic…</button></div>` : ""}
      ${rows.join("") || '<div class="sub">clean — no violations</div>'}`;
    this.onFocus(null, this.markers);
    announce(this.el, true);
    this.onChange?.();
  }
}
