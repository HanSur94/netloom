// Stitch vias (PCB workspace, Design menu): net, mode, pitch and inset go to
// POST /api/v1/pcb/stitch-vias. The result or the refusal goes to the
// workspace's command output (status line + toast); a refusal also stays in the
// dialog. Entered values are kept in memory until the page is reloaded.

import { CLIENT_ID, stitchVias, type StitchRequest, type StitchResult } from "../api/client";
import type { PcbDocument } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** Raw input text, as the agent tool's defaults. */
export interface StitchValues { net: string; mode: string; pitch: string; inset: string }
export type StitchField = keyof StitchValues;

export const STITCH_DEFAULTS: Readonly<StitchValues> = { net: "GND", mode: "grid", pitch: "2.5", inset: "1" };
export const STITCH_MODES = ["grid", "edge", "fence"] as const;

const ERRORS = {
  net: "Enter a net name",
  pitch: "Pitch must be a number from 0.5 to 50 mm",
  inset: "Inset must be a number from 0 to 50 mm",
} as const;

/** A finite number in [lo, hi] from input text, else null (empty text is not a number). */
const within = (raw: string, lo: number, hi: number): number | null => {
  const t = raw.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) && n >= lo && n <= hi ? n : null;
};

/** The request body for the entered values, or the first invalid field with its message. */
export function stitchBody(file: string, v: StitchValues, client: string): { body: StitchRequest } | { error: string; field: StitchField } {
  const net = v.net.trim();
  if (!net) return { error: ERRORS.net, field: "net" };
  const pitch = within(v.pitch, 0.5, 50);
  if (pitch === null) return { error: ERRORS.pitch, field: "pitch" };
  const inset = within(v.inset, 0, 50);
  if (inset === null) return { error: ERRORS.inset, field: "inset" };
  return { body: { file, net, mode: v.mode, pitch, inset, client } };
}

/** The line for the command output: a success, or a refusal (bad = true). */
export function formatStitch(what: { net: string; mode: string }, out: { result: StitchResult } | { refused: string }): { text: string; bad: boolean } {
  if ("refused" in out) return { text: `Stitch vias refused: ${out.refused}`, bad: true };
  const r = out.result;
  const head = `Stitch vias (${what.net}, ${what.mode}):`;
  const note = r.note ? ` ${r.note}` : "";
  return { text: r.vias_added > 0 ? `${head} ${r.vias_added} via${r.vias_added === 1 ? "" : "s"} added, ${r.dropped} dropped by DRC.${note}` : `${head} no vias added.${note}`, bad: false };
}

export type StitchOutcome =
  | { kind: "invalid"; field: StitchField; error: string }
  | { kind: "ok"; message: string; document: PcbDocument }
  | { kind: "refused"; reason: string; message: string };

/** Validate, POST, and turn the outcome into what the dialog and the workspace show. No request goes out for invalid input. */
export async function runStitch(
  file: string, v: StitchValues, client: string = CLIENT_ID,
  post: (body: StitchRequest) => Promise<{ result: StitchResult; document: PcbDocument }> = stitchVias,
): Promise<StitchOutcome> {
  const checked = stitchBody(file, v, client);
  if ("error" in checked) return { kind: "invalid", field: checked.field, error: checked.error };
  const what = { net: checked.body.net, mode: checked.body.mode };
  try {
    const r = await post(checked.body);
    return { kind: "ok", message: formatStitch(what, { result: r.result }).text, document: r.document };
  } catch (err) {
    const reason = err instanceof Error ? err.message : String(err);
    return { kind: "refused", reason, message: formatStitch(what, { refused: reason }).text };
  }
}

export interface StitchHost {
  file(): string;
  /** Adopt the returned board (one undo step on the server). */
  adopt(doc: PcbDocument, label: string): void;
  status(text: string): void;
  toast(text: string, bad?: boolean): void;
}

/** Remembered until reload, like the thermal dialog. */
let remembered: StitchValues = { ...STITCH_DEFAULTS };

export class StitchDialog {
  private el: HTMLElement;
  private busy = false;

