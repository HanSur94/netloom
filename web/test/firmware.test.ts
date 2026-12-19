import { describe, expect, it } from "vitest";
import { emptyFirmwareForm, runToPlot, setupToForm, validateFirmwareForm } from "../src/sim/firmware";
import type { FirmwareForm, PinRow } from "../src/sim/firmware";
import type { FirmwareRunResult } from "../src/api/types";

const CHIPS = ["stm32f103", "rp2040"];
const good = (): FirmwareForm => ({
  elf: "fw/app.elf", chip: "stm32f103", reference: "U1", couplingStepUs: "10", runLengthMs: "50",
  pins: [{ kind: "drives", pad: "PA0", net: "LED", high: "3.3" }, { kind: "reads", net: "VSENSE", adc: "2" }],
});
const msg = (f: FirmwareForm) => {
  const r = validateFirmwareForm(f, CHIPS);
  return r.ok ? null : r.message;
};

describe("validateFirmwareForm", () => {
  it("builds the backend setup in seconds with both pin kinds", () => {
    expect(validateFirmwareForm(good(), CHIPS)).toEqual({
      ok: true,
      setup: {
        elf: "fw/app.elf", chip: "stm32f103", reference: "U1", coupling_step: 1e-5, run_length: 0.05,
        pins: [{ pad: "PA0", drives: "LED", high: 3.3 }, { reads: "VSENSE", adc: 2 }],
      },
    });
  });
  it("defaults an empty coupling step to 10 µs", () => {
    const r = validateFirmwareForm({ ...good(), couplingStepUs: "  " }, CHIPS);
    expect(r.ok && r.setup.coupling_step).toBe(1e-5);
  });
  it.each<[string, Partial<FirmwareForm>, RegExp]>([
    ["empty ELF", { elf: " " }, /ELF/],
    ["no chip", { chip: "" }, /chip/i],
    ["unknown chip", { chip: "z80" }, /z80/],
    ["empty reference", { reference: "" }, /reference/i],
    ["step too small", { couplingStepUs: "0.5" }, /coupling step/i],
    ["step too large", { couplingStepUs: "1001" }, /coupling step/i],
    ["step not a number", { couplingStepUs: "abc" }, /coupling step/i],
    ["run length empty", { runLengthMs: "" }, /run length/i],
    ["run length zero", { runLengthMs: "0" }, /run length/i],
    ["run length negative", { runLengthMs: "-3" }, /run length/i],
    ["run length text", { runLengthMs: "x" }, /run length/i],
  ])("rejects %s", (_n, patch, re) => {
    expect(msg({ ...good(), ...patch })).toMatch(re);
  });
  it("accepts the step limits", () => {
    expect(msg({ ...good(), couplingStepUs: "1" })).toBeNull();
    expect(msg({ ...good(), couplingStepUs: "1000" })).toBeNull();
  });
  it.each<[string, PinRow]>([
    ["empty pad", { kind: "drives", pad: "", net: "N", high: "3.3" }],
    ["empty drive net", { kind: "drives", pad: "PA0", net: " ", high: "3.3" }],
    ["zero high", { kind: "drives", pad: "PA0", net: "N", high: "0" }],
    ["negative high", { kind: "drives", pad: "PA0", net: "N", high: "-1" }],
    ["blank high", { kind: "drives", pad: "PA0", net: "N", high: "" }],
    ["empty read net", { kind: "reads", net: "", adc: "0" }],
    ["fractional adc", { kind: "reads", net: "N", adc: "1.5" }],
    ["negative adc", { kind: "reads", net: "N", adc: "-1" }],
    ["blank adc", { kind: "reads", net: "N", adc: "" }],
  ])("rejects pin row with %s", (_n, row) => {
    expect(msg({ ...good(), pins: [row] })).toMatch(/^Pin 1:/);
  });
  it("reports the row number", () => {
    expect(msg({ ...good(), pins: [good().pins[0], { kind: "reads", net: "", adc: "0" }] })).toMatch(/^Pin 2:/);
  });
  it("accepts an empty pin map", () => {
    expect(msg({ ...good(), pins: [] })).toBeNull();
  });
  it("starts with the default coupling step", () => {
    expect(emptyFirmwareForm().couplingStepUs).toBe("10");
  });
});

describe("setupToForm", () => {
  it("round-trips form -> setup -> form", () => {
    const form = { ...good(), couplingStepUs: "2.5", runLengthMs: "0.3" };
    const r = validateFirmwareForm(form, CHIPS);
    expect(r.ok && setupToForm(r.setup)).toEqual(form);
  });
});

describe("runToPlot", () => {
  const run = (net_series: Record<string, { t: number[]; v: number[] }>): FirmwareRunResult => ({
    ok: true, serial_text: "", net_series, fidelity_notes: [], sim_time_reached: 1, coupling_step: 1e-5, labwired_version: "1",
  });
  it("maps one trace per net in volts over seconds", () => {
    const p = runToPlot(run({ A: { t: [0, 1, 2], v: [0, 1, 2] }, B: { t: [0, 1, 2], v: [3, 3, 3] } }));
    expect(p.x).toEqual([0, 1, 2]);
    expect(p.xUnit).toBe("s");
    expect(p.yUnit).toBe("V");
    expect(p.traces.map((t) => t.name)).toEqual(["A", "B"]);
    expect(p.traces[1].values).toEqual([3, 3, 3]);
  });
  it("combines different time bases onto one axis", () => {
    const p = runToPlot(run({ A: { t: [0, 2], v: [0, 4] }, B: { t: [1, 3], v: [10, 30] } }));
    expect(p.x).toEqual([0, 1, 2, 3]);
    expect(p.traces[0].values).toEqual([0, 2, 4, null]);
    expect(p.traces[1].values).toEqual([null, 10, 20, 30]);
  });
  it("gives no traces for an empty net_series or a failed run", () => {
    expect(runToPlot(run({})).traces).toEqual([]);
    expect(runToPlot({ ok: false, message: "boom" }).traces).toEqual([]);
  });
});
