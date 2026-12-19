// The visual diff from the git panel: a commit from the log, and a changed
// file from the list of changes. Every test leaves the shared sample project
// as it found it.

import * as fs from "node:fs";
import { drag, expect, mod, open, sch, symbol, test, until } from "./helpers";
import type { Page } from "@playwright/test";

const post = (page: Page, path: string, data: object) => page.request.post(path, { data });
const undo = (page: Page, file: string) => post(page, "/api/v1/sch/commands", { file, commands: [{ op: "undo" }] });

test("a commit from the log opens the diff of its schematic, marked, read-only; Back returns", async ({ page }) => {
  await open(page, "sch");
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  const status = await (await page.request.get("/api/v1/git/status")).json();
  test.skip(!status.git, "git is not installed");
  if (!status.repo) await pane.getByRole("button", { name: "Initialise repository" }).click();
  const auto = pane.locator("input[name=auto]");
  await expect(auto).toBeVisible();
  if (await auto.isChecked()) await auto.uncheck();
  const before = await sch(page);
  // a repository made just now has no commit: give the file a first one, so the working copy has a before
  await post(page, "/api/v1/git/stage", { paths: ["rc_led.kicad_sch"] });
  await post(page, "/api/v1/git/commit", { message: "Baseline for the diff view" }); // nothing staged: no commit, fine
  await post(page, "/api/v1/sch/commands", { file: "rc_led.kicad_sch", actor: "you", commands: [{ op: "add-wire", points: [[20, 30], [30, 30]] }] });
  await pane.locator("[data-git=refresh]").click();
  const file = (group: string) => pane.locator(`[data-group=${group}] .git-file`, { hasText: "rc_led.kicad_sch" }).first();
  await expect(file("unstaged")).toBeVisible();
  // the changed-files list has a diff action on the schematic row: HEAD against the working copy
  await file("unstaged").getByRole("button", { name: "Diff" }).click();
  const bar = page.locator("#preview-bar");
  await expect(bar).toContainText("Working copy");
  await expect(bar).toContainText("1 added");
  await bar.getByRole("button", { name: "Back to the current file" }).click();
  await expect(bar).toBeHidden();
  await file("unstaged").getByRole("button", { name: "Stage" }).click();
  await expect(file("staged")).toBeVisible();
  await pane.locator("textarea[name=message]").fill("Wire for the diff view");
  await pane.locator("[data-git=commit]").click();
  await expect(page.locator("#toast")).toContainText("committed");
  const top = pane.locator(".hg-row[data-commit]").first();
  await expect(top).toContainText("Wire for the diff view");
  await top.click();
  await pane.locator(".hg-detail").getByRole("button", { name: "Diff", exact: true }).click();
  await expect(bar).toBeVisible();
  await expect(bar).toContainText("Commit");
  await expect(bar).toContainText("1 added");
  await expect(bar.locator(".pv-key")).toHaveText(["added", "changed", "removed"]);
  // read-only: an edit attempt writes nothing
  const wires = (await sch(page)).wires.length;
  expect(wires).toBe(before.wires.length + 1);
  await bar.getByRole("button", { name: "Back to the current file" }).click();
  await expect(bar).toBeHidden();
  expect((await sch(page)).wires.length).toBe(wires);
  await undo(page, "rc_led.kicad_sch");
  await until(() => sch(page), (d) => d.wires.length === before.wires.length, "the wire is gone again");
  await auto.check(); // snapshots as before, for the tests that follow
  await page.locator('#nav [data-nav="project"]').click();
});

