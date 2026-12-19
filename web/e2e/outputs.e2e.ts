// Outputs and simulation models: the fabrication pane, the BOM with prices,
// and the choice step for parts without a simulation model. The job, price
// and run APIs are answered by route stubs (no kicad-cli, no network).

import { expect, open, test } from "./helpers";

const menu = async (page: import("@playwright/test").Page, name: string) => {
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name }).click();
};

const steps = (a: string, b: string, c: string) => [{ name: "drc", state: "done" }, { name: "kicad_fab", state: a }, { name: "translate_bom_pnp", state: b }, { name: "jlcpcb_audit", state: c }];

test("fabrication pane: one Generate, the steps, then files, ZIP and the audit; a failure shows its step", async ({ page }) => {
  await open(page, "sch");
  let starts = 0;
  let polls = 0;
  const base = { id: "job1", house: "jlcpcb", file: "rc_led.kicad_pcb", current: null, elapsed_s: 1.5 };
  const done = {
    ...base, state: "done", ready: true, drc: { ran: true, unrouted: 0, errors: 0, warnings: 2, reason: "" }, steps: steps("done", "done", "done"), zip: "/api/v1/fab/job1/zip", zip_name: "rc_led-jlcpcb.zip",
    files: [{ name: "gerbers/rc_led-F_Cu.gtl", kind: "gerber", size: 2048, url: "/api/v1/fab/job1/file?name=gerbers%2Frc_led-F_Cu.gtl" },
      { name: "drill/rc_led.drl", kind: "drill", size: 200, url: "/api/v1/fab/job1/file?name=drill%2Frc_led.drl" },
      { name: "bom.csv", kind: "bom", size: 300, url: "/api/v1/fab/job1/file?name=bom.csv" },
      { name: "cpl.csv", kind: "cpl", size: 150, url: "/api/v1/fab/job1/file?name=cpl.csv" }],
    audit: [{ designators: ["D1"], value: "<i>LED</i>", footprint: "LED_SMD:LED_0805", problems: [{ kind: "missing_lcsc" }, { kind: "rotation_manual" }] }],
    totals: { bom_rows: 4, cpl_rows: 4, basic_count: 2, extended_count: 0 },
  };
  await page.route("**/api/v1/fab/start", async (route) => {
    starts += 1;
    expect(route.request().postDataJSON()).toMatchObject({ house: "jlcpcb", file: "rc_led.kicad_pcb" });
    await route.fulfill({ json: { ok: true, job: { ...base, state: "running", current: "kicad_fab", steps: steps("running", "pending", "pending") } } });
  });
  await page.route("**/api/v1/fab/job1", async (route) => {
    polls += 1;
    await route.fulfill({ json: { ok: true, job: polls < 2 ? { ...base, state: "running", current: "translate_bom_pnp", steps: steps("done", "running", "pending") } : done } });
  });
  await menu(page, "Fabrication output (Gerber, BOM, CPL)");
  const fab = page.locator("#fab");
  await expect(fab).toBeVisible();
  await expect(fab.locator("[data-house]")).toHaveValue("jlcpcb");
  await expect(fab.locator("[data-house] option:not([disabled])")).toHaveText(["JLCPCB", "PCBWay", "NextPCB"]);
  await fab.locator("[data-generate]").click();
  await expect(fab.locator("[data-generate]")).toBeDisabled();
  await expect(fab.locator(".fab-steps li")).toHaveCount(4);
  await expect(fab.locator(".fab-state")).toContainText("Done");
  expect(starts).toBe(1);
  await expect(fab.locator(".fab-drc")).toContainText("0 unrouted connections, 0 DRC errors, 2 DRC warnings");
  await expect(fab.locator(".fab-drc-pass")).toHaveText("DRC check passed");
  await expect(fab.locator("[data-confirm]")).toHaveCount(0);
  await expect(fab.locator("[data-generate]")).toBeEnabled();
  await expect(fab.locator(".fab-group h3")).toHaveText(["Gerber", "Drill", "BOM", "CPL (positions)"]);
  await expect(fab.locator('.fab-files a[href="/api/v1/fab/job1/file?name=bom.csv"]')).toHaveText("bom.csv");
  await expect(fab.locator(".fab-zip")).toHaveAttribute("href", "/api/v1/fab/job1/zip");
  const row = fab.locator(".fab-audit tbody tr");
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("<i>LED</i>"); // server text stays text
  await expect(row).toContainText("missing");
  await expect(row).toContainText("check manually");
  // a board with problems waits for one confirmation, then is packaged and marked not ready
  const bad = { ran: true, unrouted: 3, errors: 1, warnings: 0, reason: "" };
  const bodies: { confirm?: boolean }[] = [];
  await page.unroute("**/api/v1/fab/start");
  await page.route("**/api/v1/fab/start", (route) => {
    const body = route.request().postDataJSON();
    bodies.push(body);
    return route.fulfill({ json: { ok: true, job: body.confirm
      ? { ...done, id: "job3", ready: false, drc: bad }
      : { ...base, id: "job3", state: "needs_confirmation", ready: false, drc: bad, steps: steps("pending", "pending", "pending") } } });
  });
  await fab.locator("[data-generate]").click();
  await expect(fab.locator(".fab-notready")).toContainText("not ready for fabrication");
  await expect(fab.locator(".fab-drc")).toContainText("3 unrouted connections, 1 DRC error");
  await expect(fab.locator(".fab-drc-pass")).toHaveCount(0);
  await expect(fab.locator(".fab-zip")).toHaveCount(0);
  await fab.locator("[data-confirm]").click();
  await expect(fab.locator(".fab-state")).toContainText("Done");
  expect(bodies).toHaveLength(2);
  expect(bodies[1].confirm).toBe(true);
  await expect(fab.locator(".fab-notready")).toContainText("not ready for fabrication");
  await expect(fab.locator("[data-confirm]")).toHaveCount(0);
  await expect(fab.locator(".fab-zip")).toHaveCount(1);
  // a failed job: the step and its message, no ZIP
  await page.unroute("**/api/v1/fab/start");
  await page.route("**/api/v1/fab/start", (route) => route.fulfill({ json: { ok: true, job: { ...base, id: "job2", state: "failed", steps: steps("failed", "pending", "pending"), failed_step: "kicad_fab", message: "kicad-cli not found" } } }));
  await fab.locator("[data-generate]").click();
  await expect(fab.locator(".fab-state")).toContainText("Failed in Gerbers, drill, positions and BOM: kicad-cli not found");
  await expect(fab.locator(".fab-zip")).toHaveCount(0);
  // a start the server refuses: the reason, and Generate works again
  await page.unroute("**/api/v1/fab/start");
  await page.route("**/api/v1/fab/start", (route) => route.fulfill({ status: 400, json: { ok: false, reason: "house must be jlcpcb" } }));
  await fab.locator("[data-generate]").click();
  await expect(fab.locator(".fab-state")).toContainText("Could not start: house must be jlcpcb");
  await expect(fab.locator("[data-generate]")).toBeEnabled();
  await fab.locator(".dlg").press("Escape");
  await expect(fab).toBeHidden();
});

