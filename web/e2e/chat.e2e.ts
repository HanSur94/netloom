// Agent chat: send to Hermes (inbox), Hermes' answer arrives live, the
// unread badge, workflow gate questions, threads. The test server never
// dispatches to the real Hermes (NETLOOM_NO_DISPATCH) and has no LLM key.

import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, mod, open, test } from "./helpers";
import type { Locator, Page } from "@playwright/test";

/** The id of the open thread, as the panel remembers it (the picker shows names, never ids). */
const threadId = (page: Page) => page.evaluate(() => localStorage.getItem("netloom.chat.channel") ?? "");

/** Switch threads through the popover: open it, optionally search, click the entry with this thread id. */
async function pickThread(panel: Locator, id: string, search = ""): Promise<void> {
  await panel.locator(".ch-channel").click();
  if (search) await panel.locator(".ch-tsearch").fill(search);
  await panel.locator(`.ch-titem[data-thread="${id}"]`).click();
  await expect(panel.locator(".ch-tpop")).toBeHidden();
}

test("send to Hermes, get the answer live, answer a gate question", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  // C opens the panel; the test server's settings name Hermes as the backend
  await page.locator("body").press("c");
  const panel = page.locator("#chat");
  await expect(panel).toBeVisible();
  // Hermes is the backend in the settings: the panel has no mode to pick
  await expect(panel.locator(".ch-mode")).toBeHidden();
  await expect(panel.locator('[data-mode="hermes"]')).toHaveCount(0);
  // select R1 so the message carries it as context
  await page.locator("#chat [data-close]").click();
  await page.locator('[data-ws="sch"] .inspector .link', { hasText: "R1" }).click();
  await page.locator("#chat-btn").click();
  await expect(panel.locator(".ch-ctx")).toContainText("rc_led.kicad_sch, 1 selected");
  const box = panel.locator(".ch-text");
  await expect(box).toBeFocused();
  await box.fill("Is R1 right for 3.3 V?");
  await box.press("Enter");
  await expect(panel.locator(".ch-msg.me")).toContainText("Is R1 right for 3.3 V?");
  await expect(panel.locator(".ch-msg.me .chip")).toHaveText("rc_led.kicad_sch");
  await expect(panel.locator(".ch-msg.me .ch-state")).toHaveText("queued");
  // an animation under the transcript says the agent has the request; no progress chips
  await expect(panel.locator(".ch-working")).toContainText("Agent is working");
  await expect(panel.locator(".ch-stages")).toHaveCount(0);
  const st = await (await page.request.get("/api/v1/chat?channel=main")).json();
  const id = st.rows.at(-1).id;
  expect(st.dispatch[id]).toBe("new");
  // Hermes picks it up and answers (what its tooling writes)
  writeFileSync(join(root, ".netloom", "inbox", `${id}.json`), JSON.stringify({ id, ts: "", project: "p", message: "m", status: "dispatched" }));
  await expect(panel.locator(".ch-msg.me .ch-state")).toHaveText("✓ with Hermes");
  await page.locator("#chat [data-close]").click();
  mkdirSync(join(root, ".netloom"), { recursive: true });
  appendFileSync(join(root, ".netloom", "chat.jsonl"), JSON.stringify({ ts: "2026-10-25 10:00:00", role: "agent", id, text: "Gives 1.3 mA:\n```\n(3.3-2.0)/1k\n```\nUse `270R`." }) + "\n");
  // closed panel: unread badge
  await expect(page.locator("#chat-badge")).toHaveText("1");
  await page.locator("#chat-btn").click();
  await expect(page.locator("#chat-badge")).toBeHidden();
  const reply = panel.locator(".ch-msg.them").last();
  await expect(reply).toContainText("Hermes");
  await expect(reply.locator("pre")).toHaveText("(3.3-2.0)/1k");
  await expect(reply.locator("code")).toHaveText("270R");
  // a workflow gate question, answered in the panel
  mkdirSync(join(root, ".netloom", "workflow"), { recursive: true });
  writeFileSync(join(root, ".netloom", "workflow", "gate.json"), JSON.stringify({ id: "g-r1", stage: "schematic", question: "Change R1 to 270R?", choices: ["yes", "keep 1k"] }));
  const gate = panel.locator(".ch-gate");
  await expect(gate).toContainText("Change R1 to 270R?");
  await gate.locator('[data-tile="keep 1k"]').click();
  await gate.locator("[data-confirm]").click();
  await expect(gate).toContainText("You chose: keep 1k");
  const fs = await import("node:fs");
  const answer = JSON.parse(fs.readFileSync(join(root, ".netloom", "workflow", "answer.json"), "utf-8"));
  expect(answer).toMatchObject({ id: "g-r1", choice: "keep 1k" });
  // an agent question: tiles with labels, the recommendation first and preselected, keyboard choice
  writeFileSync(join(root, ".netloom", "workflow", "gate.json"), JSON.stringify({
    id: "g-q2", kind: "agent_question", stage: "agent", question: "flat", asked: "Which regulator?", choices: ["ldo", "buck"],
    options: [{ id: "ldo", label: "Linear LDO", why: "simple" }, { id: "buck", label: "Buck converter", why: "efficient" }], recommended: "buck",
  }));
  await expect(gate).toContainText("Agent asks");
  await expect(gate.locator(".ch-tile").first()).toContainText("Buck converter");
  await expect(gate.locator(".ch-tile").first()).toContainText("Recommended");
  await expect(gate.locator(".ch-tile.sel")).toContainText("Buck converter");
  await gate.focus();
  await page.keyboard.press("2");
  await expect(gate.locator(".ch-tile.sel")).toContainText("Linear LDO");
  await page.keyboard.press("Enter");
  await expect(gate).toContainText("You chose: Linear LDO");
  expect(JSON.parse(fs.readFileSync(join(root, ".netloom", "workflow", "answer.json"), "utf-8"))).toMatchObject({ id: "g-q2", choice: "ldo" });
  // the collapsed line comes from the gate payload, so it survives a reload
  await page.reload();
  await page.locator("body").press("c");
  await expect(panel.locator(".ch-gate")).toContainText("You chose: Linear LDO");
  // clicking the scope chip opens that file
  await panel.locator(".ch-msg.me .chip").first().click();
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
});

test("threads keep their own transcript; Esc closes the panel", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await panel.locator(".ch-new").click();
  const thread = await threadId(page);
  expect(thread).toMatch(/^[0-9a-f]{8}$/);
  await expect(panel.locator(".ch-channel")).toHaveText(/New chat/); // a readable name, never the id
  await expect(panel.locator(".ch-empty, .ch-start")).toBeVisible();
  await panel.locator(".ch-text").fill("route the LED net");
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me")).toContainText("route the LED net");
  await expect(panel.locator(".ch-msg.me .chip")).toHaveText("rc_led.kicad_pcb"); // the board was open
  const main = await (await page.request.get("/api/v1/chat?channel=main")).json();
  expect(main.rows.some((r: { text: string }) => r.text === "route the LED net")).toBe(false);
  await page.reload();
  await page.locator("body").press("c");
  expect(await threadId(page)).toBe(thread); // remembered
  await expect(page.locator("#chat .ch-channel")).not.toContainText(thread);
  // switch back to main and to the thread again through the popover
  await pickThread(page.locator("#chat"), "main");
  await expect(page.locator("#chat .ch-msg.me", { hasText: "route the LED net" })).toHaveCount(0); // main has its own transcript
  await pickThread(page.locator("#chat"), thread);
  await expect(page.locator("#chat .ch-msg.me")).toContainText("route the LED net");
  await page.locator("#chat .ch-text").press("Escape");
  await expect(page.locator("#chat")).toBeHidden();
});

