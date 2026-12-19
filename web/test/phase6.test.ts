import { describe, expect, it } from "vitest";
import type { Footprint, PcbDocument } from "../src/api/types";
import { ago, textSummary } from "../src/app/autosave";
import { commentCount, commentPins, pinAt } from "../src/app/comments";
import type { DesignComment } from "../src/app/comments";
import { reportLines } from "../src/app/foreignImport";
import { commitProblem, sortFiles, stampDate, stampLabel } from "../src/app/historyPane";
import { alignedTransform, modelParts, placementOf, readTransform, sameTransform, savedTransform } from "../src/app/modelPanel";
import { choiceProblem, defaultChoice, sizeLabel } from "../src/app/partImport";
import type { StagedImport } from "../src/app/partImport";
import { keyLabel, quickKeyFor, quickKeyProblem } from "../src/app/quickPlace";
import { cleanupAt, cleanupPreview, cleanupText, connectPreview, proposalText } from "../src/app/schAssist";
import type { CleanupList, ConnectProposal } from "../src/app/schAssist";
import { editRefusal, endsIn, people, pinText, shareBody, shareCaption, startRequest } from "../src/app/share";
import type { ShareState } from "../src/app/share";
import { groupRows } from "../src/app/tickPanel";
import { modelBoxToFootprint } from "../src/board3d/modelTransform";
import { rulerLabel, rulerValues, snapRuler, snapSet, snapToOrigin } from "../src/pcb/measure";

describe("quick-place keys", () => {
  const rows = [
    { key: "r", lib_id: "Device:R", value: "" },
    { key: "D", lib_id: "Device:LED", value: "red" },
  ];
  it("matches the exact key, case included, and never with a modifier", () => {
    expect(quickKeyFor({ key: "r" }, rows)?.lib_id).toBe("Device:R");
    expect(quickKeyFor({ key: "D" }, rows)?.value).toBe("red");
    expect(quickKeyFor({ key: "d" }, rows)).toBeNull();
    expect(quickKeyFor({ key: "R" }, rows)).toBeNull();
    expect(quickKeyFor({ key: "r", metaKey: true }, rows)).toBeNull();
    expect(quickKeyFor({ key: "r", ctrlKey: true }, rows)).toBeNull();
    expect(quickKeyFor({ key: "Enter" }, rows)).toBeNull();
  });
  it("names the first problem of a key table", () => {
    expect(quickKeyProblem(rows, "wl")).toBe("");
    expect(quickKeyProblem([{ key: "w", lib_id: "Device:R", value: "" }], "wl")).toContain("already used");
    expect(quickKeyProblem([...rows, rows[0]], "")).toContain("used twice");
    expect(quickKeyProblem([{ key: "rr", lib_id: "Device:R", value: "" }], "")).toContain("not a key");
    expect(quickKeyProblem([{ key: "z", lib_id: "Resistor", value: "" }], "")).toContain("Library:Symbol");
  });
  it("shows a capital as Shift", () => {
    expect(keyLabel("D")).toBe("Shift+D");
    expect(keyLabel("r")).toBe("R");
  });
});

