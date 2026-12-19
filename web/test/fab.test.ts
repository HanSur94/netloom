import { describe, expect, it, vi } from "vitest";
import { FabTracker, HOUSE_OPTIONS, STEP_LABELS, revealZoneClick, problemText, renderJob } from "../src/app/fab";
import type { FabJob } from "../src/api/types";

const steps = (a: string, b: string, c: string) => [
  { name: "kicad_fab", state: a }, { name: "translate_bom_pnp", state: b }, { name: "jlcpcb_audit", state: c },
] as FabJob["steps"];

const done: FabJob = {
  id: "j1", state: "done", house: "jlcpcb", file: "b.kicad_pcb", current: null, steps: steps("done", "done", "done"), elapsed_s: 2.5,
  files: [
    { name: "gerbers/b-F_Cu.gtl", kind: "gerber", size: 2048, url: "/api/v1/fab/j1/file?name=gerbers%2Fb-F_Cu.gtl" },
    { name: "drill/b.drl", kind: "drill", size: 300, url: "/api/v1/fab/j1/file?name=drill%2Fb.drl" },
    { name: "bom.csv", kind: "bom", size: 400, url: "/api/v1/fab/j1/file?name=bom.csv" },
    { name: "cpl.csv", kind: "cpl", size: 200, url: "/api/v1/fab/j1/file?name=cpl.csv" },
  ],
  zip: "/api/v1/fab/j1/zip", zip_name: "b-jlcpcb.zip",
  audit: [
    { designators: ["R1", "R2"], value: "1k", footprint: "Resistor_SMD:R_0805", problems: [{ kind: "missing_lcsc" }] },
    { designators: ["U2"], value: "<b>LM1117</b>", footprint: "Package:SOT-223", problems: [{ kind: "missing_lcsc" }, { kind: "rotation_offset", from: "90", to: "270.00" }] },
    { designators: ["J1"], value: "USB-C", footprint: "Conn:USB_C", problems: [{ kind: "rotation_manual" }] },
    { designators: ["R9"], value: "0R", footprint: "Resistor_SMD:R_0805", problems: [{ kind: "dnp" }] },
  ],
  totals: { bom_rows: 5, cpl_rows: 6, filtered_orphans: 1, filtered_orphan_samples: ["TP9"], basic_count: 1, extended_count: 2, extended_fee_usd: 6 },
};