test("an empty thread offers what the agent can do here, and the other threads", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  // a first thread with one message, so there is a thread to come back to
  await panel.locator(".ch-new").click();
  const first = await threadId(page);
  expect(first).toMatch(/^[0-9a-f]{8}$/);
  await panel.locator(".ch-text").fill("keep the LED close to R1");
  await panel.locator(".ch-text").press("Enter");
  await expect(panel.locator(".ch-msg.me")).toContainText("keep the LED close to R1");
  await expect(panel.locator(".ch-empty")).toHaveCount(0);
  // a new thread: heading, cards for the open board, the first thread under Recent threads
  await panel.locator(".ch-new").click();
  await expect.poll(() => threadId(page)).not.toBe(first);
  const empty = panel.locator(".ch-empty");
  await expect(empty.locator("h3")).toHaveText("What should Hermes work on?"); // the settings name Hermes
  await expect(empty).toContainText("rc_led.kicad_pcb");
  await expect(empty.locator(".ch-card").first()).toContainText("Check this board");
  await expect(empty.locator(".ch-card", { hasText: "Review the placement" })).toHaveCount(1);
  const recent = empty.locator(`.ch-recent[data-thread="${first}"]`);
  await expect(recent).toContainText("keep the LED close to R1");
  await expect(recent).toContainText("1 message");
  // the cards follow the file in front
  await page.locator('#views [data-view="sch"]').click();
  await expect(empty.locator(".ch-card").first()).toContainText("Check this schematic");
  await expect(empty).toContainText("rc_led.kicad_sch");
  await page.locator('#views [data-view="pcb"]').click();
  await expect(empty.locator(".ch-card").first()).toContainText("Check this board");
  // a recent thread opens with a click
  await recent.click();
  await expect.poll(() => threadId(page)).toBe(first);
  await expect(panel.locator(".ch-msg.me")).toContainText("keep the LED close to R1");
  // a card sends its request with the open file as context
  await panel.locator(".ch-new").click();
  await panel.locator(".ch-empty .ch-card", { hasText: "Explain this board" }).click();
  await expect(panel.locator(".ch-msg.me")).toContainText("Explain the board in rc_led.kicad_pcb");
  await expect(panel.locator(".ch-msg.me .chip")).toHaveText("rc_led.kicad_pcb");
  await expect(panel.locator(".ch-empty")).toHaveCount(0);
});

test("without the Web Speech API there is no microphone and the composer works as before", async ({ page }) => {
  await page.addInitScript(() => {
    delete (window as any).SpeechRecognition;
    delete (window as any).webkitSpeechRecognition;
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-text")).toBeVisible();
  await expect(panel.locator(".ch-mic")).toHaveCount(0);
  await expect(panel.locator(".ch-mic-note")).toHaveCount(0);
  await panel.locator(".ch-text").fill("no mic here");
  await panel.locator(".ch-text").press("Enter");
  await expect(panel.locator(".ch-msg.me").last()).toContainText("no mic here");
});

test("dictation lands in the composer and is only sent with Send", async ({ page }) => {
  await page.addInitScript(() => {
    class Fake {
      static last: any;
      onresult: any; onend: any; onerror: any;
      lang = ""; interimResults = false; continuous = false;
      constructor() { Fake.last = this; }
      start() {}
      stop() {}
    }
    (window as any).SpeechRecognition = Fake;
    (window as any).__fake = Fake;
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const mic = panel.locator(".ch-mic");
  const sent = await panel.locator(".ch-msg.me").count(); // the project is shared with earlier tests
  await expect(mic).toBeVisible();
  await expect(mic).toHaveAttribute("type", "button");
  await expect(mic).toHaveClass(/\bibtn\b.*\bsm\b/);
  await expect(mic.locator("svg.ico")).toHaveAttribute("viewBox", "0 0 24 24");
  await expect(mic).not.toContainText("🎤");
  const clipBox = await panel.locator(".ch-clip").boundingBox();
  const micBox = await mic.boundingBox();
  expect([micBox!.width, micBox!.height]).toEqual([clipBox!.width, clipBox!.height]);
  const stop = mic.locator(".ch-mic-stop");
  await expect(stop).toBeHidden();
  await expect(panel.locator(".ch-mic-note")).toContainText("may send audio");
  const box = panel.locator(".ch-text");
  await box.fill("please");
  await mic.click();
  await expect(mic).toHaveAttribute("aria-pressed", "true");
  await expect(stop).toBeVisible();
  await page.evaluate(() => {
    const r = (window as any).__fake.last;
    r.onresult({ resultIndex: 0, results: [Object.assign([{ transcript: "route the net" }], { isFinal: true })] });
  });
  await expect(box).toHaveText("please route the net");
  await mic.click();
  await expect(mic).toHaveAttribute("aria-pressed", "false");
  await expect(stop).toBeHidden();
  await expect(panel.locator(".ch-msg.me")).toHaveCount(sent); // nothing sent yet
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me").last()).toContainText("please route the net");
  await expect(panel.locator(".ch-msg.me")).toHaveCount(sent + 1);
  await expect(box).toHaveText("");
});

test("dictation next to an @mention chip stays outside the chip, survives a stop, and is sent once", async ({ page }) => {
  await page.addInitScript(() => {
    class Fake {
      static last: any;
      onresult: any; onend: any; onerror: any;
      lang = ""; interimResults = false; continuous = false;
      constructor() { Fake.last = this; }
      start() {}
      stop() {}
    }
    (window as any).SpeechRecognition = Fake;
    (window as any).__fake = Fake;
  });
  const say = (text: string, final: boolean) =>
    page.evaluate(([t, f]) => {
      const r = (window as any).__fake.last;
      r.onresult({ resultIndex: 0, results: [Object.assign([{ transcript: t }], { isFinal: f })] });
    }, [text, final] as const);
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const box = panel.locator(".ch-text");
  const mic = panel.locator(".ch-mic");
  await box.click();
  await page.keyboard.type("fix @r1");
  await page.keyboard.press("Enter"); // picks the token
  await expect(box.locator(".ch-mention")).toHaveText("@R1");
  await page.keyboard.press("Backspace"); // the gap after the chip: the caret is now right behind it
  await mic.click();
  await say("now", false);
  await expect(box.locator(".ch-mention")).toHaveText("@R1"); // the chip is untouched
  await expect(box).toHaveText("fix @R1 now");
  // stop before the final result: the words stay, and the late final result does not double them
  await mic.click();
  await expect(mic).toHaveAttribute("aria-pressed", "false");
  await expect(box).toHaveText("fix @R1 now");
  await say("now please", true);
  await page.evaluate(() => (window as any).__fake.last.onend());
  await expect(box).toHaveText("fix @R1 now please");
  await expect(box.locator(".ch-mention")).toHaveText("@R1");
  // send while a new session still shows interim text: it is sent, and nothing comes back
  await mic.click();
  await say("today", false);
  await expect(box).toHaveText("fix @R1 now please today");
  const sent = await panel.locator(".ch-msg.me").count();
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me")).toHaveCount(sent + 1);
  await expect(panel.locator(".ch-msg.me").last()).toContainText("fix @R1 now please today");
  await expect(mic).toHaveAttribute("aria-pressed", "false");
  await say("today", true); // the final result of the session that was sent
  await expect(box).toHaveText("");
});

test("the edit permission is a three-way choice that survives a reload", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#chat-btn").click();
  const pick = page.locator("#chat .ch-apply");
  await expect(pick.locator("option")).toHaveText(["review every edit", "auto-apply small edits", "apply all edits"]);
  await expect(pick).toHaveValue("review");
  // this server has no agent key, so the panel falls back to Hermes and hides
  // the control once its state has loaded: pick without waiting for it to show
  await pick.selectOption("all", { force: true });
  await expect(page.locator("#chat .ch-auto")).toHaveAttribute("title", /without asking.*undo/);
  await page.reload();
  await page.locator("body").press("c");
  await expect(page.locator("#chat .ch-apply")).toHaveValue("all");
});

test("the panel opens at the newest message, follows a sent one, and renders markdown", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  // a long thread whose last agent row is the kind of answer Claude writes
  const thread = "c0ffee01";
  const rows = Array.from({ length: 40 }, (_, i) =>
    JSON.stringify({ ts: "2026-11-19 10:00:00", role: "agent", id: (0xab000000 + i).toString(16), text: `step ${i}\nmore\nmore` }));
  rows.push(JSON.stringify({
    ts: "2026-11-19 10:00:01", role: "agent", id: "ab0000ff",
    text: "**Parts**\n\n| Ref | Value |\n|---|---|\n| R1 | `1k` |\n\n- one\n- two",
  }));
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  writeFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), rows.join("\n") + "\n");
  await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  expect(await threadId(page)).toBe(thread);
  const last = panel.locator(".ch-msg.them").last();
  await expect(last.locator(".ch-body b")).toHaveText("Parts");
  await expect(last.locator("table.md-table th")).toHaveText(["Ref", "Value"]);
  await expect(last.locator("table.md-table td code")).toHaveText("1k");
  await expect(last.locator("ul.md-list li")).toHaveText(["one", "two"]);
  await expect(last).not.toContainText("**");
  await expect(last).toBeInViewport(); // opened at the bottom, not at step 0
  // scrolled up, then sending: the view follows your own message
  await panel.locator(".ch-log").evaluate((el) => (el.scrollTop = 0));
  await expect(last).not.toBeInViewport();
  await panel.locator(".ch-text").fill("thanks");
  await panel.locator(".ch-text").press("Enter");
  await expect(panel.locator(".ch-msg.me").last()).toContainText("thanks");
  await expect(panel.locator(".ch-msg.me").last()).toBeInViewport();
  // reading older messages is not interrupted by an update
  await panel.locator(".ch-log").evaluate((el) => (el.scrollTop = 0));
  appendFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), JSON.stringify({ ts: "2026-11-19 10:00:02", role: "agent", id: "ab0001ff", text: "later" }) + "\n");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("later");
  expect(await panel.locator(".ch-log").evaluate((el) => el.scrollTop)).toBe(0);
});

