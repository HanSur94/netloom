// Firmware-run form model: form input <-> the backend's setup, and a run
// result -> PlotData. No DOM; the Simulation tab builds on this.

import type { FirmwareRunResult, FirmwareSetup } from "../api/types";
import type { PlotData } from "./plot";
import { PROBE_COLORS } from "./probes";

export const COUPLING_DEFAULT_US = 10;
export const COUPLING_MIN_US = 1;
export const COUPLING_MAX_US = 1000;

export type PinRow =
  | { kind: "drives"; pad: string; net: string; high: string }
  | { kind: "reads"; net: string; adc: string };

/** Everything the user types, as text: coupling step in µs, run length in ms. */
export interface FirmwareForm {
  elf: string;
  chip: string;
  reference: string;
  couplingStepUs: string;
  runLengthMs: string;
  pins: PinRow[];
}

export type FirmwareFormResult = { ok: true; setup: FirmwareSetup } | { ok: false; message: string };

export const emptyFirmwareForm = (): FirmwareForm => ({
  elf: "", chip: "", reference: "", couplingStepUs: String(COUPLING_DEFAULT_US), runLengthMs: "", pins: [],
});

/** Strict number parse: blank and non-numeric text give null. */
function num(text: string): number | null {
  const t = text.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

export function validateFirmwareForm(form: FirmwareForm, chips: string[]): FirmwareFormResult {
  const fail = (message: string): FirmwareFormResult => ({ ok: false, message });
  const elf = form.elf.trim();
  if (!elf) return fail("Enter the path of the firmware ELF file.");
  const chip = form.chip.trim();
  if (!chip) return fail("Select a chip.");
  if (!chips.includes(chip)) return fail(`Chip "${chip}" is not supported by LabWired.`);
  const reference = form.reference.trim();
  if (!reference) return fail("Enter the schematic reference of the microcontroller (e.g. U1).");

  const stepText = form.couplingStepUs.trim();
  const stepUs = stepText ? num(stepText) : COUPLING_DEFAULT_US;
  if (stepUs === null) return fail("The coupling step must be a number of microseconds.");
  if (stepUs < COUPLING_MIN_US || stepUs > COUPLING_MAX_US) return fail("The coupling step must be between 1 µs and 1 ms (1–1000 µs).");

  const lengthMs = num(form.runLengthMs);
  if (lengthMs === null || lengthMs <= 0) return fail("The run length must be a positive number of milliseconds.");

  const pins: FirmwareSetup["pins"] = [];
  for (let i = 0; i < form.pins.length; i++) {
    const row = form.pins[i];
    const where = `Pin ${i + 1}`;
    if (row.kind === "drives") {
      const pad = row.pad.trim();
      const net = row.net.trim();
      if (!pad || !net) return fail(`${where}: enter both the pad and the net it drives.`);
      const high = num(row.high);
      if (high === null || high <= 0) return fail(`${where}: the high level must be a positive number of volts.`);
      pins.push({ pad, drives: net, high });
    } else {
      const net = row.net.trim();
      if (!net) return fail(`${where}: enter the net to read.`);
      const adc = num(row.adc);
      if (adc === null || !Number.isInteger(adc) || adc < 0) return fail(`${where}: the ADC channel must be an integer of 0 or more.`);
      pins.push({ reads: net, adc });
    }
  }
  return { ok: true, setup: { elf, chip, reference, coupling_step: stepUs / 1e6, run_length: lengthMs / 1e3, pins } };
}

/** Seconds -> text in the form's unit, without float noise (1e-5 s -> "10"). */
const scaled = (seconds: number, factor: number) => String(Number((seconds * factor).toPrecision(12)));

export function setupToForm(setup: FirmwareSetup): FirmwareForm {
  return {
    elf: setup.elf,
    chip: setup.chip,
    reference: setup.reference,
    couplingStepUs: scaled(setup.coupling_step, 1e6),
    runLengthMs: scaled(setup.run_length, 1e3),
    pins: setup.pins.map((p): PinRow =>
      "pad" in p ? { kind: "drives", pad: p.pad, net: p.drives, high: String(p.high) } : { kind: "reads", net: p.reads, adc: String(p.adc) }),
  };
}

/** Net voltages of a successful run on one time axis (the union of every net's
 *  sample times). A net is interpolated linearly between its samples and left
 *  empty (null) outside the span it has samples for. */
export function runToPlot(run: FirmwareRunResult): PlotData {
  const plot: PlotData = { x: [], xLog: false, xUnit: "s", yUnit: "V", traces: [], showPhase: false };
  if (!run.ok) return plot;
  const nets = Object.entries(run.net_series ?? {}).filter(([, s]) => s.t.length > 0);
  plot.x = [...new Set(nets.flatMap(([, s]) => s.t))].sort((a, b) => a - b);
  plot.traces = nets.map(([name, s], i) => {
    const values: (number | null)[] = [];
    let k = 0;
    for (const x of plot.x) {
      while (k < s.t.length - 1 && s.t[k + 1] <= x) k++;
      if (x < s.t[0] || x > s.t[s.t.length - 1]) values.push(null);
      else if (s.t[k] === x || k === s.t.length - 1) values.push(s.v[k]);
      else values.push(s.v[k] + ((s.v[k + 1] - s.v[k]) * (x - s.t[k])) / (s.t[k + 1] - s.t[k]));
    }
    return { name, color: PROBE_COLORS[i % PROBE_COLORS.length], values, visible: true };
  });
  return plot;
}