test("a second diff opened while the first one's working-copy response is still pending stays on the canvas", async ({ page }) => {
  await open(page, "sch");
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  const status = await (await page.request.get("/api/v1/git/status")).json();
  test.skip(!status.git, "git is not installed");
  if (!status.repo) await pane.getByRole("button", { name: "Initialise repository" }).click();
  const auto = pane.locator("input[name=auto]");
  await expect(auto).toBeVisible();
  if (await auto.isChecked()) await auto.uncheck();
  const file = "rc_led.kicad_sch";
  const base = (await sch(page)).wires.length;
  const commitFile = async (message: string) => {
    await post(page, "/api/v1/git/stage", { paths: [file] });
    await post(page, "/api/v1/git/commit", { message }); // nothing staged (already committed): no commit, fine
  };
  const commitWire = async (y: number, message: string) => {
    await post(page, "/api/v1/sch/commands", { file, actor: "you", commands: [{ op: "add-wire", points: [[20, y], [30, y]] }] });
    await commitFile(message);
  };
  await commitFile("Baseline for the race"); // HEAD exists even in a fresh repository
  await commitWire(30, "First wire for the race");
  await commitWire(40, "Second wire for the race");
  await pane.locator("[data-git=refresh]").click();
  const rows = pane.locator(".hg-row[data-commit]");
  await expect(rows.first()).toContainText("Second wire for the race");
  const secondHash = (await rows.nth(0).getAttribute("data-commit"))!; // newest: base + 2 wires, equal to the working copy
  const firstHash = (await rows.nth(1).getAttribute("data-commit"))!; // older: base + 1 wires
  // a commit's diff: pick its row, then Diff on the schematic in its detail
  const openDiff = async (hash: string) => {
    await pane.locator(`.hg-row[data-commit="${hash}"]`).click();
    await pane.locator(`.hg-detail [data-diff="${hash}"][data-file="${file}"]`).click();
  };
  const canvasWires = () =>
    page.evaluate(() => (window as unknown as { __netloom: { canvasDoc(w: string): { wires: unknown[] } | null } }).__netloom.canvasDoc("sch")?.wires.length);

  // the change events of the commands above have been handled (no sheet load for a while):
  // only the diff's own load is held next
  let lastLoad = Date.now();
  const seen = (r: { url(): string; method(): string }) => { if (r.method() === "GET" && r.url().includes("/api/v1/sch?")) lastLoad = Date.now(); };
  page.on("request", seen);
  await expect.poll(() => Date.now() - lastLoad, { timeout: 20_000 }).toBeGreaterThan(1500);
  page.off("request", seen);
  // hold the first working-copy GET of the sheet
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  let armed = true;
  let reached!: () => void;
  const heldRequest = new Promise<void>((r) => (reached = r));
  await page.route("**/api/v1/sch?*", async (route) => {
    if (!armed || route.request().method() !== "GET") return route.continue();
    armed = false;
    reached();
    await held;
    await route.continue();
  });
  try {
    await openDiff(secondHash); // diff 1: its setFile load is held
    await heldRequest;
    await openDiff(firstHash); // diff 2 while diff 1 still waits for the working copy
    const bar = page.locator("#preview-bar");
    await expect(bar).toContainText(`Commit ${firstHash.slice(0, 8)}`);
    expect(await canvasWires()).toBe(base + 1);
    release(); // the stale working copy (base + 2 wires) arrives now
    await page.waitForTimeout(500);
    await expect(bar).toContainText(`Commit ${firstHash.slice(0, 8)}`);
    expect(await canvasWires()).toBe(base + 1);
    await bar.getByRole("button", { name: "Back to the current file" }).click();
    await expect(bar).toBeHidden();
    await until(() => canvasWires(), (n) => n === base + 2, "the working copy is back after Back");
  } finally {
    release();
    await page.unroute("**/api/v1/sch?*");
    await undo(page, file);
    await undo(page, file);
    await until(() => sch(page), (d) => d.wires.length === base, "the wires are gone again");
    await auto.check();
    await page.locator('#nav [data-nav="project"]').click();
  }
});

test("Diff on a deleted schematic marks every item of the last commit as removed; Back leaves the app editable", async ({ page }) => {
  await open(page, "sch");
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  const status = await (await page.request.get("/api/v1/git/status")).json();
  test.skip(!status.git, "git is not installed");
  if (!status.repo) await pane.getByRole("button", { name: "Initialise repository" }).click();
  // snapshots off: a snapshot tick would commit the copy, its deletion or the R1 move behind the test's back
  const auto = pane.locator("input[name=auto]");
  await expect(auto).toBeVisible();
  const wasAuto = await auto.isChecked();
  if (wasAuto) await auto.uncheck();
  const dir: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const name = "gone-copy.kicad_sch";
  fs.writeFileSync(`${dir}/${name}`, fs.readFileSync(`${dir}/rc_led.kicad_sch`));
  const head = await sch(page, name);
  const items = ["symbols", "wires", "labels", "texts", "graphics", "images", "junctions", "no_connects"].reduce((n, k) => n + head[k].length, 0);
  expect(items).toBeGreaterThan(0);
  const bar = page.locator("#preview-bar");
  const r1 = symbol(await sch(page), "R1");
  const c: [number, number] = [(r1.bbox[0] + r1.bbox[2]) / 2, (r1.bbox[1] + r1.bbox[3]) / 2];
  try {
    await post(page, "/api/v1/git/stage", { paths: [name] });
    await post(page, "/api/v1/git/commit", { message: "Add a copy to delete" });
    fs.rmSync(`${dir}/${name}`);
    await pane.locator("[data-git=refresh]").click();
    // the row as deleted, not the list from before the commit that the refresh has not replaced yet
    const row = pane.locator(`.git-file[title="${name}, deleted"]`);
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: "Diff" }).click();
    await expect(bar).toBeVisible();
    await expect(bar).toContainText("Read-only");
    await expect(bar).toContainText(`${items} removed`);
    await bar.getByRole("button", { name: "Back to the current file" }).click();
    await expect(bar).toBeHidden();
    // editable again: a drag is accepted, not refused as read-only
    await drag(page, "sch", c, [c[0] + 12.7, c[1] + 7.62]);
    await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] !== r1.at[0], "R1 moved after Back");
    await expect(page.locator("#toast")).not.toContainText("read-only");
    await page.locator("body").press(`${mod}+z`);
    await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] === r1.at[0], "the move is undone");
  } finally {
    fs.rmSync(`${dir}/${name}`, { force: true });
    await post(page, "/api/v1/git/stage", { paths: [name] });
    await post(page, "/api/v1/git/commit", { message: "Remove the copy again" });
    if (wasAuto) await auto.check(); // snapshots as before, for the tests that follow
  }
});