test("@ in the composer offers the parts and nets of the open document as tokens", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const box = panel.locator(".ch-text");
  await box.click();
  await page.keyboard.type("check @r1");
  await expect(panel.locator(".ch-pop .ch-pop-item")).toHaveCount(1);
  await expect(panel.locator(".ch-pop")).toContainText("R1");
  // Esc closes the popover only; the panel stays
  await page.keyboard.press("Escape");
  await expect(panel.locator(".ch-pop")).toBeHidden();
  await expect(panel).toBeVisible();
  // Enter picks instead of sending (earlier tests may have left messages in this channel)
  const sentBefore = await panel.locator(".ch-msg.me").count();
  await page.keyboard.type(" @r1");
  await page.keyboard.press("Enter");
  await expect(box.locator(".ch-mention")).toHaveText("@R1");
  await expect(panel.locator(".ch-msg.me")).toHaveCount(sentBefore);
  // a token goes as a whole
  await page.keyboard.press("Backspace");
  await page.keyboard.press("Backspace");
  await expect(box.locator(".ch-mention")).toHaveCount(0);
});

test("the plan card: written by the agent, steps with their state, no editing, collapse", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  await page.locator("body").press("c");
  const card = page.locator("#chat .ch-plan");
  await expect(card).toBeHidden(); // no plan yet: no card, and nothing to start by hand
  mkdirSync(join(root, ".netloom"), { recursive: true });
  const write = (steps: { text: string; status: string }[]) =>
    writeFileSync(join(root, ".netloom", "plan.json"), JSON.stringify({ blocks: ["power"], parts: [{ role: "regulator", chosen: "AP2112K" }], decisions: [], next: [], steps }));
  // the agent writes the plan: it shows up without a reload
  write([{ text: "pick parts", status: "done" }, { text: "draw schematic <b>", status: "doing" }, { text: "route", status: "waiting" }]);
  // a chat without messages is the start view alone: the plan belongs to the chat that works on it
  if (!(await page.locator("#chat .ch-msg").count())) {
    await expect(page.locator("#chat .ch-start")).toBeVisible();
    await page.waitForTimeout(2500); // longer than one poll
    await expect(card).toHaveCount(0);
    appendFileSync(join(root, ".netloom", "chat.jsonl"), JSON.stringify({ ts: "2026-10-25 10:00:00", role: "agent", id: "ab7700aa", text: "Here is the plan." }) + "\n");
  }
  await expect(card).toContainText("1 of 3 steps done, now: draw schematic <b>");
  if (!(await card.locator(".ch-plan-body").count())) await card.locator('[data-plan="toggle"]').click();
  await expect(card.locator(".ch-step.done")).toHaveText(/pick parts/);
  await expect(card.locator(".ch-step.doing")).toHaveText(/draw schematic <b>/);
  await expect(card.locator(".ch-step.waiting")).toHaveText(/route/);
  await expect(card.locator("textarea")).toHaveCount(0);
  await expect(card.getByRole("button", { name: /Edit|Start a plan/ })).toHaveCount(0);
  await expect(card.locator("details")).toHaveCount(0); // steps only: no blocks, parts or decisions
  await expect(card).not.toContainText("AP2112K");
  // the next step starts
  write([{ text: "pick parts", status: "done" }, { text: "draw schematic <b>", status: "done" }, { text: "route", status: "doing" }]);
  await expect(card).toContainText("2 of 3 steps done, now: route");
  // collapsed state survives a reload
  await expect(page.locator("#chat .ch-log .ch-plan")).toHaveCount(1); // the plan is part of the transcript
  await card.locator('[data-plan="toggle"]').click();
  await expect(card.locator(".ch-step")).toHaveCount(0);
  await page.reload();
  await page.locator("body").press("c");
  await expect(page.locator("#chat .ch-plan")).toContainText("2 of 3 steps done");
  await expect(page.locator("#chat .ch-plan .ch-step")).toHaveCount(0);
});

test("mermaid blocks in a reply become diagrams, loaded only when needed", async ({ page }) => {
  const libRequests: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/mermaid.min.js")) libRequests.push(r.url());
  });
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const say = (id: string, text: string) => {
    mkdirSync(join(root, ".netloom"), { recursive: true });
    appendFileSync(join(root, ".netloom", "chat.jsonl"), JSON.stringify({ ts: "2026-10-25 10:00:00", role: "agent", id, text }) + "\n");
  };
  await page.locator("body").press("c");
  const panel = page.locator("#chat");
  say("plain1", "No diagram here, just `code`.");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("No diagram here"); // earlier tests left messages
  expect(libRequests).toEqual([]);
  expect(await page.locator('script[src*="mermaid"]').count()).toBe(0);
  // two valid blocks and a broken one, with text around them
  say("mm1", "Before **bold**\n```mermaid\ngraph TD\n  A-->B\n```\nbetween\n```mermaid\ngraph LR\n  C-->D\n```\nAfter the diagram");
  say("mm2", "```mermaid\nthis is not a diagram <script>x</script>\n```");
  const msg = panel.locator(".ch-msg.them", { hasText: "Before" });
  await expect(msg.locator(".ch-mermaid svg")).toHaveCount(2);
  await expect(msg.locator("pre")).toHaveCount(0);
  await expect(msg).toContainText("After the diagram");
  await expect(msg.locator("b", { hasText: "bold" })).toHaveCount(1); // the sender name is a <b> too
  const bad = panel.locator(".ch-msg.them").last();
  await expect(bad.locator(".ch-mm-err")).toContainText("The diagram could not be drawn");
  await expect(bad.locator("pre")).toContainText("this is not a diagram");
  expect(await bad.locator("script").count()).toBe(0);
  expect(libRequests).toHaveLength(1);
  // another message re-renders the transcript: the diagrams stay SVGs, never the source
  await page.evaluate(() => {
    const w = window as unknown as { __mmWait: number };
    w.__mmWait = 0;
    new MutationObserver(() => {
      if (document.querySelector("#chat .ch-mermaid[data-mm-wait]")) w.__mmWait++;
    }).observe(document.querySelector("#chat .ch-log")!, { childList: true, subtree: true });
  });
  say("later", "one more");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("one more");
  await expect(msg.locator(".ch-mermaid svg")).toHaveCount(2);
  expect(await page.evaluate(() => (window as unknown as { __mmWait: number }).__mmWait)).toBe(0);
  expect(libRequests).toHaveLength(1);
});

