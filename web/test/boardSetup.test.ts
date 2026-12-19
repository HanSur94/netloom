import { describe, expect, it, vi } from "vitest";
import { ApiError, saveBoardSetup } from "../src/api/client";
import { changedText, commitSetup, defaultCopperUm, editorPairs, formOf, trackFromCalc, LAYER_COUNTS, pairGap, pairRows, pairsChangedText, parseNets, setupPatch } from "../src/app/boardSetup";
import type { BoardSetup } from "../src/api/types";

vi.mock("../src/api/client", async (orig) => ({ ...(await orig<object>()), saveBoardSetup: vi.fn() }));

const setup: BoardSetup = {
  rules: { min_clearance: 0, min_track_width: 0.2, min_via_diameter: 0.5, min_via_drill: 0.3, min_annular_width: 0.1, min_hole_to_hole: 0.25, min_hole_clearance: 0.25, min_copper_edge_clearance: 0.5 },
  classes: [
    { name: "Default", nets: [], clearance: 0.2, track_width: 0.2, via_diameter: 0.6, via_drill: 0.3, diff_pair_width: 0.2, diff_pair_gap: 0.25 },
    { name: "Power", nets: ["+5V"], clearance: 0.25, track_width: 0.6, via_diameter: 0.9, via_drill: 0.4, diff_pair_width: 0.2, diff_pair_gap: 0.25 },
  ],
  layers: { count: 2, copper: ["F.Cu", "B.Cu"] },
  stackup: [
    { name: "F.Mask", type: "Top Solder Mask", thickness: 0.01 },
    { name: "F.Cu", type: "copper", thickness: 0.035 },
    { name: "dielectric 1", type: "core", thickness: 1.51, material: "FR4", epsilon_r: 4.5 },
    { name: "B.Cu", type: "copper", thickness: 0.035 },
  ],
  thickness: 1.6,
  mask: { pad_to_mask_clearance: 0, solder_mask_min_width: 0, pad_to_paste_clearance: 0, pad_to_paste_clearance_ratio: 0 },
  presets: [],
  project_file: "x.kicad_pro",
  has_project_file: true,
};

