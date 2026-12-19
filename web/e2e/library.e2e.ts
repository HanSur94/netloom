// Library workspace: the part generator (job answered by route stubs, preview
// and save by the real server), the symbol editor, the footprint editor, and
// the board run's stage strip in the chat panel (chat state from a stub).

import { emitActivity, expect, open, stubActivity, test } from "./helpers";

const NE555 = {
  part: "NE555", package: "SOIC-8", description: "Precision timer",
  pins: [[1, "GND", "power_in"], [2, "TRIG", "input"], [3, "OUT", "output"], [4, "~{RST}", "input"],
    [5, "CONT", "passive"], [6, "THRES", "input"], [7, "DISCH", "input"], [8, "VCC", "power_in"]].map(([number, name, type]) => ({ number, name, type })),
};
const LOG = [
  { step: "fetch", text: "fetching https://example.com/ne555.pdf" },
  { step: "locate", text: "pin table and package drawing: pages 3, 21 of 30" },
  { step: "ask", text: "asking test-model for the pin table and package" },
  { step: "validate", text: "checking the answer" },
  { step: "package", text: "package SOIC-8: standard footprint values" },
  { step: "done", text: "8 pin(s), package SOIC-8" },
];

test("part generator: progress log, editable pin table, live preview, warning, save", async ({ page }) => {
  await open(page, "lib");
  let polls = 0;
  await page.route("**/api/v1/parts/gen/start", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ part: "NE555", url: "https://example.com/ne555.pdf" });
    await route.fulfill({ json: { ok: true, job: "0123456789ab" } });
  });
  await page.route("**/api/v1/parts/gen/status?*", async (route) => {
    polls += 1;
    const running = polls < 3;
    await route.fulfill({ json: { ok: true, job: "0123456789ab", part: "NE555", status: running ? "running" : "done", log: LOG.slice(0, running ? polls * 2 : 6), errors: [], warnings: [], ...(running ? {} : { draft: NE555 }) } });
  });
  const previews: unknown[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/api/v1/parts/gen/preview")) previews.push(r.postDataJSON());
  });
  const pane = page.locator("[data-pane=gen]");
  await expect(pane).toBeVisible();
  await pane.locator("input[name=part]").fill("NE555");
  await pane.locator("input[name=url]").fill("https://example.com/ne555.pdf");
  await pane.getByRole("button", { name: "Read datasheet" }).click();
  await expect(pane.locator(".pg-log li").first()).toHaveText(LOG[0].text);
  await expect(pane.locator(".pg-log li")).toHaveText(LOG.map((l) => l.text));
  // the table is filled, the previews are drawn by the app's own renderers
  await expect(pane.locator(".pg-pins tbody tr")).toHaveCount(8);
  await expect(pane.locator(".pg-pins tbody tr").nth(1).locator("[data-f=name]")).toHaveValue("TRIG");
  await expect(pane.locator("[data-f=package]")).toHaveValue("SOIC-8");
  await expect(pane.locator("[data-f=pad_count]")).toHaveValue("8");
  await expect(pane.locator("[data-sym] svg")).toContainText("TRIG");
  await expect(pane.locator("[data-fp] svg text")).toHaveCount(8);
  await expect(pane.locator(".lib-findings li")).toHaveCount(0);
  const save = pane.getByRole("button", { name: "Save to project library" });
  await expect(save).toBeEnabled();
  // an edit asks for a new preview and shows in the symbol
  const before = previews.length;
  await pane.locator(".pg-pins tbody tr").nth(1).locator("[data-f=name]").fill("TR");
  await pane.locator(".pg-pins tbody tr").nth(1).locator("[data-f=name]").blur();
  await expect(pane.locator("[data-sym] svg")).toContainText("TR");
  await expect.poll(() => previews.length).toBeGreaterThan(before);
  expect((previews[previews.length - 1] as { draft: typeof NE555 }).draft.pins[1].name).toBe("TR");
  // a duplicate number is an error: no Save
  await pane.locator(".pg-pins tbody tr").nth(2).locator("[data-f=number]").fill("2");
  await pane.locator(".pg-pins tbody tr").nth(2).locator("[data-f=number]").blur();
  await expect(pane.locator(".lib-findings li.bad")).toContainText("duplicate pin number(s): 2");
  await expect(save).toBeDisabled();
  await pane.locator(".pg-pins tbody tr").nth(2).locator("[data-f=number]").fill("3");
  await pane.locator(".pg-pins tbody tr").nth(2).locator("[data-f=number]").blur();
  await expect(pane.locator(".lib-findings li.bad")).toHaveCount(0);
  // seven pins on eight pads: a warning, Save stays possible
  await pane.locator(".pg-pins tbody tr").nth(7).getByRole("button", { name: "Remove pin 8" }).click();
  await expect(pane.locator(".lib-findings li.warn")).toContainText("7 pin(s) but the package has 8 pad(s)");
  await expect(save).toBeEnabled();
  const posted = page.waitForRequest((r) => r.url().endsWith("/api/v1/parts/gen/save"));
  await save.click();
  const body = (await posted).postDataJSON() as { draft: typeof NE555 };
  expect(body.draft.pins.map((p) => p.name)).toEqual(["GND", "TR", "OUT", "~{RST}", "CONT", "THRES", "DISCH"]);
  await expect(pane.locator("[data-note]")).toHaveText("Saved as parts:NE555 with footprint parts:SOIC-8.");
  // a second save of the same name is refused with the server's reason
  await save.click();
  await expect(pane.locator(".pg-log [data-fail]")).toContainText("already exists");
});