describe("fabrication pane", () => {
  it("offers JLCPCB (default), PCBWay and NextPCB, all enabled and without a suffix", () => {
    expect(HOUSE_OPTIONS).toBe('<option value="jlcpcb" selected>JLCPCB</option><option value="pcbway">PCBWay</option><option value="nextpcb">NextPCB</option>');
    expect(HOUSE_OPTIONS).not.toContain("disabled");
    expect(HOUSE_OPTIONS).not.toContain("not yet");
  });

  it("labels the writer steps of the new houses", () => {
    expect(STEP_LABELS.pcbway).toBe("PCBWay format (BOM and positions)");
    expect(STEP_LABELS.nextpcb).toBe("NextPCB format (BOM and CPL)");
    const html = renderJob({ ...done, house: "pcbway", state: "running", current: "pcbway", steps: [{ name: "drc", state: "done" }, { name: "kicad_fab", state: "done" }, { name: "pcbway", state: "running" }] as FabJob["steps"], files: undefined, zip: undefined, audit: undefined });
    expect(html).toContain("PCBWay format (BOM and positions)");
    expect(html).not.toContain(">pcbway<");
  });

  it("shows the three steps of a running job with their state as text", () => {
    const html = renderJob({ ...done, state: "running", current: "translate_bom_pnp", steps: steps("done", "running", "pending"), files: undefined, zip: undefined, audit: undefined });
    expect(html).toContain("<b>Running</b>");
    expect(html.match(/<li class="/g)).toHaveLength(3);
    expect(html).toContain('<li class="done"><span class="fab-step">Gerbers, drill, positions and BOM</span> <span class="fab-step-state">done</span>');
    expect(html).toContain('<span class="fab-step-state">running…</span>');
    expect(html).toContain('<span class="fab-step-state">waiting</span>');
    expect(html).not.toContain("Download ZIP");
  });

  it("lists every file of a finished job by kind, each a link to its download URL, and one ZIP link", () => {
    const html = renderJob(done);
    expect(html).toContain("<b>Done</b>");
    for (const f of done.files!) expect(html).toContain(`href="${f.url}"`);
    for (const label of ["Gerber", "Drill", "BOM", "CPL (positions)"]) expect(html).toContain(`<h3>${label}</h3>`);
    expect(html.match(/Download ZIP/g)).toHaveLength(1);
    expect(html).toContain('href="/api/v1/fab/j1/zip" download="b-jlcpcb.zip"');
  });

  it("has one audit row per part with a problem and every problem of a part in its row", () => {
    const html = renderJob(done);
    expect(html.match(/<tr><td class="mono">/g)).toHaveLength(4);
    expect(html).toContain("R1, R2");
    const u2 = html.slice(html.indexOf('<tr><td class="mono">U2'), html.indexOf('<tr><td class="mono">J1'));
    expect(u2).toContain("<td>missing</td>");
    expect(u2).toContain("<td>90° → 270.00°</td>");
    expect(html).toContain("<td>check manually</td>");
    expect(html).toContain("<td>DNP — left out</td>");
    expect(html).toContain("5 BOM rows, 6 placed parts, 1 placement(s) without a BOM row dropped (TP9), 1 basic, 2 extended parts, extended-part fee about 6 USD");
  });

  it("says so when no part has a problem instead of showing an empty table", () => {
    const html = renderJob({ ...done, audit: [] });
    expect(html).toContain("No part has a problem");
    expect(html).not.toContain("<table");
  });

  it("shows a failed job with its step and message and no ZIP or file list", () => {
    const html = renderJob({ ...done, state: "failed", steps: steps("done", "failed", "pending"), failed_step: "translate_bom_pnp", message: "cannot parse the BOM", files: undefined, zip: undefined });
    expect(html).toContain("<b>Failed</b> in JLCPCB format (BOM and CPL): cannot parse the BOM");
    expect(html).toContain('<span class="fab-step-state">failed</span>');
    expect(html).not.toContain("Download ZIP");
    expect(html).not.toContain("fab-files");
  });

  it("renders server text as text, never as HTML", () => {
    const html = renderJob({ ...done, files: [{ name: 'gerbers/<img src=x onerror="1">.gtl', kind: "gerber", size: 1, url: "/x" }] });
    expect(html).not.toContain("<b>LM1117</b>");
    expect(html).toContain("&lt;b&gt;LM1117&lt;/b&gt;");
    expect(html).not.toContain("<img");
    expect(renderJob({ ...done, state: "failed", message: "<script>x</script>", failed_step: "kicad_fab" })).not.toContain("<script>");
  });

  it("names the columns of each problem", () => {
    expect(problemText({ kind: "missing_lcsc" })).toEqual({ col: "lcsc", text: "missing" });
    expect(problemText({ kind: "rotation_offset", from: "0", to: "180.00" })).toEqual({ col: "rotation", text: "0° → 180.00°" });
    expect(problemText({ kind: "rotation_manual" }).col).toBe("rotation");
    expect(problemText({ kind: "dnp" }).col).toBe("dnp");
  });

  it("starts one job, polls it to the end, and refuses a second start meanwhile", async () => {
    const running = { ...done, state: "running" as const, steps: steps("running", "pending", "pending"), files: undefined };
    const start = vi.fn().mockResolvedValue(running);
    const status = vi.fn().mockResolvedValueOnce(running).mockResolvedValueOnce(done);
    const seen: string[] = [];
    const t: FabTracker = new FabTracker({ start, status, wait: async () => undefined }, () => seen.push(t.job?.state || (t.error ? "error" : "starting")));
    const first = t.start("b.kicad_pcb", "jlcpcb");
    expect(t.busy).toBe(true);
    await t.start("b.kicad_pcb", "jlcpcb"); // ignored: one is on its way
    await first;
    expect(start).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledWith("b.kicad_pcb", "jlcpcb");
    expect(status).toHaveBeenCalledTimes(2);
    expect(t.job!.state).toBe("done");
    expect(t.busy).toBe(false);
    expect(seen[seen.length - 1]).toBe("done");
  });

  it("shows why a start failed and lets Generate be used again", async () => {
    const start = vi.fn().mockRejectedValueOnce(new Error("house must be jlcpcb")).mockResolvedValueOnce(done);
    const t = new FabTracker({ start, status: vi.fn(), wait: async () => undefined }, () => undefined);
    await t.start("b.kicad_pcb", "jlcpcb");
    expect(t.error).toBe("house must be jlcpcb");
    expect(t.busy).toBe(false);
    expect(renderJob(t.job, t.error)).toContain("Could not start:</b> house must be jlcpcb");
    await t.start("b.kicad_pcb", "jlcpcb");
    expect(t.error).toBe("");
    expect(t.job!.state).toBe("done");
  });

  it("a status request that fails ends the job as failed instead of polling forever", async () => {
    const running = { ...done, state: "running" as const, current: "kicad_fab", steps: steps("running", "pending", "pending") };
    const t = new FabTracker({ start: vi.fn().mockResolvedValue(running), status: vi.fn().mockRejectedValue(new Error("server unreachable")), wait: async () => undefined }, () => undefined);
    await t.start("b.kicad_pcb", "jlcpcb");
    expect(t.job).toMatchObject({ state: "failed", message: "server unreachable" });
  });

  describe("DRC result", () => {
    const drc = (o: Partial<NonNullable<FabJob["drc"]>> = {}) => ({ ran: true, unrouted: 0, errors: 0, warnings: 0, reason: "", ...o });

    it("clean board: today's dialog plus one green pass line and the counts", () => {
      const html = renderJob({ ...done, drc: drc(), ready: true });
      expect(html.match(/DRC check passed/g)).toHaveLength(1);
      expect(html).toContain("0 unrouted connections, 0 DRC errors, 0 DRC warnings");
      expect(html).not.toContain("not ready");
      expect(html).not.toContain("data-confirm");
    });

    it("warnings only: no confirmation, the warning count shown", () => {
      const html = renderJob({ ...done, drc: drc({ warnings: 3 }), ready: true });
      expect(html).toContain("3 DRC warnings");
      expect(html).not.toContain("data-confirm");
      expect(html).not.toContain("not ready");
    });

    it("waiting for confirmation: says why, one Generate anyway, no files or ZIP", () => {
      const html = renderJob({ ...done, state: "needs_confirmation", drc: drc({ unrouted: 2, errors: 1 }), ready: false, files: undefined, zip: undefined });
      expect(html).toContain("not ready for fabrication");
      expect(html).toContain("2 connections are not routed and 1 design rule error");
      expect(html.match(/data-confirm/g)).toHaveLength(1);
      expect(html).toContain("2 unrouted connections, 1 DRC error, 0 DRC warnings");
      expect(html).not.toContain("DRC check passed");
      expect(html).not.toContain("Download ZIP");
    });

    it("confirmed but not ready: the message stays above the file list, the ZIP stays, no second confirmation", () => {
      const html = renderJob({ ...done, drc: drc({ errors: 4 }), ready: false });
      expect(html.indexOf("not ready for fabrication")).toBeGreaterThan(-1);
      expect(html.indexOf("not ready for fabrication")).toBeLessThan(html.indexOf("fab-files"));
      expect(html).toContain("Download ZIP");
      expect(html).not.toContain("data-confirm");
      expect(html).not.toContain("DRC check passed");
    });

    it("not checked: says so with the reason, no pass line, no confirmation", () => {
      const html = renderJob({ ...done, drc: drc({ ran: false, reason: "kicad-cli not found <x>" }), ready: false });
      expect(html).toContain("Board not checked");
      expect(html).toContain("kicad-cli not found &lt;x&gt;");
      expect(html).not.toContain("DRC check passed");
      expect(html).not.toContain("data-confirm");
    });

    it("a confirmed start passes the flag on", async () => {
      const start = vi.fn().mockResolvedValue({ ...done, drc: drc({ errors: 1 }) });
      const t = new FabTracker({ start, status: vi.fn(), wait: async () => undefined }, () => undefined);
      await t.start("b.kicad_pcb", "jlcpcb", true);
      expect(start).toHaveBeenCalledWith("b.kicad_pcb", "jlcpcb", true);
    });
  });
  describe("empty zones", () => {
    const drc = { ran: true, unrouted: 0, errors: 0, warnings: 0, reason: "" };
    const zone = (o = {}) => ({ uuid: "z-1", name: "GND pour", net: "GND", layer: "F.Cu", ...o });
    const withZones = (empty: ReturnType<typeof zone>[], ran = true, reason = "") =>
      ({ ...done, drc, zones: { ran, reason, empty } }) as FabJob;

    it("lists each empty zone with name, net and layer, and says the board is not ready", () => {
      const html = renderJob({ ...withZones([zone(), zone({ uuid: "z-2", name: "", net: "+5V", layer: "B.Cu" })]), state: "needs_confirmation" });
      expect(html).toContain("2 empty zones");
      expect(html).toContain('data-zone="z-1"');
      expect(html).toContain("GND pour");
      expect(html).toContain("Unnamed zone");
      expect(html).toContain("+5V");
      expect(html).toContain("B.Cu");
      expect(html).toContain("not ready for fabrication");
      expect(html).toContain("<b>This board is not ready for fabrication:</b> 2 empty zones.");
      expect(html).not.toContain("DRC check passed");
    });

    it("uses the singular and joins with the DRC wording", () => {
      const html = renderJob({ ...withZones([zone()]), drc: { ...drc, unrouted: 3, errors: 1 } });
      expect(html).toContain("3 connections are not routed, 1 design rule error and 1 empty zone.");
      expect(html).not.toContain("1 empty zones");
    });

    it("escapes zone strings", () => {
      const html = renderJob(withZones([zone({ name: "<img onerror=x>", uuid: 'a"b' })]));
      expect(html).not.toContain("<img");
      expect(html).toContain("&lt;img");
      expect(html).toContain('data-zone="a&quot;b"');
    });

    it("no empty zones: nothing extra and the pass line stays", () => {
      const html = renderJob(withZones([]));
      expect(html).not.toContain("fab-zones");
      expect(html).not.toContain("empty zone");
      expect(html).toContain("DRC check passed");
    });

    it("zones not run: shown as not checked, never passed", () => {
      const html = renderJob(withZones([], false, "no <fill>"));
      expect(html).toContain("Zones not checked.");
      expect(html).toContain("no &lt;fill&gt;");
      expect(html).not.toContain("DRC check passed");
    });

    it("a click on a zone row asks the host to reveal that zone; other clicks do not", () => {
      const reveal = vi.fn();
      const row = { dataset: { zone: "z-9" } };
      expect(revealZoneClick({ closest: (sel: string) => (sel === "[data-zone]" ? row : null) }, reveal)).toBe(true);
      expect(reveal).toHaveBeenCalledWith("z-9");
      reveal.mockClear();
      expect(revealZoneClick({ closest: () => null }, reveal)).toBe(false);
      expect(reveal).not.toHaveBeenCalled();
    });
  });

  describe("show over board", () => {
    it("is offered for a done job only", () => {
      expect(renderJob(done)).toContain("data-layers");
      expect(renderJob(done)).toContain("Show over board");
      for (const state of ["running", "failed", "needs_confirmation"] as const) {
        expect(renderJob({ ...done, state, files: undefined, zip: undefined, audit: undefined })).not.toContain("Show over board");
      }
    });

    it("puts a layer error next to the button and escapes it, the button stays enabled", () => {
      const html = renderJob(done, "", "gerbonara <b>x</b>");
      expect(html).toContain('class="fab-layers-err" role="alert"');
      expect(html).toContain("Could not load layers: gerbonara &lt;b&gt;x&lt;/b&gt;");
      expect(html).not.toContain('aria-disabled="true"');
    });

    it("shows a busy button while the layers load", () => {
      const html = renderJob(done, "", "", true);
      expect(html).toContain('aria-disabled="true"');
      expect(html).toContain("Loading layers…");
    });
  });
});