describe("auto-connect and cleanup previews", () => {
  const pin = (part: string, number: string, name: string, at: [number, number]) => ({ uuid: part, part, number, name, at });
  const proposals: ConnectProposal[] = [
    { id: "a", kind: "wire", a: pin("U1", "5", "SDA", [10, 10]), b: pin("U2", "2", "SDA", [20, 10]), wire: [[10, 10], [20, 10]] },
    { id: "b", kind: "label", a: pin("U1", "6", "SCL", [10, 12]), b: pin("U2", "3", "SCL", [90, 40]), label: "SCL" },
    { id: "c", kind: "power", a: pin("U1", "1", "VCC", [10, 0]), b: pin("U2", "8", "VCC", [90, 0]), power: "VCC" },
  ];
  it("draws only the ticked proposals", () => {
    const all = connectPreview(proposals, new Set(["a", "b", "c"]));
    expect(all.lines).toEqual([[[10, 10], [20, 10]]]);
    expect(all.notes.map((n) => n.text).sort()).toEqual(["SCL", "SCL", "VCC", "VCC"]);
    expect(all.marks.length).toBe(4);
    const one = connectPreview(proposals, new Set(["b"]));
    expect(one.lines).toEqual([]);
    expect(one.notes.every((n) => n.text === "SCL")).toBe(true);
    expect(connectPreview(proposals, new Set()).marks).toEqual([]);
  });
  it("previews labels and power symbols where the backend places them, with their stubs", () => {
    const place = (at: [number, number], dir: "left" | "right" | "up" | "down", stub: [number, number][] = []) => ({ at, rot: 0, dir, stub });
    const placed: ConnectProposal[] = [
      { ...proposals[1], id: "p1", placement: { a: place([8, 12], "left", [[10, 12], [8, 12]]), b: place([90, 40], "right") } },
      { ...proposals[2], id: "p2", placement: { a: place([10, -2], "up", [[10, 0], [10, -2]]), b: place([90, 0], "up") } },
      { ...proposals[1], id: "p3", b: proposals[1].a, placement: { a: place([8, 12], "left", [[10, 12], [8, 12]]), b: place([8, 12], "left", [[10, 12], [8, 12]]) } },
    ];
    const pv = connectPreview(placed, new Set(["p1", "p2"]));
    expect(pv.notes).toEqual([
      { at: [8, 12], text: "SCL", dir: "left" },
      { at: [90, 40], text: "SCL", dir: "right" },
      { at: [10, -2], text: "VCC", dir: "up" },
      { at: [90, 0], text: "VCC", dir: "up" },
    ]);
    expect(pv.lines).toEqual([[[10, 12], [8, 12]], [[10, 0], [10, -2]]]);
    expect(pv.marks.length).toBe(4);
    const shared = connectPreview(placed, new Set(["p1", "p3"]));
    expect(shared.notes.filter((n) => n.at[0] === 8).length).toBe(1);
    expect(connectPreview(placed, new Set()).notes).toEqual([]);
  });
  it("falls back to the pin end without placement data", () => {
    const pv = connectPreview(proposals, new Set(["b"]));
    expect(pv.notes).toEqual([{ at: [10, 12], text: "SCL" }, { at: [90, 40], text: "SCL" }]);
    expect(pv.lines).toEqual([]);
  });
  it("describes a proposal in one line", () => {
    expect(proposalText(proposals[0])).toEqual({ text: "U1.5 SDA — U2.2 SDA", sub: "wire" });
    expect(proposalText(proposals[2]).sub).toBe("power VCC");
  });
  const list: CleanupList = {
    count: 2,
    groups: [
      { category: "dangling_wires", label: "Dangling wires", items: [{ uuid: "w1", at: [[0, 0], [10, 0]], text: "" }] },
      { category: "stray_no_connects", label: "Stray no-connects", items: [{ uuid: "n1", at: [5, 5], text: "" }] },
    ],
    merges: [{ uuid: "m1", removed: ["m2"], start: [0, 20], end: [30, 20] }, { uuid: "w1", removed: ["w9"], start: [0, 0], end: [20, 0] }],
  };
  it("marks what goes and joins only wires that stay", () => {
    const p = cleanupPreview(list, new Set(["w1", "n1"]), true);
    expect(p.cuts).toEqual([[[0, 0], [10, 0]]]);
    expect(p.marks).toEqual([[5, 5]]);
    expect(p.lines).toEqual([[[0, 20], [30, 20]]]); // the run that contains w1 is not joined
    expect(cleanupPreview(list, new Set(), false).lines).toEqual([]);
    expect(cleanupPreview(list, new Set(), true).lines.length).toBe(2);
  });
  it("places a row at the middle of its wire", () => {
    expect(cleanupAt(list.groups[0].items[0])).toEqual([5, 0]);
    expect(cleanupText(list.groups[1].items[0])).toEqual({ text: "marker", sub: "5.00, 5.00" });
    expect(cleanupText({ uuid: "l", at: [1, 2], text: "LOST" }).text).toBe("LOST");
  });
  it("groups rows in first-seen order", () => {
    const g = groupRows([{ id: "1", group: "B", text: "" }, { id: "2", group: "A", text: "" }, { id: "3", group: "B", text: "" }]);
    expect(g.map((x) => [x.group, x.rows.length])).toEqual([["B", 2], ["A", 1]]);
  });
});

describe("comments", () => {
  const c = (id: string, resolved: boolean): DesignComment => ({ id, anchors: ["u"], bbox: [10, 20, 30, 40], thread: [{ text: "x" }], resolved });
  it("pins sit at the top-right corner and keep their number", () => {
    const pins = commentPins([c("a", false), c("b", true), c("c", false)], null, false);
    expect(pins.map((p) => [p.id, p.n])).toEqual([["a", 1], ["c", 3]]);
    expect(pins[0].at).toEqual([30, 20]);
    expect(commentPins([c("a", false), c("b", true)], "b", false).map((p) => p.id)).toEqual(["a", "b"]);
    expect(commentPins([c("b", true)], null, true)[0].resolved).toBe(true);
  });
  it("hits a pin where it is drawn", () => {
    const pins = commentPins([c("a", false)], null, false);
    expect(pinAt(pins, [30, 20 - 10 / 4], 4)?.id).toBe("a"); // 10 px above the anchor at scale 4
    expect(pinAt(pins, [30, 30], 4)).toBeNull();
  });
  it("counts open and resolved threads", () => {
    expect(commentCount([c("a", false), c("b", true), c("c", true)])).toBe("1 open, 2 resolved");
    expect(commentCount([])).toBe("0 open");
  });
});