test("a missing mermaid library keeps the source visible and the chat usable", async ({ page }) => {
  await page.route("**/mermaid.min.js", (r) => r.abort());
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const say = (id: string, text: string) => {
    mkdirSync(join(root, ".netloom"), { recursive: true });
    appendFileSync(join(root, ".netloom", "chat.jsonl"), JSON.stringify({ ts: "2026-10-25 10:00:00", role: "agent", id, text }) + "\n");
  };
  say("mmx", "```mermaid\ngraph TD\n  A-->B\n```");
  await page.locator("body").press("c");
  const panel = page.locator("#chat");
  // this message only: diagrams of earlier tests are in the same transcript
  const block = panel.locator(".ch-msg.them").last().locator(".ch-mermaid");
  await expect(block).toHaveCount(1);
  await expect(block.locator(".ch-mm-err")).toContainText("could not be loaded");
  await expect(block.locator("pre")).toContainText("A-->B");
  say("after", "still alive");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("still alive");
});

test("New chat: the button starts an empty thread, the old one stays selectable", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const button = panel.locator(".ch-new");
  await expect(button).toHaveAttribute("aria-label", /^New chat \((⌘⇧O|Ctrl\+Shift\+O)\)$/);
  await button.click();
  const first = await threadId(page);
  await panel.locator(".ch-text").fill("first thread message");
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me")).toContainText("first thread message");
  await button.click();
  expect(await threadId(page)).not.toBe(first);
  expect(await threadId(page)).toMatch(/^[0-9a-f]{8}$/);
  await expect(panel.locator(".ch-start")).toBeVisible();
  await expect(panel.locator(".ch-msg")).toHaveCount(0);
  await expect(panel.locator(".ch-text")).toBeFocused();
  await pickThread(panel, first);
  await expect(panel.locator(".ch-msg.me")).toContainText("first thread message");
});

test("thread popover: lists readable names, searches, closes on Esc and outside click", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await panel.locator(".ch-new").click();
  await panel.locator(".ch-text").fill("Popover probe net");
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me")).toContainText("Popover probe net");
  const id = await threadId(page);
  await panel.locator(".ch-channel").click();
  const pop = panel.locator(".ch-tpop");
  await expect(pop).toBeVisible();
  const entry = pop.locator(`.ch-titem[data-thread="${id}"]`);
  await expect(entry).toContainText("Popover probe net");
  await expect(entry).toContainText("just now");
  await expect(entry).toContainText("msg");
  await expect(entry).toContainText("tokens");
  await expect(entry).toHaveClass(/cur/);
  await expect(pop).not.toContainText(id);
  await expect(pop.locator(".ch-titem", { hasText: "Main chat" })).toBeVisible();
  await pop.locator(".ch-tsearch").fill("PROBE net");
  await expect(pop.locator(".ch-titem")).toHaveCount(1);
  await pop.locator(".ch-tsearch").fill("zzz");
  await expect(pop.locator(".ch-titem")).toHaveCount(0);
  await pop.locator(".ch-tsearch").press("Escape");
  await expect(pop).toBeHidden();
  await expect(panel).toBeVisible(); // Esc closed only the popover
  await panel.locator(".ch-channel").click();
  await expect(pop).toBeVisible();
  await panel.locator(".ch-log").click();
  await expect(pop).toBeHidden();
});

/** Start a thread with one message so it has a readable name; returns its id. */
async function startThread(page: Page, text: string): Promise<string> {
  const panel = page.locator("#chat");
  await panel.locator(".ch-new").click();
  await panel.locator(".ch-text").fill(text);
  await panel.locator(".ch-send button[type=submit]").click();
  await expect(panel.locator(".ch-msg.me")).toContainText(text);
  return threadId(page);
}

test("thread actions: rename by double click persists, Esc cancels", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const id = await startThread(page, "Popover probe net");
  await panel.locator(".ch-channel").click();
  const entry = panel.locator(`.ch-titem[data-thread="${id}"]`);
  // the action buttons do not select the thread or close the popover
  await entry.locator('[data-act="rename"]').click();
  await expect(panel.locator(".ch-tpop")).toBeVisible();
  await panel.locator(".ch-trename").press("Escape");
  await expect(panel.locator(".ch-trename")).toHaveCount(0);
  await expect(panel.locator(".ch-tpop")).toBeVisible(); // Esc cancelled the rename only
  await expect(entry.locator(".ch-tname")).toHaveText("Popover probe net");
  await entry.locator(".ch-tname").dblclick();
  await expect(panel.locator(".ch-tpop")).toBeVisible();
  await panel.locator(".ch-trename").fill("LED routing");
  await panel.locator(".ch-trename").press("Enter");
  await expect(entry.locator(".ch-tname")).toHaveText("LED routing");
  await expect(panel.locator(".ch-channel")).toHaveText(/LED routing/);
  await page.reload();
  await page.locator("body").press("c");
  await expect(page.locator("#chat .ch-channel")).toHaveText(/LED routing/);
  await page.locator("#chat .ch-channel").click();
  await expect(page.locator(`#chat .ch-titem[data-thread="${id}"] .ch-tname`)).toHaveText("LED routing");
});

test("thread actions: the main thread offers no archive or delete; archive hides a thread", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const id = await startThread(page, "Archive me");
  await panel.locator(".ch-channel").click();
  const main = panel.locator('.ch-titem[data-thread="main"]');
  await expect(main.locator('[data-act="rename"]')).toBeVisible();
  await expect(main.locator('[data-act="archive"], [data-act="delete"]')).toHaveCount(0);
  await panel.locator(`.ch-titem[data-thread="${id}"] [data-act="archive"]`).click();
  await expect(panel.locator(`.ch-titem[data-thread="${id}"]`)).toHaveCount(0);
  expect(await threadId(page)).toBe("main"); // the open thread was archived
  await expect(panel.locator(".ch-channel")).toHaveText(/Main chat/);
});

test("thread actions: delete asks first; deleting the current thread switches to main", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const id = await startThread(page, "Delete me");
  await panel.locator(".ch-channel").click();
  const entry = panel.locator(`.ch-titem[data-thread="${id}"]`);
  let asked = 0;
  let accept = false;
  page.on("dialog", (d) => { asked++; void (accept ? d.accept() : d.dismiss()); });
  await entry.locator('[data-act="delete"]').click();
  await expect.poll(() => asked).toBe(1);
  await expect(entry).toHaveCount(1); // cancelled: nothing happened
  expect(await threadId(page)).toBe(id);
  accept = true;
  await entry.locator('[data-act="delete"]').click();
  await expect(panel.locator(`.ch-titem[data-thread="${id}"]`)).toHaveCount(0);
  expect(await threadId(page)).toBe("main");
  await expect(panel.locator(".ch-channel")).toHaveText(/Main chat/);
  const state = await (await page.request.get("/api/v1/chat?channel=main")).json();
  expect(state.channels.some((c: { id: string }) => c.id === id)).toBe(false);
});