test("BOM: lines at once, prices when they arrive, quantity, a manual price, and the two CSV formats", async ({ page }) => {
  await open(page, "sch");
  // give two parts an LCSC code (undone at the end)
  const doc = (await (await page.request.get("/api/v1/sch?file=rc_led.kicad_sch")).json()).document;
  const id = (ref: string) => doc.symbols.find((s: { ref: string }) => s.ref === ref).uuid;
  const edit = await page.request.post("/api/v1/sch/commands", {
    data: { file: "rc_led.kicad_sch", commands: [{ op: "set-fields", uuid: id("R1"), fields: { "LCSC Part": "C17513" } }, { op: "set-fields", uuid: id("C1"), fields: { LCSC: "C49678" } }] },
  });
  expect(edit.ok()).toBeTruthy();
  await page.reload();
  const manual: Record<string, number> = {};
  const asked: { codes: string[]; refresh?: string[] }[] = [];
  await page.route("**/api/v1/prices", async (route) => {
    const body = route.request().postDataJSON();
    asked.push(body);
    await new Promise((r) => setTimeout(r, 300)); // the lines must not wait for this
    await route.fulfill({ json: { ok: true, manual, prices: {
      C17513: { ladder: [{ qty: 1, usd: 0.01 }, { qty: 100, usd: 0.004 }], fetched: Date.now() / 1000 - 2 * 86400 },
      C49678: { none: true, reason: "LCSC lists no price for this part" },
    } } });
  });
  await page.route("**/api/v1/prices/manual", async (route) => {
    const { key, price } = route.request().postDataJSON();
    if (price === null) delete manual[key];
    else manual[key] = price;
    await route.fulfill({ json: { ok: true, manual } });
  });
  await menu(page, "Bill of materials");
  const bom = page.locator("#bom");
  await expect(bom.locator("[data-bom-ref]")).toHaveCount(4); // at once
  const line = (ref: string) => bom.locator("tbody tr", { has: page.locator(`[data-bom-ref="${ref}"]`) });
  await expect(line("R1")).toContainText("0.01"); // 10 boards x 1 part: the 1+ rung
  await expect(line("R1")).toContainText("2 days old");
  await expect(line("C1")).toContainText("no catalog price"); // a failed lookup
  await expect(line("D1")).toContainText("no catalog price"); // no LCSC code
  expect(asked[0].codes.sort()).toEqual(["C17513", "C49678"]);
  await expect(bom.locator(".bom-total")).toContainText("Board total 0.01 USD, 10 boards: 0.1 USD — incomplete: 3 lines without a price");
  await bom.locator("[data-boards]").fill("100");
  await expect(line("R1")).toContainText("0.004");
  await expect(bom.locator(".bom-total")).toContainText("100 boards: 0.4 USD");
  await bom.locator("[data-boards]").fill("");
  await expect(bom.locator(".bom-total")).toContainText("10 boards"); // empty input: the default, nothing breaks
  // a manual price replaces the catalog one, is marked, and typing does not trigger editor keys
  const input = line("D1").locator("[data-manual]");
  await input.fill("0.05");
  await input.press("Enter");
  await expect(line("D1")).toContainText("manual");
  await expect(bom.locator(".bom-total")).toContainText("Board total 0.06 USD");
  await expect(bom.locator(".bom-total")).toContainText("2 lines without a price");
  await expect(bom).toBeVisible();
  // refresh one line
  await line("R1").locator("[data-refresh]").click();
  await expect.poll(() => asked[asked.length - 1].refresh).toEqual(["C17513"]);
  // export: the file name tells the formats apart
  const save = async () => {
    const [dl] = await Promise.all([page.waitForEvent("download"), bom.locator("[data-save]").click()]);
    return dl.suggestedFilename();
  };
  expect(await save()).toBe("rc_led-bom.csv");
  await bom.locator("[data-format]").selectOption("lcsc");
  expect(await save()).toBe("rc_led-bom-lcsc.csv");
  // reopening shows the manual price again
  await bom.locator(".dlg").press("Escape");
  await expect(bom).toBeHidden();
  await menu(page, "Bill of materials");
  await expect(line("D1").locator("[data-manual]")).toHaveValue("0.05");
  // alternatives without an agent: the reason, inline
  await line("R1").locator("[data-alt]").click();
  await expect(bom.locator(".bom-alt")).toContainText("The in-app agent is not set up");
  // apply an alternative: one edit for the line, one undo back
  await bom.locator("[data-alt-form]").click();
  await bom.locator("[data-alt-apply]").click();
  await expect(bom.locator(".bom-apply .bom-alt-err")).toHaveText("value and footprint are what the line already has");
  await bom.locator("[data-alt-value]").fill("2k2");
  await bom.locator("[data-alt-apply]").click();
  await expect(line("R1")).toContainText("2k2");
  await bom.locator("[data-close]").first().click();
  for (let i = 0; i < 3; i++) await page.locator('[data-ws="sch"] [data-act="undo"]').click(); // the alternative and the two codes
  await expect.poll(async () => {
    const now = (await (await page.request.get("/api/v1/sch?file=rc_led.kicad_sch")).json()).document;
    const r1 = now.symbols.find((s: { ref: string }) => s.ref === "R1");
    return [r1.value, r1.fields.some((f: { name: string }) => f.name === "LCSC Part")];
  }).toEqual(["1k", false]);
});