test("part generator: a failed job shows its reason and offers no Save", async ({ page }) => {
  await open(page, "lib");
  await page.route("**/api/v1/parts/gen/start", (route) => route.fulfill({ json: { ok: true, job: "ffffffffffff" } }));
  await page.route("**/api/v1/parts/gen/status?*", (route) => route.fulfill({ json: { ok: true, job: "ffffffffffff", part: "X", status: "failed", log: [LOG[0], { step: "failed", text: "the datasheet link does not return a PDF" }], errors: [], warnings: [], reason: "the datasheet link does not return a PDF" } }));
  const pane = page.locator("[data-pane=gen]");
  await pane.locator("input[name=part]").fill("X");
  await pane.locator("input[name=url]").fill("https://example.com/x.html");
  await pane.getByRole("button", { name: "Read datasheet" }).click();
  await expect(pane.locator(".pg-log [data-fail]")).toHaveText("the datasheet link does not return a PDF");
  await expect(pane.getByRole("button", { name: "Save to project library" })).toHaveCount(0);
  // without a name or a source nothing is sent
  await pane.locator("input[name=url]").fill("");
  await pane.getByRole("button", { name: "Read datasheet" }).click();
  await expect(pane.locator(".pg-log [data-fail]")).toContainText("datasheet link");
});