describe("measure tool", () => {
  const doc = {
    footprints: [{ pads: [{ at: [10, 10] }, { at: [12.54, 10] }, { at: [15.08, 10] }] }],
    vias: [{ at: [40, 40] }],
    tracks: [{ a: [0, 0], b: [5, 0] }],
    graphics: [
      { layer: "Edge.Cuts", t: "polygon", pts: [[0, 0], [50, 0], [50, 30], [0, 30]] },
      { layer: "F.SilkS", t: "poly", pts: [[100, 100], [110, 100]] },
    ],
  } as unknown as PcbDocument;
  const set = snapSet(doc);
  it("measures the 2.54 mm pitch between header pins", () => {
    const a = snapRuler([10.1, 9.95], set, 0.5)!;
    const b = snapRuler([12.6, 10.1], set, 0.5)!;
    expect(rulerValues({ a, b })).toEqual({ dx: 2.54, dy: 0, d: 2.54, angle: 0 });
    expect(rulerLabel({ a, b })).toBe("2.54 mm, dx 2.54, dy 0");
    expect(rulerValues({ a: [0, 0], b: [3, 4] }).d).toBe(5);
    expect(rulerValues({ a: [0, 0], b: [0, -2] }).angle).toBe(90); // up on the screen
  });
  it("snaps to points first, then to the board outline, and to nothing far away", () => {
    expect(snapRuler([40.2, 39.9], set, 0.5)).toEqual([40, 40]);
    expect(snapRuler([25, 0.3], set, 0.5)).toEqual([25, 0]); // on the edge
    expect(snapRuler([50.2, 29.8], set, 0.5)).toEqual([50, 30]); // the corner wins over the edge
    expect(snapRuler([25, 15], set, 0.5)).toBeNull();
    expect(snapRuler([105, 100], set, 0.5)).toBeNull(); // silkscreen is not an edge
    expect(set.edges.length).toBe(4); // the outline polygon is closed
  });
  it("snaps to a grid that starts at a moved origin", () => {
    const p = snapToOrigin([10.3, 5.2], 0.25, [0.1, 0.1]);
    expect(p[0]).toBeCloseTo(10.35, 9);
    expect(p[1]).toBeCloseTo(5.1, 9);
    expect(snapToOrigin([1, 1], 0.5, [0, 0])).toEqual([1, 1]);
  });
});

describe("3D model alignment", () => {
  const fp = { uuid: "f", ref: "U1", value: "IC", at: [100, 50], rot: 0, side: "F", pads: [{ at: [98, 50] }, { at: [102, 50] }],
    model: { path: "${KIPRJMOD}/m.step", offset: [0, 0, 0], rotate: [0, 0, 0], scale: [1, 1, 1] } } as unknown as Footprint;
  it("reads number fields and names what is wrong", () => {
    const fields: Record<string, string> = {};
    for (const g of ["offset", "rotate", "scale"]) for (let i = 0; i < 3; i++) fields[`${g}${i}`] = g === "scale" ? "1" : "0";
    expect(readTransform(fields)).toEqual({ offset: [0, 0, 0], rotate: [0, 0, 0], scale: [1, 1, 1] });
    expect(readTransform({ ...fields, offset1: "1,5" })).toMatchObject({ offset: [0, 1.5, 0] });
    expect(readTransform({ ...fields, rotate2: "x" })).toBe("rotate z is not a number");
    expect(readTransform({ ...fields, scale0: "0" })).toBe("scale must not be 0");
    expect(readTransform({ ...fields, offset0: "" })).toBe("offset x is not a number");
  });
  it("auto-align puts the model's bottom on the board and its centre on the pads", () => {
    // a 4 x 2 x 1 mm body exported 3 mm to the right of the pads and floating 0.5 mm above the board
    const t = 1.6;
    const box = { min: [0.101, (t + 0.5) / 1000, 0.049] as [number, number, number], max: [0.105, (t + 1.5) / 1000, 0.051] as [number, number, number] };
    const aligned = alignedTransform(fp, t, box);
    expect(aligned.offset[0]).toBeCloseTo(-3, 6);
    expect(aligned.offset[1]).toBeCloseTo(0, 6);
    expect(aligned.offset[2]).toBeCloseTo(-0.5, 6);
    expect(aligned.rotate).toEqual([0, 0, 0]);
    const inFp = modelBoxToFootprint(placementOf(fp, t), box);
    expect(inFp.min[2]).toBeCloseTo(0.5, 6);
    expect(sameTransform(savedTransform(fp), aligned)).toBe(false);
    expect(sameTransform(savedTransform(fp), savedTransform(fp))).toBe(true);
  });
  it("lists only footprints that have a model", () => {
    const doc = { footprints: [{ ...fp, ref: "U10" }, { ...fp, ref: "U2" }, { ...fp, ref: "H1", model: null }] } as unknown as PcbDocument;
    expect(modelParts(doc).map((f) => f.ref)).toEqual(["U2", "U10"]);
  });
});