describe("board setup dialog", () => {
  it("an untouched form changes nothing", () => {
    expect(setupPatch(setup, formOf(setup))).toEqual({ patch: null });
  });

  it("sends the chosen fab preset together with every rule the form shows", () => {
    const f = formOf(setup);
    const all = Object.fromEntries(Object.entries(setup.rules));
    expect(setupPatch(setup, f, "jlcpcb-2l")).toEqual({ patch: { preset: "jlcpcb-2l", rules: all } });
    f.rules.min_track_width = "0.15";
    expect(setupPatch(setup, f, "jlcpcb-2l")).toEqual({ patch: { preset: "jlcpcb-2l", rules: { ...all, min_track_width: 0.15 } } });
  });

  it("a value typed back to its saved value after picking a preset is still sent, so the preset cannot overwrite it", () => {
    const f = formOf(setup);
    f.rules.min_track_width = "0.1"; // the preset filled in a lower value
    f.rules.min_track_width = "0.2"; // the user types the saved value back
    const r = setupPatch(setup, f, "jlcpcb-2l");
    expect(r).toHaveProperty("patch.rules.min_track_width", 0.2);
  });

  it("shows a fast class ticked and treats a missing fast field as unticked", () => {
    const fastSetup: BoardSetup = { ...setup, classes: [setup.classes[0], { ...setup.classes[1], fast: true }] };
    expect(formOf(fastSetup).classes.map((c) => c.fast)).toEqual([false, true]);
    expect(formOf(setup).classes.map((c) => c.fast)).toEqual([false, false]);
    expect(setupPatch(fastSetup, formOf(fastSetup))).toEqual({ patch: null });
  });

  it("ticking Fast sends the full class list with that class fast", () => {
    const f = formOf(setup);
    f.classes[1].fast = true;
    const out = setupPatch(setup, f) as { patch: { classes: { name: string; fast: boolean }[] } };
    expect(out.patch.classes.map((c) => [c.name, c.fast])).toEqual([["Default", false], ["Power", true]]);
  });

  it("unticking Fast sends that class as not fast", () => {
    const fastSetup: BoardSetup = { ...setup, classes: [{ ...setup.classes[0], fast: true }, { ...setup.classes[1], fast: true }] };
    const f = formOf(fastSetup);
    f.classes[0].fast = false;
    const out = setupPatch(fastSetup, f) as { patch: { classes: { name: string; fast: boolean }[] } };
    expect(out.patch.classes.map((c) => [c.name, c.fast])).toEqual([["Default", false], ["Power", true]]);
  });

  it("sends only the rules and mask values that differ", () => {
    const f = formOf(setup);
    f.rules.min_track_width = "0.15";
    f.mask.pad_to_mask_clearance = "0.05";
    expect(setupPatch(setup, f)).toEqual({ patch: { rules: { min_track_width: 0.15 }, mask: { pad_to_mask_clearance: 0.05 } } });
  });

  it("sends the whole class list when a class or its nets change", () => {
    const f = formOf(setup);
    f.classes[1].nets = "+5V, VBUS* ;+5V";
    f.classes.push({ name: " Fast ", nets: "USB_D?", fast: false, values: { ...f.classes[0].values, track_width: "0.15" } });
    const out = setupPatch(setup, f) as { patch: { classes: { name: string; nets: string[]; track_width: number }[] } };
    expect(out.patch.classes.map((c) => c.name)).toEqual(["Default", "Power", "Fast"]);
    expect(out.patch.classes[1].nets).toEqual(["+5V", "VBUS*"]);
    expect(out.patch.classes[2]).toMatchObject({ nets: ["USB_D?"], track_width: 0.15, clearance: 0.2 });
  });

  it("a new layer count is sent alone; stackup edits wait for the new stackup", () => {
    const f = formOf(setup);
    f.layers = 4;
    f.stackup[1].thickness = "0.07";
    expect(setupPatch(setup, f)).toEqual({ patch: { layers: 4 } });
  });

  it("offers 2, 4, 6 and 8 copper layers and sends 6 or 8 like any other count", () => {
    expect(LAYER_COUNTS).toEqual([2, 4, 6, 8]);
    const f = formOf(setup);
    f.layers = 6;
    expect(setupPatch(setup, f)).toEqual({ patch: { layers: 6 } });
    f.layers = 8;
    expect(setupPatch(setup, f)).toEqual({ patch: { layers: 8 } });
  });

  it("sends the stackup rows that changed, by name", () => {
    const f = formOf(setup);
    f.stackup[2].thickness = "1.0";
    f.stackup[2].material = "FR408";
    f.stackup[2].epsilon_r = "3.7";
    expect(setupPatch(setup, f)).toEqual({ patch: { stackup: [{ name: "dielectric 1", thickness: 1, material: "FR408", epsilon_r: 3.7 }] } });
  });

  it("names the field that is not a number, or a class without a name, before any request", () => {
    let f = formOf(setup);
    f.rules.min_via_drill = "";
    expect(setupPatch(setup, f)).toEqual({ error: "Minimum via drill must be a number" });
    f = formOf(setup);
    f.classes[1].values.via_drill = "x";
    expect(setupPatch(setup, f)).toEqual({ error: "Power: Via drill must be a number" });
    f = formOf(setup);
    f.classes.push({ name: "  ", nets: "", fast: false, values: { ...f.classes[0].values } });
    expect(setupPatch(setup, f)).toEqual({ error: "every net class needs a name" });
    f = formOf(setup);
    f.classes.push({ name: "Power", nets: "", fast: false, values: { ...f.classes[0].values } });
    expect(setupPatch(setup, f)).toEqual({ error: "two net classes have the same name" });
    f = formOf(setup);
    f.stackup[1].thickness = "thick";
    expect(setupPatch(setup, f)).toEqual({ error: "F.Cu: thickness must be a number" });
  });

  it("says what was saved in words, not in key names", () => {
    expect(changedText(["min_clearance", "min_track_width", "classes", "net assignments", "layers"])).toBe("2 rules, net classes, net assignments, layers");
    expect(changedText(["min_via_drill"])).toBe("1 rule");
    expect(changedText([])).toBe("nothing changed");
  });

  it("splits net lists on commas, spaces and semicolons", () => {
    expect(parseNets(" +5V,VBUS*  GND;+5V ")).toEqual(["+5V", "VBUS*", "GND"]);
    expect(parseNets("")).toEqual([]);
  });
});