test("New chat: the shortcut works from the composer and with the panel closed", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const before = await threadId(page);
  await panel.locator(".ch-text").focus();
  await page.keyboard.press(`${mod}+Shift+O`);
  expect(await threadId(page)).not.toBe(before);
  await expect(panel.locator(".ch-text")).toBeFocused();
  const second = await threadId(page);
  await panel.locator("[data-close]").click();
  await expect(panel).toBeHidden();
  await page.locator("body").press(`${mod}+Shift+O`);
  await expect(panel).toBeVisible();
  expect(await threadId(page)).not.toBe(second);
  await expect(panel.locator(".ch-text")).toBeFocused();
});

// ---- the agent proposes a new project (agent.propose-project) ---------------
// No LLM key here: the proposal is what the tool records for a turn, written to
// the project's workflow folder; the server hands it to the chat state as it would.

const NEWBASE = join(tmpdir(), `netloom-e2e-newprojects-${process.env.E2E_PORT || 8811}`);
const PROPOSAL = { id: "pr0p0001", name: "temp-logger", folder: "temp_logger", description: "A temperature logger.", prompt: "Draw the sensor input stage", base: NEWBASE, problem: "" };

function propose(root: string, extra: Record<string, unknown> = {}): void {
  const dir = join(root, ".netloom", "workflow", "proposals");
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "main.json"), JSON.stringify({ ...PROPOSAL, ...extra }));
}

/** Every design file of the project (the app's own .netloom* bookkeeping excluded): mtime and content. */
function designFiles(root: string): Record<string, string> {
  return Object.fromEntries(
    readdirSync(root).filter((n) => !n.startsWith(".netloom") && statSync(join(root, n)).isFile())
      .map((n) => [n, `${statSync(join(root, n)).mtimeMs}:${readFileSync(join(root, n), "utf8")}`]),
  );
}

test("the proposal card validates, waits for a running turn, shows a create error and creates once", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  propose(root);
  let busy = true;
  await page.route("**/api/v1/chat?*", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, busy, turns: busy ? { main: "running" } : {} } });
  });
  const creates: Record<string, string>[] = [];
  await page.route("**/api/v1/project/new", async (route) => {
    creates.push(route.request().postDataJSON());
    await route.fulfill({ status: 409, json: { error: "folder already exists and is not empty" } });
  });
  await page.locator("body").press("c");
  const card = page.locator("#chat .ch-proposal");
  await expect(card).toBeVisible();
  await expect(card.locator('[data-f="name"]')).toHaveValue("temp-logger");
  await expect(card.locator('[data-f="folder"]')).toHaveValue("temp_logger");
  await expect(card.locator('[data-f="description"]')).toHaveValue("A temperature logger.");
  await expect(card.locator(".welcome-card-path")).toContainText(`${NEWBASE}/temp_logger`);
  // a bad folder or name: the card's validation message, Accept disabled
  for (const bad of ["a/b", "..", "/abs", ".hidden"]) {
    await card.locator('[data-f="folder"]').fill(bad);
    await expect(card.locator(".welcome-card-hint")).toContainText("Folder:");
    await expect(card.locator("[data-accept]")).toBeDisabled();
  }
  await card.locator('[data-f="folder"]').fill("logger_a");
  await card.locator('[data-f="name"]').fill("a/b");
  await expect(card.locator(".welcome-card-hint")).toContainText("Name:");
  await expect(card.locator("[data-accept]")).toBeDisabled();
  await card.locator('[data-f="name"]').fill("logger-a");
  await card.locator('[data-f="description"]').fill("edited");
  await expect(card.locator("[data-accept]")).toBeEnabled();
  // a turn still runs: no create request, the card says it waits
  await card.locator("[data-accept]").click();
  await expect(card.locator(".welcome-card-wait")).toContainText("waiting for the current turn");
  expect(creates).toHaveLength(0);
  // the turn ends: exactly one create request, with the edited fields and the proposal's prompt
  busy = false;
  await pickThread(page.locator("#chat"), "main"); // reloads the open thread
  await expect.poll(() => creates.length).toBe(1);
  expect(creates[0]).toMatchObject({ name: "logger-a", folder: "logger_a", description: "edited", prompt: PROPOSAL.prompt, proposal: PROPOSAL.id, channel: "main" });
  // the create error stays in the card, which stays editable; nothing is created or opened
  await expect(card.locator(".welcome-card-create")).toContainText("folder already exists and is not empty");
  await expect(card.locator('[data-f="folder"]')).toBeEditable();
  expect(existsSync(join(NEWBASE, "logger_a"))).toBe(false);
  expect((await (await page.request.get("/api/v1/project")).json()).path).toBe(root);
  await page.request.post("/api/v1/chat/decline-project", { data: { channel: "main", id: PROPOSAL.id } });
});

test("declining a proposal creates nothing; accepting creates and opens the new project", async ({ page }) => {
  await open(page, "sch");
  const home: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const before = designFiles(home);
  const creates: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/v1/project/new")) creates.push(r.url()); });
  propose(home);
  await page.locator("body").press("c");
  const card = page.locator("#chat .ch-proposal");
  await expect(card).toBeVisible();
  await card.locator("[data-decline]").click();
  await expect(card).toBeHidden();
  expect(creates).toHaveLength(0);
  expect(readdirSync(NEWBASE)).toEqual([]);
  expect((await (await page.request.get("/api/v1/chat?channel=main")).json()).proposal ?? null).toBeNull();
  propose(home, { id: "pr0p0002" });
  try {
    await page.reload();
    await expect(page.locator("#live")).toContainText("live");
    await page.locator("body").press("c");
    await expect(card).toBeVisible();
    await card.locator('[data-f="name"]').fill("temp-logger2");
    await card.locator("[data-accept]").click();
    await expect.poll(async () => (await (await page.request.get("/api/v1/project")).json()).path, { timeout: 15000 }).toContain("temp_logger");
    // the new project opens with its main thread in the agent panel, the prompt as the first message
    await expect(page.locator("#chat")).toBeVisible();
    await expect(page.locator("#chat .ch-msg.me").first()).toContainText(PROPOSAL.prompt);
    expect(existsSync(join(NEWBASE, "temp_logger"))).toBe(true);
  } finally {
    await page.request.post("/api/v1/project/open", { data: { path: home } });
    // the created project sits under a projects root: left there, later tests count one more project
    rmSync(join(NEWBASE, "temp_logger"), { recursive: true, force: true });
    await page.request.get("/api/v1/projects?fresh=1");
  }
  expect(designFiles(home)).toEqual(before);
});

