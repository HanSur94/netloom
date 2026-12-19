import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/api/client", async (orig) => ({
  ...(await orig<typeof import("../src/api/client")>()),
  chatAttach: vi.fn(),
  chatSend: vi.fn(),
}));
import { chatSkills } from "../src/api/client";
import { viewBox, VIEW_PX_PER_MM } from "../src/app/context";
import { COMPACT, isCompact, matchCommands } from "../src/app/skills";
import { compactLine, rowBody, ASK_PLACEHOLDER, QUEUE_CHIP_MAX, batchToast, composerMode, isSteerKey, queueChips, queuedFree, costText, emptyThread, gateCard, gateInitial, gateTiles, ghostBatchBar, ghostCard, planCard, planSummary, planSteps, recentThreads, renderText, sendBody, skillChipHtml, cleanMode, suggestions, toolCard, usageFooter, usageTotal, whenText, longThread, longThreadHint, summaryChat, loadPanel } from "../src/app/chat";

describe("ghost card", () => {
  const base = { id: "g1", ts: "", kind: "symbol", file: "a.kicad_sch", op: "move", class: "small" as const, reason: "small edit", ghost: {} };

  it("marks an out-of-scope ghost with its escaped reason and keeps both buttons", () => {
    const html = ghostCard({ ...base, out_of_scope: true, scope_reason: "moves <C5>, not named" });
    expect(html).toContain("out of scope");
    expect(html).toMatch(/class="ch-ghost\s+oos"/);
    expect(html).toContain("moves &lt;C5&gt;, not named");
    expect(html).toContain('data-ghost="g1" data-action="apply"');
    expect(html).toContain('data-ghost="g1" data-action="dismiss"');
  });

  it("renders a staged write with an empty ghost as an Apply/Dismiss card", () => {
    const html = ghostCard({ ...base, kind: "project", op: "new-files", ghost: { added: [], changed: [], removed: [] } });
    expect(html).toContain("new-files");
    expect(html).toContain("+0 ~0 −0");
    expect(html).toContain('data-action="apply"');
    expect(html).toContain('data-action="dismiss"');
  });

  it("renders an unflagged ghost without the marker", () => {
    const html = ghostCard(base);
    expect(html).not.toContain("out of scope");
    expect(html).not.toContain("oos");
  });
});

describe("ghost batch bar", () => {
  const g = (id: string, cls: "small" | "destructive" = "small", status?: "stale") =>
    ({ id, ts: "", kind: "symbol", file: "a.kicad_sch", op: "move", class: cls, reason: "r", ghost: {}, status });

  it("renders nothing for zero or one staged edit", () => {
    expect(ghostBatchBar([])).toBe("");
    expect(ghostBatchBar([g("a")])).toBe("");
  });

  it("offers Apply all and Dismiss all with the count for two or more", () => {
    const html = ghostBatchBar([g("a"), g("b"), g("c")]);
    expect(html).toContain('data-batch="apply-all"');
    expect(html).toContain("Apply all (3)");
    expect(html).toContain('data-batch="dismiss-all"');
    expect(html).toContain("Dismiss all (3)");
  });

  it("asks about destructive edits by count, with a decline that keeps them staged", () => {
    const html = ghostBatchBar([g("a"), g("b", "destructive"), g("c", "destructive")], "apply-all");
    expect(html).toContain("2 destructive edits");
    expect(html).toContain('data-batch="apply-yes"');
    expect(html).toContain('data-batch="apply-small"');
  });

  it("asks once before dismissing everything", () => {
    const html = ghostBatchBar([g("a"), g("b")], "dismiss-all");
    expect(html).toContain('data-batch="dismiss-yes"');
    expect(html).toContain('data-batch="cancel"');
  });

  it("shows why an edit failed on its card", () => {
    expect(ghostCard({ ...g("a"), error_reason: "part is locked" })).toContain("part is locked");
  });
});

describe("chat text", () => {
  it("escapes HTML and keeps line breaks", () => {
    expect(renderText("<b>hi</b>\nthere")).toBe("&lt;b&gt;hi&lt;/b&gt;<br>there");
  });

  it("renders fenced blocks and inline code without stray breaks", () => {
    const html = renderText("gives:\n```\nI = 1.3 mA\n```\nuse `270R`.");
    expect(html).toBe('gives:<pre class="mono">I = 1.3 mA</pre>use <code class="mono">270R</code>.');
  });

  it("links URLs but never builds markup from them", () => {
    expect(renderText("see https://example.com/x?a=1.")).toBe(
      'see <a class="link" href="https://example.com/x?a=1" target="_blank" rel="noreferrer">https://example.com/x?a=1</a>.',
    );
    expect(renderText('https://e.com/"onmouseover="x')).not.toContain('"onmouseover');
  });

  it("renders bold, but not inside code and never as raw HTML", () => {
    expect(renderText("**Done:** `a**b**c` <i>x</i>")).toBe(
      '<b>Done:</b> <code class="mono">a**b**c</code> &lt;i&gt;x&lt;/i&gt;',
    );
    expect(renderText("2 ** 3 and 4 * 5")).toBe("2 ** 3 and 4 * 5");
  });

  it("renders a markdown table, with a pipe inside code kept in its cell", () => {
    const html = renderText("Parts:\n\n| Ref | Value |\n|---|---|\n| R1 | `1k|5%` |\n| C1 | **100n** |\n\nDone.");
    expect(html).toBe(
      'Parts:<div class="md-scroll"><table class="md-table"><thead><tr><th>Ref</th><th>Value</th></tr></thead>' +
        '<tbody><tr><td>R1</td><td><code class="mono">1k|5%</code></td></tr><tr><td>C1</td><td><b>100n</b></td></tr></tbody></table></div>Done.',
    );
  });

  it("leaves a lone pipe line alone (no rule line, no table)", () => {
    expect(renderText("| not a table |")).toBe("| not a table |");
  });

  it("renders lists with one nesting level and wrapped item text", () => {
    expect(renderText("Two edits:\n- **Via:** staged\n  - at (1, 2)\n- Label\n  on the wire\nApply them.")).toBe(
      'Two edits:<ul class="md-list"><li><b>Via:</b> staged</li><li class="md-sub">at (1, 2)</li><li>Label<br>on the wire</li></ul>Apply them.',
    );
    expect(renderText("1. first\n2. second")).toBe('<ol class="md-list"><li>first</li><li>second</li></ol>');
  });

  it("renders headings and keeps paragraph gaps between plain lines", () => {
    expect(renderText("## Result\nfine\n\nnext")).toBe('<div class="md-h">Result</div>fine<br><br>next');
    expect(renderText("-5 V rail, #3 of 4")).toBe("-5 V rail, #3 of 4");
  });

  it("escapes markup inside table cells and list items", () => {
    const html = renderText("| a |\n|---|\n| <img src=x onerror=1> |\n- <script>x</script>");
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<script");
  });
});

import { Dictation, speechCtor, textSpot } from "../src/app/chat";

class FakeRecognition {
  static last: FakeRecognition;
  static startError: Error | null = null;
  lang = "";
  interimResults = false;
  continuous = false;
  started = 0;
  stopped = 0;
  onresult: ((e: unknown) => void) | null = null;
  onend: (() => void) | null = null;
  onerror: ((e: { error: string }) => void) | null = null;
  constructor() {
    FakeRecognition.last = this;
  }
  start() {
    if (FakeRecognition.startError) throw FakeRecognition.startError;
    this.started++;
  }
  stop() {
    this.stopped++;
  }
  /** One recognition event: results = [text, isFinal] pairs, all new. */
  say(...results: [string, boolean][]) {
    const list = results.map(([t, f]) => Object.assign([{ transcript: t }], { isFinal: f }));
    this.onresult!({ resultIndex: 0, results: list });
  }
}

function setup(value = "", sel: [number, number] | null = null, focused = true) {
  const box = {
    value,
    selectionStart: sel ? sel[0] : value.length,
    selectionEnd: sel ? sel[1] : value.length,
    setSelectionRange(a: number, b: number) {
      this.selectionStart = a;
      this.selectionEnd = b;
    },
  };
  const classes = new Set<string>();
  const attrs: Record<string, string> = {};
  const button = {
    classList: { toggle: (c: string, on: boolean) => void (on ? classes.add(c) : classes.delete(c)) },
    setAttribute: (n: string, v: string) => void (attrs[n] = v),
  };
  const toast = vi.fn();
  const d = new Dictation(FakeRecognition as never, box, () => focused, button, toast, "de-DE");
  return { box, d, toast, classes, attrs, rec: () => FakeRecognition.last };
}

describe("dictation: support detection", () => {
  it("finds the standard, the prefixed or no constructor", () => {
    class A {}
    class B {}
    expect(speechCtor({ SpeechRecognition: A })).toBe(A);
    expect(speechCtor({ webkitSpeechRecognition: B })).toBe(B);
    expect(speechCtor({})).toBeNull();
  });
});

describe("dictation: toggle and active state", () => {
  it("starts with the browser language, marks active, stops on the second click", () => {
    const { d, rec, classes, attrs } = setup();
    d.toggle();
    expect(rec().started).toBe(1);
    expect(rec().lang).toBe("de-DE");
    expect(classes.has("listening")).toBe(true);
    expect(attrs["aria-pressed"]).toBe("true");
    d.toggle();
    expect(rec().stopped).toBe(1);
    expect(classes.has("listening")).toBe(false);
    expect(attrs["aria-pressed"]).toBe("false");
  });

  it("drops the active state when recognition ends by itself", () => {
    const { d, rec, classes, attrs } = setup();
    d.toggle();
    rec().onend!();
    expect(classes.has("listening")).toBe(false);
    expect(attrs["aria-pressed"]).toBe("false");
    d.toggle(); // can start again
    expect(rec().started).toBe(1);
  });

  it("stop() (panel closed) stops a running session and is harmless otherwise", () => {
    const { d, rec } = setup();
    d.stop();
    d.toggle();
    d.stop();
    expect(rec().stopped).toBe(1);
  });
});

