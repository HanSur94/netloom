import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../src/api/client", async (orig) => ({
  ...(await orig<typeof import("../src/api/client")>()),
  boardRepoPreview: vi.fn(), boardRepoDiscard: vi.fn(), boardRepoClone: vi.fn(),
  boardRepoGlbUrl: vi.fn((id: string, file: string) => `/glb?id=${id}&file=${file}`),
  fetchSchematic: vi.fn(), fetchBoard: vi.fn(), gitDocumentAt: vi.fn(), boardGlbUrl: vi.fn(),
}));

import * as client from "../src/api/client";
import type { BoardRepoEnvelope } from "../src/api/types";
import { BoardRepoFlow, clientDeps, type BoardRepoDeps } from "../src/app/boardRepo";

const m = vi.mocked(client);
const sch = { symbols: [], wires: [], paper: { size: "A4" } } as never;
const pcb = { footprints: [], tracks: [] } as never;
const ID = "a".repeat(32);

const envelope = (): BoardRepoEnvelope => ({
  schema: "boardrepo_preview/1", ok: true, source: "u", untrusted: true,
  data: {
    preview_id: ID, name: "Blinky", author: "Ann", license: "MIT", version: "1.2", source_url: "u", readme: "hi",
    files: [
      { path: "a.kicad_sch", kind: "sch", status: "ok", document: sch },
      { path: "bad.kicad_sch", kind: "sch", status: "error", error: "unexpected token" },
      { path: "b.kicad_pcb", kind: "pcb", status: "ok", document: pcb },
    ],
    bom: [{ refs: ["R1"], value: "1k", footprint: "R_0805", quantity: 1 }],
  },
} as BoardRepoEnvelope);

function setup() {
  const ui = {
    showGlb: vi.fn(async (_url: string) => undefined), hideGlb: vi.fn(),
    showDocument: vi.fn(), endDocument: vi.fn(), openClone: vi.fn(), toast: vi.fn(),
  };
  const deps: BoardRepoDeps = { ...clientDeps(), ...ui };
  const flow = new BoardRepoFlow(deps);
  flow.start();
  return { flow, ui };
}

const forbiddenUntouched = () => {
  for (const f of [m.fetchSchematic, m.fetchBoard, m.gitDocumentAt, m.boardGlbUrl]) expect(f).not.toHaveBeenCalled();
};

beforeEach(() => {
  vi.clearAllMocks();
  m.boardRepoPreview.mockResolvedValue(envelope());
  m.boardRepoDiscard.mockResolvedValue({ ok: true });
  m.boardRepoClone.mockResolvedValue({} as never);
});

describe("preview flow", () => {
  it("opens, shows schematic, PCB and 3D, closes - never touching the open project's routes", async () => {
    const { flow, ui } = setup();
    await flow.open(" https://boardrepo.com/x/a ");
    expect(m.boardRepoPreview).toHaveBeenCalledWith("https://boardrepo.com/x/a");
    expect(flow.stage).toBe("preview");

    flow.showFile("a.kicad_sch");
    expect(ui.showDocument).toHaveBeenLastCalledWith("sch", expect.anything(), expect.stringContaining("a.kicad_sch"), expect.any(Function));
    flow.showFile("b.kicad_pcb");
    expect(ui.endDocument).toHaveBeenCalledTimes(1); // the schematic preview ended before the board one
    expect(ui.showDocument).toHaveBeenLastCalledWith("pcb", expect.anything(), expect.stringContaining("b.kicad_pcb"), expect.any(Function));

    await flow.show3d("b.kicad_pcb");
    expect(ui.showGlb).toHaveBeenCalledWith(`/glb?id=${ID}&file=b.kicad_pcb`);
    expect(m.boardRepoGlbUrl).toHaveBeenCalledWith(ID, "b.kicad_pcb");
    expect(flow.glb).toEqual({ status: "ok", file: "b.kicad_pcb" });

    await flow.close();
    expect(flow.isOpen).toBe(false);
    forbiddenUntouched();
  });

  it("a file with a parse error cannot be opened, the others can", async () => {
    const { flow, ui } = setup();
    await flow.open("u");
    const bad = flow.model!.files.find((f) => f.path === "bad.kicad_sch")!;
    expect(bad).toMatchObject({ viewable: false, error: "unexpected token" });
    flow.showFile("bad.kicad_sch");
    expect(ui.showDocument).not.toHaveBeenCalled();
    flow.showFile("a.kicad_sch");
    expect(ui.showDocument).toHaveBeenCalledTimes(1);
  });

  it("the preview ending from the canvas brings the view back", async () => {
    const { flow, ui } = setup();
    await flow.open("u");
    flow.showFile("a.kicad_sch");
    expect(flow.viewing).toBe("a.kicad_sch");
    ui.showDocument.mock.calls[0][3]();
    expect(flow.viewing).toBeNull();
    expect(flow.isOpen).toBe(true);
  });

  it("a failing 3D load replaces the view with a message and the rest stays usable", async () => {
    const { flow, ui } = setup();
    ui.showGlb.mockRejectedValueOnce(Object.assign(new Error("http 503"), { status: 503 }));
    await flow.open("u");
    await flow.show3d("b.kicad_pcb");
    expect(flow.glb).toMatchObject({ status: "error" });
    expect((flow.glb as { message: string }).message).toContain("kicad-cli");
    expect(flow.stage).toBe("preview");
    flow.showFile("a.kicad_sch");
    expect(ui.showDocument).toHaveBeenCalled();
  });

  it("a failed fetch shows the error text and leaves nothing behind", async () => {
    const { flow, ui } = setup();
    m.boardRepoPreview.mockRejectedValueOnce(new client.ApiError(400, "no", "bad_url"));
    await flow.open("nope");
    expect(flow.stage).toBe("prompt");
    expect(flow.message).toContain("not a BoardRepo board link");
    expect(flow.busy).toBe(false);
    expect(ui.showDocument).not.toHaveBeenCalled();
    expect(m.boardRepoDiscard).not.toHaveBeenCalled();
  });
});

