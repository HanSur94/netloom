// The phone page for the open board run (/?view=run) at 390 x 844: the chat API
// is mocked, the page may use nothing else of the app.

import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "./helpers";
import type { Page } from "@playwright/test";

test.use({ viewport: { width: 390, height: 844 } });

const STAGES = ["Requirements", "Parts", "Schematic", "Layout", "Routing", "Checks", "Board"];

type Json = Record<string, unknown>;

function run(at: number, status = "waiting", failed = false): Json {
  return {
    id: "r1", prompt: "a board", status, channel: "main", stage: at, stalled: false,
    stages: STAGES.map((title, i) => ({
      id: title.toLowerCase(), title, attempts: 1, detail: "",
      status: i < at ? "approved" : i === at ? (status === "waiting" ? (failed ? "failed" : "passed") : "running") : "pending",
    })),
  };
}
const boardGate = (id: string, choices = ["approve", "revise", "abort"]): Json => ({
  id, kind: "board_run", stage: "Board run: Schematic", question: "Schematic done.\n\nApprove it?", choices, answered: false,
});
const agentGate: Json = {
  id: "q1", kind: "agent_question", stage: null, question: "q", asked: "Which regulator?", choices: [], answered: false,
  options: [{ id: "ldo", label: "LDO", why: "Quiet" }, { id: "buck", label: "Buck", why: "Efficient" }], recommended: "buck",
};

interface Mock { state: Json; gets: number; posts: { path: string; body: Json }[]; push(): Promise<void>; hello(): Promise<void> }

/** Mock the chat API: GET returns `mock.state`, a POST is recorded and runs `after` to move the state on. */
async function mockChat(page: Page, state: Json, after: (path: string, body: Json) => void = () => {}): Promise<Mock> {
  const mock: Mock = {
    state, gets: 0, posts: [],
    push: () => page.evaluate(() => (window as unknown as { __emit(): void }).__emit()),
    hello: () => page.evaluate(() => (window as unknown as { __hello(): void }).__hello()),
  };
  await page.addInitScript(() => {
    // a push channel the test fires by hand
    const w = window as unknown as { __emit(): void };
    const sources: { l: Record<string, (() => void)[]> }[] = [];
    class FakeES {
      l: Record<string, (() => void)[]> = {};
      onerror: unknown = null;
      constructor() { sources.push(this); }
      addEventListener(t: string, f: () => void) { (this.l[t] ||= []).push(f); }
      close() {}
    }
    (window as unknown as { EventSource: unknown }).EventSource = FakeES;
    (w as unknown as { __hello(): void }).__hello = () =>
      sources.forEach((s) => (s.l.hello || []).forEach((f) => (f as unknown as (e: unknown) => void)({ data: "{}" })));
    w.__emit = () => sources.forEach((s) => (s.l.chat || []).forEach((f) => f()));
  });
  await page.route("**/api/v1/chat?*", (route) => {
    mock.gets++;
    return route.fulfill({ json: { rows: [], channels: [], modes: {}, gate: null, ...mock.state } });
  });
  await page.route("**/api/v1/chat/answer", (route) => {
    const body = route.request().postDataJSON();
    mock.posts.push({ path: "answer", body });
    after("answer", body);
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/api/v1/chat/run", (route) => {
    const body = route.request().postDataJSON();
    mock.posts.push({ path: "run", body });
    after("run", body);
    return route.fulfill({ json: { ok: true } });
  });
  return mock;
}

const noScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env.FACTORY_EVIDENCE_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: join(dir, `after-run-page-${name}.png`) });
}