describe("dictation: inserting text", () => {
  it("inserts at the cursor and keeps the text around it", () => {
    const { d, box, rec } = setup("hello world", [5, 5]);
    d.toggle();
    rec().say(["big", true]);
    expect(box.value).toBe("hello big world");
  });

  it("replaces a selection", () => {
    const { d, box, rec } = setup("hello brave world", [6, 11]);
    d.toggle();
    rec().say(["new", true]);
    expect(box.value).toBe("hello new world");
  });

  it("appends at the end when the textarea has no focus", () => {
    const { d, box, rec } = setup("hello world", [0, 0], false);
    d.toggle();
    rec().say(["again", true]);
    expect(box.value).toBe("hello world again");
  });

  it("adds no space in an empty box or after whitespace", () => {
    const a = setup("");
    a.d.toggle();
    a.rec().say(["first", true]);
    expect(a.box.value).toBe("first");
    const b = setup("line\n", [5, 5]);
    b.d.toggle();
    b.rec().say(["next", true]);
    expect(b.box.value).toBe("line\nnext");
  });

  it("continues after the previous final result without duplicating", () => {
    const { d, box, rec } = setup("a b", [1, 1]);
    d.toggle();
    rec().say(["one", true]);
    rec().say(["two", true]);
    expect(box.value).toBe("a one two b");
  });

  it("shows interim text, replaced by the final one", () => {
    const { d, box, rec } = setup("x ", [2, 2]);
    d.toggle();
    rec().say(["hel", false]);
    expect(box.value).toBe("x hel");
    rec().say(["hello", false]);
    expect(box.value).toBe("x hello");
    rec().say(["hello there", true]);
    expect(box.value).toBe("x hello there");
  });

  it("leaves no interim text behind when recognition ends", () => {
    const { d, box, rec } = setup("keep", [4, 4]);
    d.toggle();
    rec().say(["one", true], ["tw", false]);
    expect(box.value).toBe("keep one tw");
    rec().onend!();
    expect(box.value).toBe("keep one");
  });
});

describe("dictation: stopping and sending keep what was said", () => {
  it("keeps the words when the mic is clicked before the final result", () => {
    const { d, box, rec, classes } = setup("");
    d.toggle();
    rec().say(["route the net", false]);
    d.toggle(); // stop click
    expect(classes.has("listening")).toBe(false);
    expect(d.listening).toBe(false);
    expect(box.value).toBe("route the net"); // not deleted by the stop
    rec().say(["route the net", true]); // the late final result of this session
    rec().onend!();
    expect(box.value).toBe("route the net");
  });

  it("keeps interim words when the session ends without a final result after a stop", () => {
    const { d, box, rec } = setup("fix", [3, 3]);
    d.toggle();
    rec().say(["the short", false]);
    d.stop(); // panel closed / Esc
    rec().onend!();
    expect(box.value).toBe("fix the short");
  });

  it("a late final result replaces the interim text instead of doubling it", () => {
    const { d, box, rec } = setup("a ", [2, 2]);
    d.toggle();
    rec().say(["route", false]);
    d.toggle();
    rec().say(["route the net", true]);
    rec().onend!();
    expect(box.value).toBe("a route the net");
  });

  it("a new session after a stop starts behind the kept text and ignores the old session", () => {
    const { d, box, rec } = setup("");
    d.toggle();
    const first = rec();
    first.say(["one", false]);
    d.toggle(); // stop, the session has not ended yet
    d.toggle(); // start again
    expect(rec()).not.toBe(first);
    expect(d.listening).toBe(true);
    first.say(["one late", true]); // ignored
    rec().say(["two", true]);
    expect(box.value).toBe("one two");
  });

  it("reset() (send) keeps the shown text, stops the session and lets nothing come back", () => {
    const { d, box, rec, classes } = setup("please ", [7, 7]);
    d.toggle();
    rec().say(["route the net", false]);
    expect(box.value).toBe("please route the net");
    d.reset(); // send() reads the composer after this ...
    expect(box.value).toBe("please route the net");
    expect(rec().stopped).toBe(1);
    expect(classes.has("listening")).toBe(false);
    expect(d.listening).toBe(false);
    box.value = ""; // ... and clears it
    rec().say(["route the net", true]); // the final result arrives after the send
    rec().onend!();
    expect(box.value).toBe("");
    d.reset(); // harmless without a session
  });
});

describe("dictation: @mention chips are atomic", () => {
  const text = (len: number) => ({ len, chip: false });
  const chip = (len: number) => ({ len, chip: true });

  it("puts an offset right after a chip behind the chip, not into it", () => {
    // "fix " + chip "@U1", caret directly after the chip
    expect(textSpot([text(4), chip(3)], 7)).toEqual({ index: 1, offset: 0, side: "after" });
    // the same with text following the chip
    expect(textSpot([text(4), chip(3), text(5)], 7)).toEqual({ index: 1, offset: 0, side: "after" });
  });

  it("never returns a position inside a chip", () => {
    for (let at = 0; at <= 12; at++) {
      const spot = textSpot([chip(3), text(4), chip(3), text(2)], at)!;
      if (spot.side === "in") expect([1, 3]).toContain(spot.index);
    }
    expect(textSpot([text(4), chip(3)], 5)).toEqual({ index: 1, offset: 0, side: "after" });
  });

  it("puts offset 0 before a chip that starts the composer", () => {
    expect(textSpot([chip(3), text(2)], 0)).toEqual({ index: 0, offset: 0, side: "before" });
  });

  it("keeps plain text positions, and the end of text before a chip stays in the text", () => {
    expect(textSpot([text(4), chip(3)], 2)).toEqual({ index: 0, offset: 2, side: "in" });
    expect(textSpot([text(4), chip(3)], 4)).toEqual({ index: 0, offset: 4, side: "in" });
    expect(textSpot([text(4)], 99)).toEqual({ index: 0, offset: 4, side: "in" });
    expect(textSpot([text(2), chip(3)], 99)).toEqual({ index: 1, offset: 0, side: "after" });
    expect(textSpot([], 0)).toBeNull();
  });
});

describe("dictation: errors", () => {
  it.each(["not-allowed", "service-not-allowed", "audio-capture", "network"])("%s: toast, stop, text intact", (code) => {
    const { d, box, rec, toast, classes } = setup("my text");
    d.toggle();
    rec().onerror!({ error: code });
    expect(toast).toHaveBeenCalledWith(expect.stringContaining("dictation"), true);
    expect(classes.has("listening")).toBe(false);
    expect(box.value).toBe("my text");
  });

  it("is quiet for aborted and no-speech and keeps the text", () => {
    const { d, box, rec, toast, classes } = setup("my text");
    d.toggle();
    rec().say(["tmp", false]);
    rec().onerror!({ error: "no-speech" });
    rec().onend!();
    d.toggle();
    rec().onerror!({ error: "aborted" });
    expect(toast).not.toHaveBeenCalled();
    expect(classes.has("listening")).toBe(false);
    expect(box.value).toBe("my text");
  });

  it("reports a start() that throws", () => {
    FakeRecognition.startError = new Error("already started");
    try {
      const { d, toast, classes } = setup("t");
      d.toggle();
      expect(toast).toHaveBeenCalledWith(expect.stringContaining("already started"), true);
      expect(classes.has("listening")).toBe(false);
    } finally {
      FakeRecognition.startError = null;
    }
  });
});

describe("chat usage", () => {
  it("shows tokens as input plus output, with the stored cost", () => {
    expect(usageFooter({ input_tokens: 1200, output_tokens: 345, cost: 0.0123, currency: "USD" })).toBe(
      '<div class="ch-usage sub">1,545 tokens, 0.0123 USD</div>',
    );
  });

  it("shows tokens only without a cost", () => {
    expect(usageFooter({ input_tokens: 10, output_tokens: 5 })).toBe('<div class="ch-usage sub">15 tokens</div>');
  });

  it("renders no footer without usable usage", () => {
    expect(usageFooter(undefined)).toBe("");
    expect(usageFooter(null)).toBe("");
    expect(usageFooter("x")).toBe("");
    expect(usageFooter({ input_tokens: "<b>", output_tokens: 1 })).toBe("");
    expect(usageFooter({ input_tokens: 1 })).toBe("");
  });

  it("ignores a malformed cost and escapes the currency", () => {
    expect(usageFooter({ input_tokens: 1, output_tokens: 1, cost: "<i>" })).toBe('<div class="ch-usage sub">2 tokens</div>');
    expect(usageFooter({ input_tokens: 1, output_tokens: 1, cost: 1, currency: "<i>" })).toContain("&lt;i&gt;");
  });

  it("prints a cost without float noise or exponent notation", () => {
    expect(costText(0.1 + 0.2)).toBe("0.3");
    expect(costText(4e-7)).toBe("0.0000004");
    expect(costText(0.0123)).toBe("0.0123");
    expect(costText(125)).toBe("125");
    expect(costText(100.5)).toBe("100.5");
    expect(costText(0)).toBe("0");
    expect(usageTotal({ tokens: 30, turns: 2, cost: 0.1 + 0.2, currency: "USD" })).toBe("30 tokens, 0.3 USD");
    expect(usageFooter({ input_tokens: 1, output_tokens: 1, cost: 4e-7 })).toBe(
      '<div class="ch-usage sub">2 tokens, 0.0000004 USD</div>',
    );
  });

  it("formats the thread total, with a cost only when served", () => {
    expect(usageTotal({ tokens: 2500, turns: 2, cost: 0.5, currency: "USD" })).toBe("2,500 tokens, 0.5 USD");
    expect(usageTotal({ tokens: 2500, turns: 2 })).toBe("2,500 tokens");
  });

  it("shows no total when none is served", () => {
    expect(usageTotal(undefined)).toBe("");
    expect(usageTotal(null)).toBe("");
    expect(usageTotal({ tokens: "x" })).toBe("");
  });
});

import { APPLY_MODES, applyMode } from "../src/app/chat";

