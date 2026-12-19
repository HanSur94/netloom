import { describe, expect, it } from "vitest";
import { branchNameFor, branchOf, countLabel, fileChange, filterCommits, onBranch, filtersActive, hiddenLabel, layout, NO_FILTER, whenLabel } from "../src/app/historyGraph";
import type { GraphCommit } from "../src/app/historyGraph";

const c = (hash: string, parents: string[], extra: Partial<GraphCommit> = {}): GraphCommit =>
  ({ hash, short: hash, subject: hash, author: "t", date: "2026-12-04T10:00:00+01:00", parents, files: [], who: "you", refs: [], ...extra });

// main: start - place - reroute - merge ; decoupling: place - try - add - merge
const HISTORY = [
  c("merge", ["reroute", "add"], { subject: "Merge decoupling into main", head: true, refs: [{ name: "main", kind: "branch" }] }),
  c("add", ["try"], { subject: "Add C2 decoupling at U1", who: "ai", refs: [{ name: "decoupling", kind: "branch" }], files: ["blinker.kicad_sch", "blinker.kicad_pcb"] }),
  c("reroute", ["place"], { subject: "Reroute OUT to J1", files: ["blinker.kicad_pcb"] }),
  c("try", ["place"], { subject: "Try 100n decoupling at VCC", who: "ai", files: ["blinker.kicad_sch"] }),
  c("place", ["start"], { subject: "Place the 555 and passives", who: "ai", refs: [{ name: "v0.1", kind: "tag" }] }),
  c("start", [], { subject: "Start the project" }),
];

describe("commit graph layout", () => {
  it("a straight history stays in one lane", () => {
    const rows = layout([c("c", ["b"]), c("b", ["a"]), c("a", [])]);
    expect(rows.map((r) => r.lane)).toEqual([0, 0, 0]);
    expect(rows.map((r) => r.width)).toEqual([1, 1, 1]);
    expect(rows[0].lines).toEqual([{ from: 0, to: 0, half: "bottom", lane: 0 }]);
    expect(rows[1].lines).toEqual([{ from: 0, to: 0, half: "top", lane: 0 }, { from: 0, to: 0, half: "bottom", lane: 0 }]);
    expect(rows[2].lines).toEqual([{ from: 0, to: 0, half: "top", lane: 0 }]);
  });

  it("two branches and a merge: the branch gets its own lane and comes back", () => {
    const rows = layout(HISTORY);
    const lane = Object.fromEntries(rows.map((r) => [r.hash, r.lane]));
    expect(lane).toEqual({ merge: 0, add: 1, reroute: 0, try: 1, place: 0, start: 0 });
    // the merge reaches down into both lanes
    expect(rows[0].lines).toEqual([{ from: 0, to: 0, half: "bottom", lane: 0 }, { from: 0, to: 1, half: "bottom", lane: 1 }]);
    // main passes the agent's commit by
    expect(rows[1].lines).toContainEqual({ from: 0, to: 0, half: "bottom", lane: 0 });
    // the branch started at "place": below its first commit the line bends into the lane that leads there
    expect(rows[3].lines).toContainEqual({ from: 1, to: 0, half: "bottom", lane: 1 });
    expect(rows[4].lines).toEqual([{ from: 0, to: 0, half: "top", lane: 0 }, { from: 0, to: 0, half: "bottom", lane: 0 }]);
    expect(rows[5].width).toBe(1);
  });

  it("a branch tip that is not merged starts a lane of its own", () => {
    const rows = layout([c("x", ["a"]), c("m", ["a"]), c("a", [])]);
    expect(rows.map((r) => r.lane)).toEqual([0, 1, 0]);
    expect(rows[1].lines).toEqual([{ from: 0, to: 0, half: "top", lane: 0 }, { from: 0, to: 0, half: "bottom", lane: 0 }, { from: 1, to: 0, half: "bottom", lane: 1 }]);
    expect(rows[2].lines).toEqual([{ from: 0, to: 0, half: "top", lane: 0 }]);
  });

  it("a parent outside the list ends the line instead of pointing nowhere", () => {
    const rows = layout([c("b", ["gone"])]);
    expect(rows[0].lines).toEqual([]);
  });
});