describe("part file import", () => {
  const staged: StagedImport = {
    id: "x", name: "p.zip", warnings: [],
    symbols: [{ name: "A", file: "a.kicad_sym", pins: 2, footprint: "F", value: "A", extends: "", exists: false, preview: null },
      { name: "B", file: "a.kicad_sym", pins: 2, footprint: "", value: "B", extends: "", exists: true, preview: null }],
    footprints: [{ name: "F", file: "f.kicad_mod", pads: 2, models: [], exists: false, preview: null }],
    models: [{ name: "F.step", file: "F.step", size: 2048 }],
  };
  it("ticks everything new and leaves existing items for the user to decide", () => {
    expect(defaultChoice(staged)).toEqual({ symbols: ["A"], footprints: ["F"], models: ["F.step"], overwrite: false });
  });
  it("asks for the Replace tick before overwriting", () => {
    expect(choiceProblem(staged, defaultChoice(staged))).toBe("");
    expect(choiceProblem(staged, { symbols: [], footprints: [], models: [], overwrite: false })).toContain("Tick at least one");
    expect(choiceProblem(staged, { symbols: ["B"], footprints: [], models: [], overwrite: false })).toContain("B already exists");
    expect(choiceProblem(staged, { symbols: ["B"], footprints: [], models: [], overwrite: true })).toBe("");
  });
  it("writes sizes for people", () => {
    expect(sizeLabel(2048)).toBe("2 kB");
    expect(sizeLabel(3 * 1024 * 1024)).toBe("3.0 MB");
  });
});

describe("history and git pane", () => {
  it("reads a version stamp as UTC", () => {
    expect(stampDate("20261126T125052_653Z")?.toISOString()).toBe("2026-11-26T12:50:52.653Z");
    expect(stampDate("yesterday")).toBeNull();
    const now = new Date(Date.UTC(2026, 10, 26, 13, 0, 0));
    expect(stampLabel("20261126T125052_653Z", now)).toMatch(/^today \d\d:50:52$/);
    expect(stampLabel("20261001T080000_000Z", now)).toMatch(/^1 Oct \d\d:00$/);
    expect(stampLabel("junk")).toBe("junk");
  });
  it("orders conflicts first, then staged files", () => {
    const f = (path: string, staged: boolean, state = "modified") => ({ path, staged, unstaged: !staged, state, design: false });
    expect(sortFiles([f("b", false), f("a", true), f("z", false, "conflict"), f("c", false)]).map((x) => x.path)).toEqual(["z", "a", "b", "c"]);
  });
  it("says why Commit is not ready", () => {
    const st = { git: true, repo: true, files: [{ path: "a", staged: false, unstaged: true, state: "modified", design: true }] };
    expect(commitProblem(null, "x")).toBe("not a git repository");
    expect(commitProblem(st, "x")).toBe("stage files to commit");
    st.files[0].staged = true;
    expect(commitProblem(st, " ")).toBe("write a message");
    expect(commitProblem(st, "add R3")).toBe("");
    st.files[0].state = "conflict";
    expect(commitProblem(st, "x")).toBe("resolve the merge conflicts first");
    expect(commitProblem({ git: true, repo: true, files: [], merging: true }, "merge")).toBe("");
  });
});

