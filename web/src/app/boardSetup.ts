// Board Setup dialog (PCB workspace): design-rule minimums with fab presets,
// net classes with their nets, and the layer count, stackup, mask and paste
// settings. Save sends only what was changed.

import { ApiError, calc, getBoardSetup, saveBoardSetup } from "../api/client";
import type { BoardSetup, CalcResponse, PcbDocument, SetupClass, StackRow } from "../api/types";
import type { DiffPairSpec } from "../pcb/pair";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const RULE_LABELS: [string, string][] = [
  ["min_clearance", "Minimum clearance"],
  ["min_track_width", "Minimum track width"],
  ["min_via_diameter", "Minimum via diameter"],
  ["min_via_drill", "Minimum via drill"],
  ["min_annular_width", "Minimum annular ring"],
  ["min_hole_to_hole", "Minimum hole to hole"],
  ["min_hole_clearance", "Minimum hole clearance"],
  ["min_copper_edge_clearance", "Minimum copper to edge"],
];
export const CLASS_COLS: [keyof SetupClass & string, string][] = [
  ["clearance", "Clearance"], ["track_width", "Track"], ["via_diameter", "Via Ø"], ["via_drill", "Via drill"],
  ["diff_pair_width", "DP width"], ["diff_pair_gap", "DP gap"],
];
/** The copper layer counts the dialog (and the backend) can switch between. */
export const LAYER_COUNTS = [2, 4, 6, 8];
export const MASK_LABELS: [string, string][] = [
  ["pad_to_mask_clearance", "Mask clearance"],
  ["solder_mask_min_width", "Mask minimum web"],
  ["pad_to_paste_clearance", "Paste clearance"],
  ["pad_to_paste_clearance_ratio", "Paste clearance ratio"],
];

/** What the dialog's inputs hold, as text (nothing is parsed before Save). */
export interface SetupForm {
  rules: Record<string, string>;
  classes: { name: string; nets: string; fast: boolean; values: Record<string, string> }[];
  layers: number;
  stackup: { name: string; thickness: string; material: string; epsilon_r: string }[];
  mask: Record<string, string>;
  /** the confirmed pairs, as the dialog holds them (limits as text) */
  pairs: PairForm[];
}

export interface PairForm { base: string; positive: string | null; negative: string | null; uncoupled: string; skew: string }
/** One row of the Differential pairs table. */
export interface PairRow extends PairForm { confirmed: boolean; gap: number | null }

export const PAIR_DEFAULTS = { uncoupled_max: 5, skew_max: 0.5 };

/** The server's list of what changed, in the dialog's words. */
export function changedText(changed: string[], pairs: string[] = []): string {
  const rules = changed.filter((c) => RULE_LABELS.some(([k]) => k === c));
  const rest = [...changed.filter((c) => !rules.includes(c) && !(c === "diff_pairs" && pairs.length)), ...pairs].map((c) => (c === "classes" ? "net classes" : c));
  const parts = [...(rules.length ? [`${rules.length} rule${rules.length === 1 ? "" : "s"}`] : []), ...rest];
  return parts.join(", ") || "nothing changed";
}

export const parseNets = (text: string): string[] => [...new Set(text.split(/[\s,;]+/).filter(Boolean))];

const numOf = (text: string, what: string): number | string => {
  const t = text.trim();
  const n = Number(t);
  return t === "" || !isFinite(n) ? `${what} must be a number` : n;
};

