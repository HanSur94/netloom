// The firmware-run section of the Simulation tab: configure a LabWired run,
// save it, run it, repeat it and read the result. The Plot belongs to the
// workspace; this panel only hands it the data.

import { fetchFirmwareAvailability, fetchFirmwareSetup, runFirmware, saveFirmwareSetup } from "../api/client";
import type { FirmwareRunResult } from "../api/types";
import { emptyFirmwareForm, runToPlot, setupToForm, validateFirmwareForm } from "../sim/firmware";
import type { FirmwareForm, PinRow } from "../sim/firmware";
import type { PlotData } from "../sim/plot";
import { si } from "../sim/plot";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export interface FirmwareHost {
  /** The open .kicad_sch circuit, or null when there is none. */
  circuit(): string | null;
  showPlot(data: PlotData): void;
}

const PIN_FIELDS: Record<PinRow["kind"], { key: string; label: string }[]> = {
  drives: [{ key: "pad", label: "pad" }, { key: "net", label: "net" }, { key: "high", label: "high level (V)" }],
  reads: [{ key: "net", label: "net" }, { key: "adc", label: "ADC channel" }],
};

export class FirmwarePanel {
  private chips: string[] = [];
  private available = false;
  private saved = false;       // a setup is stored on the server
  private touched = false;     // the form holds edits that a reload must not overwrite
  private busy = false;
  private opening = 0;

