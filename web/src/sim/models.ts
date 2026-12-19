// Parts without a simulation model: the rules of the choice step (which
// options can be picked, when the run may continue, what is sent) and the
// lines the results pane shows about how each part was handled.

import type { ModelChoice, ModelOption, ModelPart, SimModels } from "../api/types";

export type Picks = Record<string, ModelChoice>;

/** Every option, "generate from datasheet" included, is selectable as the backend says. */
export const optionEnabled = (o: ModelOption): boolean => o.available;

export const optionTitle = (o: ModelOption): string => (optionEnabled(o) ? "" : o.reason || "not available");

/** The run may continue once every listed part has a choice that is enabled for it. */
export function canContinue(parts: ModelPart[], picks: Picks): boolean {
  return parts.length > 0 && parts.every((p) => {
    const pick = picks[p.ref];
    return !!pick && p.options.some((o) => o.id === pick && optionEnabled(o));
  });
}

/** What the run request carries: the picks for the listed parts plus the
 *  stand-ins decided earlier for this circuit (a later pick wins). */
export function choicesPayload(parts: ModelPart[], picks: Picks, remembered: Picks = {}): Picks {
  const out: Picks = { ...remembered };
  for (const p of parts) if (picks[p.ref]) out[p.ref] = picks[p.ref];
  return out;
}

/** Stand-ins are not stored in the schematic: remember them for further runs
 *  of the same circuit. An excluded part carries its flag in the file. */
export function rememberStandins(remembered: Picks, sent: Picks): Picks {
  const out: Picks = {};
  for (const [ref, pick] of Object.entries({ ...remembered, ...sent })) if (pick === "standin") out[ref] = pick;
  return out;
}

const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

/** One line per way parts were handled; nothing when no part needed a model. */
export function modelSummary(models: SimModels | undefined): string[] {
  const by = { builtin: [] as string[], standin: [] as string[], excluded: [] as string[] };
  for (const [ref, m] of Object.entries(models || {}).sort((a, b) => natural(a[0], b[0]))) {
    if (m.how === "excluded") by.excluded.push(ref);
    else by[m.how]?.push(`${ref} (${m.model}${m.note ? `; ${m.note}` : ""})`);
  }
  const out: string[] = [];
  if (by.builtin.length) out.push(`Built-in model: ${by.builtin.join(", ")}`);
  if (by.standin.length) out.push(`Ideal stand-in: ${by.standin.join(", ")}`);
  if (by.excluded.length) out.push(`Left out of the simulation: ${by.excluded.join(", ")}`);
  return out;
}

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** The rows of the choice step. */
export function choiceRows(parts: ModelPart[], picks: Picks): string {
  return parts
    .map((p) => `<tr><td class="mono">${esc(p.ref)}</td><td><span class="mono">${esc(p.value)}</span>${p.kind_label ? ` <span class="sub">${esc(p.kind_label)}</span>` : ""}</td>
      ${p.options
        .map((o) => `<td><label title="${esc(optionTitle(o))}"><input type="radio" name="sm-${esc(p.ref)}" data-ref="${esc(p.ref)}" value="${esc(o.id)}"${picks[p.ref] === o.id ? " checked" : ""}${optionEnabled(o) ? "" : " disabled"}> ${esc(o.label)}${optionEnabled(o) ? "" : ` <span class="sub">(${esc(o.id === "generate" ? optionTitle(o) : "not for this part")})</span>`}</label></td>`)
        .join("")}</tr>`)
    .join("");
}

/** The blocking step: one row per part without a model. Resolves with the
 *  picks once every part has one, or null when the user cancels. */
export class ModelChoiceDialog {
  private el: HTMLElement;
  private done: ((picks: Picks | null) => void) | null = null;
  private parts: ModelPart[] = [];
  private picks: Picks = {};

  constructor(parent: HTMLElement) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "sim-models";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg simmodels" role="dialog" aria-modal="true" aria-label="Parts without a simulation model" tabindex="-1">
      <div class="dlg-head"><b>Parts without a simulation model</b><button class="close" data-cancel title="Cancel (Esc)" aria-label="Cancel">×</button></div>
      <div class="sm-body"><div class="sub">ngspice has no model for these parts. Choose per part; nothing runs before every part has a choice.</div>
        <table class="sm-table"><thead><tr><th>Part</th><th>Value</th><th colspan="3">Simulate as</th></tr></thead><tbody></tbody></table></div>
      <div class="dlg-foot"><span class="sub">A stand-in is kept for this session; exclude writes the part's flag.</span><span class="spacer"></span>
        <button class="btn" data-cancel>Cancel</button><button class="btn primary" data-go disabled>Run</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-cancel]")) this.finish(null);
      else if (t.closest("[data-go]") && canContinue(this.parts, this.picks)) this.finish({ ...this.picks });
    });
    this.el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (!t.matches("[data-ref]") || t.disabled) return;
      this.picks[t.dataset.ref!] = t.value as ModelChoice;
      this.gate();
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.finish(null);
      e.stopPropagation();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  ask(parts: ModelPart[]): Promise<Picks | null> {
    this.finish(null); // an older question is void
    this.parts = parts;
    this.picks = {};
    (this.el.querySelector("tbody") as HTMLElement).innerHTML = choiceRows(parts, this.picks);
    this.gate();
    this.el.hidden = false;
    (this.el.querySelector(".dlg") as HTMLElement).focus();
    return new Promise((resolve) => (this.done = resolve));
  }

  private gate(): void {
    (this.el.querySelector("[data-go]") as HTMLButtonElement).disabled = !canContinue(this.parts, this.picks);
  }

  private finish(picks: Picks | null): void {
    this.el.hidden = true;
    const done = this.done;
    this.done = null;
    done?.(picks);
  }
}