describe("apply mode", () => {
  it("offers exactly review, small and all", () => {
    expect(APPLY_MODES.map((m) => m.value)).toEqual(["review", "small", "all"]);
    expect(APPLY_MODES.find((m) => m.value === "all")!.title).toMatch(/without asking.*undo/i);
  });
  it("falls back to review for nothing or an unknown value", () => {
    expect(applyMode("all")).toBe("all");
    expect(applyMode("small")).toBe("small");
    expect(applyMode("")).toBe("review");
    expect(applyMode("yolo")).toBe("review");
    expect(applyMode(null)).toBe("review");
  });
});

describe("chat request", () => {
  const base = { text: "hi", channel: "main", scope: ["a.net"], items: ["R1"] };

  it("sends Ask as mode ask in review mode, even when apply-all was picked", () => {
    expect(sendBody("ask", base, "all")).toEqual({ ...base, mode: "ask", apply_mode: "review" });
  });

  it("sends the picked apply mode for In-app and Hermes requests", () => {
    expect(sendBody("agent", base, "all")).toEqual({ ...base, mode: "agent", apply_mode: "all" });
    expect(sendBody("agent", base, "small")).toEqual({ ...base, mode: "agent", apply_mode: "small" });
    expect(sendBody("hermes", base, "review")).toEqual({ ...base, mode: "hermes", apply_mode: "review" });
    expect(sendBody("plan", base, "all")).toEqual({ ...base, mode: "plan", apply_mode: "review" }); // a plan turn changes nothing
    expect(sendBody("run", base, "all")).toEqual({ ...base, mode: "run", apply_mode: "review" }); // a board run starts reviewed
    expect(suggestions({ file: "a.kicad_sch", mode: "run", findings: null })).toEqual([]);
    expect(emptyThread({ file: "", mode: "run", cards: [], threads: [] })).toContain("What board should we build?");
    expect(cleanMode("hermes")).toBe("agent"); // a stored mode of an older version
    expect(cleanMode("run")).toBe("agent");
    expect(cleanMode("plan")).toBe("plan");
  });

  it("passes the picked skill through next to mentions, and sends none without a chip", () => {
    const m = [{ kind: "part" as const, name: "R1" }];
    expect(sendBody("agent", { ...base, mentions: m, skill: "review" }, "review")).toEqual({ ...base, mentions: m, skill: "review", mode: "agent", apply_mode: "review" });
    expect("skill" in sendBody("agent", base, "review")).toBe(false);
  });
});

describe("composer placeholder", () => {
  it("names the / skill picker", () => {
    expect(ASK_PLACEHOLDER).toBe("Ask the agent… (/ skill, @ part or net, ⏎ send, ⇧⏎ new line)");
  });
});

describe("chatSkills", () => {
  const reply = (body: unknown, ok = true) => vi.stubGlobal("fetch", vi.fn(async () => ({ ok, status: ok ? 200 : 500, json: async () => body })));
  const sk = { name: "review", description: "d", project: true, available: true };

  it("reads {skills: [...]} and a bare array", async () => {
    reply({ skills: [sk] });
    expect(await chatSkills()).toEqual([sk]);
    reply([sk]);
    expect(await chatSkills()).toEqual([sk]);
    vi.unstubAllGlobals();
  });

  it("turns the served source into the project flag", async () => {
    reply({ skills: [{ name: "a", description: "", source: "project", available: true }, { name: "b", description: "", source: "builtin", available: true }] });
    expect((await chatSkills()).map((s) => s.project)).toEqual([true, false]);
    vi.unstubAllGlobals();
  });

  it("gives an empty list when the fetch fails", async () => {
    reply({ ok: false, reason: "nope" }, false);
    expect(await chatSkills()).toEqual([]);
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("down"); }));
    expect(await chatSkills()).toEqual([]);
    vi.unstubAllGlobals();
  });
});

describe("design plan card", () => {
  const empty = { blocks: [], parts: [], decisions: [], next: [] };
  const plan = {
    blocks: [{ name: "power", note: "3V3 rail" }, "mcu"],
    parts: [
      { role: "regulator", candidates: ["AMS1117", "AP2112K"], chosen: "AP2112K", ruled_out: [{ mpn: "AMS1117", why: "dropout <too> high" }] },
      { role: "connector" },
    ],
    decisions: ["2 layers"],
    next: ["place <img onerror=alert(1)>"],
  };

  const stepped = { ...plan, steps: [{ text: "pick parts", status: "done" }, { text: "draw <b> schematic", status: "doing" }, { text: "route", status: "waiting" }, { text: "", status: "done" }, { text: "odd", status: "x" }] };

  it("summarises the plan in one line", () => {
    expect(planSummary(empty)).toBe("no steps");
    expect(planSummary(plan)).toBe("0 of 1 step done"); // an older plan: its next list as waiting steps
    expect(planSummary(stepped)).toBe("1 of 4 steps done, now: draw <b> schematic");
  });

  it("shows no card when the plan has no steps", () => {
    expect(planCard(empty, true)).toBe("");
    expect(planCard({ ...empty, blocks: ["power"], parts: [{ role: "regulator" }] }, true)).toBe("");
    expect(planCard(empty, true, "stored plan.json is unreadable")).toContain("unreadable");
  });

  it("shows every step as done, in progress or waiting, and nothing else", () => {
    expect(planSteps(stepped).map((s) => s.status)).toEqual(["done", "doing", "waiting", "waiting"]);
    const html = planCard(stepped, true);
    expect(html).toContain('<li class="ch-step done"><span class="ch-step-mark" aria-hidden="true"></span><span class="ch-step-text">pick parts</span><span class="sr-only"> (done)</span></li>');
    expect(html).toContain('class="ch-step doing"');
    expect(html).toContain("draw &lt;b&gt; schematic");
    expect(html).toContain("(in progress)");
    expect(html).toContain("(waiting)");
    expect(html).not.toContain("<b> schematic");
    // no editing, and no blocks, parts, decisions or notes
    for (const gone of ["Edit", "textarea", "Design details", "Blocks", "regulator", "AP2112K", "2 layers", "place &lt;img"]) expect(html).not.toContain(gone);
  });

  it("collapsed shows only the head, and a read problem is named", () => {
    const html = planCard(plan, false, "stored plan.json is unreadable");
    expect(html).not.toContain("ch-plan-body");
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("stored plan.json is unreadable");
  });

  it("offers 'Build as a board run' only with steps and no open run", () => {
    const btn = 'data-plan="run"';
    expect(planCard(stepped, true, undefined, { canRun: true })).toContain(btn);
    expect(planCard(stepped, true, undefined, { canRun: true })).toContain("Build as a board run");
    expect(planCard(stepped, true)).not.toContain(btn); // a run is open (or unknown)
    expect(planCard(stepped, true, undefined, { canRun: false })).not.toContain(btn);
    expect(planCard(empty, true, "stored plan.json is unreadable", { canRun: true })).not.toContain(btn); // no steps
  });

  it("shows the plan's age in the button's tooltip", () => {
    const now = 1_000_000;
    const title = (mtime?: number, busy = false) => /data-plan="run"[^>]*title="([^"]*)"/.exec(planCard(stepped, false, undefined, { canRun: true, mtime, busy, now: now * 1000 }))![1];
    expect(title(now - 12 * 60)).toBe("Plan from 12 minutes ago");
    expect(title(now - 3 * 3600)).toBe("Plan from 3 hours ago");
    expect(title(now - 86400)).toBe("Plan from yesterday");
    expect(title(now - 20)).toBe("Plan from just now");
    expect(title(undefined)).toBe("Start a board run from this plan");
    expect(title(now - 60, true)).toBe("Starting the board run…");
    expect(planCard(stepped, false, undefined, { canRun: true, busy: true })).toContain('aria-disabled="true"');
  });
});

import { runStrip } from "../src/app/chat";
import type { BoardRun } from "../src/api/types";

describe("board run strip", () => {
  const stage = (title: string, status: BoardRun["stages"][0]["status"], detail = "") => ({ id: title.toLowerCase(), title, status, attempts: 1, detail });
  const run = (over: Partial<BoardRun> = {}): BoardRun => ({
    id: "r1", prompt: "blinker", status: "waiting", channel: "main", stage: 1, stalled: false,
    stages: [stage("Plan", "approved", "1 block(s)"), stage("Parts", "passed", "5 part(s) chosen, all in stock"), stage("Schematic", "pending")],
    ...over,
  });
  it("is empty without a run", () => {
    expect(runStrip(null)).toBe("");
    expect(runStrip(undefined)).toBe("");
  });
  it("shows every stage and what the run waits for", () => {
    const html = runStrip(run());
    expect(html).toContain('class="approved"');
    expect(html).toContain('class="passed now"');
    expect(html).toContain("5 part(s) chosen, all in stock");
    expect(html).toContain("Parts waits for your answer (stage 2 of 3).");
    expect(html).toContain('data-run-act="abort"');
    expect(html).not.toContain('data-run-act="resume"');
  });
  it("offers Resume only for a stalled stage", () => {
    const html = runStrip(run({ status: "running", stalled: true }));
    expect(html).toContain('data-run-act="resume"');
    expect(html).toContain("Parts was interrupted");
    expect(runStrip(run({ status: "running" }))).toContain("Parts is running (stage 2 of 3).");
  });
  it("a finished or aborted run has no buttons", () => {
    expect(runStrip(run({ status: "done" }))).not.toContain("data-run-act");
    expect(runStrip(run({ status: "aborted" }))).toContain("aborted at Parts");
  });
});

import { pausedLine } from "../src/app/chat";

describe("paused run line", () => {
  it("shows the line and a Resume button for a paused thread", () => {
    const html = pausedLine("limit");
    expect(html).toContain("paused at limit");
    expect(html).toContain("data-resume");
    expect(html).toContain("Resume");
  });
  it("says tool calls, not limit, for a pause at the tool-call cap", () => {
    const html = pausedLine("calls");
    expect(html).toContain("paused after many tool calls");
    expect(html).not.toContain("limit");
    expect(html).toContain("data-resume");
  });
  it("is empty for a thread that never paused", () => {
    expect(pausedLine(undefined)).toBe("");
    expect(pausedLine("")).toBe("");
  });
});