  constructor(private el: HTMLElement, private host: FirmwareHost) {
    const touch = () => (this.touched = true);
    el.addEventListener("input", touch);
    el.addEventListener("change", touch);
    el.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-fw], [data-fw-del]");
      if (!b) return;
      if (b.dataset.fwDel !== undefined) {
        this.addPins(this.readForm().pins.filter((_, i) => i !== Number(b.dataset.fwDel)));
        this.touched = true;
      } else if (b.dataset.fw === "add-drives" || b.dataset.fw === "add-reads") {
        const row: PinRow = b.dataset.fw === "add-drives" ? { kind: "drives", pad: "", net: "", high: "3.3" } : { kind: "reads", net: "", adc: "0" };
        this.addPins([...this.readForm().pins, row]);
        this.touched = true;
      } else if (b.dataset.fw === "save") void this.save();
      else if (b.dataset.fw === "run") void this.run(true);
      else if (b.dataset.fw === "repeat") void this.run(false);
    });
    this.sync();
  }

  private $<T extends HTMLElement>(sel: string): T {
    return this.el.querySelector(sel) as T;
  }

  /** Called when the section is shown: ask what LabWired offers and load the saved setup. */
  async open(): Promise<void> {
    const seq = ++this.opening;
    let chips: string[] = [];
    try {
      const a = await fetchFirmwareAvailability();
      if (seq !== this.opening) return;
      this.available = a.available;
      if (a.available) chips = a.chips;
      this.$(".fw-unavail").textContent = a.available ? "" : a.hint || "LabWired is not installed.";
    } catch (e) {
      if (seq !== this.opening) return;
      this.available = false;
      this.$(".fw-unavail").textContent = `LabWired is not available: ${errText(e)}`;
    }
    this.chips = chips;
    this.fillChips(this.$<HTMLSelectElement>("[name=chip]").value);
    if (this.available && !this.touched) {
      try {
        const out = await fetchFirmwareSetup();
        if (seq !== this.opening) return;
        this.saved = !!out.setup;
        if (out.setup) this.writeForm(setupToForm(out.setup));
      } catch (e) {
        if (seq !== this.opening) return;
        this.message(`Could not load the saved setup: ${errText(e)}`);
      }
    }
    this.sync();
  }

  private fillChips(wanted: string): void {
    const sel = this.$<HTMLSelectElement>("[name=chip]");
    sel.replaceChildren(new Option("— select a chip —", ""), ...this.chips.map((c) => new Option(c, c)));
    sel.value = this.chips.includes(wanted) ? wanted : "";
  }

  private sync(): void {
    this.$(".fw-unavail").hidden = this.available;
    this.$(".fw-body").hidden = !this.available;
    this.el.querySelectorAll<HTMLButtonElement>("[data-fw=save], [data-fw=run], [data-fw=repeat]").forEach((b) => (b.disabled = this.busy));
  }

  private message(text: string): void {
    const box = this.$(".fw-msg");
    box.textContent = text;
    box.hidden = !text;
  }

  private addPins(pins: PinRow[]): void {
    this.$(".fw-pins").innerHTML = pins
      .map((p, i) => `<div class="fw-pin" data-kind="${p.kind}"><span class="sub">${p.kind === "drives" ? "pin drives net" : "pin reads net"}</span>${PIN_FIELDS[p.kind]
        .map((f) => `<input class="mono" data-f="${f.key}" placeholder="${f.label}" aria-label="Pin ${i + 1} ${f.label}" value="${esc((p as Record<string, string>)[f.key])}" />`).join("")}<button class="x" data-fw-del="${i}" title="Remove this pin">×</button></div>`)
      .join("");
  }

  private writeForm(f: FirmwareForm): void {
    for (const k of ["elf", "reference", "couplingStepUs", "runLengthMs"] as const) this.$<HTMLInputElement>(`[name=${k}]`).value = f[k];
    this.fillChips(f.chip);
    this.addPins(f.pins);
  }

  private readForm(): FirmwareForm {
    const f = emptyFirmwareForm();
    for (const k of ["elf", "reference", "couplingStepUs", "runLengthMs"] as const) f[k] = this.$<HTMLInputElement>(`[name=${k}]`).value;
    f.chip = this.$<HTMLSelectElement>("[name=chip]").value;
    f.pins = [...this.el.querySelectorAll<HTMLElement>(".fw-pin")].map((row) => {
      const v = (key: string) => row.querySelector<HTMLInputElement>(`[data-f=${key}]`)!.value;
      return row.dataset.kind === "drives"
        ? { kind: "drives", pad: v("pad"), net: v("net"), high: v("high") }
        : { kind: "reads", net: v("net"), adc: v("adc") };
    });
    return f;
  }

  /** Validate and store the form; false (with the reason shown) when that fails. */
  private async save(): Promise<boolean> {
    if (this.busy) return false;
    const checked = validateFirmwareForm(this.readForm(), this.chips);
    if (!checked.ok) {
      this.message(checked.message);
      return false;
    }
    this.busy = true;
    this.sync();
    try {
      await saveFirmwareSetup(checked.setup);
      this.saved = true;
      this.touched = false;
      this.message("");
      return true;
    } catch (e) {
      this.message(errText(e));
      return false;
    } finally {
      this.busy = false;
      this.sync();
    }
  }

  /** Run on the open circuit; `store` saves the form first, otherwise the saved setup runs as it is. */
  private async run(store: boolean): Promise<void> {
    if (this.busy) return;
    const file = this.host.circuit();
    if (!file) {
      this.message("Open a circuit (.kicad_sch) in the Simulation tab to run firmware on it.");
      return;
    }
    if (store && !(await this.save())) return;
    if (!store && !this.saved) {
      this.message("Nothing saved yet: fill in the form and press Run first.");
      return;
    }
    this.busy = true;
    this.sync();
    this.message("");
    this.showResult(null, "Running…");
    try {
      const out = await runFirmware(file);
      if (!out.ok) throw new Error(out.message);
      this.showResult(out);
      this.host.showPlot(runToPlot(out));
    } catch (e) {
      this.showResult(null);
      this.message(errText(e));
    } finally {
      this.busy = false;
      this.sync();
    }
  }

  private showResult(run: Extract<FirmwareRunResult, { ok: true }> | null, pending = ""): void {
    const box = this.$(".fw-result");
    box.hidden = !run && !pending;
    if (!run) {
      box.innerHTML = `<div class="sub">${esc(pending)}</div>`;
      return;
    }
    const plot = runToPlot(run);
    box.innerHTML = `<h3>Serial output</h3><pre class="mono">${esc(run.serial_text) || "(none)"}</pre>
      <h3>Nets</h3>${plot.traces.map((t) => `<div><span class="sw" style="background:${t.color}"></span>${esc(t.name)}</div>`).join("") || '<div class="sub">no nets mapped</div>'}
      <h3>Run</h3>
      <div class="sub">simulated time reached: ${esc(si(run.sim_time_reached, "s"))}</div>
      <div class="sub">coupling step: ${esc(si(run.coupling_step, "s"))}</div>
      <div class="sub">LabWired version: ${esc(run.labwired_version ?? "unknown")}</div>
      <h3>Fidelity notes</h3>${run.fidelity_notes.map((n) => `<div class="sub">${esc(n)}</div>`).join("") || '<div class="sub">none</div>'}`;
  }
}