const globRe = (p: string) => new RegExp("^" + p.replace(/[.+^$(){}|\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".") + "$");

/** The net class a pair's gap comes from: the one whose patterns match the positive net, else Default. */
export function pairClass(s: BoardSetup, net: string | null): SetupClass | undefined {
  const hit = net === null ? undefined : s.classes.find((c) => c.name !== "Default" && c.nets.some((p) => globRe(p).test(net)));
  return hit ?? s.classes.find((c) => c.name === "Default");
}
export const pairGap = (s: BoardSetup, net: string | null): number | null => pairClass(s, net)?.diff_pair_gap ?? null;

/** The confirmed pairs as the route tool lays them down: width from the class of the positive net
    (diff_pair_width, else track_width), gap the pair's own stored one (as the Board setup shows and the .dru rule checks), else that class's. */
export function editorPairs(s: BoardSetup): DiffPairSpec[] {
  const out: DiffPairSpec[] = [];
  for (const c of s.diff_pairs?.confirmed ?? []) {
    if (!c.positive || !c.negative) continue;
    const cls = pairClass(s, c.positive);
    const gap = c.gap ?? pairGap(s, c.positive);
    if (gap === null || !cls) continue;
    out.push({ base: c.base, positive: c.positive, negative: c.negative, width: cls.diff_pair_width || cls.track_width, gap });
  }
  return out;
}

const limitText = (v: number | null | undefined, fallback: number) => String(v ?? fallback);

/** The table rows: confirmed pairs first, then the detected ones that are not confirmed, each by base name. */
export function pairRows(s: BoardSetup, form: SetupForm): PairRow[] {
  const byBase = (a: PairRow, b: PairRow) => (a.base < b.base ? -1 : a.base > b.base ? 1 : 0);
  const was = new Map((s.diff_pairs?.confirmed ?? []).map((c) => [c.base, c]));
  const confirmed = form.pairs.map((p) => ({ ...p, confirmed: true, gap: was.get(p.base)?.gap ?? pairGap(s, p.positive) }));
  const open = (s.diff_pairs?.candidates ?? [])
    .filter((c) => !form.pairs.some((p) => p.base === c.base))
    .map((c) => ({ ...newPair(c), confirmed: false, gap: pairGap(s, c.positive) }));
  return [...confirmed.sort(byBase), ...open.sort(byBase)];
}

/** A detected pair as a confirmed one with the default limits. */
export const newPair = (c: { base: string; positive: string; negative: string }): PairForm => ({
  base: c.base, positive: c.positive, negative: c.negative, uncoupled: String(PAIR_DEFAULTS.uncoupled_max), skew: String(PAIR_DEFAULTS.skew_max),
});

type PairChange = { base: string; what: "confirmed" | "limits changed" | "removed" };
/** The pairs that were confirmed, changed or removed against what the backend had. */
function pairChanges(before: BoardSetup, pairs: PairForm[]): PairChange[] {
  const was = formOf(before).pairs;
  const out: PairChange[] = [];
  for (const p of pairs) {
    const old = was.find((w) => w.base === p.base);
    if (!old) out.push({ base: p.base, what: "confirmed" });
    else if (Number(old.uncoupled) !== Number(p.uncoupled) || Number(old.skew) !== Number(p.skew)) out.push({ base: p.base, what: "limits changed" });
  }
  for (const w of was) if (!pairs.some((p) => p.base === w.base)) out.push({ base: w.base, what: "removed" });
  return out;
}

/** The saved summary's words for the pairs that changed. */
export const pairsChangedText = (before: BoardSetup, pairs: PairForm[]): string[] => pairChanges(before, pairs).map((c) => `diff pair ${c.base} ${c.what}`);

export function formOf(s: BoardSetup): SetupForm {
  return {
    pairs: (s.diff_pairs?.confirmed ?? []).map((c) => ({ base: c.base, positive: c.positive, negative: c.negative, uncoupled: limitText(c.uncoupled_max, PAIR_DEFAULTS.uncoupled_max), skew: limitText(c.skew_max, PAIR_DEFAULTS.skew_max) })),
    rules: Object.fromEntries(RULE_LABELS.map(([k]) => [k, String(s.rules[k] ?? "")])),
    classes: s.classes.map((c) => ({ name: c.name, nets: c.nets.join(", "), fast: c.fast === true, values: Object.fromEntries(CLASS_COLS.map(([k]) => [k, String(c[k] ?? "")])) })),
    layers: s.layers.count,
    stackup: s.stackup.map((r) => ({ name: r.name, thickness: r.thickness === undefined ? "" : String(r.thickness), material: r.material ?? "", epsilon_r: r.epsilon_r === undefined ? "" : String(r.epsilon_r) })),
    mask: Object.fromEntries(MASK_LABELS.map(([k]) => [k, String(s.mask[k] ?? 0)])),
  };
}

/** The patch that turns `before` into the form: only what differs. */
export function setupPatch(before: BoardSetup, form: SetupForm, preset = ""): { patch: Record<string, unknown> | null } | { error: string } {
  const patch: Record<string, unknown> = {};
  // the fab preset travels with the patch: the server writes its fab rules into the .kicad_dru
  if (preset) patch.preset = preset;
  const rules: Record<string, number> = {};
  for (const [key, label] of RULE_LABELS) {
    const n = numOf(form.rules[key] ?? "", label);
    if (typeof n === "string") return { error: n };
    // with a preset the server loads its values first, so every rule the form shows is sent and wins over them
    if (preset || n !== before.rules[key]) rules[key] = n;
  }
  if (Object.keys(rules).length) patch.rules = rules;

  const classes: SetupClass[] = [];
  for (const row of form.classes) {
    const name = row.name.trim();
    if (!name) return { error: "every net class needs a name" };
    const c = { name, nets: name === "Default" ? [] : parseNets(row.nets) } as SetupClass;
    for (const [key, label] of CLASS_COLS) {
      const n = numOf(row.values[key] ?? "", `${name}: ${label}`);
      if (typeof n === "string") return { error: n };
      (c as unknown as Record<string, number>)[key] = n;
    }
    c.fast = row.fast === true;
    classes.push(c);
  }
  if (new Set(classes.map((c) => c.name)).size !== classes.length) return { error: "two net classes have the same name" };
  if (JSON.stringify(classes) !== JSON.stringify(before.classes.map((c) => ({ name: c.name, nets: c.nets, ...Object.fromEntries(CLASS_COLS.map(([k]) => [k, c[k]])), fast: c.fast === true })))) patch.classes = classes;

  if (form.layers !== before.layers.count) patch.layers = form.layers;
  else {
    const rows: Partial<StackRow>[] = [];
    for (const [i, row] of form.stackup.entries()) {
      const was = before.stackup[i];
      if (!was) continue;
      const one: Partial<StackRow> = { name: row.name };
      if (row.thickness.trim() !== "" || was.thickness !== undefined) {
        const n = numOf(row.thickness, `${row.name}: thickness`);
        if (typeof n === "string") return { error: n };
        if (n !== was.thickness) one.thickness = n;
      }
      if (row.epsilon_r.trim() !== "" || was.epsilon_r !== undefined) {
        const n = numOf(row.epsilon_r, `${row.name}: εr`);
        if (typeof n === "string") return { error: n };
        if (n !== was.epsilon_r) one.epsilon_r = n;
      }
      if (row.material.trim() !== (was.material ?? "") && row.material.trim()) one.material = row.material.trim();
      if (Object.keys(one).length > 1) rows.push(one);
    }
    if (rows.length) patch.stackup = rows;
  }

  const mask: Record<string, number> = {};
  for (const [key, label] of MASK_LABELS) {
    const n = numOf(form.mask[key] ?? "", label);
    if (typeof n === "string") return { error: n };
    if (n !== (before.mask[key] ?? 0)) mask[key] = n;
  }
  if (Object.keys(mask).length) patch.mask = mask;

  const limits: { base: string; positive: string | null; negative: string | null; uncoupled_max: number; skew_max: number }[] = [];
  for (const p of form.pairs) {
    const u = numOf(p.uncoupled, `Diff pair ${p.base}: uncoupled max`);
    if (typeof u === "string") return { error: u };
    const k = numOf(p.skew, `Diff pair ${p.base}: skew max`);
    if (typeof k === "string") return { error: k };
    limits.push({ base: p.base, positive: p.positive, negative: p.negative, uncoupled_max: u, skew_max: k });
  }
  if (pairChanges(before, form.pairs).length) patch.pairs = limits;
  return { patch: Object.keys(patch).length ? patch : null };
}

/** The board's outer copper layer: the first copper row of the stackup. */
const outerCopper = (s: BoardSetup) => s.stackup.find((r) => r.type === "copper");

/** The copper thickness in µm the track-width prompt starts with: the outer copper layer's (mm in the stackup), else 35. */
export function defaultCopperUm(s: BoardSetup): number {
  const t = outerCopper(s)?.thickness;
  return typeof t === "number" && t > 0 ? Number((t * 1000).toFixed(3)) : 35;
}

/** A calc answer as the Track field's text (two decimals), or the error to show. */
export function trackFromCalc(out: CalcResponse | Error): { text: string } | { error: string } {
  if (out instanceof Error) return { error: out instanceof ApiError && out.status === 0 ? "Server not reachable" : out.message };
  if (!out.ok) return { error: String(out.error ?? "calculation failed") };
  return { text: out.value.toFixed(2) };
}

const ZAP = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/></svg>';

/** A finite number from input text, else null (the backend then answers with its error). */
const numOrNull = (raw: string): number | null => {
  const t = raw.trim();
  const n = Number(t);
  return t === "" || !isFinite(n) ? null : n;
};

export interface BoardSetupHost {
  file(): string;
  adopt(doc: PcbDocument, label: string): void;
  toast(text: string, bad?: boolean): void;
  /** the setup answer of a successful save */
  setupSaved(setup: BoardSetup): void;
}

/** Saves the patch, then hands the document and the new setup to the host. */
export async function commitSetup(host: BoardSetupHost, before: BoardSetup, form: SetupForm, preset = ""): Promise<{ setup: BoardSetup; text: string } | { error: string } | null> {
  const made = setupPatch(before, form, preset);
  if ("error" in made) return { error: made.error };
  if (!made.patch) return null;
  const pairsText = pairsChangedText(before, form.pairs);
  const out = await saveBoardSetup(host.file(), made.patch);
  const text = changedText(out.result.changed, pairsText);
  host.adopt(out.document, `board setup saved: ${text}`);
  host.setupSaved(out.setup);
  host.toast(`Board setup saved: ${text}`);
  return { setup: out.setup, text };
}

type Tab = "rules" | "classes" | "stackup" | "pairs";
const why = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));