describe("mode buttons in the composer form", () => {
  it("are type=button, so a click switches the mode and never submits the form", () => {
    const src = readFileSync(join(__dirname, "../src/app/chat.ts"), "utf8");
    const tags = src.match(/<button\b[^>]*data-mode="[^"]+"[^>]*>/g) ?? [];
    expect(tags.length).toBe(4);
    for (const t of tags) expect(t).toContain('type="button"');
  });
});

import { diagramBlock, diagramView } from "../src/app/chat";
describe("open a chat diagram as a tab", () => {
  it("offers the action on a rendered diagram only", () => {
    expect(diagramView({ svg: "<svg></svg>" }, "graph TD")).toContain("data-mm-open");
    expect(diagramView({ error: "boom" }, "graph TD")).not.toContain("data-mm-open");
  });
  it("shows no action on a placeholder that is still loading", () => {
    const html = diagramBlock("m1", "graph TD\n  A-->B");
    expect(html).toContain("data-mm-wait");
    expect(html).not.toContain("data-mm-open");
  });
});

describe("running turn controls", () => {
  const st = (channel: string, turns: Record<string, "running" | "queued">, queue: { id: string; text: string; steer?: boolean }[] = []) =>
    ({ channel, turns, queue: queue.map((q) => ({ ts: "", role: "user", ...q })) });

  it("reads Stop only while the open channel's turn runs", () => {
    expect(composerMode(st("main", { main: "running" }), "main")).toBe("stop");
    expect(composerMode(st("main", { main: "running" }), "other")).toBe("send");
    expect(composerMode(st("main", { other: "running" }), "main")).toBe("send");
    expect(composerMode(st("main", { main: "queued" }), "main")).toBe("send");
    expect(composerMode(null, "main")).toBe("send");
  });

  it("renders one chip per queued row in order, shortened, with the full text in the title and a cancel button", () => {
    const long = "x".repeat(60);
    const html = queueChips(st("main", {}, [{ id: "a", text: "first <b>" }, { id: "b", text: long }]), "main");
    expect(html.indexOf('data-dequeue="a"')).toBeLessThan(html.indexOf('data-dequeue="b"'));
    expect(html).toContain("first &lt;b&gt;");
    expect(html).toContain(`title="${long}"`);
    expect(html).toContain("x".repeat(QUEUE_CHIP_MAX) + "…");
    expect(html).not.toContain("x".repeat(QUEUE_CHIP_MAX + 1) + "…");
    expect(html.match(/data-dequeue=/g)).toHaveLength(2);
  });

  it("shows no chips for another channel's state or an empty queue", () => {
    expect(queueChips(st("main", {}, [{ id: "a", text: "t" }]), "other")).toBe("");
    expect(queueChips(st("main", {}), "main")).toBe("");
    expect(queueChips(null, "main")).toBe("");
    // a steered message is not waiting in the queue: no chip, no cancel button
    expect(queueChips(st("main", {}, [{ id: "s", text: "steer me", steer: true }, { id: "q", text: "later" }]), "main")).not.toContain("steer me");
    expect(queueChips(st("main", {}, [{ id: "s", text: "steer me", steer: true }]), "main")).toBe("");
  });

  it("drops queued transcript rows", () => {
    const rows = [{ id: "1", ts: "", role: "user", text: "a" }, { id: "2", ts: "", role: "user", text: "b", status: "queued" as const }];
    expect(queuedFree(rows).map((r) => r.id)).toEqual(["1"]);
    const steered = [...rows, { id: "3", ts: "", role: "user", text: "c", status: "queued" as const, steer: true }];
    expect(queuedFree(steered).map((r) => r.id)).toEqual(["1", "3"]);
  });

  it("detects Ctrl/Cmd+Enter as the steer key", () => {
    expect(isSteerKey({ key: "Enter", ctrlKey: true, metaKey: false })).toBe(true);
    expect(isSteerKey({ key: "Enter", ctrlKey: false, metaKey: true })).toBe(true);
    expect(isSteerKey({ key: "Enter", ctrlKey: false, metaKey: false })).toBe(false);
    expect(isSteerKey({ key: "a", ctrlKey: true, metaKey: false })).toBe(false);
  });
});

describe("gate card", () => {
  const ask = {
    id: "q1", kind: "agent_question", stage: null, answered: false, choices: ["a", "b"],
    question: "flattened", asked: "Which regulator?",
    options: [{ id: "a", label: "Linear LDO", why: "simple" }, { id: "b", label: "Buck", why: "x".repeat(200) }],
    recommended: "b",
  };

  it("shows labels not ids, the question as title and the agent header", () => {
    const html = gateCard(ask, gateInitial(ask));
    expect(html).toContain("Agent asks");
    expect(html).toContain("Which regulator?");
    expect(html).toContain("Linear LDO");
    expect(html).not.toContain(">a<");
    expect(html).toContain("Own answer");
  });

  it("puts the recommended option first, preselected, with a badge", () => {
    expect(gateTiles(ask)[0]).toMatchObject({ key: "b", recommended: true });
    expect(gateInitial(ask).sel).toBe("b");
    const html = gateCard(ask, gateInitial(ask));
    expect(html.indexOf("Buck")).toBeLessThan(html.indexOf("Linear LDO"));
    expect(html).toContain("Recommended");
    expect(html).toMatch(/ch-tile rec sel/);
  });

  it("clamps a long why and offers more", () => {
    const html = gateCard(ask, gateInitial(ask));
    expect(html).toContain("clamp");
    expect(html).toContain('data-more="b"');
    expect(gateCard(ask, { ...gateInitial(ask), more: ["b"] })).not.toContain("clamp");
  });

  it("collapses to the chosen label, or the free text of an own answer", () => {
    expect(gateCard({ ...ask, answered: true, answer: { choice: "a", comment: "" } }, gateInitial(ask))).toBe('<div class="ch-gate-done">You chose: <b>Linear LDO</b></div>');
    expect(gateCard({ ...ask, answered: true, answer: { choice: "", comment: "use <x>" } }, gateInitial(ask))).toContain("You chose: <b>use &lt;x&gt;</b>");
  });

  it("renders board-run gates from choices, with the comment field and no own answer", () => {
    const run = { id: "r1", kind: "board_run", stage: "Board run · schematic", answered: false, choices: ["approve", "revise", "retry", "abort"], question: "Approve?" };
    const html = gateCard(run, gateInitial(run));
    expect(html).toContain("Board run · schematic");
    expect(html).not.toContain("asks");
    expect(html).toContain("Approve</b>");
    expect(html).toContain("ch-gate-note");
    expect(html).not.toContain("Own answer");
    expect(html).not.toContain("Recommended");
  });

  it("renders an older agent gate without options from question and choices", () => {
    const old = { id: "o", kind: "agent_question", stage: null, answered: false, choices: ["yes"], question: "Go on?" };
    const html = gateCard(old, gateInitial(old));
    expect(html).toContain("Go on?");
    expect(html).toContain("yes");
  });

  it("shows the own-answer field only while that tile is selected, with the typed text kept", () => {
    const ask = { id: "q", kind: "agent_question", stage: "agent", answered: false, choices: ["a"], question: "q", asked: "Pick?", options: [{ id: "a", label: "A", why: "" }] };
    expect(gateCard(ask, gateInitial(ask))).not.toContain("ch-gate-own");
    expect(gateCard(ask, { ...gateInitial(ask), sel: "__own", own: "my <text>" })).toContain('value="my &lt;text&gt;"');
  });
});

describe("the line after Apply all", () => {
  const out = (o: object) => ({ ok: true, action: "apply" as const, applied: [], failed: null, left: [], ...o });
  it("says nothing when every edit landed", () => {
    expect(batchToast(out({ applied: ["a", "b"] }))).toBe("");
  });
  it("names what did not fit and why", () => {
    expect(batchToast(out({ applied: ["a"], failed: { id: "b", reason: "part is locked" }, left: ["c"] }))).toBe("Applied 1 edit, 2 edits did not fit: part is locked");
  });
  it("says that the rest of the request waits and what to do", () => {
    const line = batchToast(out({ applied: ["a", "b"], failed: { id: "c", reason: "D1 is already placed" }, left: ["d", "e"], held: ["d", "e"] }));
    expect(line).toContain("Applied 2 edits, 1 edit did not fit: D1 is already placed. 2 edits from the same request wait");
    expect(line).toContain("Apply all again");
  });
});

import { textBeforeCaret } from "../src/app/chat";
import { skillQuery } from "../src/app/skills";
// a minimal DOM-shaped tree (the suite runs in node)
type FakeNode = { nodeName: string; nodeType: number; childNodes: FakeNode[]; textContent?: string; data?: string };
const txt = (data: string): FakeNode => ({ nodeName: "#text", nodeType: 3, childNodes: [], data, textContent: data });
const elem = (nodeName: string, ...childNodes: FakeNode[]): FakeNode => ({ nodeName, nodeType: 1, childNodes });
describe("textBeforeCaret", () => {
  it("sees a Shift+Enter line that Chrome wraps in a div as a new line", () => {
    const t = txt("/dr");
    const root = elem("DIV", txt("first line"), elem("DIV", t));
    const text = textBeforeCaret(root as never, t as never, 3);
    expect(text).toBe("first line\n/dr");
    expect(skillQuery(text, text.length, false)).toEqual({ start: 11, query: "dr" });
  });
  it("keeps br lines and mid-line slashes as before", () => {
    const t = txt("b and/or");
    const root = elem("DIV", txt("a"), elem("BR"), t);
    expect(textBeforeCaret(root as never, t as never, 8)).toBe("a\nb and/or");
  });
});