test("part generator: an agent activity opens its draft with the banner, pages and Save", async ({ page }) => {
  await stubActivity(page);
  await open(page, "sch");
  const paged = { ...NE555, pins: NE555.pins.map((p, i) => (i < 7 ? { ...p, page: 3 } : p)) };
  await page.route("**/api/v1/parts/gen/status?*", (route) => {
    expect(route.request().url()).toContain("job=0123456789ab");
    return route.fulfill({ json: { ok: true, job: "0123456789ab", part: "NE555", status: "done", log: [], errors: [], warnings: [], draft: paged } });
  });
  await page.route("**/api/v1/parts/gen/save", (route) => route.fulfill({ json: { ok: true, lib_id: "parts:NE555", footprint: "parts:SOIC-8" } }));
  // while the tool runs the strip says what the agent does
  await emitActivity(page, { tool: "parts.generate", label: "building a part from its datasheet", place: { tag: "library", view: "lib" }, partgen: { part: "NE555", source: "datasheet:NE555", page: 3 } });
  await expect(page.locator("#agent-strip")).toContainText("building a part from its datasheet");
  await emitActivity(page, { tool: "parts.generate", label: "building a part from its datasheet", place: { tag: "library", view: "lib" }, partgen: { part: "NE555", source: "datasheet:NE555", page: 3, draft_ref: "0123456789ab" } });
  const pane = page.locator("[data-pane=gen]");
  await expect(pane).toBeVisible();
  await expect(pane.locator(".pg-banner")).toHaveText("Drafted by the agent from datasheet:NE555, page 3");
  await expect(pane.locator(".pg-pins tbody tr")).toHaveCount(8);
  await expect(pane.locator(".pg-pins tbody tr").first().locator(".pg-page")).toHaveText("3");
  await expect(pane.locator(".pg-pins tbody tr").nth(7).locator(".pg-page")).toHaveText("standard table");
  await pane.getByRole("button", { name: "Save to project library" }).click();
  await expect(pane.locator("[data-note]")).toContainText("Saved as parts:NE555");
  // a draft that cannot be fetched changes nothing and the strip keeps working
  await page.unroute("**/api/v1/parts/gen/status?*");
  await page.route("**/api/v1/parts/gen/status?*", (route) => route.fulfill({ status: 404, json: { ok: false, error: "unknown job" } }));
  await emitActivity(page, { tool: "parts.generate", label: "building a part from its datasheet", place: { tag: "library", view: "lib" }, partgen: { part: "X", draft_ref: "ffffffffffff" } });
  await expect(page.locator("#agent-strip")).toContainText("building a part from its datasheet");
  await expect(pane.locator(".pg-banner")).toHaveCount(1);
});

test("symbol editor: open the generated part, add and edit a pin, a unit, checks, save", async ({ page, request }) => {
  await open(page, "lib");
  await page.locator("[data-mode=sym]").click();
  const pane = page.locator("[data-pane=sym]");
  await pane.locator("[data-open=NE555]").click();
  await expect(pane.locator("[data-stage] [data-pin]")).toHaveCount(7);
  await expect(pane.locator("input[name=name]")).toHaveValue("NE555");
  await expect(pane.locator("[data-checks]")).toContainText("No findings");
  // the pin tool adds pin 8 where the user clicks, on the grid
  await pane.getByRole("button", { name: "Pin", exact: true }).click();
  const box = (await pane.locator("[data-stage]").boundingBox())!;
  await page.mouse.click(box.x + 40, box.y + 40);
  await expect(pane.locator("[data-stage] [data-pin]")).toHaveCount(8);
  const row = pane.locator("tr[data-pin-row].sel");
  await expect(row.locator("[data-f=number]")).toHaveValue("8");
  await row.locator("[data-f=name]").fill("VCC");
  await row.locator("[data-f=name]").blur();
  await pane.locator("tr[data-pin-row].sel [data-f=type]").selectOption("power_in");
  await expect(pane.locator("[data-stage] svg")).toContainText("VCC");
  // a duplicate number is found and shown; it does not block saving
  await pane.locator("tr[data-pin-row].sel [data-f=number]").fill("1");
  await pane.locator("tr[data-pin-row].sel [data-f=number]").blur();
  await expect(pane.locator("[data-checks] li.bad")).toContainText("pin number 1 is used 2 times");
  await expect(pane.locator("tr[data-pin-row].flag")).toHaveCount(2);
  await pane.locator("tr[data-pin-row].sel [data-f=number]").fill("8");
  await pane.locator("tr[data-pin-row].sel [data-f=number]").blur();
  await expect(pane.locator("[data-checks]")).toContainText("No findings");
  // a second unit starts empty; the rectangle tool draws its body
  await pane.getByRole("button", { name: "+ unit" }).click();
  await pane.getByRole("button", { name: "Unit B" }).click();
  await expect(pane.locator("[data-stage] [data-pin]")).toHaveCount(0);
  await pane.getByRole("button", { name: "Rectangle" }).click();
  await page.mouse.move(box.x + box.width / 2 - 60, box.y + box.height / 2 - 60);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2 + 60, { steps: 4 });
  await page.mouse.up();
  await expect(pane.locator(".le-sel")).toContainText("Selected rectangle");
  await pane.getByRole("button", { name: "Save", exact: true }).click();
  await expect(pane.locator("[data-note]")).toContainText("Saved as parts:NE555.");
  const saved = await (await request.get("/api/v1/libedit/symbol?id=parts:NE555")).json();
  expect(saved.symbol.units).toBe(2);
  expect(saved.symbol.pins.find((p: { number: string }) => p.number === "8")).toMatchObject({ name: "VCC", type: "power_in" });
  expect(saved.symbol.graphics.filter((g: { kind: string }) => g.kind === "rect").length).toBe(2);
  // the edited part is placeable: the place preview resolves it
  const placed = await (await request.get("/api/v1/lib/symbol?lib_id=parts:NE555&unit=1")).json();
  expect(placed.symbol.pins.length).toBe(8);
});

