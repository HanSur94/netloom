// Shared helpers: open a workspace, map model points (mm) to screen points
// through the app's test hook, read documents straight from the API, and
// fail a test on any uncaught page error or console error.

import { expect, Page, test as base } from "@playwright/test";

type Pt = [number, number];
type Ws = "sch" | "pcb" | "3d" | "sim" | "lib" | "diagram";

export const test = base.extend<{ errors: string[] }>({
  errors: [
    async ({ page }, use) => {
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
      page.on("console", (m) => {
        // the browser logs failed requests the app handles itself (e.g. a 4xx it toasts)
        if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
      });
      await use(errors);
      expect(errors, "uncaught errors in the page").toEqual([]);
    },
    { auto: true },
  ],
});
export { expect };

export async function open(page: Page, ws: Ws, file?: string): Promise<void> {
  await page.addInitScript(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto(`/?view=${ws}${file ? `&file=${encodeURIComponent(file)}` : ""}`);
  await expect(page.locator("#live")).toContainText("live");
  await expect(page.locator(`#views [data-view="${ws}"]`)).toHaveClass(/sel/);
}

/** Client pixel of a world point (mm) in a workspace. */
export async function at(page: Page, ws: Ws, p: Pt): Promise<Pt> {
  const pt = await page.evaluate(([w, q]) => (window as unknown as { __netloom: { client(w: string, p: number[]): number[] | null } }).__netloom.client(w, q), [ws, p] as const);
  if (!pt) throw new Error(`no screen point for ${ws} ${p}`);
  return [pt[0], pt[1]];
}

export async function click(page: Page, ws: Ws, p: Pt, opts: { shift?: boolean } = {}): Promise<void> {
  const [x, y] = await at(page, ws, p);
  if (opts.shift) await page.keyboard.down("Shift");
  await page.mouse.click(x, y);
  if (opts.shift) await page.keyboard.up("Shift");
}

export async function drag(page: Page, ws: Ws, from: Pt, to: Pt): Promise<void> {
  const a = await at(page, ws, from);
  const b = await at(page, ws, to);
  await page.mouse.move(a[0], a[1]);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) await page.mouse.move(a[0] + ((b[0] - a[0]) * i) / 8, a[1] + ((b[1] - a[1]) * i) / 8);
  await page.mouse.up();
}

/** Alt-drag a lasso through world points (mm), back to the start; Shift adds to the selection. */
export async function lasso(page: Page, ws: Ws, path: Pt[], opts: { shift?: boolean } = {}): Promise<void> {
  const px = await Promise.all(path.map((p) => at(page, ws, p)));
  if (opts.shift) await page.keyboard.down("Shift");
  await page.keyboard.down("Alt");
  await page.mouse.move(px[0][0], px[0][1]);
  await page.mouse.down();
  for (const p of [...px.slice(1), px[0]]) await page.mouse.move(p[0], p[1], { steps: 6 });
  await page.mouse.up();
  await page.keyboard.up("Alt");
  if (opts.shift) await page.keyboard.up("Shift");
}

/* eslint-disable @typescript-eslint/no-explicit-any */
export async function sch(page: Page, file = "rc_led.kicad_sch"): Promise<any> {
  return (await (await page.request.get(`/api/v1/sch?file=${encodeURIComponent(file)}`)).json()).document;
}

export async function pcb(page: Page, file = "rc_led.kicad_pcb"): Promise<any> {
  return (await (await page.request.get(`/api/v1/pcb?file=${encodeURIComponent(file)}`)).json()).document;
}

export const symbol = (doc: any, ref: string) => doc.symbols.find((s: any) => s.ref === ref);
export const footprint = (doc: any, ref: string) => doc.footprints.find((f: any) => f.ref === ref);

/** Wait until the API document satisfies a predicate (edits are async). */
export async function until<T>(read: () => Promise<T>, ok: (v: T) => boolean, what: string): Promise<T> {
  let v = await read();
  for (let i = 0; i < 40 && !ok(v); i++) {
    await new Promise((r) => setTimeout(r, 150));
    v = await read();
  }
  expect(ok(v), what).toBe(true);
  return v;
}

export const mod = process.platform === "darwin" ? "Meta" : "Control";

/** Feed in-app agent activity rows through the push channel. No endpoint publishes them, so wrap
 *  EventSource: the real stream stays, and `emitActivity` delivers a row as an `activity` event
 *  in the shape the client parses (JSON in `data`). Call before `open`. */
export async function stubActivity(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const Real = window.EventSource;
    const live: EventSource[] = [];
    class Stub extends Real {
      constructor(url: string | URL, init?: EventSourceInit) {
        super(url, init);
        if (String(url).includes("/api/v1/events")) live.push(this);
      }
    }
    window.EventSource = Stub as typeof EventSource;
    (window as unknown as { __activity: (row: unknown) => void }).__activity = (row) => {
      for (const es of live) es.dispatchEvent(new MessageEvent("activity", { data: JSON.stringify(row) }));
    };
  });
}

export const emitActivity = (page: Page, row: Record<string, unknown>) =>
  page.evaluate((r) => (window as unknown as { __activity: (row: unknown) => void }).__activity(r), row);