describe("autosave and import reports", () => {
  it("summarises a draft against the saved text", () => {
    expect(textSummary("a\nb\nc", "a\nx\nc")).toBe("3 lines, 1 differs from the saved file");
    expect(textSummary("a", "a\nb\nc")).toBe("1 line, 2 differ from the saved file");
  });
  it("says how long ago a draft was written", () => {
    expect(ago(1000, 1030)).toBe("a moment ago");
    expect(ago(1000, 1000 + 600)).toBe("10 minutes ago");
    expect(ago(1000, 1000 + 7200)).toBe("2 hours ago");
    expect(ago(1000, 1000 + 86400 * 3)).toBe("3 days ago");
  });
  it("turns an import report into plain lines", () => {
    const lines = reportLines({
      name: "b", format: "eagle", project_dir: "/p", sources: [], warnings: ["w"], missing: ["schematic"],
      documents: {
        board: { source: "/x/b.brd", converter: "kicad-cli", output: "b.kicad_pcb", warnings: ["w"] },
        schematic: { source: "/x/b.sch", converter: null, output: null, warnings: [], skipped: "not supported" },
      },
    });
    expect(lines).toEqual([
      { text: "board: b.brd → b.kicad_pcb (1 warning)", level: "warn" },
      { text: "schematic: b.sch was not converted (not supported)", level: "warn" },
      { text: "no schematic file was given, so the project has none", level: "warn" },
    ]);
  });
});

describe("shared session roles", () => {
  const edit = [{ op: "add-wire" }];
  const comment = [{ op: "add-comment" }, { op: "comment-reply" }];
  it("lets each role send only what the server will take", () => {
    expect(editRefusal("host", edit)).toBe("");
    expect(editRefusal("edit", edit)).toBe("");
    expect(editRefusal("comment", comment)).toBe("");
    expect(editRefusal("comment", edit)).toContain("comment");
    expect(editRefusal("comment", [...comment, ...edit])).not.toBe("");
    expect(editRefusal("comment", [])).not.toBe("");
    expect(editRefusal("view", comment)).toContain("view");
  });
  it("formats the PIN, the time left and the people list", () => {
    expect(pinText("123456")).toBe("123 456");
    expect(endsIn(1000 + 3 * 3600 + 12 * 60, 1000)).toBe("ends in 3 h 12 min");
    expect(endsIn(1000 + 300, 1000)).toBe("ends in 5 min");
    expect(endsIn(900, 1000)).toBe("ends now");
    const list = [{ actor: "Zoe", role: "view" }, { actor: "Host", role: "host" }, { actor: "kicad-agent" }, { actor: "Ada", role: "edit" }];
    expect(people(list, "Host").map((p) => p.actor)).toEqual(["Ada", "Zoe"]);
  });
});

describe("share dialog network choice", () => {
  const idle: ShareState = { active: false, lan: true, tailnet: { available: true, reason: "" } };
  const MSG = "Install Tailscale (tailscale.com) and sign in to share beyond your network";
  it("selects Local network by default and sends no tailnet", () => {
    const html = shareBody(idle, { network: "lan", error: "" });
    expect(html).toMatch(/data-net="lan"[^>]*class="sel"|class="sel"[^>]*data-net="lan"/);
    expect(html).toContain("not encrypted");
    expect(html).not.toContain("Certificate Transparency");
    expect(startRequest("view", "4", "lan").network).toBe("lan");
  });
  it("disables Tailnet with the server's message when unavailable", () => {
    const html = shareBody({ ...idle, tailnet: { available: false, reason: MSG } }, { network: "tailnet", error: "" });
    expect(html).toContain(MSG);
    expect(html).toMatch(/data-net="tailnet"[^>]*aria-disabled="true"/);
    expect(html).toContain("not encrypted"); // fell back to Local network
  });
  it("sends the chosen network and notes the Certificate Transparency logs", () => {
    const html = shareBody(idle, { network: "tailnet", error: "" });
    expect(html).toContain("public Certificate Transparency logs");
    expect(html).not.toContain("not encrypted");
    expect(html).not.toContain("No local network address");
    expect(startRequest("edit", "1", "tailnet")).toEqual({ role: "edit", hours: 1, network: "tailnet" });
  });
  it("shows the server's start error and escapes it", () => {
    const html = shareBody(idle, { network: "tailnet", error: "cert failed <b>. Turn on HTTPS" });
    expect(html).toContain('role="alert"');
    expect(html).toContain("cert failed &lt;b&gt;. Turn on HTTPS");
  });
  it("shows the plain-HTTP warning for LAN shares only", () => {
    const run: ShareState = { active: true, lan: true, url: "https://m.tail1.ts.net:5000", network: "tailnet", access: [], guests: [] };
    const tail = shareBody(run, { network: "lan", error: "" });
    expect(tail).not.toContain("not encrypted");
    expect(shareCaption(run)).toBe("over your tailnet, HTTPS");
    expect(shareCaption({ ...run, network: "lan" })).toBe("");
    expect(tail).toContain("m.tail1.ts.net");
    expect(shareBody({ ...run, network: "lan", url: "http://192.168.0.2:5000" }, { network: "lan", error: "" })).toContain("not encrypted");
  });
});