describe("search and filters", () => {
  it("nothing set shows every commit", () => {
    expect(filtersActive(NO_FILTER)).toBe(false);
    expect(filterCommits(HISTORY, NO_FILTER)).toEqual({ shown: HISTORY, hidden: 0 });
  });

  it("search reads the subject, the hash and branch or tag names", () => {
    expect(filterCommits(HISTORY, { ...NO_FILTER, query: "Decoupling" }).shown.map((x) => x.hash)).toEqual(["merge", "add", "try"]);
    expect(filterCommits(HISTORY, { ...NO_FILTER, query: "v0.1" }).shown.map((x) => x.hash)).toEqual(["place"]);
    expect(filterCommits(HISTORY, { ...NO_FILTER, query: "rerou" }).shown.map((x) => x.hash)).toEqual(["reroute"]);
  });

  it("filters combine: the agent's commits to the open file that match the search", () => {
    const f = { query: "decoupling", ai: true, you: false, file: "blinker.kicad_sch" };
    const out = filterCommits(HISTORY, f);
    expect(out.shown.map((x) => x.hash)).toEqual(["add", "try"]);
    expect(out.hidden).toBe(4);
    expect(filtersActive(f)).toBe(true);
    expect(countLabel(out.shown.length, HISTORY.length, true)).toBe("2 of 6");
    expect(hiddenLabel(out.hidden)).toBe("4 other commits hidden");
    expect(hiddenLabel(1)).toBe("1 other commit hidden");
  });

  it("AI and You together mean everybody", () => {
    expect(filterCommits(HISTORY, { ...NO_FILTER, ai: true, you: true }).hidden).toBe(0);
    expect(filtersActive({ ...NO_FILTER, ai: true, you: true })).toBe(false);
    expect(filterCommits(HISTORY, { ...NO_FILTER, you: true }).shown.map((x) => x.hash)).toEqual(["merge", "reroute", "start"]);
    expect(countLabel(6, 6, false)).toBe("6");
  });
});

describe("row labels", () => {
  it("shows the time today and the day before that", () => {
    const now = new Date(2026, 11, 8, 22, 0);
    expect(whenLabel(new Date(2026, 11, 8, 21, 40).toISOString(), now)).toBe("21:40");
    expect(whenLabel(new Date(2026, 11, 4, 9, 5).toISOString(), now)).toBe("4 Dec");
    expect(whenLabel(new Date(2025, 11, 4, 9, 5).toISOString(), now)).toBe("4 Dec 2025");
    expect(whenLabel("garbage", now)).toBe("garbage");
  });

  it("names the branch a commit was made on", () => {
    expect(branchOf(HISTORY, "add")).toBe("decoupling");
    expect(branchOf(HISTORY, "try")).toBe("decoupling");
    expect(branchOf(HISTORY, "reroute")).toBe("main");
    expect(branchOf([c("a", [])], "a")).toBe("");
  });

  it("suggests a free branch name from the subject", () => {
    expect(branchNameFor(HISTORY[1], [])).toBe("from-add-c2-decoupling-at-u1");
    expect(branchNameFor(HISTORY[1], ["from-add-c2-decoupling-at-u1"])).toBe("from-add-c2-decoupling-at-u1-2");
    expect(branchNameFor(c("abc1234", [], { subject: "…" }), [])).toBe("from-abc1234");
  });
});

describe("one branch", () => {
  it("shows what its tip reaches and nothing made elsewhere", () => {
    expect(onBranch(HISTORY, "decoupling").map((x) => x.hash)).toEqual(["add", "try", "place", "start"]);
    expect(onBranch(HISTORY, "main")).toEqual(HISTORY);
    expect(onBranch(HISTORY, "gone")).toEqual(HISTORY);
    expect(layout(onBranch(HISTORY, "decoupling")).map((r) => r.lane)).toEqual([0, 0, 0, 0]);
  });
});

describe("a file of a commit", () => {
  it("says what changed in a schematic or board, else its state", () => {
    expect(fileChange("modified", "added 2 tracks")).toBe("added 2 tracks");
    expect(fileChange("modified", undefined)).toBe("modified");
    expect(fileChange("added", "added 9 symbols")).toBe("added");
    expect(fileChange("deleted", "")).toBe("deleted");
  });
});