test("footprint editor: generator, pad edit, overlap finding, pad array, save", async ({ page, request }) => {
  await open(page, "lib");
  await page.locator("[data-mode=fp]").click();
  const pane = page.locator("[data-pane=fp]");
  await pane.getByRole("button", { name: "Package generator…" }).click();
  await pane.locator("[data-panel] [name=kind]").selectOption("bga");
  await pane.locator("[data-panel] [name=rows]").fill("3");
  await pane.locator("[data-panel] [name=cols]").fill("3");
  await pane.getByRole("button", { name: "Generate", exact: true }).click();
  await expect(pane.locator("[data-stage] g[data-pad]")).toHaveCount(9);
  await expect(pane.locator("[data-pads] tbody tr").first()).toContainText("A1");
  await pane.getByRole("button", { name: "Package generator…" }).click();
  await pane.locator("[data-panel] [name=kind]").selectOption("soic");
  await pane.getByRole("button", { name: "Generate", exact: true }).click();
  await expect(pane.locator("[data-stage] g[data-pad]")).toHaveCount(8);
  await expect(pane.locator("input[name=name]")).toHaveValue("SOIC-8");
  await expect(pane.locator("[data-checks]")).toContainText("No findings");
  // select pad 2 in the table, set its properties
  await pane.locator("tr[data-pad-row]").nth(1).click();
  const box = pane.locator("[data-padbox]");
  await expect(box.locator("[data-p=number]")).toHaveValue("2");
  await box.locator("[data-p=zone_connect]").selectOption("2");
  await box.locator("[data-p=property]").selectOption("pad_prop_testpoint");
  // move it onto pad 1: the overlap is found and both rows are flagged
  await box.locator("[data-p=y]").fill("-1.905");
  await box.locator("[data-p=y]").blur();
  await expect(pane.locator("[data-checks] li.bad")).toContainText("pads 1 and 2 overlap");
  await expect(pane.locator("tr[data-pad-row].flag")).toHaveCount(2);
  await box.locator("[data-p=y]").fill("-0.635");
  await box.locator("[data-p=y]").blur();
  await expect(pane.locator("[data-checks]")).toContainText("No findings");
  // a 2 x 2 grid shaped like the selected pad, with JEDEC numbers, next to it
  await pane.getByRole("button", { name: "Pad array…" }).click();
  await pane.locator("[data-panel] [name=rows]").fill("2");
  await pane.locator("[data-panel] [name=cols]").fill("2");
  await pane.locator("[data-panel] [name=pitch_x]").fill("0.4");
  await pane.locator("[data-panel] [name=replace]").uncheck();
  await pane.getByRole("button", { name: "Add pads" }).click();
  await expect(pane.locator("[data-stage] g[data-pad]")).toHaveCount(12);
  await expect(pane.locator("[data-pads]")).toContainText("B2");
  await expect(pane.locator("[data-checks] li.bad").first()).toContainText("overlap");   // pads on pads: said, not hidden
  await pane.locator("input[name=name]").fill("SOIC-8_TEST");
  await pane.locator("input[name=name]").blur();
  await pane.getByRole("button", { name: "Save", exact: true }).click();
  await expect(pane.locator("[data-note]")).toContainText("Saved as parts:SOIC-8_TEST.");
  await expect(pane.locator("[data-open='SOIC-8_TEST']")).toBeVisible();
  const saved = await (await request.get("/api/v1/libedit/footprint?id=parts:SOIC-8_TEST")).json();
  expect(saved.footprint.pads.length).toBe(12);
  expect(saved.footprint.pads[1]).toMatchObject({ number: "2", zone_connect: 2, property: "pad_prop_testpoint" });
  // the footprint browser finds the saved footprint
  const preview = await (await request.get("/api/v1/fp/footprint?id=parts:SOIC-8_TEST")).json();
  expect(preview.footprint.pads.length).toBe(12);
});