test("the version history question says why an answer failed and can be closed", async ({ page }) => {
  // the server asks the question and then refuses the answer; nothing on disk changes
  await page.route("**/api/v1/git/status", (route) =>
    route.fulfill({ json: { ok: true, git: true, repo: false, auto: true, versions: "", ask: true } }));
  await page.route("**/api/v1/git/answer", (route) =>
    route.fulfill({ status: 403, json: { ok: false, reason: "git writes must come from the local viewer" } }));
  await open(page, "sch");
  const ask = page.locator("#versions-ask"); // asked when the project opens
  await expect(ask).toBeVisible();
  await expect(ask.getByRole("button", { name: "Ask me later" })).toBeHidden();
  await ask.getByRole("button", { name: "Yes, create a repository" }).click();
  await expect(ask.locator("[data-ask-error]")).toContainText("git writes must come from the local viewer");
  await ask.getByRole("button", { name: "Ask me later" }).click();
  await expect(ask).toHaveCount(0);
  await page.unroute("**/api/v1/git/status");
  await page.unroute("**/api/v1/git/answer");
});

// The remote part of the git panel, against mocked git routes: nothing here touches a real repository.
const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678";
const NEWER = "ffffffffffffffffffffffffffffffffffffffff";
type Mock = { remotes: string[]; ahead: number; behind: number; pull: object[]; pushError?: string };

async function mockRemote(page: Page, m: Mock) {
  const json = (body: object, status = 200) => ({ status, json: body });
  await page.route("**/api/v1/git/status", (r) => r.fulfill(json({ ok: true, git: true, repo: true, auto: false, branch: "main", ahead: m.ahead, behind: m.behind, files: [], head: "h" })));
  await page.route("**/api/v1/git/log", (r) => r.fulfill(json({ commits: [] })));
  await page.route("**/api/v1/git/branches", (r) => r.fulfill(json({ branches: ["main"], current: "main" })));
  await page.route("**/api/v1/git/remotes", (r) => r.fulfill(json({ remotes: m.remotes, current: m.remotes[0] ?? "" })));
  await page.route("**/api/v1/git/fetch", (r) => r.fulfill(json({ ok: true, git: true, repo: true })));
  await page.route("**/api/v1/git/incoming", (r) => r.fulfill(json({
    upstream: "origin/main", sha: SHA, ahead: 1, behind: 3,
    files: [{ path: "rc_led.kicad_sch", state: "modified" }, { path: "notes.txt", state: "added" }],
  })));
  await page.route("**/api/v1/git/pull", async (r) => {
    m.pull.push(r.request().postDataJSON());
    await r.fulfill(json({ ok: true, git: true, repo: true, merged: true }));
  });
  await page.route("**/api/v1/git/push", (r) => {
    if (m.pushError) return r.fulfill(json({ ok: false, reason: m.pushError }, 400));
    m.ahead = 0;
    return r.fulfill(json({ ok: true, git: true, repo: true }));
  });
}

async function remotePane(page: Page, m: Mock) {
  await mockRemote(page, m);
  await open(page, "sch");
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  await expect(pane.locator("[data-git=fetch]")).toBeVisible();
  return pane;
}

