import { describe, expect, it } from "vitest";
import { editableParams, formatParams, parseParams, simFields, valueIsModel } from "../src/sim/params";
import { addProbe, isGround, probeFor, probeKey, probeLabel } from "../src/sim/probes";
import { rerunAnalysis, unreadableHint } from "../src/sim/rerun";
import type { SchDocument } from "../src/api/types";

describe("Sim.Params", () => {
  it("round-trips plain and quoted values", () => {
    const text = 'y1=0 y2=1 pwl="0 -1 50n -1" td=2n';
    const p = parseParams(text);
    expect(p).toEqual([["y1", "0"], ["y2", "1"], ["pwl", "0 -1 50n -1"], ["td", "2n"]]);
    expect(formatParams(p)).toBe(text);
  });

  it("drops emptied params and offers the usual slots of a source type", () => {
    expect(formatParams([["dc", "0"], ["td", ""], ["f", "3k"]])).toBe("dc=0 f=3k");
    const slots = editableParams("SIN", [["ampl", "2"]]).map(([k]) => k);
    expect(slots).toEqual(["ampl", "dc", "f", "td", "phase", "ac"]);
  });

  it("knows when the value is the model", () => {
    const dc = simFields([{ name: "Sim.Device", text: "V" }, { name: "Sim.Type", text: "DC" }]);
    const sin = simFields([{ name: "Sim.Device", text: "V" }, { name: "Sim.Type", text: "SIN" }, { name: "Sim.Params", text: "f=1k" }]);
    expect(valueIsModel("V1", dc)).toBe(true);
    expect(valueIsModel("V1", sin)).toBe(false);
    expect(valueIsModel("R1", simFields([]))).toBe(true);
    expect(valueIsModel("U1", simFields([]))).toBe(false);
  });
});

describe("probes", () => {
  const doc = {
    nets: [{ id: 0, name: "/out", pins: [], items: [] }, { id: 1, name: "GND", pins: [], items: [] }],
  } as unknown as SchDocument;

  it("wires probe voltages, parts probe currents, ground is not probed", () => {
    const v = probeFor(doc, { kind: "wire", uuid: "w", net: 0 })!;
    expect(probeKey(v)).toBe("v:/out");
    expect(probeLabel(v)).toBe("V(out)");
    expect(probeFor(doc, { kind: "wire", uuid: "g", net: 1 })).toBeNull();
    const sym = { ref: "R1", power: false } as never;
    expect(probeLabel(probeFor(doc, { kind: "symbol", uuid: "s", net: null, sym })!)).toBe("I(R1)");
  });
});

describe("re-run", () => {
  const last = { file: "sim/a.kicad_sch", analysis: { type: "tran", step: "1u", stop: "2m" } };

  it("has nothing to run before any analysis ran", () => {
    expect(rerunAnalysis(null, "sim/a.kicad_sch")).toBeNull();
  });

  it("has nothing to run for another file", () => {
    expect(rerunAnalysis(last, "sim/b.kicad_sch")).toBeNull();
  });

  it("uses the stored type and parameters", () => {
    expect(rerunAnalysis(last, "sim/a.kicad_sch")).toEqual({ type: "tran", step: "1u", stop: "2m" });
  });

  it("names unreadable power nets and says to add a source", () => {
    expect(unreadableHint([])).toBe("");
    const t = unreadableHint(["VDD", "+5VA"]);
    expect(t).toContain("VDD");
    expect(t).toContain("+5VA");
    expect(t).toMatch(/add a source by hand/i);
  });
});

describe("wire click probe", () => {
  const v = { kind: "v", net: "/out" } as const;

  it("adds a net that is not probed yet", () => {
    expect(addProbe([], v)).toEqual([v]);
  });

  it("keeps exactly one probe for a net already probed", () => {
    const list = [{ kind: "i", ref: "R1" } as const, v];
    expect(addProbe(list, { kind: "v", net: "/out" })).toEqual(list);
  });

  it("treats DGND as ground", () => {
    expect(isGround("DGND")).toBe(true);
    expect(isGround("GND")).toBe(true);
    expect(isGround("+5V")).toBe(false);
  });
});

import { canContinue, choiceRows, choicesPayload, modelSummary, optionEnabled, optionTitle, rememberStandins } from "../src/sim/models";
import type { ModelPart } from "../src/api/types";