test("board run: the stage strip, the gate with a comment, and Abort", async ({ page }) => {
  const stage = (title: string, status: string, detail = "") => ({ id: title.toLowerCase(), title, status, attempts: 1, detail });
  const run = {
    id: "r1", prompt: "USB-C powered 555 blinker", status: "waiting", channel: "main", stage: 1, stalled: false,
    stages: [stage("Plan", "approved", "2 block(s), 3 part role(s)"), stage("Parts", "passed", "3 part(s) chosen, all in stock"),
      ...["Schematic", "ERC", "Board", "DRC", "Outputs"].map((t) => stage(t, "pending"))],
  };
  let state: Record<string, unknown> = { run, gate: { id: "g1", kind: "board_run", stage: "Board run: Parts", question: "Stage 2 of 7, Parts, passed its test: 3 part(s) chosen, all in stock.\n\nApprove to go on with Schematic, or revise with a comment.", choices: ["approve", "revise", "abort"], answered: false } };
  await page.route("**/api/v1/chat?*", async (route) => {
    const res = await route.fetch();
    await route.fulfill({ json: { ...(await res.json()), ...state } });
  });
  const answers: unknown[] = [];
  await page.route("**/api/v1/chat/answer", async (route) => {
    answers.push(route.request().postDataJSON());
    state = { run: { ...run, status: "running", stalled: true, stages: run.stages.map((s, i) => (i === 1 ? { ...s, status: "running" } : s)) }, gate: null };
    await route.fulfill({ json: { ok: true } });
  });
  const actions: unknown[] = [];
  await page.route("**/api/v1/chat/run", async (route) => {
    actions.push(route.request().postDataJSON());
    state = { run: { ...run, status: "aborted" }, gate: null };
    await route.fulfill({ json: { ok: true } });
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const chat = page.locator("#chat");
  const strip = chat.locator(".ch-run");
  await expect(strip.locator("li")).toHaveText(["✓Plan", "?Parts", "Schematic", "ERC", "Board", "DRC", "Outputs"]);
  await expect(strip.locator("li.now")).toHaveText("?Parts");
  await expect(strip).toContainText("Parts waits for your answer (stage 2 of 7).");
  await expect(chat.locator(".ch-gate .ch-gate-head")).toHaveText("Board run: Parts"); // a board-run gate is headed by its stage, without "asks"
  await chat.locator(".ch-gate-note").fill("use the SOIC variant");
  await chat.locator(".ch-gate [data-tile=revise]").click();
  await chat.locator(".ch-gate [data-confirm]").click();
  await expect.poll(() => answers).toEqual([{ id: "g1", choice: "revise", comment: "use the SOIC variant" }]);
  // the stage was cut off (a restarted viewer): Resume is offered, then Abort ends the run
  await expect(strip).toContainText("Parts was interrupted");
  await expect(strip.getByRole("button", { name: "Resume" })).toBeVisible();
  await strip.getByRole("button", { name: "Abort run" }).click();
  await expect.poll(() => actions).toEqual([{ action: "abort" }]);
  await expect(strip).toContainText("Board run aborted at Parts.");
  await expect(strip.getByRole("button")).toHaveCount(0);
});