describe("close", () => {
  it("discards by preview id and ends the read-only preview it started", async () => {
    const { flow, ui } = setup();
    await flow.open("u");
    flow.showFile("a.kicad_sch");
    await flow.close();
    expect(m.boardRepoDiscard).toHaveBeenCalledWith(ID);
    expect(ui.endDocument).toHaveBeenCalledTimes(1);
    expect(flow.viewing).toBeNull();
  });

  it("closing the prompt does not call discard; a failing discard is reported but closes", async () => {
    const a = setup();
    await a.flow.close();
    expect(m.boardRepoDiscard).not.toHaveBeenCalled();

    const b = setup();
    m.boardRepoDiscard.mockRejectedValueOnce(new Error("boom"));
    await b.flow.open("u");
    await b.flow.close();
    expect(b.flow.isOpen).toBe(false);
    expect(b.ui.toast).toHaveBeenCalledWith(expect.stringContaining("boom"), true);
  });

  it("a preview that arrives after closing is discarded", async () => {
    const { flow, ui } = setup();
    const p = flow.open("u");
    await flow.close();
    await p;
    expect(m.boardRepoDiscard).toHaveBeenCalledWith(ID);
    expect(flow.model).toBeNull();
    expect(ui.showDocument).not.toHaveBeenCalled();
  });
});

describe("welcome entry", () => {
  it("is rendered only when web access is on", async () => {
    const { boardRepoEntryHtml } = await import("../src/app/welcome");
    expect(boardRepoEntryHtml({ web: { enabled: true } } as never)).toContain("Open from BoardRepo");
    expect(boardRepoEntryHtml({ web: { enabled: false } } as never)).toBe("");
    expect(boardRepoEntryHtml(null)).toBe("");
  });
});

describe("clone", () => {
  it("calls the clone route with the url and preview id, then opens the new project", async () => {
    const { flow, ui } = setup();
    await flow.open("https://boardrepo.com/x/a");
    await flow.clone();
    expect(m.boardRepoClone).toHaveBeenCalledWith("https://boardrepo.com/x/a", ID);
    expect(ui.openClone).toHaveBeenCalledTimes(1);
    expect(m.boardRepoClone.mock.invocationCallOrder[0]).toBeLessThan(ui.openClone.mock.invocationCallOrder[0]);
  });

  it("a failed clone shows a message, opens nothing and the preview stays", async () => {
    const { flow, ui } = setup();
    await flow.open("u");
    m.boardRepoClone.mockRejectedValueOnce(new Error("disk full"));
    await flow.clone();
    expect(ui.openClone).not.toHaveBeenCalled();
    expect(flow.message).toContain("disk full");
    expect(flow.stage).toBe("preview");
    expect(flow.busy).toBe(false);
  });
});