describe("parts without a simulation model", () => {
  const opts = (standin: boolean) => [
    { id: "standin" as const, label: "ideal stand-in", available: standin, ...(standin ? {} : { reason: "no ideal stand-in for this kind of part" }) },
    { id: "exclude" as const, label: "exclude from simulation", available: true },
    { id: "generate" as const, label: "generate from datasheet", available: false, reason: "not available yet" },
  ];
  const parts: ModelPart[] = [
    { ref: "D1", value: "LED", lib_id: "Device:LED", kind: "diode", kind_label: "diode", options: opts(true) },
    { ref: "J1", value: "Conn_01x02", lib_id: "Connector_Generic:Conn_01x02", kind: null, kind_label: "", options: opts(false) },
  ];

  it("offers every option as the backend allows, generate included", () => {
    expect(parts[0].options.map(optionEnabled)).toEqual([true, true, false]);
    expect(parts[1].options.map(optionEnabled)).toEqual([false, true, false]);
    expect(optionEnabled({ id: "generate", label: "", available: true })).toBe(true);
    expect(optionEnabled({ id: "generate", label: "", available: false })).toBe(false);
  });

  it("titles an unavailable option with the server reason", () => {
    const g = (o: object) => ({ id: "generate" as const, label: "", available: false, ...o });
    expect(optionTitle(g({ reason: "fetch the datasheet first" }))).toBe("fetch the datasheet first");
    expect(optionTitle(g({}))).toBe("not available");
    expect(optionTitle({ id: "generate", label: "", available: true })).toBe("");
  });

  it("renders generate as a radio with the server reason, enabled only when available", () => {
    const mk = (g: object) => [{ ...parts[0], options: [{ id: "generate" as const, label: "Generate", available: false, ...g }] }];
    const on = choiceRows(mk({ available: true }), {});
    expect(on).not.toContain("disabled");
    expect(on).not.toContain("(");
    const off = choiceRows(mk({ reason: "fetch the datasheet first" }), {});
    expect(off).toContain("disabled");
    expect(off).toContain("(fetch the datasheet first)");
    expect(off).toContain('title="fetch the datasheet first"');
    expect(choiceRows(mk({}), {})).toContain("(not available)");
  });

  it("continues with an available generate pick, sends it, and does not remember it", () => {
    const gp = [{ ...parts[0], options: [{ id: "generate" as const, label: "G", available: true }] }];
    const np = [{ ...parts[0], options: [{ id: "generate" as const, label: "G", available: false }] }];
    expect(canContinue(gp, { D1: "generate" })).toBe(true);
    expect(canContinue(np, { D1: "generate" })).toBe(false);
    expect(choicesPayload(gp, { D1: "generate" })).toEqual({ D1: "generate" });
    expect(rememberStandins({}, { D1: "generate", J1: "standin" })).toEqual({ J1: "standin" });
  });

  it("lets the run continue only once every listed part has an enabled choice", () => {
    expect(canContinue(parts, {})).toBe(false);
    expect(canContinue(parts, { D1: "standin" })).toBe(false);
    expect(canContinue(parts, { D1: "standin", J1: "standin" })).toBe(false); // not for a connector
    expect(canContinue(parts, { D1: "standin", J1: "exclude" })).toBe(true);
    expect(canContinue(parts, { D1: "exclude", J1: "exclude" })).toBe(true);
    expect(canContinue([], {})).toBe(false);
  });

  it("sends exactly the picks for the listed parts plus the stand-ins decided before", () => {
    expect(choicesPayload(parts, { D1: "standin", J1: "exclude", X9: "exclude" } as never, { Q3: "standin" })).toEqual({ Q3: "standin", D1: "standin", J1: "exclude" });
    expect(choicesPayload([], {}, { Q3: "standin" })).toEqual({ Q3: "standin" });
    expect(choicesPayload(parts, { D1: "exclude" }, { D1: "standin" })).toEqual({ D1: "exclude" });
  });

  it("remembers stand-ins for further runs, not exclusions (those are in the file)", () => {
    expect(rememberStandins({ Q3: "standin" }, { D1: "standin", J1: "exclude" })).toEqual({ Q3: "standin", D1: "standin" });
    expect(rememberStandins({ D1: "standin" }, { D1: "exclude" })).toEqual({});
  });

  it("renders one row per part with three options, the unavailable ones disabled and labelled", () => {
    const html = choiceRows(parts, { D1: "standin" });
    expect(html.match(/<tr>/g)).toHaveLength(2);
    expect(html.match(/type="radio"/g)).toHaveLength(6);
    expect(html).toContain('data-ref="D1" value="standin" checked>');
    expect(html).toContain('data-ref="J1" value="standin" disabled>');
    expect(html.match(/value="generate" disabled>/g)).toHaveLength(2);
    expect(html.match(/\(not available yet\)/g)).toHaveLength(2);
    expect(html).toContain('title="no ideal stand-in for this kind of part"');
    expect(choiceRows([{ ...parts[0], value: "<b>x</b>" }], {})).not.toContain("<b>x</b>");
  });

  it("sums up how the parts were handled, and says nothing when none needed a model", () => {
    expect(modelSummary(undefined)).toEqual([]);
    expect(modelSummary({})).toEqual([]);
    expect(modelSummary({
      U1: { how: "builtin", model: "LM358", kind: "opamp", note: "no supply pins on the sheet: +/-15 V assumed" },
      D10: { how: "standin", model: "NL_IDEAL_D", kind: "diode" },
      D2: { how: "builtin", model: "D1N4148", kind: "diode" },
      J1: { how: "excluded" },
    })).toEqual([
      "Built-in model: D2 (D1N4148), U1 (LM358; no supply pins on the sheet: +/-15 V assumed)",
      "Ideal stand-in: D10 (NL_IDEAL_D)",
      "Left out of the simulation: J1",
    ]);
  });
});
