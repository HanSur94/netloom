import { describe, expect, it } from "vitest";
import { applyEvent, defaultPreset, emptyState, LINES_SHOWN, panelControls, phaseOf, resultLine, RoutePanelState } from "../src/app/autoroute";
import type { RouteJob } from "../src/api/types";

const FILE = "b.kicad_pcb";
const job = (over: Partial<RouteJob> = {}): RouteJob => ({
  id: "j1", file: FILE, state: "running", preset: "balanced-2-layer", layers: ["F.Cu", "B.Cu"], lines: [], routed: null, unrouted: null, open_nets: [],
  tracks: null, vias: null, ghost: null, note: "", error: "", partial: false, elapsed_s: 0, ...over,
});
const st = (over: Partial<RouteJob> | null, more: Partial<RoutePanelState> = {}): RoutePanelState => ({ ...emptyState(FILE), job: over ? job(over) : null, ...more });

describe("autorouter panel state", () => {
  it("idle: only start and the options are available", () => {
    expect(phaseOf(st(null))).toBe("idle");
    expect(panelControls(st(null))).toEqual({ start: true, stop: false, decide: false, ghost: null, options: true });
  });

  it("running: start is off, stop is on, the options are locked", () => {
    expect(panelControls(st({ state: "running" }))).toEqual({ start: false, stop: true, decide: false, ghost: null, options: false });
    expect(panelControls(st({ state: "stopping" }))).toEqual({ start: false, stop: false, decide: false, ghost: null, options: false });
  });

  it("stopped with a partial result: exactly keep or discard", () => {
    const s = st({ state: "stopped", partial: true, routed: 3, unrouted: 2 });
    expect(phaseOf(s)).toBe("decide");
    expect(panelControls(s)).toEqual({ start: false, stop: false, decide: true, ghost: null, options: false });
  });

  it("stopped with nothing to keep, or discarded: back to idle", () => {
    expect(phaseOf(st({ state: "stopped", partial: false }))).toBe("idle");
    expect(panelControls(st({ state: "discarded" })).start).toBe(true);
  });

  it("finished or kept: the ghost can be applied or dismissed, no keep/discard, a new run can start", () => {
    for (const state of ["finished", "kept"] as const) {
      const c = panelControls(st({ state, ghost: "ab12cd34", routed: 5, unrouted: 0 }));
      expect(c).toEqual({ start: true, stop: false, decide: false, ghost: "ab12cd34", options: true });
    }
    expect(panelControls(st({ state: "finished", ghost: null })).ghost).toBeNull();
    expect(panelControls(st({ state: "finished", ghost: "ab12cd34" }, { resolved: "applied" })).ghost).toBeNull();
  });

  it("error: a new run can be started", () => {
    const s = st({ state: "error", error: "autoroute failed: rc=7" });
    expect(phaseOf(s)).toBe("error");
    expect(panelControls(s)).toMatchObject({ start: true, stop: false, decide: false, ghost: null });
  });

  it("appends pushed lines of this board and ignores another board's", () => {
    let s = st({ lines: ["a"] });
    s = applyEvent(s, { file: FILE, job: "j1", state: "running", line: "b" });
    expect(s.job!.lines).toEqual(["a", "b"]);
    const same = applyEvent(s, { file: "other.kicad_pcb", job: "j9", state: "running", line: "x" });
    expect(same).toBe(s);
  });

  it("takes the open nets from a pushed event", () => {
    const s = applyEvent(st({}), { file: FILE, job: "j1", state: "finished", routed: 3, unrouted: 1, open_nets: ["GND"] });
    expect(s.job!.open_nets).toEqual(["GND"]);
  });

  it("keeps only the last lines", () => {
    let s = st({});
    for (let i = 0; i < LINES_SHOWN + 20; i++) s = applyEvent(s, { file: FILE, job: "j1", state: "running", line: `l${i}` });
    expect(s.job!.lines).toHaveLength(LINES_SHOWN);
    expect(s.job!.lines[0]).toBe("l20");
  });

  it("a state event carries the result, a new job replaces the old one and clears a refusal", () => {
    let s = st({ lines: ["a"] }, { message: "an autoroute run is already active", resolved: "dismissed" });
    s = applyEvent(s, { file: FILE, job: "j1", state: "finished", routed: 5, unrouted: 0, ghost: "ab12cd34", note: "13 track(s)" });
    expect(s.message).toBe("");
    expect(s.job).toMatchObject({ state: "finished", routed: 5, unrouted: 0, ghost: "ab12cd34", note: "13 track(s)", lines: ["a"] });
    expect(s.resolved).toBe("dismissed");
    s = applyEvent(s, { file: FILE, job: "j2", state: "running", line: "pass 1" });
    expect(s.job).toMatchObject({ id: "j2", state: "running", lines: ["pass 1"], ghost: null });
    expect(s.resolved).toBe("");
    s = applyEvent(s, { file: FILE, job: "j2", state: "error", error: "autoroute failed: boom" });
    expect(phaseOf(s)).toBe("error");
    expect(s.job!.error).toBe("autoroute failed: boom");
  });

  it("a client that connects mid-run starts from the first event it sees", () => {
    const s = applyEvent(emptyState(FILE), { file: FILE, job: "j7", state: "running", line: "pass 4" });
    expect(s.job).toMatchObject({ id: "j7", state: "running", lines: ["pass 4"] });
  });

  it("sums a run up with preset, layers and the counts", () => {
    expect(resultLine(null)).toBe("");
    expect(resultLine(job())).toBe("");
    expect(resultLine(job({ state: "finished", routed: 5, unrouted: 0 }))).toBe("balanced-2-layer on F.Cu, B.Cu finished: 5 connections routed, 0 left");
    expect(resultLine(job({ state: "finished", routed: 0, unrouted: 0, layers: ["F.Cu"], preset: "1-layer" }))).toBe("1-layer on F.Cu finished: nothing to route, every connection is made");
    expect(resultLine(job({ state: "finished", routed: 3, unrouted: 2, open_nets: ["GND", "VCC"] }))).toBe("balanced-2-layer on F.Cu, B.Cu finished: 3 connections routed, 2 left (open: GND, VCC)");
    expect(resultLine(job({ state: "kept", routed: 1, unrouted: 4, layers: ["F.Cu"], preset: "1-layer" }))).toBe("1-layer on F.Cu stopped: 1 connection routed, 4 left");
  });
});

describe("default autoroute preset", () => {
  const presets = [{ name: "single-layer" }, { name: "balanced-2-layer" }, { name: "multilayer-planes" }];
  it("a 2-layer board starts balanced, a 4, 6 or 8 layer board on every layer", () => {
    expect(defaultPreset(["F.Cu", "B.Cu"], presets)).toBe("balanced-2-layer");
    expect(defaultPreset(["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], presets)).toBe("multilayer-planes");
    expect(defaultPreset(["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"], presets)).toBe("multilayer-planes");
    expect(defaultPreset(["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu"], presets)).toBe("multilayer-planes");
    expect(defaultPreset(["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], [{ name: "x" }])).toBe("x");
  });
});