  constructor(parent: HTMLElement, private host: StitchHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "stitch";
    this.el.hidden = true;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      if (t.closest("[data-run]")) void this.submit();
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      else if (e.key === "Enter" && (e.target as HTMLElement).matches("input, select")) void this.submit();
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
    this.el.addEventListener("input", (e) => {
      remembered = this.read();
      const f = (e.target as HTMLElement).closest<HTMLElement>("[data-f]")?.dataset.f as StitchField | undefined;
      if (f) this.mark(f, null);
    });
    this.el.addEventListener("focusout", (e) => {
      const f = (e.target as HTMLElement).dataset?.f as StitchField | undefined;
      if (f === "pitch" || f === "inset") this.mark(f, this.check(f));
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    const v = remembered;
    const row = (f: StitchField, label: string, control: string, unit = "") =>
      `<div class="st-row"><label for="stitch-${f}">${label}</label>${control}${unit}</div><div class="st-err" id="stitch-${f}-err" data-err="${f}" hidden></div>`;
    const num = (f: "pitch" | "inset", min: number) =>
      `<input id="stitch-${f}" class="mono num" type="number" step="0.1" min="${min}" max="50" data-f="${f}" value="${esc(v[f])}">`;
    this.el.innerHTML = `<div class="dlg stitch" role="dialog" aria-modal="true" aria-label="Stitch vias">
      <div class="dlg-head"><b>Stitch vias</b><span class="mono sub">${esc(this.host.file())}</span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="dlg-body">
        ${row("net", "Net", `<input id="stitch-net" class="mono net" type="text" spellcheck="false" autocomplete="off" data-f="net" value="${esc(v.net)}">`)}
        ${row("mode", "Mode", `<select id="stitch-mode" data-f="mode">${STITCH_MODES.map((m) => `<option value="${m}"${m === v.mode ? " selected" : ""}>${m[0].toUpperCase()}${m.slice(1)}</option>`).join("")}</select>`)}
        ${row("pitch", "Pitch", num("pitch", 0.5), `<span class="sub">mm</span>`)}
        ${row("inset", "Inset", num("inset", 0), `<span class="sub">mm</span>`)}
        <div class="hint">Adds vias where the net's pours overlap on two layers. A DRC check drops any via that breaks a rule. The pours are not refilled: run Refill zones afterwards.</div>
      </div>
      <div class="st-msg" data-msg role="status" aria-live="polite"></div>
      <div class="dlg-foot"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-run>Stitch vias</button></div>
    </div>`;
    this.setBusy(this.busy);
    this.el.hidden = false;
    const net = this.input("net") as HTMLInputElement | null;
    net?.focus();
    net?.select();
  }

  close(): void {
    this.el.hidden = true;
  }

  private input(f: StitchField): HTMLInputElement | HTMLSelectElement | null {
    return this.el.querySelector(`[data-f="${f}"]`);
  }

  private read(): StitchValues {
    const get = (f: StitchField) => this.input(f)?.value ?? STITCH_DEFAULTS[f];
    return { net: get("net"), mode: get("mode"), pitch: get("pitch"), inset: get("inset") };
  }

  private check(f: StitchField): string | null {
    const r = stitchBody("", this.read(), "");
    return "error" in r && r.field === f ? r.error : null;
  }

  /** Show or clear one field's inline error. */
  private mark(f: StitchField, error: string | null): void {
    const inp = this.input(f);
    const err = this.el.querySelector<HTMLElement>(`[data-err="${f}"]`);
    if (!inp || !err) return;
    err.hidden = !error;
    err.textContent = error ?? "";
    if (error) {
      inp.setAttribute("aria-invalid", "true");
      inp.setAttribute("aria-describedby", err.id);
    } else {
      inp.removeAttribute("aria-invalid");
      inp.removeAttribute("aria-describedby");
    }
  }

  private message(text: string, bad = false): void {
    const m = this.el.querySelector<HTMLElement>("[data-msg]");
    if (!m) return;
    m.textContent = text;
    m.classList.toggle("bad", bad);
  }

  private setBusy(on: boolean): void {
    this.busy = on;
    const run = this.el.querySelector<HTMLButtonElement>("[data-run]");
    if (!run) return;
    run.textContent = on ? "Stitching…" : "Stitch vias";
    run.classList.toggle("busy", on);
    if (on) {
      run.setAttribute("aria-disabled", "true");
      run.title = "Stitching is running";
      this.message("Running the DRC gate, this can take a while…");
    } else {
      run.removeAttribute("aria-disabled");
      run.removeAttribute("title");
    }
    this.el.querySelectorAll<HTMLInputElement | HTMLSelectElement>("[data-f]").forEach((i) => (i.disabled = on));
  }

  private async submit(): Promise<void> {
    if (this.busy) return;
    const values = this.read();
    remembered = values;
    for (const f of ["net", "mode", "pitch", "inset"] as const) this.mark(f, null);
    this.message("");
    const checked = stitchBody("", values, "");
    if ("error" in checked) {
      this.mark(checked.field, checked.error);
      this.input(checked.field)?.focus();
      return;
    }
    const file = this.host.file();
    this.setBusy(true);
    const out = await runStitch(file, values);
    // the dialog may have been closed and re-rendered meanwhile: only touch it while it is the same view
    if (out.kind === "ok") {
      this.busy = false;
      this.close();
      this.host.adopt(out.document, out.message);
      this.host.toast(out.message);
    } else if (out.kind === "refused") {
      this.setBusy(false);
      this.message(`Refused: ${out.reason}`, true);
      this.host.status(out.message);
      this.host.toast(out.message, true);
    } else {
      this.setBusy(false);
    }
  }
}