describe("empty thread", () => {
  const none = null;

  it("offers a check, a review and an explanation for a schematic", () => {
    const cards = suggestions({ file: "amp.kicad_sch", mode: "agent", findings: none });
    expect(cards.map((c) => c.title)).toEqual(["Check this schematic", "Review the schematic", "Explain this circuit"]);
    expect(cards[0].prompt).toContain("Run ERC on amp.kicad_sch");
    expect(cards[0].send).toBe(true);
  });

  it("speaks of DRC and the placement for a board", () => {
    const cards = suggestions({ file: "amp.kicad_pcb", mode: "agent", findings: none });
    expect(cards.map((c) => c.title).slice(0, 3)).toEqual(["Check this board", "Review the placement", "Explain this board"]);
    expect(cards[0].prompt).toContain("Run DRC on amp.kicad_pcb");
  });

  it("turns the first card into a fix for the findings of the Checks panel", () => {
    const [first] = suggestions({ file: "amp.kicad_sch", mode: "agent", findings: { errors: 1, warnings: 2 } });
    expect(first.title).toBe("Fix the 3 findings");
    expect(first.sub).toBe("1 error, 2 warnings in the Checks panel");
    expect(suggestions({ file: "amp.kicad_sch", mode: "agent", findings: { errors: 0, warnings: 1 } })[0].title).toBe("Fix the 1 finding");
  });

  it("never offers to change the design in Ask", () => {
    const cards = suggestions({ file: "amp.kicad_sch", mode: "ask", findings: { errors: 1, warnings: 0 } });
    expect(cards[0].title).toBe("Explain the 1 finding");
    expect(cards[0].prompt).toContain("explain each finding");
    expect(cards[0].prompt).not.toMatch(/\bfix the findings\b/);
    expect(suggestions({ file: "amp.kicad_sch", mode: "ask", findings: none })[0].sub).toBe("run ERC and explain the findings");
  });

  it("never offers to change the design in Plan either, and has the same cards with Hermes", () => {
    expect(suggestions({ file: "amp.kicad_sch", mode: "plan", findings: { errors: 2, warnings: 0 } })[0].title).toBe("Explain the 2 findings");
    expect(suggestions({ file: "amp.kicad_sch", mode: "hermes", findings: none }).map((c) => c.icon)).toEqual(["check", "review", "explain"]);
    expect(suggestions({ file: "", mode: "hermes", findings: none }).map((c) => c.title)).toEqual(["Explain this project"]);
  });

  it("says when a thread was last used: the time today, then yesterday, a weekday, a date", () => {
    const now = new Date(2026, 11, 5, 15, 0, 0); // Sat 5 Dec 2026
    expect(whenText("2026-12-05 14:02:11", now)).toBe("14:02");
    expect(whenText("2026-12-04 23:59:00", now)).toBe("yesterday");
    expect(whenText("2026-11-30 08:00:00", now)).toBe("Mon");
    expect(whenText("2026-11-20 08:00:00", now)).toBe("20 Nov");
    expect(whenText("2026-12-05T09:07:00", now)).toBe("09:07");
    expect(whenText(null, now)).toBe("");
    expect(whenText("soon", now)).toBe("");
  });

  const ch = (id: string, count: number, updated: string | null, last = "") => ({ id, label: id, count, updated, last });

  it("lists the other threads that hold messages, newest first", () => {
    const all = [ch("main", 3, "2026-12-01 10:00:00"), ch("aa", 0, null), ch("bb", 2, "2026-12-04 10:00:00"), ch("cc", 1, "2026-12-03 10:00:00"), ch("dd", 5, "2026-12-05 10:00:00")];
    expect(recentThreads(all, "dd").map((c) => c.id)).toEqual(["bb", "cc", "main"]);
    expect(recentThreads(all, "aa", 2).map((c) => c.id)).toEqual(["dd", "bb"]);
  });

  it("draws the heading, one button per card and the recent threads, with escaped text", () => {
    const cards = suggestions({ file: "a<b>.kicad_sch", mode: "agent", findings: none });
    const html = emptyThread({ file: "a<b>.kicad_sch", mode: "agent", cards, threads: [ch("main", 1, "2026-12-05 14:02:00", "is <R1> ok?")], now: new Date(2026, 11, 5, 15, 0, 0) });
    expect(html).toContain('class="ch-empty ch-start"');
    expect(html).toContain("What should we work on?");
    expect(html).toContain("a&lt;b&gt;.kicad_sch");
    expect(html.match(/data-suggest="/g)!.length).toBe(3);
    expect(html).toContain('data-thread="main"');
    expect(html).toContain("Main chat");
    expect(html).toContain("is &lt;R1&gt; ok?");
    expect(html).toContain("1 message, 14:02");
    expect(html).not.toContain("·");
  });

  it("has no Recent threads heading without other threads", () => {
    const html = emptyThread({ file: "", mode: "plan", cards: suggestions({ file: "", mode: "plan", findings: none }), threads: [] });
    expect(html).toContain("What should we plan?");
    expect(html).not.toContain("Recent threads");
  });
});

// ---- tool calls as cards ---------------------------------------------------- //
import { FoldWindow, clearFoldDelay, foldResumeDelay, logHtml, toolAnnouncements, toolPanelText, toolStatuses } from "../src/app/chat";
import type { ChatRow, ChatRow as ToolRow, ChatToolInfo, DesignPlan } from "../src/api/types";

let rowN = 0;
const trow = (role: string, text: string, tool?: ChatToolInfo): ToolRow => ({ id: `t${++rowN}`, ts: "", role, text, ...(tool && { tool }) });
const tcall = (id: string, name: string, args: unknown = {}) => trow("agent", `→ ${name}`, { phase: "call", id, name, args, started: 1 });
const tres = (id: string, name: string, res: unknown, extra: Partial<ChatToolInfo> = {}) => trow("agent", "", { phase: "result", id, name, result: res, ...extra });
const msg = (text: string, role = "agent") => trow(role, text);
const other = (r: ToolRow) => `<div class="ch-msg" data-id="${r.id}">${r.text}</div>`;
const log = (rows: ToolRow[], running = false, open = new Map<string, boolean>()) => logHtml(rows, running, open, other);

describe("one agent turn: every row carries the same id", () => {
  it("shows the request, the steps and the answer, in order", () => {
    const same = (r: ToolRow): ToolRow => ({ ...r, id: "turn1" });
    const rows = [
      msg("please route the board", "user"),
      tcall("a", "design.autoroute"),
      tres("a", "design.autoroute", { ok: false, error: "autoroute failed" }, { status: "error" }),
      tcall("b", "agent.board_status"),
      tres("b", "agent.board_status", { ok: true }),
      msg("I could not route the board: the autorouter is not installed."),
    ].map(same);
    const html = log(rows);
    const at = (text: string) => html.indexOf(text);
    expect(at("please route the board")).toBeGreaterThanOrEqual(0);
    expect(at("2 steps")).toBeGreaterThan(at("please route the board"));
    expect(at("I could not route the board")).toBeGreaterThan(at("2 steps"));
    expect(html.match(/class="ch-steps[ "]/g)).toHaveLength(1);
    // a second turn after it starts its own block
    const next = [msg("try again", "user"), tcall("c", "design.autoroute"), tres("c", "design.autoroute", { ok: true }), msg("Routed.")].map((r) => ({ ...r, id: "turn2" }));
    const both = log([...rows, ...next]);
    expect(both.match(/class="ch-steps[ "]/g)).toHaveLength(2);
    expect(both.indexOf("Routed.")).toBeGreaterThan(both.indexOf("try again"));
  });
});