test("tool calls render as cards in a step block, with a live region and calm motion", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const thread = "c0ffee02";
  const file = join(root, ".netloom", "chats", `${thread}.jsonl`);
  const row = (id: string, tool: object | null, text: string) =>
    JSON.stringify({ ts: "2026-11-19 10:00:00", role: "agent", id, text, ...(tool && { tool }) }) + "\n";
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  writeFileSync(file, row("ab100001", null, "Working on it."));
  await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-msg.them")).toContainText("Working on it.");
  const live = panel.locator('.ch-live[aria-live="polite"]');
  await expect(live).toHaveCount(1);
  // a call starts: a card slides in, the live region names it
  appendFileSync(file, row("ab100002", { phase: "call", id: "k1", name: "run.netlist", args: { format: "spice" }, started: Date.now() }, "→ run.netlist"));
  const card = panel.locator('.ch-tool[data-call="k1"]');
  await expect(card).toContainText("Export SPICE netlist");
  await expect(card.locator(".ch-tool-raw")).toHaveText("run.netlist");
  await expect(card.locator(".ch-tool-state")).toContainText("running");
  await expect(card.locator(".ch-spin")).toHaveCount(1);
  await expect(live).toHaveText("Tool call: Export SPICE netlist");
  // it finishes: announced once
  appendFileSync(file, row("ab100003", { phase: "result", id: "k1", name: "run.netlist", result: { ok: true, saved: "out/n.cir" }, duration_ms: 1500 }, ""));
  await expect(card.locator(".ch-tool-state")).toContainText("ok");
  await expect(card.locator(".ch-tool-dur")).toHaveText("1.5 s");
  await expect(live).toHaveText("Export SPICE netlist finished");
  appendFileSync(file, row("ab100004", { phase: "call", id: "k2", name: "pcb.route", args: { net: "GND" }, started: Date.now() }, "→ pcb.route"));
  appendFileSync(file, row("ab100005", { phase: "result", id: "k2", name: "pcb.route", result: { error: "no room\nsecond" }, status: "error", duration_ms: 200 }, ""));
  const bad = panel.locator('.ch-tool[data-call="k2"]');
  await expect(bad.locator(".ch-tool-state")).toContainText("error");
  await expect(bad.locator(".ch-tool-error")).toHaveText("no room");
  // grouped into one block; folded once the turn is over, opened again by a click
  const head = panel.locator(".ch-steps-head");
  await expect(head).toHaveText("2 steps · 1.7 s");
  await expect(head).toHaveAttribute("aria-expanded", "false");
  await expect(panel.locator(".ch-tool")).toHaveCount(2);
  await expect(card).toBeHidden();
  await head.click();
  await expect(head).toHaveAttribute("aria-expanded", "true");
  await expect(card).toBeVisible();
  // expand a card and copy its text
  const toggle = card.locator(".ch-tool-head");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(card.locator(".ch-tool-text")).toContainText('"format": "spice"');
  await card.locator("[data-tool-copy]").click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('"saved": "out/n.cir"');
  // a further update keeps the open state and replays no motion on old cards
  appendFileSync(file, row("ab100006", null, "All done."));
  await expect(panel.locator(".ch-msg.them").last()).toContainText("All done.");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(panel.locator(".ch-enter, .ch-settle")).toHaveCount(0);
});

test("a legacy text thread renders the same cards", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const thread = "c0ffee03";
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  const rows = [
    { id: "ab200001", text: '→ files.read {"path":"a.md"}' },
    { id: "ab200002", text: '  {"ok":true}' },
    { id: "ab200003", text: "answer" },
  ].map((r) => JSON.stringify({ ts: "2026-11-19 10:00:00", role: "agent", ...r }));
  writeFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), rows.join("\n") + "\n");
  await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-steps-head")).toHaveText("1 step · 0.0 s");
  await panel.locator(".ch-steps-head").click();
  await expect(panel.locator(".ch-tool .ch-tool-state")).toContainText("ok");
  await expect(panel.locator(".ch-tool [data-file]")).toHaveText("a.md");
  // history is not announced and does not animate
  await expect(panel.locator(".ch-live")).toHaveText("");
  await expect(panel.locator(".ch-enter")).toHaveCount(0);
});

test("a parts.generate call is a card with the datasheet link, previews and Open in Part generator", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const thread = "c0ffee05";
  const file = join(root, ".netloom", "chats", `${thread}.jsonl`);
  const draft = {
    part: "NE555", package: "SOIC-8", datasheet: "datasheet:NE555",
    pins: [[1, "GND", "power_in"], [2, "TRIG", "input"], [3, "OUT", "output"], [8, "VCC", "power_in"]].map(([number, name, type]) => ({ number, name, type, page: 3 })),
  };
  const row = (id: string, tool: object, text: string) => JSON.stringify({ ts: "2026-11-19 10:00:00", role: "agent", id, text, tool }) + "\n";
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  writeFileSync(file, row("ab400001", { phase: "call", id: "pg1", name: "parts.generate", args: { part: "NE555", source: "datasheet:NE555" }, started: Date.now() }, "→ parts.generate"));
  appendFileSync(file, row("ab400002", { phase: "result", id: "pg1", name: "parts.generate", result: { ok: true, part: "NE555", draft, draft_ref: "0123456789ab", pages: [3], saved: true, lib_id: "parts:NE555" }, duration_ms: 900 }, ""));
  await page.route("**/api/v1/parts/gen/preview", (route) => route.fulfill({ json: { ok: true, errors: [], warnings: [], symbol: null, footprint: null, package: "SOIC-8", dims_source: "" } }));
  await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await panel.locator(".ch-steps-head").click();
  const card = panel.locator('.ch-tool[data-call="pg1"]');
  await expect(card.locator(".ch-pg-name")).toHaveText("NE555");
  await expect(card.locator("[data-pg-lib]")).toHaveText("parts:NE555");
  await expect(card.locator("a[data-datasheet]")).toHaveAttribute("data-page", "3");
  await card.locator("[data-pg-open]").click();
  const pane = page.locator("[data-pane=gen]");
  await expect(pane).toBeVisible();
  await expect(pane.locator(".pg-banner")).toHaveText("Drafted by the agent from datasheet:NE555, page 3");
  await expect(pane.locator(".pg-pins tbody tr")).toHaveCount(4);
  await expect(pane.locator(".pg-pins tbody tr").first().locator(".pg-page")).toHaveText("3");
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("a new card and the spinner run no animation", async ({ page }) => {
    await open(page, "sch");
    const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
    const thread = "c0ffee04";
    const file = join(root, ".netloom", "chats", `${thread}.jsonl`);
    mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
    writeFileSync(file, JSON.stringify({ ts: "", role: "agent", id: "ab300001", text: "hi" }) + "\n");
    await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
    await page.reload();
    await expect(page.locator("#live")).toContainText("live");
    await page.locator("#chat-btn").click();
    appendFileSync(file, JSON.stringify({ ts: "", role: "agent", id: "ab300002", text: "→ x", tool: { phase: "call", id: "r1", name: "x", started: Date.now() } }) + "\n");
    const card = page.locator('#chat .ch-tool[data-call="r1"]');
    await expect(card).toHaveClass(/ch-enter/);
    const running = await card.evaluate((el) =>
      [el, ...el.querySelectorAll("*")].flatMap((e) => e.getAnimations()).filter((a) => a.playState === "running").length);
    expect(running).toBe(0);
  });
});

