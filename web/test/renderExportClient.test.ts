import { afterEach, expect, it, vi } from "vitest";
import { startRenderExport } from "../src/api/client";

afterEach(() => vi.unstubAllGlobals());

function stub() {
  const f = vi.fn(async (_url: string, _init?: RequestInit) =>
    new Response(JSON.stringify({ job: { id: "r1", state: "running" } }), { status: 200 }));
  vi.stubGlobal("fetch", f);
  return f;
}
const sent = (f: ReturnType<typeof stub>) => [f.mock.calls[0][0], JSON.parse(String(f.mock.calls[0][1]?.body))] as const;

it("sends file, format and the DXF options to export-render", async () => {
  const f = stub();
  await startRenderExport("a.kicad_pcb", "dxf", { layers: ["Edge.Cuts", "F.Cu"], per_layer: true, drill_holes: false });
  const [url, body] = sent(f);
  expect(url).toBe("/api/v1/pcb/export-render");
  expect(body).toEqual({ file: "a.kicad_pcb", format: "dxf", layers: ["Edge.Cuts", "F.Cu"], per_layer: true, drill_holes: false });
});

it("still sends exactly file and format for PDF and SVG", async () => {
  for (const format of ["pdf", "svg"] as const) {
    const f = stub();
    await startRenderExport("a.kicad_pcb", format);
    expect(sent(f)[1]).toEqual({ file: "a.kicad_pcb", format });
    vi.unstubAllGlobals();
  }
});
