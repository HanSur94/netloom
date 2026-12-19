import { describe, expect, it } from "vitest";
import { ApiError } from "../src/api/client";
import { calcBody, calcView, defaultInputs, formatValue, type CalcState } from "../src/app/calculators";

const base = (): CalcState => ({ mode: "trace-width", shape: "microstrip", internal: false, inputs: defaultInputs() });

describe("calcBody", () => {
  it("trace width, external", () => {
    expect(calcBody(base())).toEqual({ kind: "trace-width", current_a: 2, rise_k: 10, copper_um: 35, internal: false });
  });
  it("trace width, internal", () => {
    expect(calcBody({ ...base(), internal: true })).toMatchObject({ kind: "trace-width", internal: true });
  });
  it("microstrip", () => {
    expect(calcBody({ ...base(), mode: "impedance" })).toEqual({ kind: "impedance", type: "microstrip", width_mm: 0.3, height_mm: 0.2, er: 4.3, t_um: 35 });
  });
  it("stripline", () => {
    expect(calcBody({ ...base(), mode: "impedance", shape: "stripline" })).toEqual({ kind: "impedance", type: "stripline", width_mm: 0.2, spacing_mm: 0.5, er: 4.3, t_um: 35 });
  });
  it("via current", () => {
    expect(calcBody({ ...base(), mode: "via-current" })).toEqual({ kind: "via-current", drill_mm: 0.3, plating_um: 25, rise_k: 10 });
  });
  it("sends empty and non-numeric fields as null, zero as 0", () => {
    const s = base();
    s.inputs["trace-width"].current_a = "";
    s.inputs["trace-width"].rise_k = "abc";
    s.inputs["trace-width"].copper_um = "0";
    expect(calcBody(s)).toMatchObject({ current_a: null, rise_k: null, copper_um: 0 });
  });
});

describe("formatValue", () => {
  it("two decimals and unit, ohm as Ω", () => {
    expect(formatValue(0.9312, "mm")).toBe("0.93 mm");
    expect(formatValue(55.083, "ohm")).toBe("55.08 Ω");
    expect(formatValue(1.676, "A")).toBe("1.68 A");
  });
});

describe("calcView", () => {
  it("shows a trace width result with the IPC-2221 value", () => {
    expect(calcView({ ok: true, value: 0.93, unit: "mm", method: "IPC-2152 external-layer fit", note: "n", ipc2221_external_mm: 0.78 }))
      .toEqual({ kind: "result", value: "0.93 mm", ipc2221: "IPC-2221: 0.78 mm", method: "IPC-2152 external-layer fit", note: "n" });
  });
  it("has no IPC-2221 line without the field", () => {
    expect(calcView({ ok: true, value: 55.08, unit: "ohm", method: "m", note: "n" })).toMatchObject({ kind: "result", value: "55.08 Ω", ipc2221: "" });
  });
  it("shows the route's error text instead of a result", () => {
    expect(calcView(new ApiError(400, "current_a must be > 0"))).toEqual({ kind: "error", text: "current_a must be > 0" });
  });
  it("shows 'Server not reachable' only for a network failure", () => {
    expect(calcView(new ApiError(0, "server unreachable"))).toEqual({ kind: "error", text: "Server not reachable" });
  });
  it("treats {ok:false} as an error", () => {
    expect(calcView({ ok: false, error: "bad" })).toEqual({ kind: "error", text: "bad" });
  });
});