test("netloom-plot blocks in a reply are interactive plots of a stored result", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  // a stored result (what the simulation tools leave in .netloom/sim-results) and one that failed
  const store = join(root, ".netloom", "sim-results");
  mkdirSync(store, { recursive: true });
  const good = "sr-0123456789ab";
  const bad = "sr-ba0000000bad";
  const n = 200;
  const xs = Array.from({ length: n }, (_, i) => (i * 1e-3) / (n - 1));
  writeFileSync(join(store, `${good}.json`), JSON.stringify({
    id: good, state: "done", created: 1,
    result: {
      x: { name: "time", unit: "s", values: xs },
      traces: [
        { name: "v(out)", unit: "V", values: xs.map((x) => 2.5 + 2.5 * Math.sin(2 * Math.PI * 4000 * x)) },
        { name: "v(in)", unit: "V", values: xs.map((x) => (Math.sin(2 * Math.PI * 4000 * x) > 0 ? 5 : 0)) },
      ],
    },
  }));
  writeFileSync(join(store, `${bad}.json`), JSON.stringify({ id: bad, state: "failed", created: 1, error: "ngspice: singular matrix" }));
  const fence = (o: object) => "```netloom-plot\n" + JSON.stringify(o) + "\n```";
  const thread = "ab1269c0";
  const row = (id: string, text: string) => JSON.stringify({ ts: "2026-12-06 10:00:00", role: "agent", id, text });
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  writeFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), [
    row("ab126901", "Here is the filter:\n" + fence({ result_id: good, traces: ["v(out)", "v(in)"] }) + "\nLooks fine."),
    row("ab126902", "That one broke:\n" + fence({ result_id: bad, traces: ["v(out)"] })),
    row("ab126903", "And a missing one:\n" + fence({ result_id: "sr-000000000000" })),
    row("ab126904", "Plain text after the errors"),
  ].join("\n") + "\n");
  await page.evaluate((id) => localStorage.setItem("netloom.chat.channel", id), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  expect(await threadId(page)).toBe(thread);

  const msg = panel.locator(".ch-msg.them", { hasText: "Here is the filter" });
  const plot = msg.locator(".chat-plot");
  const canvas = plot.locator("canvas");
  await expect(canvas).toHaveCount(1);
  await expect(msg).not.toContainText("netloom-plot");
  await expect(msg).toContainText("Looks fine.");
  await expect(plot.locator(".chat-plot-key")).toHaveText(["v(out)", "v(in)"]);
  // as wide as the message body
  const bodyW = (await msg.locator(".ch-body").boundingBox())!.width;
  const canvasW = (await canvas.boundingBox())!.width;
  expect(canvasW).toBeGreaterThan(bodyW - 4);
  expect(canvasW).toBeLessThanOrEqual(bodyW + 1);

  // drag-zoom narrows the x range, double-click restores it
  const range = async () => (await canvas.getAttribute("data-x-range"))!.split(",").map(Number);
  const full = await range();
  expect(full[1]).toBeCloseTo(1e-3, 9);
  await canvas.scrollIntoViewIfNeeded();
  const box = (await canvas.boundingBox())!;
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width * 0.3, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, y, { steps: 5 });
  await page.mouse.move(box.x + box.width * 0.7, y, { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => { const r = await range(); return r[1] - r[0]; }).toBeLessThan((full[1] - full[0]) * 0.9);
  await canvas.dblclick();
  await expect.poll(range).toEqual(full);
  // the readout follows the pointer
  await page.mouse.move(box.x + box.width * 0.5, y);
  await expect(plot.locator(".chat-plot-readout")).toContainText("v(out)");

  // CSV of the whole result
  const [download] = await Promise.all([page.waitForEvent("download"), plot.getByRole("button", { name: "Download CSV" }).click()]);
  expect(download.suggestedFilename()).toContain(good);
  const header = readFileSync((await download.path())!, "utf-8").split("\n")[0];
  expect(header).toContain("time");
  expect(header).toContain("v(out)");
  expect(header).toContain("v(in)");

  // a failed and a missing result show their reason; the rest of the transcript still renders
  await expect(panel.locator(".ch-msg.them", { hasText: "That one broke" }).locator(".chat-plot-error")).toContainText("singular matrix");
  await expect(panel.locator(".ch-msg.them", { hasText: "And a missing one" }).locator(".chat-plot-error")).toContainText("not found");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("Plain text after the errors");
  await expect(panel.locator(".ch-text")).toBeEnabled();

  // another row re-renders the transcript: the plot stays and is not fetched again
  const fetches: string[] = [];
  page.on("request", (r) => { if (r.url().includes(`/sim/results/${good}`)) fetches.push(r.url()); });
  appendFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), row("ab126905", "one more row") + "\n");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("one more row");
  await expect(canvas).toHaveCount(1);
  expect(fetches).toEqual([]);

  // the plot is drawn again in the other theme
  const dark = await canvas.evaluate((c: HTMLCanvasElement) => c.toDataURL());
  await page.locator("#theme").click(); // auto (dark by the OS) -> light
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => canvas.evaluate((c: HTMLCanvasElement) => c.toDataURL())).not.toBe(dark);

  // after a reload and after reopening the thread from the list
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  await expect(panel.locator(".ch-msg.them", { hasText: "Here is the filter" }).locator("canvas")).toHaveCount(1);
  await pickThread(panel, "main");
  await expect(panel.locator(".ch-msg.them", { hasText: "Here is the filter" })).toHaveCount(0);
  await pickThread(panel, thread);
  await expect(panel.locator(".ch-msg.them", { hasText: "Here is the filter" }).locator("canvas")).toHaveCount(1);
});

test("Open in Simulation shows the stored result with all its points in the Simulation workspace", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const store = join(root, ".netloom", "sim-results");
  mkdirSync(store, { recursive: true });
  const id = "sr-0123456789ab";
  const n = 3000; // the downsampled copy has at most ~1000 points
  const xs = Array.from({ length: n }, (_, i) => (i * 1e-3) / (n - 1));
  writeFileSync(join(store, `${id}.json`), JSON.stringify({
    id, state: "done", created: 1,
    result: {
      x: { name: "time", unit: "s", values: xs },
      traces: [
        { name: "v(out)", unit: "V", values: xs.map((x) => 2.5 + 2.5 * Math.sin(2 * Math.PI * 4000 * x)) },
        { name: "v(in)", unit: "V", values: xs.map((x) => (Math.sin(2 * Math.PI * 4000 * x) > 0 ? 5 : 0)) },
      ],
    },
  }));
  const thread = "ab1269c1";
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  const fence = "```netloom-plot\n" + JSON.stringify({ result_id: id, traces: ["v(out)"] }) + "\n```";
  writeFileSync(join(root, ".netloom", "chats", `${thread}.jsonl`), JSON.stringify({ ts: "2026-12-06 10:00:00", role: "agent", id: "ab126911", text: `Here is the filter:\n${fence}` }) + "\n");
  await page.evaluate((t) => localStorage.setItem("netloom.chat.channel", t), thread);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#chat-btn").click();
  const plot = page.locator("#chat .ch-msg.them", { hasText: "Here is the filter" }).locator(".chat-plot");
  await expect(plot.locator("canvas")).toHaveCount(1);
  const fetched: string[] = [];
  page.on("request", (r) => { if (r.url().includes(`/sim/results/${id}`)) fetched.push(new URL(r.url()).pathname); });
  await plot.getByRole("button", { name: "Open in Simulation" }).click();
  await expect(page.locator('[data-ws="sim"]')).toBeVisible();
  // every trace of the result, not only the one the chat plot drew, with all points
  await expect(page.locator('[data-ws="sim"] .traces .tr-name')).toHaveText(["v(out)", "v(in)"]);
  await expect(page.locator("#st-hint")).toContainText(`${n} points`);
  expect(fetched).toContain(`/api/v1/sim/results/${id}`);
});

test("the agent's modes are Edit, Ask and Plan; a Plan message is sent as a plan request", async ({ page }) => {
  // an agent backend with a key, as the chat state reports it
  await page.route("**/api/v1/chat?channel=*", async (route) => {
    try {
      const res = await route.fetch();
      const body = await res.json();
      body.modes = { ...body.modes, agent: true, agent_model: "test-model", backend: "agent" };
      await route.fulfill({ response: res, json: body });
    } catch {
      // a request still on its way when the test ends
    }
  });
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/v1/chat/send", async (route) => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true, id: "abcd1234", channel: "main", mode: "plan" } });
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-mode button")).toHaveText(["Edit", "Ask", "Plan", "Board run"]);
  await expect(panel.locator('.ch-mode [data-mode="agent"]')).toHaveClass(/sel/);
  await panel.locator('.ch-mode [data-mode="plan"]').click();
  await expect(panel.locator('.ch-mode [data-mode="plan"]')).toHaveClass(/sel/);
  await expect(panel.locator(".ch-auto")).toBeHidden(); // nothing to apply in Plan
  await expect(panel.locator(".ch-send .ch-mode")).toBeVisible(); // the modes sit at the message box
  await panel.locator(".ch-text").fill("route the board");
  await panel.locator(".ch-text").press("Enter");
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toMatchObject({ mode: "plan", apply_mode: "review", text: "route the board" });
});

