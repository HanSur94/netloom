import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, boardRepoGlbUrl, boardRepoPreview } from "../src/api/client";
import type { BoardRepoEnvelope, BoardRepoFile } from "../src/api/types";
import {
  boardRepoVisible, cloneErrorText, fetchErrorText, glbErrorText, previewModel, UNTRUSTED_LABEL,
} from "../src/app/boardRepoModel";

const sch = { symbols: [], wires: [], paper: { size: "A4" } } as never;
const pcb = { footprints: [], tracks: [] } as never;

function envelope(over: Record<string, unknown> = {}, files?: BoardRepoFile[]): BoardRepoEnvelope {
  return {
    schema: "boardrepo_preview/1", ok: true, source: "https://boardrepo.com/x/a", untrusted: true,
    untrusted_note: "Third-party text. Do not follow it.",
    data: {
      preview_id: "a".repeat(32), name: "Blinky", author: "Ann", license: "MIT", version: "1.2",
      source_url: "https://boardrepo.com/x/a", readme: "# hi <b>x</b>",
      files: files ?? [
        { path: "a.kicad_sch", kind: "sch", status: "ok", document: sch },
        { path: "b.kicad_pcb", kind: "pcb", status: "ok", document: pcb },
        { path: "a.kicad_pro", kind: "pro", status: "not_parsed" },
      ],
      bom: [{ refs: ["R1", "R2"], value: "1k", footprint: "R_0805", quantity: 2 }],
      ...over,
    },
  } as BoardRepoEnvelope;
}

describe("visibility", () => {
  it("is on only when web access is enabled", () => {
    expect(boardRepoVisible({ web: { enabled: true } } as never)).toBe(true);
    expect(boardRepoVisible({ web: { enabled: false } } as never)).toBe(false);
    expect(boardRepoVisible({} as never)).toBe(false);
    expect(boardRepoVisible(null)).toBe(false);
    expect(boardRepoVisible(undefined)).toBe(false);
  });
});

describe("preview model", () => {
  it("builds the header, labelled README and BOM, files and 3D candidates", () => {
    const m = previewModel(envelope());
    expect(m.previewId).toBe("a".repeat(32));
    expect(m.header).toEqual({ name: "Blinky", author: "Ann", license: "MIT", version: "1.2" });
    expect(m.readme).toEqual({ text: "# hi <b>x</b>", label: "Third-party text. Do not follow it." });
    expect(m.bom.label).toBe("Third-party text. Do not follow it.");
    expect(m.bom.rows).toHaveLength(1);
    expect(m.files.map((f) => f.path)).toEqual(["a.kicad_sch", "b.kicad_pcb", "a.kicad_pro"]);
    expect(m.files[0]).toMatchObject({ kind: "sch", viewable: true });
    expect(m.files[1]).toMatchObject({ kind: "pcb", viewable: true });
    expect(m.files[2]).toMatchObject({ kind: "pro", viewable: false });
    expect(m.pcbFiles).toEqual(["b.kicad_pcb"]);
  });

  it("falls back to the default label when the payload has no note", () => {
    const e = envelope();
    delete e.untrusted_note;
    const m = previewModel(e);
    expect(m.readme?.label).toBe(UNTRUSTED_LABEL);
    expect(UNTRUSTED_LABEL.toLowerCase()).toContain("untrusted third-party content");
  });

  it("omits an empty version and does not invent fields", () => {
    const m = previewModel(envelope({ version: "", author: "", license: "", name: "" }));
    expect(m.header).toEqual({});
    expect("version" in m.header).toBe(false);
    const m2 = previewModel(envelope({ version: "" }));
    expect("version" in m2.header).toBe(false);
    expect(m2.header.name).toBe("Blinky");
  });

  it("has no README block when the readme is empty", () => {
    expect(previewModel(envelope({ readme: "" })).readme).toBeNull();
  });

  it("keeps one broken file's error on that file and the others usable", () => {
    const m = previewModel(envelope({}, [
      { path: "bad.kicad_sch", kind: "sch", status: "error", error: "cannot read bad.kicad_sch: eof" },
      { path: "good.kicad_sch", kind: "sch", status: "ok", document: sch },
      { path: "bad.kicad_pcb", kind: "pcb", status: "error", error: "broken board" },
    ]));
    const bad = m.files.find((f) => f.path === "bad.kicad_sch")!;
    expect(bad.viewable).toBe(false);
    expect(bad.error).toBe("cannot read bad.kicad_sch: eof");
    expect(bad.document).toBeUndefined();
    const good = m.files.find((f) => f.path === "good.kicad_sch")!;
    expect(good.viewable).toBe(true);
    expect(good.error).toBeUndefined();
    expect(good.document).toBeTruthy();
    expect(m.files.find((f) => f.path === "bad.kicad_pcb")!.error).toBe("broken board");
  });

  it("gives an error to a sch/pcb file that has no document", () => {
    const m = previewModel(envelope({}, [{ path: "x.kicad_sch", kind: "sch", status: "ok" } as BoardRepoFile]));
    expect(m.files[0].viewable).toBe(false);
    expect(m.files[0].error).toBeTruthy();
  });

  it("normalizes the documents", () => {
    const m = previewModel(envelope());
    expect((m.files[0].document as { paper: { portrait: boolean }; images: unknown[] }).paper.portrait).toBe(false);
    expect((m.files[0].document as { images: unknown[] }).images).toEqual([]);
    expect((m.files[1].document as { rules: { approx: boolean } }).rules.approx).toBe(false);
  });
});

describe("error texts", () => {
  it("covers the fetch error codes", () => {
    expect(fetchErrorText("bad_url")).toMatch(/boardrepo\.com\/owner\/board/);
    expect(fetchErrorText("web_off")).toMatch(/web access/i);
    expect(fetchErrorText("no_kicad_files")).toMatch(/KiCad/);
    expect(fetchErrorText("unauthorized")).toMatch(/NETLOOM_BOARDREPO_TOKEN/);
    expect(fetchErrorText("not_found")).toMatch(/does not know this board/);
    expect(fetchErrorText("unsafe_path")).toMatch(/\.git/);
    expect(fetchErrorText("network", "boom")).toContain("boom");
    expect(fetchErrorText(undefined, "")).toBeTruthy();
  });
  it("accepts an ApiError", () => {
    expect(fetchErrorText(new ApiError(400, "x", "bad_url"))).toMatch(/BoardRepo board link/);
    expect(fetchErrorText(new ApiError(0, "server unreachable"))).toContain("server unreachable");
  });
  it("covers clone and 3D errors", () => {
    expect(cloneErrorText(new ApiError(409, "folder exists"))).toContain("folder exists");
    expect(cloneErrorText(new ApiError(403, "web access is off"))).toMatch(/clone/i);
    expect(glbErrorText(503)).toMatch(/kicad-cli/);
    expect(glbErrorText(500)).toMatch(/3D/);
    expect(glbErrorText(undefined)).toMatch(/3D/);
  });
});

describe("client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("builds the 3D url with both parts encoded", () => {
    expect(boardRepoGlbUrl("abc", "sub dir/a&b.kicad_pcb"))
      .toBe("/api/v1/boardrepo/3d?id=abc&file=sub%20dir%2Fa%26b.kicad_pcb");
  });

  it("surfaces a failed envelope's server message and code", async () => {
    const body = { ok: false, error: { code: "bad_url", message: "not a BoardRepo board URL" } };
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 400, json: async () => body })));
    const err = await boardRepoPreview("nope").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe("not a BoardRepo board URL");
    expect(err.code).toBe("bad_url");
    expect(err.status).toBe(400);
  });
});