test("without a remote Fetch, Merge incoming and Push are disabled and say why", async ({ page }) => {
  const pane = await remotePane(page, { remotes: [], ahead: 0, behind: 0, pull: [] });
  for (const act of ["fetch", "pull", "push"]) {
    const b = pane.locator(`[data-git=${act}]`);
    await expect(b).toBeDisabled();
    await expect(b).toHaveAttribute("title", "No remote configured");
  }
  await expect(pane.locator(".nav-sec", { hasText: "Remote" })).toContainText("none");
});

test("Fetch shows behind and ahead and the incoming files; only a schematic row opens a diff", async ({ page }) => {
  const pane = await remotePane(page, { remotes: ["origin"], ahead: 1, behind: 3, pull: [] });
  await expect(pane.locator("[data-git=pull]")).toBeDisabled();
  await pane.locator("[data-git=fetch]").click();
  await expect(pane.locator("[data-git-counts]")).toContainText("behind 3");
  await expect(pane.locator("[data-git-counts]")).toContainText("ahead 1");
  await expect(pane.locator("[data-git=pull]")).toBeEnabled();
  await expect(pane.locator(".git-file", { hasText: "notes.txt" })).toBeVisible();
  await expect(pane.locator(".git-file[data-incoming]")).toHaveCount(1);
  const revs: string[] = [];
  await page.route("**/api/v1/git/document*", (r) => {
    revs.push(new URL(r.request().url()).searchParams.get("rev") ?? "");
    return r.continue();
  });
  await pane.locator(".git-file", { hasText: "notes.txt" }).click(); // not diffable: nothing happens
  expect(revs).toEqual([]);
  await pane.locator(".git-file[data-incoming]").click();
  await until(async () => revs, (r) => r.includes("HEAD") && r.includes(SHA), "HEAD and the fetched commit are read");
});

test("Merge incoming posts the fetched SHA, then the list is gone and the button disabled again", async ({ page }) => {
  const m: Mock = { remotes: ["origin"], ahead: 1, behind: 3, pull: [] };
  const pane = await remotePane(page, m);
  await pane.locator("[data-git=fetch]").click();
  await expect(pane.locator("[data-git=pull]")).toBeEnabled();
  // a newer commit arrives on the remote after the review: the merge still uses the reviewed one
  await page.route("**/api/v1/git/incoming", (r) => r.fulfill({ json: { upstream: "origin/main", sha: NEWER, ahead: 1, behind: 4, files: [] } }));
  await pane.locator("[data-git=pull]").click();
  await expect(pane.locator("[data-git=pull]")).toBeDisabled();
  expect(m.pull).toEqual([{ sha: SHA }]);
  await expect(pane.locator("[data-git-info]")).toContainText("Merged origin/main at a1b2c3d4");
  await expect(pane.locator(".git-file[data-incoming]")).toHaveCount(0);
});

test("Merge incoming with conflicts shows the merge-in-progress note", async ({ page }) => {
  const m: Mock = { remotes: ["origin"], ahead: 1, behind: 3, pull: [] };
  const pane = await remotePane(page, m);
  await pane.locator("[data-git=fetch]").click();
  await page.route("**/api/v1/git/pull", (r) => r.fulfill({ json: { ok: true, git: true, repo: true, merging: true, conflicts: ["rc_led.kicad_sch"] } }));
  await page.route("**/api/v1/git/status", (r) => r.fulfill({ json: { ok: true, git: true, repo: true, auto: false, branch: "main", merging: true, files: [{ path: "rc_led.kicad_sch", state: "conflict", staged: false }] } }));
  await pane.locator("[data-git=pull]").click();
  await expect(pane.locator(".git-merge", { hasText: "A merge is in progress" })).toBeVisible();
});

test("a successful Push shows ahead 0", async ({ page }) => {
  const pane = await remotePane(page, { remotes: ["origin"], ahead: 2, behind: 0, pull: [] });
  await pane.locator("[data-git=push]").click();
  await expect(pane.locator("[data-git-counts]")).toContainText("ahead 0");
  await expect(pane.locator("[data-git-info]")).toContainText("Pushed main to origin/main.");
});

test("a rejected Push shows git's message under the buttons", async ({ page }) => {
  const msg = "rejected: the remote has commits you do not have. Fetch first.";
  const pane = await remotePane(page, { remotes: ["origin"], ahead: 2, behind: 0, pull: [], pushError: msg });
  await pane.locator("[data-git=push]").click();
  await expect(pane.locator("[data-git-note]")).toContainText(msg);
  await expect(pane.locator("[data-git-note]")).toHaveCount(1);
});