describe("tool call cards", () => {
  const rows = [
    msg("hi", "user"),
    tcall("a", "run.netlist", { format: "spice" }),
    tres("a", "run.netlist", { ok: true, saved: "out/n.cir" }, { duration_ms: 1500 }),
    tcall("b", "pcb.route", { net: "GND" }),
    tres("b", "pcb.route", { error: "no room\nsecond line" }, { status: "error", duration_ms: 200 }),
    tcall("c", "zzz"),
    msg("done"),
  ];

  it("renders one card per call with icon, names, summary, duration and state", () => {
    const html = log(rows);
    expect(html.match(/class="ch-tool /g)).toHaveLength(3);
    expect(html.match(/ch-tool-ico/g)).toHaveLength(3); // generic tools get a line icon too
    expect(html).toContain("Export SPICE netlist");
    expect(html).toContain('<span class="ch-tool-raw sub">run.netlist</span>');
    expect(html).toContain("format: spice");
    expect(html).toContain("1.5 s");
    expect(html).toContain("0.2 s");
  });

  it("shows state by shape and word", () => {
    const html = log(rows);
    expect(html).toContain('data-state="done"><svg class="ch-mark ok"');
    expect(html).toContain('<span class="ch-tool-label">ok</span>');
    expect(html).toContain('data-state="error"><svg class="ch-mark err"');
    expect(html).toContain('<span class="ch-tool-label">error</span>');
    expect(html).toContain('<div class="ch-tool-error">no room</div>');
    expect(html).toContain('data-state="running"><span class="ch-spin"');
    expect(html).toContain('<span class="ch-tool-label">running</span>');
  });

  it("never renders tool rows or results as message bubbles", () => {
    const html = log(rows);
    expect(html.match(/class="ch-msg"/g)).toHaveLength(2); // the user message and "done"
    for (const r of rows.slice(1, 6)) expect(html).not.toContain(`data-id="${r.id}"`);
  });

  it("has a button header with aria-expanded and a panel with a copy button", () => {
    const closed = log(rows);
    expect(closed).toMatch(/<button type="button" class="ch-tool-head"[^>]*aria-expanded="false"/);
    expect(closed).toContain("data-tool-panel hidden");
    expect(closed).toContain("data-tool-copy");
    const opened = log(rows, false, new Map([["c:a", true]]));
    expect(opened).toMatch(/data-tool-toggle="c:a" aria-expanded="true"/);
    expect(opened).toMatch(/data-tool-toggle="c:b" aria-expanded="false"/);
  });

  it("pretty-prints JSON and keeps a plain-text result as text (the text the copy button copies)", () => {
    const json = toolPanelText({ args: { a: 1 }, result: { ok: true } } as never);
    expect(json).toContain('{\n  "a": 1\n}');
    expect(json).toContain('{\n  "ok": true\n}');
    expect(toolPanelText({ args: {}, result: "plain words" } as never)).toContain("Result\nplain words");
    expect(log(rows)).toContain(toolPanelText({ args: { format: "spice" }, result: { ok: true, saved: "out/n.cir" } } as never).replace(/"/g, "&quot;"));
  });

  it("keeps the open state across renders and renders file paths as data-file", () => {
    const open = new Map([["c:a", true], ["g:a", true]]);
    const first = log(rows, false, open);
    const more = log([...rows, msg("later")], false, open);
    expect(more).toContain('data-tool-toggle="c:a" aria-expanded="true"');
    expect(more).toContain('data-tool-toggle="g:a" aria-expanded="true"');
    expect(first).toContain('<button type="button" class="chip mono" data-file="out/n.cir"');
  });

  it("groups consecutive calls under '<n> steps · <total> s', open while running and folded after", () => {
    const calls = [tcall("a", "read"), tres("a", "read", {}, { duration_ms: 1000 }), tcall("b", "read"), tres("b", "read", {}, { duration_ms: 500 })];
    const running = log(calls, true);
    expect(running).toContain("2 steps · 1.5 s");
    expect(running).toMatch(/data-tool-toggle="g:a" aria-expanded="true"/);
    const after = log([...calls, msg("all done")], false);
    expect(after).toMatch(/data-tool-toggle="g:a" aria-expanded="false"/);
    expect(after).toContain('class="ch-steps-body" data-tool-panel hidden');
    const reopened = log([...calls, msg("all done")], false, new Map([["g:a", true]]));
    expect(reopened).toMatch(/data-tool-toggle="g:a" aria-expanded="true"/);
    const closedByUser = log(calls, true, new Map([["g:a", false]]));
    expect(closedByUser).toMatch(/data-tool-toggle="g:a" aria-expanded="false"/);
  });

  it("renders a legacy text thread as the same cards", () => {
    const html = log([msg('→ files.read {"path":"a.md"}'), msg('  {"ok":true}'), msg("answer")]);
    expect(html).toContain('class="ch-tool done"');
    expect(html).toContain('data-file="a.md"');
    expect(html).toContain("1 step · 0.0 s");
    expect(html.match(/class="ch-msg"/g)).toHaveLength(1);
  });
});

describe("tool card motion and announcements", () => {
  const first = [tcall("m1", "run.netlist"), tcall("m2", "pcb.route")];
  const render = (rows: ToolRow[], prev?: ReturnType<typeof toolStatuses>) => logHtml(rows, true, new Map(), other, prev);

  it("animates nothing on a first render, only new cards afterwards, nothing when unchanged", () => {
    expect(render(first)).not.toMatch(/ch-enter|ch-settle/);
    const prev = toolStatuses(first);
    expect(render(first, prev)).not.toMatch(/ch-enter|ch-settle/);
    const more = [...first, tcall("m3", "zzz")];
    const html = render(more, prev);
    expect(html.match(/ch-enter/g)).toHaveLength(1);
    expect(html).toMatch(/ch-enter" data-call="m3"/);
  });

  it("marks only the card that went from running to ok or error", () => {
    const prev = toolStatuses(first);
    const done = [first[0], tres("m1", "run.netlist", { ok: true }), first[1], tres("m2", "pcb.route", { error: "x" }, { status: "error" }), tcall("m4", "a")];
    const html = render(done, prev);
    expect(html).toMatch(/ch-tool done ch-settle" data-call="m1"/);
    expect(html).toMatch(/ch-tool error ch-settle" data-call="m2"/);
    expect(html).toMatch(/ch-tool running ch-enter" data-call="m4"/);
    expect(render(done, toolStatuses(done))).not.toMatch(/ch-enter|ch-settle/);
  });

  it("folds a block by animation when the turn ends, but not when the user folded it or it was never open", () => {
    const wasOpen = new Set(["g:m1"]);
    const done = [...first, tres("m1", "run.netlist", { ok: true }), tres("m2", "pcb.route", { ok: true })];
    const body = (h: string) => h.match(/<div class="ch-steps-body[^>]*>/)![0];
    expect(logHtml(first, true, new Map(), other)).toContain('class="ch-steps open"');
    const folded = body(logHtml(done, false, new Map(), other, undefined, wasOpen));
    expect(folded).toContain("ch-fold");
    expect(folded).not.toContain("hidden");
    expect(body(logHtml(done, false, new Map([["g:m1", false]]), other, undefined, wasOpen))).not.toContain("ch-fold");
    const never = body(logHtml(done, false, new Map(), other, undefined, new Set()));
    expect(never).toContain("hidden");
    expect(never).not.toContain("ch-fold");
  });

  it("keeps an automatic fold going across a re-render inside the fold window, then lets it hide", () => {
    vi.useFakeTimers();
    try {
      const done = [...first, tres("m1", "run.netlist", { ok: true }), tres("m2", "pcb.route", { ok: true })];
      const body = (h: string) => h.match(/<div class="ch-steps-body[^>]*>/)![0];
      const fw = new FoldWindow();
      // render 1 (turn just ended): the block was open in the previous DOM
      const r1 = body(logHtml(done, false, new Map(), other, undefined, fw.folding(new Set(["g:m1"]), Date.now())));
      expect(r1).toContain("ch-fold");
      expect(r1).not.toContain("hidden");
      const left = fw.start("g:m1", Date.now());
      expect(left).toBe(180);
      // render 2 within the window: DOM no longer has it open, yet it still folds with the animation
      vi.advanceTimersByTime(100);
      const r2 = body(logHtml(done, false, new Map(), other, undefined, fw.folding(new Set(), Date.now())));
      expect(r2).toContain("ch-fold");
      expect(r2).not.toContain("hidden");
      expect(fw.start("g:m1", Date.now())).toBe(80); // the timer does not restart
      // after the window the block is hidden without the animation class
      vi.advanceTimersByTime(80);
      const r3 = body(logHtml(done, false, new Map(), other, undefined, fw.folding(new Set(), Date.now())));
      expect(r3).toContain("hidden");
      expect(r3).not.toContain("ch-fold");
    } finally {
      vi.useRealTimers();
    }
  });

  it("resumes a re-rendered fold at the elapsed time instead of restarting the animation", () => {
    expect(foldResumeDelay(180)).toBe("0ms");
    expect(foldResumeDelay(80)).toBe("-100ms");
    expect(foldResumeDelay(0)).toBe("-180ms");
  });

  it("drops the resume delay so a later manual fold or unfold plays in full", () => {
    const panel = { style: { animationDelay: foldResumeDelay(80) } };
    expect(panel.style.animationDelay).toBe("-100ms");
    clearFoldDelay(panel);
    expect(panel.style.animationDelay).toBe("");
  });

  it("announces each call and each completion once, however often it renders", () => {
    const said = new Set<string>();
    expect(toolAnnouncements(first, said)).toEqual(["Tool call: Run: netlist", "Tool call: Pcb: route"]);
    expect(toolAnnouncements(first, said)).toEqual([]);
    const done = [...first, tres("m1", "run.netlist", { ok: true }), tres("m2", "pcb.route", { error: "no room" }, { status: "error" })];
    expect(toolAnnouncements(done, said)).toEqual(["Run: netlist finished", "Pcb: route failed: no room"]);
    expect(toolAnnouncements(done, said)).toEqual([]);
  });

  it("stays silent about history it sees first (quiet) and about it later", () => {
    const said = new Set<string>();
    expect(toolAnnouncements(first, said, true)).toEqual([]);
    expect(toolAnnouncements(first, said)).toEqual([]);
  });

  it("puts the quota gauge on its own header line without giving the thread picker a basis", () => {
    const css = readFileSync(join(__dirname, "../src/styles.css"), "utf8");
    const threads = /\n\.ch-threads \{([^}]*)\}/.exec(css)![1];
    expect(threads).toMatch(/flex:\s*1;/);
    const quota = /\n\.ch-quota \{([^}]*)\}/.exec(css)![1];
    expect(quota).toMatch(/flex:\s*0 0 100%/);
  });

  it("has a reduced-motion rule that stops card, block and spinner motion", () => {
    const css = readFileSync(join(__dirname, "../src/styles.css"), "utf8");
    const from = css.indexOf("@media (prefers-reduced-motion: reduce) {\n  .ch-tool.ch-enter");
    expect(from).toBeGreaterThan(-1);
    const block = css.slice(from, css.indexOf("\n}\n", from));
    for (const sel of [".ch-spin", ".ch-enter", ".ch-settle", ".ch-unfold", ".ch-fold"]) expect(block).toContain(sel);
    expect(block).toContain("animation: none");
  });
});

describe("plot blocks in a row", () => {
  const fence = (o: object) => "```netloom-plot\n" + JSON.stringify(o) + "\n```";
  const block = fence({ result_id: "sr-0123456789ab", traces: ["v(out)"] });
  const mm = { id: "d1", src: "graph TD\n A-->B\n" };

  it("puts a placeholder where a plot segment is, between text and a mermaid diagram", () => {
    const html = rowBody({ id: "r1", text: "x", seg: [{ text: "Before **it**\n" }, { text: block, plot: { result_id: "sr-0123456789ab" } }, mm, { text: "\nAfter" }] });
    const at = (needle: string) => html.indexOf(needle);
    expect(html).toContain('class="ch-plot"');
    expect(html).toContain('data-plot-key="r1:0"');
    expect(html).toContain("&quot;resultId&quot;:&quot;sr-0123456789ab&quot;");
    expect(at("Before")).toBeLessThan(at("ch-plot"));
    expect(at("ch-plot")).toBeLessThan(at("ch-mermaid"));
    expect(at("ch-mermaid")).toBeLessThan(at("After"));
    expect(html).toContain("<b>it</b>");
  });
  it("does not show the raw fence of a valid plot", () => {
    const html = rowBody({ id: "r1", text: block, seg: [{ text: block, plot: {} }] });
    expect(html).not.toContain("netloom-plot");
    expect(html).not.toContain("result_id");
  });
  it("shows the server's reason for a plot_error segment", () => {
    const html = rowBody({ id: "r1", text: "x", seg: [{ text: "```netloom-plot\nnope\n```", plot_error: "invalid <JSON>" }] });
    expect(html).toContain("chat-plot-error");
    expect(html).toContain("invalid &lt;JSON&gt;");
    expect(html).not.toContain('class="ch-plot"');
  });
  it("handles a live row without seg the same way", () => {
    const html = rowBody({ id: "pending-1", text: "Look:\n" + block + "\nDone" });
    expect(html).toContain('data-plot-key="pending-1:0"');
    expect(html).toContain("Look:");
    expect(html).toContain("Done");
    expect(html).not.toContain("netloom-plot");
  });
  it("a fence the client cannot parse shows an error, not the placeholder", () => {
    const html = rowBody({ id: "p", text: '```netloom-plot\n{"result_id": "bad"}\n```' });
    expect(html).toContain("chat-plot-error");
    expect(html).not.toContain("data-plot-key");
  });
  it("leaves a row without plots as renderText makes it", () => {
    expect(rowBody({ id: "r", text: "a\nb" })).toBe(renderText("a\nb"));
  });
});

describe("long-thread hint", () => {
  it("shows above 100 messages, not at 100", () => {
    expect(longThread({ messages: 101, tokens: 0 }, null)).toBe(true);
    expect(longThread({ messages: 100, tokens: 0 }, null)).toBe(false);
  });
  it("shows above the token threshold, not at it", () => {
    expect(longThread({ messages: 5, tokens: 1001 }, 1000)).toBe(true);
    expect(longThread({ messages: 5, tokens: 1000 }, 1000)).toBe(false);
  });
  it("ignores tokens when the threshold is off or unset", () => {
    expect(longThread({ messages: 5, tokens: 9e9 }, "off")).toBe(false);
    expect(longThread({ messages: 5, tokens: 9e9 }, null)).toBe(false);
    expect(longThread({ messages: 5, tokens: 9e9 }, undefined)).toBe(false);
  });
  it("shows nothing for a new empty thread or an unknown one", () => {
    expect(longThread({ messages: 0, tokens: 0 }, 1)).toBe(false);
    expect(longThread({ count: 0 }, 1)).toBe(false);
    expect(longThread(undefined, 1)).toBe(false);
  });
  it("has the exact text, names the command and has no button", () => {
    const html = longThreadHint();
    expect(html).toContain("This chat is long: a new chat is faster and cheaper.");
    expect(html).toContain("/compact");
    expect(html).not.toContain("<button");
  });
});

describe("/compact", () => {
  it("is the command only when nothing else is typed", () => {
    for (const yes of ["/compact", " /compact \n", "/COMPACT"]) expect(isCompact(yes)).toBe(true);
    for (const no of ["/compact now", "please /compact", "/compacted", ""]) expect(isCompact(no)).toBe(false);
  });
  it("is found by the start of its name only, after the skills", () => {
    const skill = { name: "find-part", description: "Find a part in a new chat", project: false, available: true };
    expect(matchCommands([skill, { ...skill, name: "Compact" }], "").map((s) => s.name)).toEqual(["find-part", "compact"]);
    expect(matchCommands([skill], "com")).toEqual([COMPACT]);
    // a skill whose description matches the typed start does not get in front
    expect(matchCommands([{ ...skill, description: "compare parts" }], "comp")[0]).toBe(COMPACT);
    expect(matchCommands([], "compact")).toEqual([COMPACT]);
    // typed as the start of its name it ranks with the name matches, above a skill that only
    // mentions the letters in its description (Enter takes the first entry)
    const cmp = { ...skill, name: "review", description: "Compare two boards" };
    expect(matchCommands([cmp], "comp").map((s) => s.name)).toEqual(["compact", "review"]);
    // its description never matches: /new and /chat are ordinary text
    for (const q of ["new", "chat", "summarize", "ompact"]) expect(matchCommands([], q)).toEqual([]);
    expect(matchCommands([skill], "new")).toEqual([skill]);
    // a bare / without skills shows nothing, so Enter sends as before
    expect(matchCommands([], "")).toEqual([]);
  });
  it("shows that it works, why it failed, or the hint of a long chat", () => {
    expect(compactLine(true, "", true)).toContain("Compacting");
    expect(compactLine(true, "", true)).not.toContain("This chat is long");
    const failed = compactLine(false, "the <agent> is off", false);
    expect(failed).toContain("Not compacted: the &lt;agent&gt; is off");
    expect(failed).not.toContain("This chat is long");
    expect(compactLine(false, "x", true)).toContain("This chat is long");
    expect(compactLine(false, "", false)).toBe("");
  });
});

describe("summaryChat", () => {
  const stub = (status: number, body: unknown) => {
    const f = vi.fn(async () => ({ ok: status < 300, status, json: async () => body, text: async () => JSON.stringify(body) }));
    vi.stubGlobal("fetch", f);
    return f;
  };
  it("posts only to summarize and hands the summary to open", async () => {
    const f = stub(200, { ok: true, summary: "Decisions: X" });
    const open = vi.fn();
    expect(await summaryChat("main", open)).toBeNull();
    expect(open).toHaveBeenCalledWith("Decisions: X");
    expect(f).toHaveBeenCalledTimes(1);
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/chat/summarize");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ channel: "main" });
  });
  it("returns the error and opens no thread when the request fails", async () => {
    stub(503, { ok: false, error: "In-app agent is not available" });
    const open = vi.fn();
    const err = await summaryChat("main", open);
    expect(err).toContain("not available");
    expect(open).not.toHaveBeenCalled();
  });
});

describe("loadPanel", () => {
  const route = (settings: () => { ok: boolean; status: number; body: unknown }) => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const r = String(url).includes("settings") ? settings() : { ok: true, status: 200, body: { channels: [], modes: {} } };
      return { ok: r.ok, status: r.status, json: async () => r.body, text: async () => JSON.stringify(r.body) };
    }));
  };
  it("returns the configured token threshold together with the state", async () => {
    route(() => ({ ok: true, status: 200, body: { long_thread_tokens: 60000 } }));
    const r = await loadPanel("main", null);
    expect(r.longTokens).toBe(60000);
    expect(longThread({ messages: 80, tokens: 200000 }, r.longTokens)).toBe(true);
  });
  it("picks up a changed threshold on the next load", async () => {
    route(() => ({ ok: true, status: 200, body: { long_thread_tokens: "off" } }));
    expect((await loadPanel("main", 60000)).longTokens).toBe("off");
  });
  it("keeps the previous threshold when settings fail", async () => {
    route(() => ({ ok: false, status: 500, body: { error: "x" } }));
    expect((await loadPanel("main", 5000)).longTokens).toBe(5000);
  });
});

describe("markdown links", () => {
  it("links http(s) markdown links once", () => {
    for (const u of ["https://example.com/a", "http://example.com/a"]) {
      const html = renderText(`see [label](${u}) now`);
      expect(html).toBe(`see <a class="link" href="${u}" target="_blank" rel="noreferrer">label</a> now`);
    }
  });
  it("never makes anchors from other schemes", () => {
    for (const u of ["javascript:alert(1)", "data:text/html,x", "mailto:a@b.c", "file:///etc/passwd"]) {
      const html = renderText(`[label](${u})`);
      expect(html).not.toContain("<a");
      expect(html).not.toContain("href");
      expect(html).toContain("label");
    }
  });
  it("leaves code spans and datasheet links alone", () => {
    expect(renderText("`[a](https://e.com)`")).toBe('<code class="mono">[a](https://e.com)</code>');
    expect(renderText("[ds](datasheet:LM358#page=3)")).toContain("ds-link");
    // the link has a real address: the PDF at its page, not "#"
    expect(renderText("[ds](datasheet:LM358#page=3)")).toContain('href="/api/v1/parts/datasheet/file?part=LM358#page=3"');
  });
});

const call = (over: Record<string, unknown>) => ({
  id: "c1", name: "web.search", title: "Web search", family: "web", args: {}, result: undefined, status: "done",
  durationMs: 1200, summary: "s", paths: [], rowIds: [], ...over,
}) as never;

describe("web tool cards", () => {
  it("shows the query and a link per result", () => {
    const html = toolCard(call({
      args: { query: "op <amp>" },
      result: { results: [{ title: "A & B", url: "https://a.com/x" }, { url: "https://b.com" }, { title: "bad", url: "javascript:alert(1)" }, 5] },
    }), false);
    expect(html).toContain("op &lt;amp&gt;");
    expect(html).toContain('<a class="link" href="https://a.com/x" target="_blank" rel="noreferrer">A &amp; B</a>');
    expect(html).toContain('href="https://b.com" target="_blank" rel="noreferrer">https://b.com</a>');
    expect(html).not.toContain('href="javascript');
    expect(html).toContain('data-call="c1"');
    expect(html).toContain("data-tool-copy");
  });
  it("survives running, failed and odd results", () => {
    expect(toolCard(call({ args: { query: "q" }, status: "running" }), false)).toContain("q");
    expect(toolCard(call({ args: { query: "q" }, status: "error", error: "boom", result: "x" }), false)).toContain("boom");
    expect(() => toolCard(call({ result: { results: "no" } }), false)).not.toThrow();
    expect(() => toolCard(call({ args: null, result: null }), false)).not.toThrow();
  });
  it("shows the host of a fetched page as a link", () => {
    const html = toolCard(call({ name: "web.fetch", args: { url: "https://docs.example.com/p?a=1&b=2" } }), false);
    expect(html).toContain('<a class="link" href="https://docs.example.com/p?a=1&amp;b=2" target="_blank" rel="noreferrer">docs.example.com</a>');
    const fromResult = toolCard(call({ name: "web.fetch", args: {}, result: { url: "https://r.org/z" } }), false);
    expect(fromResult).toContain('href="https://r.org/z"');
    expect(toolCard(call({ name: "web.fetch", args: { url: "javascript:x" } }), false)).not.toContain('href="javascript');
  });
  it("leaves other tools unchanged", () => {
    const html = toolCard(call({ name: "read.schematic", args: { query: "q", url: "https://a.com" } }), false);
    expect(html).not.toContain("ch-web");
    expect(html).not.toContain("<a ");
  });
});

describe("chat view state", () => {
  const base = { text: "hi", channel: "main", scope: ["a.net"], items: ["R1"] };
  const view = { file: "a.kicad_sch", kind: "schematic" as const, area: [0, 0, 100, 50] as [number, number, number, number], zoom: 2, selection: ["U1", "R3"] };

  it("carries the open view in agent and ask mode, whatever the scope", () => {
    expect(sendBody("agent", { ...base, view }, "review").view).toEqual(view);
    expect(sendBody("ask", { ...base, scope: [], items: [], view }, "all").view).toEqual(view);
  });

  it("has no view key without an open view", () => {
    expect("view" in sendBody("agent", base, "review")).toBe(false);
  });

  it("turns a viewport into the visible mm area and a zoom in view-tool units", () => {
    const vp = { scale: 10, toWorld: (x: number, y: number): [number, number] => [x / 10 + 5, y / 10 - 2] };
    expect(viewBox(vp, 1000, 500)).toEqual({ area: [5, -2, 105, 48], zoom: 10 / VIEW_PX_PER_MM });
    expect(VIEW_PX_PER_MM).toBe(5);
  });
});

describe("the plan in the transcript", () => {
  const user = (id: string, text: string, extra: Partial<ChatRow> = {}): ChatRow => ({ id, ts: "", role: "user", text, ...extra });
  const agent = (id: string, text: string): ChatRow => ({ id, ts: "", role: "agent", text });
  const planRows = (id: string, steps: { text: string; status: string }[]): ChatRow[] => [
    { id, ts: "", role: "agent", text: "→ plan.update", tool: { phase: "call", id: `p${id}`, name: "plan.update", args: {} } },
    { id, ts: "", role: "agent", text: "", tool: { phase: "result", id: `p${id}`, name: "plan.update", result: { ok: true, plan: { steps } }, status: "ok" } },
  ];
  const live = { blocks: [], parts: [], decisions: [], next: [], steps: [{ text: "route", status: "doing" }, { text: "check", status: "waiting" }] } as unknown as DesignPlan;
  const draw = (rows: ChatRow[], plan: DesignPlan = live, open = true) =>
    logHtml(rows, false, new Map(), (r) => `<p class="m ${r.role}">${r.text}</p>`, undefined, undefined, { live: plan, open });

  it("puts the current plan on top of the newest run that wrote one, under the request", () => {
    const html = draw([user("a", "build it"), ...planRows("a", [{ text: "old", status: "doing" }]), agent("a", "done"), user("b", "thanks"), agent("b", "welcome")]);
    expect(html.match(/ch-plan-now/g)!.length).toBe(1);
    expect(html.indexOf("build it")).toBeLessThan(html.indexOf("ch-plan-now"));
    expect(html.indexOf("ch-plan-now")).toBeLessThan(html.indexOf("ch-steps"));
    expect(html.indexOf("ch-plan-now")).toBeLessThan(html.indexOf("thanks"));
    expect(html).toContain("route"); // the plan as it is now, not as that run left it
    expect(html).not.toContain("ch-plan-past");
  });

  it("shows an earlier run's plan as that run left it, folded", () => {
    const html = draw([user("a", "first"), ...planRows("a", [{ text: "first plan", status: "done" }]), agent("a", "ok"), user("b", "second"), ...planRows("b", [{ text: "x", status: "doing" }]), agent("b", "ok")]);
    expect(html.match(/ch-plan-past/g)!.length).toBe(1);
    expect(html).toMatch(/<details class="ch-plan ch-plan-past">.*first plan/s);
    expect(html.indexOf("ch-plan-past")).toBeLessThan(html.indexOf("second"));
    expect(html.indexOf("second")).toBeLessThan(html.indexOf("ch-plan-now"));
  });

  it("puts the plan on the newest run when no run in view wrote one, and on a Plan mode run", () => {
    const none = draw([user("a", "hi"), agent("a", "hello"), user("b", "more"), agent("b", "sure")]);
    expect(none.indexOf("more")).toBeLessThan(none.indexOf("ch-plan-now"));
    expect(none.indexOf("ch-plan-now")).toBeLessThan(none.indexOf("sure"));
    const planned = draw([user("a", "plan it", { plan_mode: true }), agent("a", "here is the plan"), user("b", "thanks"), agent("b", "ok")]);
    expect(planned.indexOf("ch-plan-now")).toBeLessThan(planned.indexOf("here is the plan"));
  });

  it("draws no card for a plan without steps, and none when no plan is passed", () => {
    const empty = { blocks: [], parts: [], decisions: [], next: [], steps: [] } as unknown as DesignPlan;
    expect(draw([user("a", "hi"), agent("a", "hello")], empty)).not.toContain("ch-plan");
    expect(logHtml([user("a", "hi"), agent("a", "hello")], false, new Map(), (r) => r.text)).toBe("hihello");
  });

  it("folds the current plan shut", () => {
    expect(draw([user("a", "hi"), agent("a", "hello")], live, false)).not.toContain("ch-plan-body");
  });
});

describe("the skill of a sent message", () => {
  it("is shown in the bubble as the chip the composer had, escaped, and only on your own messages", () => {
    expect(skillChipHtml({ role: "user", skill: "find-part" })).toContain('class="ch-skill-chip"');
    expect(skillChipHtml({ role: "user", skill: "find-part" })).toContain("/find-part");
    expect(skillChipHtml({ role: "user", skill: "a<b" })).toContain("/a&lt;b");
    expect(skillChipHtml({ role: "user" })).toBe("");
    expect(skillChipHtml({ role: "agent", skill: "find-part" })).toBe("");
  });
});

// ---- Chat.ask with files and a skill ---------------------------------------- //

import { ChatPanel } from "../src/app/chat";
import * as apiClient from "../src/api/client";

describe("ChatPanel.ask with files and a skill", () => {
  const attachMock = vi.mocked(apiClient.chatAttach);
  const sendMock = vi.mocked(apiClient.chatSend);
  const proto = ChatPanel.prototype as unknown as Record<string, (...a: unknown[]) => unknown>;
  const pdf = (name = "board.pdf", size = 10) => ({ name, size, type: "application/pdf" }) as File;

  /** A stand-in for the panel: the real ask/attach/send plumbing, a recorded composer. */
  function panel(agent = true) {
    const sent: unknown[] = [];
    const toast = vi.fn();
    const self: Record<string, unknown> = {
      state: { modes: { agent } },
      channel: "main",
      mode: "agent",
      files: [] as unknown[],
      el: { hidden: true },
      toBottom: false,
      host: { toast },
      setChannel(c: string) { self.channel = c; self.files = []; },
      setMode: vi.fn(),
      renderFiles: vi.fn(),
      text: "",
      chip: undefined as string | undefined,
      setPieces(p: string[], skill?: string) { self.text = p.join(""); self.chip = skill; },
      async send() {
        const out = await sendMock({ text: self.text, channel: self.channel as string, ...(self.chip ? { skill: self.chip as string } : {}), ...((self.files as { name: string }[]).length ? { attachments: (self.files as { name: string }[]).map((f) => f.name) } : {}) } as never);
        sent.push(out);
      },
    };
    self.attach = proto.attach.bind(self);
    const ask = (text: string, opts?: object) => {
      const r = proto.ask.call(self, text, opts) as boolean;
      return r;
    };
    return { self, ask, sent, toast };
  }
  const flush = () => new Promise((r) => setTimeout(r, 0));

  const setup = () => {
    attachMock.mockReset(); sendMock.mockReset();
    attachMock.mockImplementation(async (_c, name) => ({ attachment: { name, type: "application/pdf", size: 10 } }) as never);
    sendMock.mockResolvedValue({ id: "m1" } as never);
    vi.stubGlobal("FileReader", class { result = "data:application/pdf;base64,QUJD"; onload: () => void = () => {}; onerror: () => void = () => {}; readAsDataURL() { queueMicrotask(() => this.onload()); } });
  };

  it("uploads a pdf to the new thread, then sends it with the skill", async () => {
    setup();
    const { self, ask } = panel();
    expect(ask("rebuild this", { newThread: true, files: [pdf()], skill: "rebuild-pdf" })).toBe(true);
    await flush();
    expect(attachMock).toHaveBeenCalledTimes(1);
    const [channel, name, data] = attachMock.mock.calls[0];
    expect(channel).toBe(self.channel);
    expect(channel).not.toBe("main");
    expect([name, data]).toEqual(["board.pdf", "QUJD"]);
    expect(sendMock).toHaveBeenCalledTimes(1);
    expect(sendMock.mock.calls[0][0]).toMatchObject({ text: "rebuild this", channel, skill: "rebuild-pdf", attachments: ["board.pdf"] });
    expect(attachMock.mock.invocationCallOrder[0]).toBeLessThan(sendMock.mock.invocationCallOrder[0]);
  });

  it("sends nothing when attachProblem rejects a file or the upload fails", async () => {
    setup();
    const a = panel();
    a.ask("x", { files: [pdf("notes.txt")], skill: "rebuild-pdf" });
    await flush();
    expect(attachMock).not.toHaveBeenCalled();
    expect(a.toast).toHaveBeenCalledWith(expect.stringContaining("notes.txt: only png, jpg and pdf"), true);
    attachMock.mockRejectedValueOnce(new Error("boom"));
    const b = panel();
    b.ask("x", { files: [pdf()], skill: "rebuild-pdf" });
    await flush();
    expect(b.toast).toHaveBeenCalledWith("board.pdf: boom", true);
    expect(sendMock).not.toHaveBeenCalled();
  });

  it("uploads nothing and returns false when the agent is not set up", async () => {
    setup();
    const { ask, toast } = panel(false);
    expect(ask("x", { files: [pdf()], skill: "rebuild-pdf" })).toBe(false);
    await flush();
    expect(toast).toHaveBeenCalledWith("The in-app agent needs a key: set one in ⚙ Settings", true);
    expect(attachMock).not.toHaveBeenCalled();
    expect(sendMock).not.toHaveBeenCalled();
  });

  it("without files or a skill sends the plain message as before", async () => {
    setup();
    const { ask } = panel();
    expect(ask("hello", { newThread: true })).toBe(true);
    await flush();
    expect(attachMock).not.toHaveBeenCalled();
    const body = sendMock.mock.calls[0][0] as Record<string, unknown>;
    expect(body).toMatchObject({ text: "hello" });
    expect(body).not.toHaveProperty("skill");
    expect(body).not.toHaveProperty("attachments");
  });
});