test("simulation: parts without a model open a blocking choice; the run continues with exactly those choices", async ({ page }) => {
  await open(page, "sim", "rc_led.kicad_sch");
  const sent: Record<string, unknown>[] = [];
  const opts = (standin: boolean) => [
    { id: "standin", label: "ideal stand-in", available: standin, ...(standin ? {} : { reason: "no ideal stand-in for this kind of part" }) },
    { id: "exclude", label: "exclude from simulation", available: true },
    { id: "generate", label: "generate from datasheet", available: false, reason: "not available yet" },
  ];
  const result = { ok: true, analysis: "op", directive: ".op", measures: {}, errors: [], log: "", x: null, traces: [], op: {}, op_nets: {}, op_refs: {}, netlist: "* deck", summary: "",
    models: { D1: { how: "standin", model: "NL_IDEAL_D", kind: "diode" }, J1: { how: "excluded" } } };
  await page.route("**/api/v1/sim/schematic-run", async (route) => {
    const body = route.request().postDataJSON();
    sent.push(body.choices);
    const picked = body.choices || {};
    if (picked.D1 && (picked.J1 || sent.length > 3)) return route.fulfill({ json: result });
    await route.fulfill({ json: { ok: true, ran: false, needs_choice: true, parts: [
      { ref: "D1", value: "LED", lib_id: "Device:LED", kind: "diode", kind_label: "diode", options: opts(true) },
      { ref: "J1", value: "PWR", lib_id: "Connector:Conn_01x02", kind: null, kind_label: "", options: opts(false) }] } });
  });
  const ws = page.locator('[data-ws="sim"]');
  await ws.locator(".sim-file").selectOption("rc_led.kicad_sch"); // a circuit, not the sample deck
  await expect(page.locator("#st-info")).toContainText("parts");
  await ws.locator('[data-analysis="op"], [data-an="op"]').first().click();
  await ws.locator(".run").click();
  const dlg = page.locator("#sim-models");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator("tbody tr")).toHaveCount(2);
  await expect(dlg.locator('input[value="generate"]')).toHaveCount(2);
  for (const el of await dlg.locator('input[value="generate"]').all()) await expect(el).toBeDisabled();
  await expect(dlg.locator('input[data-ref="J1"][value="standin"]')).toBeDisabled();
  await expect(dlg.locator("[data-go]")).toBeDisabled();
  // cancel: no run, nothing sent again
  await dlg.locator("[data-cancel]").last().click();
  await expect(dlg).toBeHidden();
  expect(sent).toHaveLength(1);
  await ws.locator(".run").click();
  await dlg.locator('input[data-ref="D1"][value="standin"]').check();
  await expect(dlg.locator("[data-go]")).toBeDisabled(); // one part is still open
  await dlg.locator('input[data-ref="J1"][value="exclude"]').check();
  await dlg.locator("[data-go]").click();
  await expect(dlg).toBeHidden();
  expect(sent[sent.length - 1]).toEqual({ D1: "standin", J1: "exclude" });
  await ws.locator('[data-side="results"]').click();
  await expect(ws.locator(".sim-models")).toContainText("Ideal stand-in: D1 (NL_IDEAL_D)");
  await expect(ws.locator(".sim-models")).toContainText("Left out of the simulation: J1");
  // the stand-in is reused: the next run sends it without asking
  await ws.locator(".run").click();
  await expect.poll(() => sent[sent.length - 1]).toEqual({ D1: "standin" });
  await expect(dlg).toBeHidden();
});
