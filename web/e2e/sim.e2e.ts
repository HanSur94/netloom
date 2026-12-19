// Simulation workspace: example circuit, run all analyses, edit a source
// (live re-run), probe a current, side tabs, draw a new circuit from the
// palette, deck mode, dock resize.

import { click, expect, open, sch, symbol, test, until } from "./helpers";

const ws = '[data-ws="sim"]';

test("the RC example runs; analyses, probes and the inspector work", async ({ page }) => {
  await open(page, "sim");
  await expect(page.locator(`${ws} .sim-empty`)).toBeVisible();
  await expect(page.locator("#zoomctl")).toBeHidden(); // nothing to zoom yet
  await page.locator(`${ws} .sim-example`).click();
  // created, opened and run (transient) with V(in) and V(out) probed
  await expect(page.locator(`${ws} .sim-file`)).toHaveValue(/^sim\/rc_lowpass.*\.kicad_sch$/);
  await expect(page.locator(`${ws} .sim-stage #zoomctl`)).toBeVisible(); // the zoom pill sits on the circuit
  const file = await page.locator(`${ws} .sim-file`).inputValue();
  const traces = page.locator(`${ws} .traces`);
  await expect(traces).toContainText("V(in)", { timeout: 30_000 });
  await expect(traces).toContainText("V(out)");
  await expect(page.locator("#st-hint")).toContainText("ngspice ok");
  // plot readout follows the cursor and lands on the canvas call-outs
  const plot = page.locator(`${ws} .plot canvas`);
  const pb = (await plot.boundingBox())!;
  await page.mouse.move(pb.x + pb.width * 0.4, pb.y + pb.height / 2);
  await expect(page.locator(`${ws} .readout`)).toContainText("time =");
  await expect(traces.locator('[data-val="v:/out"]')).not.toHaveText("");
  // inspector: edit the sine frequency → the file changes, live re-run
  await page.locator(`${ws} .sim-insp .link`, { hasText: "V1" }).click();
  await expect(page.locator(`${ws} .sim-insp h2`)).toHaveText("V1");
  const freq = page.locator(`${ws} .sim-insp [data-param="f"]`);
  await expect(freq).toHaveValue("1k");
  await freq.fill("3k");
  await freq.press("Enter");
  await until(() => sch(page, file).then((d) => symbol(d, "V1")), (s) => s.fields.some((f: { name: string; text: string }) => f.name === "Sim.Params" && f.text.includes("f=3k")), "Sim.Params updated");
  await expect(page.locator("#st-hint")).toContainText("ngspice ok");
  // probe R1's current with the Probe tool
  await page.locator(`${ws} .sim-insp [data-do="close"]`).click();
  await page.locator("body").press("p");
  await expect(page.locator(`${ws} [data-tool="probe"]`)).toHaveClass(/sel/);
  const r1 = symbol(await sch(page, file), "R1");
  await click(page, "sim", [(r1.bbox[0] + r1.bbox[2]) / 2, (r1.bbox[1] + r1.bbox[3]) / 2]);
  await expect(traces).toContainText("I(R1)", { timeout: 30_000 });
  await page.locator("body").press("Escape");
  // AC: Bode plot with phase toggle
  await page.locator(`${ws} [data-an="ac"]`).click();
  await page.locator(`${ws} .run`).click();
  await expect(page.locator("#st-hint")).toContainText(".ac dec");
  await expect(page.locator(`${ws} .show-phase`)).toBeVisible();
  await page.mouse.move(pb.x + pb.width * 0.5, pb.y + pb.height / 2);
  await expect(traces.locator('[data-val="v:/out"]')).toContainText("dB");
  // DC sweep of V1
  await page.locator(`${ws} [data-an="dc"]`).click();
  await expect(page.locator(`${ws} [data-params="dc"] [name="source"]`)).toHaveValue("V1");
  await page.locator(`${ws} .run`).click();
  await expect(page.locator("#st-hint")).toContainText(".dc V1");
  // OP: values on the circuit and in the Results tab
  await page.locator(`${ws} [data-an="op"]`).click();
  await page.locator(`${ws} .run`).click();
  await expect(page.locator("#st-hint")).toContainText("operating point");
  await page.locator(`${ws} [data-side="results"]`).click();
  await expect(page.locator(`${ws} .results`)).toContainText("Node voltages");
  await expect(page.locator(`${ws} .results`)).toContainText("Currents");
  await page.locator(`${ws} [data-side="netlist"]`).click();
  await expect(page.locator(`${ws} .netlist`)).toContainText("vprobe_r1");
  await expect(page.locator(`${ws} .netlist`)).toContainText(".op");
  await page.locator(`${ws} [data-side="traces"]`).click();
  // remove the current probe from the trace list
  await page.locator(`${ws} [data-an="tran"]`).click();
  await page.locator(`${ws} .run`).click();
  await expect(traces).toContainText("I(R1)");
  await traces.locator('[data-unprobe="i:R1"]').click();
  await expect(traces).not.toContainText("I(R1)");
});