describe("differential pairs", () => {
  const usb: BoardSetup = { ...setup, diff_pairs: { candidates: [{ base: "USB_D", positive: "USB_D+", negative: "USB_D-" }], confirmed: [] } };
  const confirmedUsb: BoardSetup = {
    ...setup,
    diff_pairs: {
      candidates: [{ base: "USB_D", positive: "USB_D+", negative: "USB_D-" }],
      confirmed: [{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", gap: 0.15, uncoupled_max: 4, skew_max: null }],
    },
  };
  type Pairs = { pairs: { base: string; positive: string | null; negative: string | null; uncoupled_max: number; skew_max: number; gap?: number }[] };
  const pairsOf = (s: BoardSetup, f = formOf(s)) => (setupPatch(s, f) as { patch: Pairs | null }).patch;

  it("a setup without diff_pairs builds a form with no pairs and no patch", () => {
    expect(setup.diff_pairs).toBeUndefined();
    const f = formOf(setup);
    expect(f.pairs).toEqual([]);
    expect(pairRows(setup, f)).toEqual([]);
    expect(setupPatch(setup, f)).toEqual({ patch: null });
  });

  it("lists a detected pair as unconfirmed with the net class gap", () => {
    const rows = pairRows(usb, formOf(usb));
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ base: "USB_D", positive: "USB_D+", negative: "USB_D-", confirmed: false, gap: 0.25 });
  });

  it("takes the gap from the class whose patterns match the positive net, else Default", () => {
    const s: BoardSetup = { ...usb, classes: [setup.classes[0], { ...setup.classes[1], name: "USB", nets: ["USB_*"], diff_pair_gap: 0.15 }] };
    expect(pairGap(s, "USB_D+")).toBe(0.15);
    expect(pairGap(s, "CLK+")).toBe(0.25);
  });

  it("a confirmed pair shows the backend gap and prefilled limits (5 / 0.5 when missing)", () => {
    const rows = pairRows(confirmedUsb, formOf(confirmedUsb));
    expect(rows[0]).toMatchObject({ confirmed: true, gap: 0.15, uncoupled: "4", skew: "0.5" });
  });

  it("an untouched dialog yields no pairs entry", () => {
    expect(pairsOf(usb)).toBeNull();
    expect(pairsOf(confirmedUsb)).toBeNull();
  });

  it("confirming sends the whole set with the defaults and never a gap", () => {
    const f = formOf(usb);
    f.pairs.push({ base: "USB_D", positive: "USB_D+", negative: "USB_D-", uncoupled: "5", skew: "0.5" });
    const p = pairsOf(usb, f)!;
    expect(p.pairs).toEqual([{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", uncoupled_max: 5, skew_max: 0.5 }]);
    expect("gap" in p.pairs[0]).toBe(false);
  });

  it("changing a limit sends the pair; the other settings stay out", () => {
    const f = formOf(confirmedUsb);
    f.pairs[0].skew = "0.2";
    const patch = pairsOf(confirmedUsb, f)!;
    expect(Object.keys(patch)).toEqual(["pairs"]);
    expect(patch.pairs).toEqual([{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", uncoupled_max: 4, skew_max: 0.2 }]);
  });

  it("removing the last pair sends an empty list", () => {
    const f = formOf(confirmedUsb);
    f.pairs = [];
    expect(pairsOf(confirmedUsb, f)!.pairs).toEqual([]);
    expect(pairRows(confirmedUsb, f)[0]).toMatchObject({ confirmed: false });
  });

  it("removing one of two keeps the other", () => {
    const two: BoardSetup = { ...confirmedUsb, diff_pairs: { candidates: [], confirmed: [...confirmedUsb.diff_pairs!.confirmed, { base: "CLK", positive: "CLK+", negative: "CLK-", gap: 0.2, uncoupled_max: 5, skew_max: 0.5 }] } };
    const f = formOf(two);
    f.pairs = f.pairs.filter((r) => r.base !== "USB_D");
    expect(pairsOf(two, f)!.pairs.map((r) => r.base)).toEqual(["CLK"]);
  });

  it("a non-numeric limit is an error naming the pair", () => {
    const f = formOf(confirmedUsb);
    f.pairs[0].skew = "abc";
    expect(setupPatch(confirmedUsb, f)).toEqual({ error: "Diff pair USB_D: skew max must be a number" });
    f.pairs[0].skew = "0.5";
    f.pairs[0].uncoupled = "";
    expect(setupPatch(confirmedUsb, f)).toEqual({ error: "Diff pair USB_D: uncoupled max must be a number" });
  });

  it("the saved summary names each pair", () => {
    expect(pairsChangedText(usb, [{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", uncoupled: "5", skew: "0.5" }])).toEqual(["diff pair USB_D confirmed"]);
    expect(pairsChangedText(confirmedUsb, [{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", uncoupled: "4", skew: "0.1" }])).toEqual(["diff pair USB_D limits changed"]);
    expect(pairsChangedText(confirmedUsb, [])).toEqual(["diff pair USB_D removed"]);
    expect(pairsChangedText(confirmedUsb, formOf(confirmedUsb).pairs)).toEqual([]);
  });
});

describe("pairs for the editor", () => {
  const conf = (o: object) => ({ base: "USB_D", positive: "USB_D+", negative: "USB_D-", gap: null, uncoupled_max: null, skew_max: null, ...o });
  const withPairs = (confirmed: object[], classes = setup.classes): BoardSetup => ({ ...setup, classes, diff_pairs: { candidates: [], confirmed: confirmed as never } });

  it("takes only confirmed pairs, the stored pair gap first, else the class gap", () => {
    const s = withPairs([conf({ gap: 0.15 }), conf({ base: "CLK", positive: "CLK+", negative: "CLK-" })]);
    expect(editorPairs(s)).toEqual([
      { base: "USB_D", positive: "USB_D+", negative: "USB_D-", width: 0.2, gap: 0.15 },
      { base: "CLK", positive: "CLK+", negative: "CLK-", width: 0.2, gap: 0.25 },
    ]);
  });

  it("keeps the stored pair gap although the class gap differs (as the dialog and DRC show it)", () => {
    const classes = [setup.classes[0], { ...setup.classes[1], name: "USB", nets: ["USB_*"], diff_pair_gap: 0.3 }];
    expect(editorPairs(withPairs([conf({ gap: 0.15 })], classes))[0].gap).toBe(0.15);
    expect(editorPairs(withPairs([conf({})], classes))[0].gap).toBe(0.3);
  });

  it("falls back to the stored pair gap when the class has none", () => {
    const noGap = [{ ...setup.classes[0], diff_pair_gap: undefined as unknown as number }];
    expect(editorPairs(withPairs([conf({ gap: 0.15 })], noGap))[0].gap).toBe(0.15);
  });

  it("uses diff_pair_width of the class, not track_width", () => {
    const classes = [setup.classes[0], { ...setup.classes[1], name: "USB", nets: ["USB_*"], track_width: 0.3, diff_pair_width: 0.12, diff_pair_gap: 0.1 }];
    expect(editorPairs(withPairs([conf({})], classes))).toEqual([{ base: "USB_D", positive: "USB_D+", negative: "USB_D-", width: 0.12, gap: 0.1 }]);
  });

  it("falls back to track_width when diff_pair_width is missing or 0", () => {
    const cls = (w: number | undefined) => [{ ...setup.classes[0], track_width: 0.3, diff_pair_width: w as number }];
    expect(editorPairs(withPairs([conf({})], cls(0)))[0].width).toBe(0.3);
    expect(editorPairs(withPairs([conf({})], cls(undefined)))[0].width).toBe(0.3);
  });

  it("drops pairs without a net or without a gap, and an older backend gives none", () => {
    const noGap = [{ ...setup.classes[0], diff_pair_gap: undefined as unknown as number }];
    expect(editorPairs(withPairs([conf({ negative: null }), conf({ positive: null })]))).toEqual([]);
    expect(editorPairs(withPairs([conf({})], noGap))).toEqual([]); // no gap anywhere
    expect(editorPairs(setup)).toEqual([]);
  });
});

describe("saving the board setup", () => {
  it("hands the new setup answer to the host", async () => {
    const fresh: BoardSetup = { ...setup, diff_pairs: { candidates: [], confirmed: [{ base: "A", positive: "A+", negative: "A-", gap: 0.1, uncoupled_max: 5, skew_max: 0.5 }] } };
    vi.mocked(saveBoardSetup).mockResolvedValue({ result: { changed: ["diff_pairs"] }, setup: fresh, document: { file: "x" } as never });
    const host = { file: () => "x.kicad_pcb", adopt: vi.fn(), toast: vi.fn(), setupSaved: vi.fn() };
    const form = formOf(setup);
    form.rules.min_clearance = "0.3";
    await commitSetup(host, setup, form);
    expect(saveBoardSetup).toHaveBeenCalled();
    expect(host.setupSaved).toHaveBeenCalledWith(fresh);
  });

  it("sends the chosen fab preset along with the patch", async () => {
    vi.mocked(saveBoardSetup).mockClear();
    vi.mocked(saveBoardSetup).mockResolvedValue({ result: { changed: ["rules"] }, setup, document: { file: "x" } as never });
    const host = { file: () => "x.kicad_pcb", adopt: vi.fn(), toast: vi.fn(), setupSaved: vi.fn() };
    await commitSetup(host, setup, formOf(setup), "jlcpcb");
    expect(vi.mocked(saveBoardSetup).mock.calls[0][1]).toMatchObject({ preset: "jlcpcb" });
  });
});

describe("track width from a current", () => {
  it("rounds a successful answer to two decimals as the field text", () => {
    expect(trackFromCalc({ ok: true, value: 0.9312, unit: "mm", method: "IPC-2152", note: "" })).toEqual({ text: "0.93" });
  });

  it("gives the route's error text for ok=false", () => {
    expect(trackFromCalc({ ok: false, error: "current_a must be > 0" })).toEqual({ error: "current_a must be > 0" });
  });

  it("says Server not reachable for status 0 and the message for other failures", () => {
    expect(trackFromCalc(new ApiError(0, "server unreachable"))).toEqual({ error: "Server not reachable" });
    expect(trackFromCalc(new ApiError(500, "boom"))).toEqual({ error: "boom" });
  });

  it("takes the outer copper thickness from the stackup in µm, else 35", () => {
    expect(defaultCopperUm(setup)).toBe(35);
    expect(defaultCopperUm({ ...setup, stackup: setup.stackup.map((r) => (r.name === "F.Cu" ? { ...r, thickness: 0.07 } : r)) })).toBe(70);
    expect(defaultCopperUm({ ...setup, stackup: setup.stackup.filter((r) => r.type !== "copper") })).toBe(35);
    expect(defaultCopperUm({ ...setup, stackup: [{ name: "F.Cu", type: "copper" }] })).toBe(35);
  });
});