export class BoardSetupDialog {
  private el: HTMLElement;
  private tab: Tab = "rules";
  private setup: BoardSetup | null = null;
  private form: SetupForm | null = null;
  private busy = false;
  private preset = "";
  /** the class row whose "From current…" prompt is open, with its copper and the last-used numbers */
  private calcRow: number | null = null;
  private calcCopper = 35;
  private calcLast = { current_a: "2", rise_k: "10" };
  private calcBusy = false;
  /** bumped whenever the prompt goes away, so a late answer is dropped */
  private calcToken = 0;

  constructor(parent: HTMLElement, private host: BoardSetupHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "board-setup";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg bsetup" role="dialog" aria-modal="true" aria-label="Board setup" tabindex="-1">
      <div class="dlg-head"><b>Board setup</b><span class="sub bs-file"></span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="seg bsu-tabs" role="tablist"><button role="tab" data-tab="rules">Rules</button><button role="tab" data-tab="classes">Net classes</button><button role="tab" data-tab="stackup">Stackup</button><button role="tab" data-tab="pairs">Diff pairs</button></div>
      <div class="bsu-body"></div>
      <div class="bsu-msg" role="status" aria-live="polite"></div>
      <div class="dlg-foot"><span class="sub">Rules and net classes are saved in the project file, layers and stackup in the board.</span><span class="spacer"></span>
        <button class="btn" data-close>Cancel</button><button class="btn primary" data-save>Save</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      const tab = t.closest<HTMLElement>("[data-tab]");
      if (tab) return this.show(tab.dataset.tab as Tab);
      if (t.closest("[data-save]")) return void this.save();
      if (t.closest("[data-fill]")) return this.fill();
      const from = t.closest<HTMLElement>("[data-from-current]");
      if (from) return this.openCalc(Number(from.dataset.fromCurrent));
      if (t.closest("[data-calc-cancel]")) return this.closeCalc(true);
      if (t.closest("[data-calc-run]")) return void this.runCalc();
      if (t.closest("[data-add-class]")) {
        this.read();
        const d = this.form!.classes[0];
        this.form!.classes.push({ name: "", nets: "", fast: false, values: { ...d.values } });
        this.render();
        const rows = this.el.querySelectorAll<HTMLInputElement>("[data-class-name]");
        return rows[rows.length - 1]?.focus();
      }
      const conf = t.closest<HTMLElement>("[data-confirm-pair]");
      if (conf) {
        this.read();
        const base = conf.dataset.confirmPair!;
        const c = this.setup!.diff_pairs?.candidates.find((x) => x.base === base);
        if (c) this.form!.pairs.push(newPair(c));
        this.render();
        return this.pairInput(base)?.focus();
      }
      const rm = t.closest<HTMLElement>("[data-remove-pair]");
      if (rm) {
        this.read();
        const at = pairRows(this.setup!, this.form!).findIndex((r) => r.base === rm.dataset.removePair);
        this.form!.pairs = this.form!.pairs.filter((p) => p.base !== rm.dataset.removePair);
        this.render();
        const rows = [...this.el.querySelectorAll<HTMLElement>("[data-pair-row]")];
        const next = rows[Math.min(at, rows.length - 1)]?.querySelector<HTMLElement>("input, button");
        return (next ?? this.el.querySelector<HTMLElement>('[data-tab="pairs"]'))?.focus();
      }
      const del = t.closest<HTMLElement>("[data-del-class]");
      if (del) {
        this.read();
        this.calcRow = null;
        this.calcToken++;
        this.form!.classes.splice(Number(del.dataset.delClass), 1);
        this.render();
      }
    });
    this.el.addEventListener("keydown", (e) => {
      const inPrompt = (e.target as HTMLElement).closest(".bsu-calc-row");
      if (e.key === "Escape") {
        if (inPrompt) this.closeCalc(true);
        else this.close();
      } else if (e.key === "Enter" && inPrompt && (e.target as HTMLElement).matches("input")) {
        e.preventDefault();
        void this.runCalc();
      }
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  async open(): Promise<void> {
    this.preset = "";
    this.el.hidden = false;
    this.setup = null;
    this.form = null;
    this.msg("");
    (this.el.querySelector(".bs-file") as HTMLElement).textContent = this.host.file();
    (this.el.querySelector(".bsu-body") as HTMLElement).innerHTML = '<div class="sub">loading…</div>';
    (this.el.querySelector(".dlg") as HTMLElement).focus();
    try {
      this.setup = (await getBoardSetup(this.host.file())).setup;
    } catch (err) {
      (this.el.querySelector(".bsu-body") as HTMLElement).innerHTML = "";
      return this.msg(why(err), true);
    }
    this.form = formOf(this.setup);
    this.render();
  }

  close(): void {
    this.el.hidden = true;
    this.calcRow = null;
    this.calcToken++;
  }

  /** Show the "From current…" prompt under class row `i` (one at a time); typed edits stay. */
  private openCalc(i: number): void {
    if (!this.form || !this.setup) return;
    this.read();
    this.calcRow = i;
    this.calcCopper = defaultCopperUm(this.setup);
    this.calcBusy = false;
    this.calcToken++;
    this.render();
    this.el.querySelector<HTMLInputElement>('[data-calc="current_a"]')?.focus();
  }

  /** Remove the prompt without touching the form; the answer still in flight is dropped. */
  private closeCalc(refocus = false): void {
    const i = this.calcRow;
    if (i === null) return;
    this.read();
    this.calcRow = null;
    this.calcBusy = false;
    this.calcToken++;
    this.render();
    if (refocus) this.el.querySelector<HTMLElement>(`[data-from-current="${i}"]`)?.focus();
  }

  private calcError(text: string): void {
    const el = this.el.querySelector<HTMLElement>(".bsu-calc-err");
    if (!el) return;
    el.textContent = text;
    el.hidden = text === "";
  }

  private async runCalc(): Promise<void> {
    const i = this.calcRow;
    if (i === null || this.calcBusy || !this.form) return;
    const get = (k: string) => this.el.querySelector<HTMLInputElement>(`[data-calc="${k}"]`)?.value ?? "";
    const typed = { current_a: get("current_a"), rise_k: get("rise_k"), copper_um: get("copper_um") };
    this.calcLast = { current_a: typed.current_a, rise_k: typed.rise_k };
    const token = ++this.calcToken;
    const run = this.el.querySelector<HTMLElement>("[data-calc-run]");
    this.calcBusy = true;
    this.calcError("");
    run?.setAttribute("aria-disabled", "true");
    run?.classList.add("busy");
    if (run) run.textContent = "Calculating…";
    let out: CalcResponse | Error;
    try {
      out = await calc({ kind: "trace-width", current_a: numOrNull(typed.current_a), rise_k: numOrNull(typed.rise_k), copper_um: numOrNull(typed.copper_um), internal: false });
    } catch (err) {
      out = err instanceof Error ? err : new Error(String(err));
    }
    if (token !== this.calcToken) return; // cancelled, another prompt, or the dialog closed meanwhile
    this.calcBusy = false;
    const made = trackFromCalc(out);
    if ("error" in made) {
      run?.removeAttribute("aria-disabled");
      run?.classList.remove("busy");
      if (run) run.textContent = "Set track width";
      return this.calcError(made.error);
    }
    this.read();
    const row = this.form.classes[i];
    this.calcRow = null;
    this.calcToken++;
    if (row) row.values.track_width = made.text;
    this.render();
    this.el.querySelectorAll<HTMLInputElement>('[data-col="track_width"]')[i]?.focus();
    this.msg(`${row?.name.trim() || "new class"}: track width ${made.text} mm from ${typed.current_a.trim()} A, ${typed.rise_k.trim()} K, ${typed.copper_um.trim()} µm (IPC-2152 external). Not saved yet.`);
  }

  private msg(text: string, bad = false): void {
    const el = this.el.querySelector(".bsu-msg") as HTMLElement;
    el.textContent = text;
    el.classList.toggle("bad", bad);
  }

  private show(tab: Tab): void {
    this.read();
    this.tab = tab;
    this.calcRow = null;
    this.calcToken++;
    this.render();
  }

  private pairInput(base: string): HTMLInputElement | null {
    const row = [...this.el.querySelectorAll<HTMLElement>("[data-pair-row]")].find((r) => r.dataset.pairRow === base);
    return row?.querySelector<HTMLInputElement>('[data-pair="uncoupled"]') ?? null;
  }

  /** Take what the visible tab's inputs hold into the form. */
  private read(): void {
    const f = this.form;
    if (!f) return;
    const val = (sel: string) => this.el.querySelector<HTMLInputElement>(sel)?.value;
    if (this.tab === "rules") for (const [k] of RULE_LABELS) f.rules[k] = val(`[data-rule="${k}"]`) ?? f.rules[k];
    else if (this.tab === "pairs") {
      this.el.querySelectorAll<HTMLElement>("[data-pair-row]").forEach((row) => {
        const p = f.pairs.find((x) => x.base === row.dataset.pairRow);
        const get = (k: string) => row.querySelector<HTMLInputElement>(`[data-pair="${k}"]`)?.value;
        if (p) Object.assign(p, { uncoupled: get("uncoupled") ?? p.uncoupled, skew: get("skew") ?? p.skew });
      });
    } else if (this.tab === "classes") {
      f.classes = [...this.el.querySelectorAll<HTMLElement>("[data-class-row]")].map((row) => ({
        name: row.querySelector<HTMLInputElement>("[data-class-name]")!.value,
        nets: row.querySelector<HTMLInputElement>("[data-class-nets]")?.value ?? "",
        fast: row.querySelector<HTMLInputElement>("[data-class-fast]")?.checked === true,
        values: Object.fromEntries(CLASS_COLS.map(([k]) => [k, row.querySelector<HTMLInputElement>(`[data-col="${k}"]`)!.value])),
      }));
    } else {
      f.layers = Number(val("[data-layers]") ?? f.layers);
      this.el.querySelectorAll<HTMLElement>("[data-stack-row]").forEach((row, i) => {
        const get = (k: string) => row.querySelector<HTMLInputElement>(`[data-stack="${k}"]`)?.value;
        const r = f.stackup[i];
        if (r) Object.assign(r, { thickness: get("thickness") ?? r.thickness, material: get("material") ?? r.material, epsilon_r: get("epsilon_r") ?? r.epsilon_r });
      });
      for (const [k] of MASK_LABELS) f.mask[k] = val(`[data-mask="${k}"]`) ?? f.mask[k];
    }
  }

  private render(): void {
    const s = this.setup;
    const f = this.form;
    if (!s || !f) return;
    this.el.querySelectorAll<HTMLElement>("[data-tab]").forEach((b) => {
      b.classList.toggle("sel", b.dataset.tab === this.tab);
      b.setAttribute("aria-selected", String(b.dataset.tab === this.tab));
    });
    const num = (attr: string, value: string) => `<input class="mono" ${attr} inputmode="decimal" value="${esc(value)}" spellcheck="false">`;
    let html: string;
    if (this.tab === "rules") {
      html = `<div class="bsu-row"><label for="bsu-preset">Fab preset</label><select id="bsu-preset" data-preset><option value="">choose…</option>${s.presets.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("")}</select><button class="btn" data-fill>Fill the minimums</button></div>
        <div class="sub bsu-note">Presets are conservative starting values, checked ${esc(s.presets[0]?.checked || "")}. The fab's own page decides.</div>
        <div class="bsu-grid">${RULE_LABELS.map(([k, label]) => `<label>${esc(label)} <span class="sub">mm</span>${num(`data-rule="${k}"`, f.rules[k])}</label>`).join("")}</div>`;
    } else if (this.tab === "classes") {
      html = `<table class="bsu-table"><thead><tr><th>Name</th>${CLASS_COLS.map(([, l]) => `<th>${esc(l)}</th>`).join("")}<th class="bsu-fast">Fast</th><th>Nets (names or patterns)</th><th></th></tr></thead><tbody>${f.classes
        .map((c, i) => {
          const isDefault = c.name === "Default" && i === 0;
          return `<tr data-class-row><td><input data-class-name value="${esc(c.name)}"${isDefault ? " readonly" : ""} spellcheck="false" aria-label="Class name"></td>
            ${CLASS_COLS.map(([k, l]) => {
              const input = num(`data-col="${k}" aria-label="${esc(l)}"`, c.values[k]);
              if (k !== "track_width") return `<td>${input}</td>`;
              const open = this.calcRow === i;
              return `<td><div class="bsu-track">${input}<button class="btn sm bsu-from" data-from-current="${i}" aria-expanded="${open}" aria-label="From current… (${esc(c.name.trim() || "new class")})" title="From current…: size the track width from a current">${ZAP}</button></div></td>`;
            }).join("")}
            <td class="bsu-fast"><input type="checkbox" data-class-fast${c.fast ? " checked" : ""} aria-label="Fast ${esc(c.name.trim() || "new class")}" title="Fast class"></td>
            <td>${isDefault ? '<span class="sub">every other net</span>' : `<input data-class-nets value="${esc(c.nets)}" placeholder="+5V, VBUS*" spellcheck="false" aria-label="Nets">`}</td>
            <td>${isDefault ? "" : `<button class="btn sm" data-del-class="${i}" title="Remove this class" aria-label="Remove class ${esc(c.name)}">×</button>`}</td></tr>${this.calcRow === i ? this.calcPrompt(c.name.trim() || "new class") : ""}`;
        })
        .join("")}</tbody></table><div><button class="btn" data-add-class>Add net class</button> <span class="sub">all values in mm</span></div>`;
    } else if (this.tab === "pairs") {
      const rows = pairRows(s, f);
      const list = rows.length
        ? `<table class="bsu-table"><thead><tr><th>Pair</th><th>Members</th><th>Status</th><th>Gap mm</th><th>Uncoupled max mm</th><th>Skew max mm</th><th></th></tr></thead><tbody>${rows
            .map((r) => {
              const b = esc(r.base);
              const dash = '<span class="sub">–</span>';
              return `<tr data-pair-row="${b}"><td class="mono bsu-nw">${b}</td>
                <td class="mono sub bsu-nw">${esc(r.positive ?? "–")} / ${esc(r.negative ?? "–")}</td>
                <td>${r.confirmed ? '<span class="badge ok">confirmed</span>' : '<span class="badge warn">unconfirmed</span>'}</td>
                <td class="mono sub" data-pair-gap title="From net class ${esc(pairClass(s, r.positive)?.name ?? "Default")}">${r.gap === null ? "–" : esc(r.gap)}</td>
                <td>${r.confirmed ? num(`data-pair="uncoupled" aria-label="Uncoupled max ${b}"`, r.uncoupled) : dash}</td>
                <td>${r.confirmed ? num(`data-pair="skew" aria-label="Skew max ${b}"`, r.skew) : dash}</td>
                <td class="bsu-act">${r.confirmed ? `<button class="btn sm" data-remove-pair="${b}" title="Remove this pair" aria-label="Remove pair ${b}">×</button>` : `<button class="btn sm" data-confirm-pair="${b}" aria-label="Confirm pair ${b}">Confirm</button>`}</td></tr>`;
            })
            .join("")}</tbody></table><div class="sub">all values in mm</div>`
        : `<div class="bsu-empty"><div class="bsu-empty-ic"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/></svg></div>
            <div class="bsu-empty-title">No differential pairs</div><div class="bsu-empty-line">Name two nets NAME+ and NAME− (or _P / _N) in the schematic and they show up here.</div></div>`;
      html = `<h3>Differential pairs</h3><div class="sub bsu-note">Pairs found from net names (NAME+ / NAME−). Confirm a pair to route and check it as a pair. The gap comes from the net class.</div>${list}`;
    } else {
      const stack = f.stackup.length
        ? `<table class="bsu-table"><thead><tr><th>Layer</th><th>Type</th><th>Thickness mm</th><th>Material</th><th>εr</th></tr></thead><tbody>${f.stackup
            .map((r, i) => {
              const was = s.stackup[i];
              const has = (k: "thickness" | "epsilon_r" | "material") => was && was[k] !== undefined;
              return `<tr data-stack-row><td class="mono">${esc(r.name)}</td><td class="sub">${esc(was?.type)}</td>
                <td>${has("thickness") ? num('data-stack="thickness" aria-label="Thickness"', r.thickness) : ""}</td>
                <td>${has("material") ? `<input data-stack="material" value="${esc(r.material)}" spellcheck="false" aria-label="Material">` : ""}</td>
                <td>${has("epsilon_r") ? num('data-stack="epsilon_r" aria-label="Relative permittivity"', r.epsilon_r) : ""}</td></tr>`;
            })
            .join("")}</tbody></table>`
        : '<div class="sub">This board has no stackup of its own yet (KiCad uses its default). Changing the layer count writes one.</div>';
      html = `<div class="bsu-row"><label for="bsu-layers">Copper layers</label><select id="bsu-layers" data-layers>${LAYER_COUNTS.map((n) => `<option value="${n}"${n === f.layers ? " selected" : ""}>${n}</option>`).join("")}${LAYER_COUNTS.includes(f.layers) ? "" : `<option value="${f.layers}" selected>${f.layers}</option>`}</select>
          <span class="sub">${esc(s.layers.copper.join(", "))}, board ${s.thickness} mm thick</span></div>
        <div class="sub bsu-note">A new layer count writes a default stackup; edit its values after saving.</div>
        ${stack}
        <h3>Solder mask and paste</h3><div class="bsu-grid">${MASK_LABELS.map(([k, label]) => `<label>${esc(label)}${k.endsWith("ratio") ? "" : ' <span class="sub">mm</span>'}${num(`data-mask="${k}"`, f.mask[k])}</label>`).join("")}</div>`;
    }
    (this.el.querySelector(".bsu-body") as HTMLElement).innerHTML = html;
  }

  /** The inline "From current…" prompt row for the class called `name`. */
  private calcPrompt(name: string): string {
    const outer = this.setup ? outerCopper(this.setup) : undefined;
    const hasCu = typeof outer?.thickness === "number" && outer.thickness > 0;
    const caption = hasCu ? `IPC-2152, external layer. Copper from the stackup (${esc(outer!.name)}).` : "IPC-2152, external layer. Copper 35 µm (the stackup has none).";
    const field = (key: string, label: string, unit: string, value: string, first = false) =>
      `<label>${label} <input class="mono" data-calc="${key}" inputmode="decimal" value="${esc(value)}" spellcheck="false"${first ? ' aria-describedby="bsu-calc-err"' : ""}> <span class="unit">${unit}</span></label>`;
    return `<tr class="bsu-calc-row"><td colspan="${CLASS_COLS.length + 4}"><div class="bsu-calc" role="group" aria-label="Track width from current, ${esc(name)}">
      <div class="bsu-calc-line"><b>Track width from current</b> <span class="mono">${esc(name)}</span>
        ${field("current_a", "Current", "A", this.calcLast.current_a, true)}${field("rise_k", "Temp. rise", "K", this.calcLast.rise_k)}${field("copper_um", "Copper", "µm", String(this.calcCopper))}
        <span class="spacer"></span><button class="btn sm primary" data-calc-run>Set track width</button><button class="btn sm" data-calc-cancel>Cancel</button></div>
      <div class="bsu-calc-cap">${caption}</div>
      <div class="hint bad bsu-calc-err" id="bsu-calc-err" role="alert" hidden></div></div></td></tr>`;
  }

  private fill(): void {
    const id = (this.el.querySelector("[data-preset]") as HTMLSelectElement).value;
    const preset = this.setup?.presets.find((p) => p.id === id);
    if (!preset || !this.form) return this.msg("choose a preset first", true);
    this.read();
    for (const [k, v] of Object.entries(preset.rules)) this.form.rules[k] = String(v);
    this.preset = id;
    this.render();
    (this.el.querySelector("[data-preset]") as HTMLSelectElement).value = id;
    this.msg(`${preset.label}: minimums filled in, not saved yet. Source: ${preset.source}`);
  }

  private async save(): Promise<void> {
    if (this.busy || !this.setup || !this.form) return;
    this.read();
    this.busy = true;
    try {
      const out = await commitSetup(this.host, this.setup, this.form, this.preset);
      if (!out) return this.msg("nothing was changed");
      if ("error" in out) return this.msg(out.error, true);
      this.setup = out.setup;
      this.form = formOf(out.setup);
      this.preset = "";
      this.close();
    } catch (err) {
      this.msg(why(err), true);
    } finally {
      this.busy = false;
    }
  }
}