test("draw a new circuit from the palette, wire it and run an operating point", async ({ page }) => {
  await open(page, "sim");
  await page.locator(`${ws} .sim-new`).click();
  const ask = page.locator("#ask input");
  await expect(ask).toBeFocused();
  await ask.pressSequentially("e2e_divider");
  await ask.press("Enter");
  await expect(page.locator(`${ws} .sim-file`)).toHaveValue("sim/e2e_divider.kicad_sch");
  const file = "sim/e2e_divider.kicad_sch";
  const place = async (label: string, at: [number, number], key?: string) => {
    if (key) await page.locator("body").press(key);
    else await page.locator(`${ws} .pal-item`, { hasText: label }).first().click();
    await expect(page.locator("#st-hint")).toContainText("click to place");
    const n = (await sch(page, file)).symbols.length;
    await click(page, "sim", at);
    await until(() => sch(page, file), (d) => d.symbols.length === n + 1, `${label} placed`);
  };
  await place("DC voltage", [50.8, 63.5]);
  await place("Resistor", [76.2, 55.88]);
  await place("Resistor", [76.2, 71.12]);
  await place("Ground", [50.8, 81.28], "g");
  const doc = await until(() => sch(page, file), (d) => d.symbols.length === 4, "4 parts placed");
  const pin = (ref: string, n: string) => symbol(doc, ref).pins.find((p: { number: string }) => p.number === n).at as [number, number];
  // wires: V1+ → R1.1, R1.2 → R2.1, R2.2 → GND, V1- → GND (pins snap and finish the wire)
  const wire = async (a: [number, number], b: [number, number]) => {
    await page.locator("body").press("w");
    await click(page, "sim", a);
    await click(page, "sim", b);
    await page.locator("body").press("Escape");
  };
  const gnd = symbol(doc, "#PWR01").pins[0].at;
  await wire(pin("V1", "1"), pin("R1", "1"));
  await wire(pin("R1", "2"), pin("R2", "1"));
  await wire(pin("R2", "2"), gnd);
  await wire(pin("V1", "2"), gnd);
  const wired = await until(() => sch(page, file), (d) => d.nets.filter((n: { pins: unknown[] }) => n.pins.length >= 2).length === 3, "three connected nets");
  expect(wired.nets.find((n: { name: string }) => n.name === "GND").pins).toHaveLength(3);
  // set R2 = 3k through the inspector value field
  await page.locator("body").press("Escape");
  await page.locator(`${ws} .sim-insp .link`, { hasText: "R2" }).click();
  const value = page.locator(`${ws} .sim-insp [data-field="Value"]`);
  await value.fill("3k");
  await value.press("Enter");
  await until(() => sch(page, file).then((d) => symbol(d, "R2")), (s) => s.value === "3k", "R2 = 3k");
  // OP: 1 V * 3k / 4k = 750 mV in the middle
  await page.locator(`${ws} [data-an="op"]`).click();
  await page.locator(`${ws} .run`).click();
  await page.locator(`${ws} [data-side="results"]`).click();
  await expect(page.locator(`${ws} .results`)).toContainText("750 mV");
  // undo the value edit
  await page.locator(`${ws} [data-act="undo"]`).click();
  await until(() => sch(page, file).then((d) => symbol(d, "R2")), (s) => s.value === "1k", "undo");
});

test("SPICE decks open in the text editor and run; the plot dock resizes", async ({ page }) => {
  await open(page, "sim");
  await page.locator(`${ws} .sim-file`).selectOption("sim/rc_lowpass.cir");
  await expect(page.locator(`${ws} .sim-deck`)).toBeVisible();
  await expect(page.locator(`${ws} .deck-text`)).toHaveValue(/\.tran/);
  await expect(page.locator(`${ws} .sim-palette`)).toBeHidden();
  await page.locator(`${ws} [data-an="deck"]`).click();
  await page.locator(`${ws} .run`).click();
  await expect(page.locator(`${ws} .traces`)).toContainText("v(out)", { timeout: 30_000 });
  await page.locator(`${ws} [data-side="results"]`).click();
  await expect(page.locator(`${ws} .results`)).toContainText("trise");
  // resize the dock
  const plot = page.locator(`${ws} .plot`);
  const h0 = (await plot.boundingBox())!.height;
  const split = (await page.locator(`${ws} .sim-split`).boundingBox())!;
  await page.mouse.move(split.x + split.width / 2, split.y + 2);
  await page.mouse.down();
  await page.mouse.move(split.x + split.width / 2, split.y - 120, { steps: 5 });
  await page.mouse.up();
  expect((await plot.boundingBox())!.height).toBeGreaterThan(h0 + 60);
});