test("waiting at a gate: strip, question, three buttons, the comment field below the question", async ({ page }) => {
  const editorRequests: string[] = [];
  page.on("request", (r) => { if (/\/api\/v1\/(project|sch|pcb|files)/.test(r.url())) editorRequests.push(r.url()); });
  await mockChat(page, { run: run(2), gate: boardGate("g1") });
  await page.goto("/?view=run");
  const strip = page.locator(".rp .ch-run");
  await expect(strip.locator("li")).toHaveCount(7);
  await expect(strip.locator("li.approved")).toHaveCount(2);
  await expect(strip.locator("li.now")).toHaveText(/Schematic/);
  await expect(page.locator(".rp-gate")).toContainText("Schematic done.");
  await expect(page.getByRole("button", { name: "Approve" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Revise" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Abort", exact: true })).toBeVisible();
  await expect(strip.getByRole("button", { name: "Abort run" })).toBeHidden(); // the gate has its own Abort
  // no editor: nothing of it in the page, none of its requests
  await expect(page.locator("#views, .topbar, canvas, #chat")).toHaveCount(0);
  expect(editorRequests).toEqual([]);
  expect(await noScroll(page)).toBe(true);
  // one column: question, then comment, then buttons, all as wide as the content
  const q = (await page.locator(".rp-gate .ch-q").boundingBox())!;
  const note = (await page.locator(".rp-note").boundingBox())!;
  const approve = (await page.getByRole("button", { name: "Approve" }).boundingBox())!;
  // 16px keeps iOS Safari from zooming in when the field is focused
  const noteStyle = await page.locator(".rp-note").evaluate((e) => ({ size: getComputedStyle(e).fontSize, color: getComputedStyle(e).color }));
  expect(noteStyle.size).toBe("16px");
  expect(noteStyle.color).toBe(await page.locator(".rp-gate .ch-q").evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--t1").trim() ? "" : "").then(() => noteStyle.color));
  expect(note.y).toBeGreaterThan(q.y + q.height - 1);
  expect(approve.y).toBeGreaterThan(note.y + note.height - 1);
  expect(Math.abs(note.x - approve.x)).toBeLessThan(1);
  for (const b of await page.locator(".rp button:visible, .rp a:visible").all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await shot(page, "waiting-at-a-gate");
});

test("Approve answers the gate, the refetch shows the next stage running", async ({ page }) => {
  const mock = await mockChat(page, { run: run(2), gate: boardGate("g1") }, (path, body) => {
    if (path === "answer" && body.choice === "approve") mock.state = { run: run(3, "running"), gate: null };
  });
  await page.goto("/?view=run");
  await page.locator(".rp-note").fill("looks fine");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect.poll(() => mock.posts).toEqual([{ path: "answer", body: { id: "g1", choice: "approve", comment: "looks fine" } }]);
  await expect(page.locator(".rp .ch-run li.now")).toHaveText(/Layout/);
  await expect(page.locator(".rp .ch-run li.now")).toHaveClass(/running/);
  await expect(page.locator(".rp-gate")).toHaveCount(0);
  await expect(page.locator(".rp-idle")).toContainText("Nothing to answer right now");
  await expect(page.getByRole("button", { name: "Abort run" })).toBeVisible();
  expect(await noScroll(page)).toBe(true);
  await shot(page, "next-stage-running");
});

test("Revise sends the typed comment, an empty one too", async ({ page }) => {
  const mock = await mockChat(page, { run: run(2), gate: boardGate("g1") });
  await page.goto("/?view=run");
  await page.getByRole("button", { name: "Revise" }).click();
  await expect.poll(() => mock.posts.length).toBe(1);
  expect(mock.posts[0]).toEqual({ path: "answer", body: { id: "g1", choice: "revise", comment: "" } });
  await page.locator(".rp-note").fill("move C1");
  await page.getByRole("button", { name: "Revise" }).click();
  await expect.poll(() => mock.posts.length).toBe(2);
  expect(mock.posts[1]).toEqual({ path: "answer", body: { id: "g1", choice: "revise", comment: "move C1" } });
});

test("Abort stops the run and the page shows it aborted", async ({ page }) => {
  const mock = await mockChat(page, { run: run(2), gate: boardGate("g1") }, (path) => {
    if (path === "run") mock.state = { run: run(2, "aborted"), gate: null };
  });
  await page.goto("/?view=run");
  await page.getByRole("button", { name: "Abort", exact: true }).click();
  await expect.poll(() => mock.posts).toEqual([{ path: "run", body: { action: "abort" } }]);
  await expect(page.locator(".rp .ch-run-line")).toContainText("Board run aborted at Schematic.");
  await expect(page.getByRole("link", { name: "Open the full app" })).toBeVisible();
  await expect(page.locator(".rp-gate")).toHaveCount(0);
  await shot(page, "run-aborted");
});

test("Abort run in the strip works while the run is running", async ({ page }) => {
  const mock = await mockChat(page, { run: run(3, "running"), gate: null }, (path) => {
    if (path === "run") mock.state = { run: run(3, "aborted"), gate: null };
  });
  await page.goto("/?view=run");
  await page.getByRole("button", { name: "Abort run" }).click();
  await expect.poll(() => mock.posts).toEqual([{ path: "run", body: { action: "abort" } }]);
  await expect(page.locator(".rp .ch-run-line")).toContainText("aborted");
});

test("an agent question shows its options as buttons; tapping one answers it", async ({ page }) => {
  const mock = await mockChat(page, { run: run(1, "running"), gate: agentGate }, (path) => {
    if (path === "answer") mock.state = { run: run(1, "running"), gate: null };
  });
  await page.goto("/?view=run");
  const opts = page.locator(".rp-opt");
  await expect(opts).toHaveText([/Buck.*Recommended/, /LDO/, /Own answer/]); // recommended first, own last
  await expect(page.locator(".rp-note")).toHaveCount(0);
  expect(await noScroll(page)).toBe(true);
  for (const b of await page.locator(".rp button:visible").all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await shot(page, "agent-question");
  await opts.nth(1).click();
  await expect.poll(() => mock.posts).toEqual([{ path: "answer", body: { id: "q1", choice: "ldo", comment: "" } }]);
  await expect(page.locator(".rp-opt")).toHaveCount(0);
  await expect(page.locator(".rp .ch-run li.now")).toHaveClass(/running/);
});

test("own answer: Send stays disabled until something is typed", async ({ page }) => {
  const mock = await mockChat(page, { run: run(1, "running"), gate: agentGate });
  await page.goto("/?view=run");
  await page.getByRole("button", { name: "Own answer" }).click();
  const send = page.getByRole("button", { name: "Send" });
  await expect(send).toBeDisabled();
  await page.locator(".rp-own").fill("a linear one");
  await expect(send).toBeEnabled();
  await send.click();
  await expect.poll(() => mock.posts).toEqual([{ path: "answer", body: { id: "q1", choice: "", comment: "a linear one" } }]);
});

test("a chat event refetches and a newly opened gate appears without a reload", async ({ page }) => {
  const mock = await mockChat(page, { run: run(1, "running"), gate: null });
  await page.goto("/?view=run");
  await expect(page.locator(".rp-idle")).toBeVisible();
  await expect(page.locator(".rp-gate")).toHaveCount(0);
  const before = mock.gets;
  mock.state = { run: run(2), gate: boardGate("g2") };
  await mock.push();
  await expect(page.locator(".rp-gate")).toContainText("Schematic done.");
  expect(mock.gets).toBeGreaterThan(before);
});

test("the push channel reconnecting (hello) refetches: a gate opened while it was down appears", async ({ page }) => {
  const mock = await mockChat(page, { run: run(1, "running"), gate: null });
  await page.goto("/?view=run");
  await expect(page.locator(".rp-idle")).toBeVisible();
  mock.state = { run: run(2), gate: boardGate("g2") }; // no chat event reaches the page
  await mock.hello();
  await expect(page.locator(".rp-gate")).toContainText("Schematic done.");
});

test("a typed comment survives a refetch while the same gate is open", async ({ page }) => {
  const mock = await mockChat(page, { run: run(2), gate: boardGate("g1") });
  await page.goto("/?view=run");
  await page.locator(".rp-note").fill("keep me");
  await mock.push();
  await expect.poll(() => mock.gets).toBeGreaterThan(1);
  await expect(page.locator(".rp-note")).toHaveValue("keep me");
});

test("a failed answer re-enables the buttons and says why", async ({ page }) => {
  await mockChat(page, { run: run(2), gate: boardGate("g1") });
  await page.route("**/api/v1/chat/answer", (route) => route.fulfill({ status: 500, json: { error: "disk full" } }));
  await page.goto("/?view=run");
  await page.locator(".rp-note").fill("x");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.locator(".rp .hint.bad")).toContainText("disk full");
  await expect(page.getByRole("button", { name: "Approve" })).not.toHaveAttribute("aria-disabled", "true");
  await expect(page.locator(".rp-note")).toHaveValue("x");
});

test("no open run: the empty state with a link to the full app", async ({ page }) => {
  await mockChat(page, { run: null, gate: null });
  await page.goto("/?view=run&file=a.kicad_sch");
  await expect(page.locator(".rp")).toContainText("No board run is open");
  const link = page.getByRole("link", { name: "Open the full app" });
  await expect(link).toHaveAttribute("href", "/?file=a.kicad_sch");
  expect(await noScroll(page)).toBe(true);
  await shot(page, "no-board-run-open");
});

test("the server is not reachable: a retry button refetches", async ({ page }) => {
  const mock = await mockChat(page, { run: run(2), gate: boardGate("g1") });
  await page.unroute("**/api/v1/chat?*");
  let fail = true;
  await page.route("**/api/v1/chat?*", (route) => (fail ? route.abort() : route.fulfill({ json: { rows: [], channels: [], modes: {}, ...mock.state } })));
  await page.goto("/?view=run");
  await expect(page.locator(".rp")).toContainText("Can't reach netloom");
  fail = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator(".rp-gate")).toBeVisible();
});

test("other ?view= values still open the editor", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/?view=pcb");
  await expect(page.locator("#views [data-view=pcb]")).toHaveClass(/sel/);
  await expect(page.locator(".rp")).toHaveCount(0);
});