test("Board run: start from the chat, approve a stage, abort, and a refusal; no LLM", async ({ page }) => {
  const stages = ["Plan", "Parts", "Schematic", "ERC", "Board", "DRC", "Outputs"].map((title) => ({ id: title.toLowerCase(), title, status: "pending", attempts: 0, detail: "" }));
  let run: Record<string, unknown> | null = null;
  let gate: Record<string, unknown> | null = null;
  await page.route("**/api/v1/chat?channel=*", async (route) => {
    try {
      const res = await route.fetch();
      const body = await res.json();
      body.modes = { ...body.modes, agent: true, agent_model: "test-model", backend: "agent" };
      body.run = run;
      body.gate = gate;
      await route.fulfill({ response: res, json: body });
    } catch {
      // a request still on its way when the test ends
    }
  });
  const sent: Record<string, unknown>[] = [];
  const answered: Record<string, unknown>[] = [];
  const runActs: Record<string, unknown>[] = [];
  let refuse: { status: number; error: string } | null = null;
  await page.route("**/api/v1/chat/send", async (route) => {
    sent.push(route.request().postDataJSON());
    if (refuse) return route.fulfill({ status: refuse.status, json: { error: refuse.error } });
    run = { id: "r1", prompt: "a blinky", status: "waiting", channel: "main", stage: 0, stalled: false, stages: stages.map((s, i) => (i === 0 ? { ...s, status: "passed" } : s)) };
    gate = { id: "g1", kind: "board_run", question: "Approve the plan?", choices: ["approve", "revise", "abort"], stage: "Board run: Plan", answered: false };
    await route.fulfill({ json: { ok: true, id: "abcd1234", channel: "main", mode: "run" } });
  });
  await page.route("**/api/v1/chat/answer", async (route) => {
    answered.push(route.request().postDataJSON());
    run = { ...run, stage: 1, stages: stages.map((s, i) => (i === 0 ? { ...s, status: "approved" } : i === 1 ? { ...s, status: "passed" } : s)) };
    gate = { id: "g2", kind: "board_run", question: "Approve the parts?", choices: ["approve", "revise", "abort"], stage: "Board run: Parts", answered: false };
    await route.fulfill({ json: { ok: true } });
  });
  await page.route("**/api/v1/chat/run", async (route) => {
    runActs.push(route.request().postDataJSON());
    run = { ...run, status: "aborted" };
    gate = null;
    await route.fulfill({ json: { ok: true } });
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const runBtn = panel.locator('.ch-mode [data-mode="run"]');
  await expect(panel.locator(".ch-mode button")).toHaveText(["Edit", "Ask", "Plan", "Board run"]);
  const box = panel.locator(".ch-text");
  // a refused send: the server's words, no strip, the prompt is back, Board run stays picked
  refuse = { status: 503, error: "the in-app agent is not set up" };
  await runBtn.click();
  await expect(runBtn).toHaveClass(/sel/);
  await expect(panel.locator(".ch-auto")).toBeHidden();
  await expect(box).toHaveAttribute("data-placeholder", "Describe the board to build");
  await box.fill("a blinky board");
  await box.press("Enter");
  await expect(panel.locator(".ch-refusal")).toContainText("Not sent: the in-app agent is not set up");
  await expect(panel.locator(".ch-run")).toBeHidden();
  await expect(runBtn).toHaveClass(/sel/);
  await expect(box).toContainText("a blinky board");
  // a mode button must not submit the form: switching modes after a refusal sends nothing
  await panel.locator('.ch-mode [data-mode="ask"]').click();
  await runBtn.click();
  await page.waitForTimeout(300);
  expect(sent.length).toBe(1);
  refuse = { status: 409, error: "a board run is already open" };
  await box.press("Enter");
  await expect(panel.locator(".ch-refusal")).toContainText("Not sent: a board run is already open");
  await expect(panel.locator(".ch-run")).toBeHidden();
  // accepted: the strip and the gate show up at once, and the picker is back on Edit
  refuse = null;
  await box.press("Enter");
  await expect.poll(() => sent.length).toBe(3);
  expect(sent[2]).toMatchObject({ mode: "run", apply_mode: "review", text: "a blinky board" });
  await expect(panel.locator(".ch-run").first()).toBeVisible();
  await expect(panel.locator(".ch-run li.now")).toContainText("Plan");
  await expect(panel.locator(".ch-gate")).toContainText("Board run: Plan");
  await expect(panel.locator('.ch-mode [data-mode="agent"]')).toHaveClass(/sel/);
  await expect(panel.locator(".ch-auto")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("netloom.chat.mode"))).not.toBe("run");
  // a run is open: the button is disabled and says why; a click does nothing
  await expect(runBtn).toHaveAttribute("aria-disabled", "true");
  await expect(runBtn).toHaveAttribute("title", /already open/);
  await runBtn.click({ force: true });
  await expect(runBtn).not.toHaveClass(/sel/);
  // approve the stage
  await panel.locator(".ch-gate [data-confirm]").click();
  await expect.poll(() => answered.length).toBe(1);
  expect(answered[0]).toMatchObject({ id: "g1", choice: "approve" });
  await expect(panel.locator(".ch-gate")).toContainText("Board run: Parts");
  await expect(panel.locator(".ch-run li.now")).toContainText("Parts");
  // abort the run
  await panel.locator('.ch-run [data-run-act="abort"]').click();
  await expect.poll(() => runActs.length).toBe(1);
  expect(runActs[0]).toMatchObject({ action: "abort" });
  await expect(panel.locator(".ch-run").first()).toContainText("Board run aborted at Parts.");
  await expect(panel.locator('.ch-run [data-run-act="abort"]')).toHaveCount(0);
  await expect(panel.locator(".ch-gate")).toBeHidden();
  await expect(runBtn).toHaveAttribute("aria-disabled", "false");
  await runBtn.click();
  await expect(runBtn).toHaveClass(/sel/);
  // Board run is never remembered: after a reload the picker shows the last mode the user
  // picked for good (Ask, clicked above), not Board run
  await page.reload();
  await page.locator("#chat-btn").click();
  await expect(page.locator('#chat .ch-mode [data-mode="run"]')).not.toHaveClass(/sel/);
  await expect(page.locator('#chat .ch-mode [data-mode="ask"]')).toHaveClass(/sel/);
});

test("/compact puts a summary of the chat into a new chat and is never sent as a message", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const box = panel.locator(".ch-text");
  // the old button is gone
  await expect(panel.locator(".ch-long-btn")).toHaveCount(0);
  let answer: { status: number; body: unknown } = { status: 503, body: { error: "the in-app agent is not available" } };
  const asked: string[] = [];
  await page.route("**/api/v1/chat/summarize", async (route) => {
    asked.push(route.request().postDataJSON().channel);
    await route.fulfill({ status: answer.status, contentType: "application/json", body: JSON.stringify(answer.body) });
  });
  const before = (await threadId(page)) || "main"; // nothing remembered yet: the main chat
  const sent = await panel.locator(".ch-msg.me").count();
  // a failure stays in this chat and says why
  await box.click();
  await page.keyboard.type("/comp");
  await expect(panel.locator(".ch-pop .ch-skill").first()).toContainText("/compact");
  await page.keyboard.press("Enter");
  await expect(panel.locator(".ch-long .err")).toContainText("Not compacted: the in-app agent is not available");
  expect((await threadId(page)) || "main").toBe(before);
  // typed out and sent with the list closed: still the command
  answer = { status: 200, body: { ok: true, summary: "SUMMARY OF THE OLD CHAT" } };
  await box.click();
  await page.keyboard.type("/compact");
  await page.keyboard.press("Escape");
  await expect(panel.locator(".ch-pop")).toBeHidden();
  await page.keyboard.press("Enter");
  await expect(box).toContainText("SUMMARY OF THE OLD CHAT");
  expect(await threadId(page)).not.toBe(before);
  expect(asked).toEqual([before, before]);
  await expect(panel.locator(".ch-long")).toBeHidden();
  // nothing went to the agent in the old chat
  await pickThread(panel, before);
  await expect(panel.locator(".ch-msg.me")).toHaveCount(sent);
});
