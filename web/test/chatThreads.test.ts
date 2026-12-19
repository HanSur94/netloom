import { afterEach, describe, expect, it, vi } from "vitest";
import { chatArchive, chatDelete, chatRename } from "../src/api/client";
import {
  attachmentChips, attachProblem, conflictCard, ghostCard, newChatLabel, startView, renderText, sendBody, relativeTime, threadActions, threadName, threadEntries, turnNotice, versionControl, visibleRows,
} from "../src/app/chat";
import type { ChatRow } from "../src/api/types";

const row = (id: string, role: string, extra: Partial<ChatRow> = {}): ChatRow => ({ id, ts: "", role, text: id, ...extra });

describe("attachments", () => {
  it("accepts png, jpg and pdf up to 10 MB and names the reason otherwise", () => {
    expect(attachProblem({ name: "sketch.PNG", size: 2000 })).toBeNull();
    expect(attachProblem({ name: "a.jpeg", size: 1 })).toBeNull();
    expect(attachProblem({ name: "ds.pdf", size: 10 * 1024 * 1024 })).toBeNull();
    expect(attachProblem({ name: "notes.txt", size: 10 })).toContain("png, jpg and pdf");
    expect(attachProblem({ name: "big.pdf", size: 10 * 1024 * 1024 + 1 })).toContain("10 MB");
    expect(attachProblem({ name: "empty.png", size: 0 })).toContain("empty");
  });

  it("shows one chip per attachment, names as text, images as links to their thread", () => {
    const html = attachmentChips([
      { name: "sketch-ab12.png", type: "image/png", size: 10 },
      { name: "<img onerror=x>.pdf", type: "application/pdf", size: 10 },
    ], "0a1b2c3d");
    expect(html).toContain('href="/api/v1/chat/attachment?channel=0a1b2c3d&amp;name=sketch-ab12.png"');
    expect(html).toContain("image: sketch-ab12.png");
    expect(html).toContain("pdf: &lt;img onerror=x&gt;.pdf");
    expect(html).not.toContain("<img");
    expect(attachmentChips(undefined, "main")).toBe("");
    expect(attachmentChips([], "main")).toBe("");
  });

  it("travel with the message as stored names; a resend names the rewound message", () => {
    const msg = { text: "hi", channel: "main", scope: [], items: [] };
    expect(sendBody("agent", { ...msg, attachments: ["a.png"], resend_of: "aaaa0001" }, "small"))
      .toMatchObject({ attachments: ["a.png"], resend_of: "aaaa0001", mode: "agent" });
    expect(sendBody("agent", msg, "small")).not.toHaveProperty("resend_of");
    expect(sendBody("agent", msg, "small")).not.toHaveProperty("attachments");
  });
});

describe("datasheet links in replies", () => {
  it("turns a bare reference into a link with part and page", () => {
    const html = renderText("see datasheet:NE555DR#page=7 (page 7, Table 3)");
    expect(html).toContain('data-datasheet="NE555DR" data-page="7"');
    expect(html).toContain(">datasheet:NE555DR#page=7</a> (page 7, Table 3)");
  });

  it("shows the text of a markdown link and opens page 1 without #page", () => {
    const html = renderText("R1 is [page 7, Table 3](datasheet:NE555DR#page=7), also [the sheet](datasheet:LM317)");
    expect(html).toContain('data-datasheet="NE555DR" data-page="7"');
    expect(html).toContain(">page 7, Table 3</a>");
    expect(html).toContain('data-datasheet="LM317" data-page="1"');
    expect(html).not.toContain("](datasheet:");
  });

  it("decodes an encoded mpn and leaves code and junk alone", () => {
    expect(renderText("datasheet:TPS7A47-Q1.5%2B%2FA%23x#page=2")).toContain('data-datasheet="TPS7A47-Q1.5+/A#x" data-page="2"');
    expect(renderText("`datasheet:NE555DR#page=7`")).toBe('<code class="mono">datasheet:NE555DR#page=7</code>');
    for (const junk of ["datasheet: is ready", "datasheet:%3Cscript%3E#page=1", "[x](datasheet:%22onmouseover%3Dalert(1))", "datasheet:%ZZ"]) {
      const html = renderText(junk);
      expect(html).not.toContain("data-datasheet");
      expect(html).not.toContain("<script");
    }
    expect(renderText("https://example.com/a")).toContain('href="https://example.com/a"');
  });
});

describe("rewind and versions", () => {
  const rows = [
    row("m1", "user", { status: "superseded", group: "m1", version: 1, versions: 2, active: false }),
    row("m1", "agent", { status: "superseded" }),
    row("m7", "user", { group: "m1", version: 2, versions: 2, active: true }),
    row("m7", "agent"),
  ];

  it("hides rewound turns and keeps the active version", () => {
    expect(visibleRows(rows).map((r) => `${r.role}:${r.id}`)).toEqual(["user:m7", "agent:m7"]);
    expect(visibleRows([row("a", "user"), row("a", "agent")])).toHaveLength(2);
  });

  it("keeps the newest version visible when none is active, so it can be restored", () => {
    const rewound = [row("m1", "user", { status: "superseded", group: "m1", version: 1, versions: 1, active: false }), row("m1", "agent", { status: "superseded" })];
    expect(visibleRows(rewound).map((r) => r.role)).toEqual(["user"]);
    const html = versionControl(rewound[0]);
    expect(html).toContain("rewound");
    expect(html).toContain('data-message="m1" data-version="1"');
  });

  it("shows `2 / 2` with previous enabled and next disabled", () => {
    const html = versionControl(rows[2]);
    expect(html).toContain("<span>2 / 2</span>");
    expect(html).toMatch(/data-version="1" aria-label="Previous version"/);
    expect(html).toMatch(/data-version="3" disabled aria-label="Next version"/);
    expect(versionControl(row("x", "user"))).toBe("");
  });

  it("asks keep / undo / cancel when other edits were made, escaped", () => {
    const html = conflictCard({
      kind: "interleaved", message: "2 edit(s) <b>",
      edits: [{ file: "a.kicad_sch", op: "add-label", seq: 4 }],
      choices: [{ id: "keep", label: "Keep my edits" }, { id: "include", label: "Undo them too" }],
    });
    expect(html).toContain('data-conflict="keep">Keep my edits');
    expect(html).toContain('data-conflict="include">Undo them too');
    expect(html).toContain('data-conflict="cancel"');
    expect(html).toContain("2 edit(s) &lt;b&gt;");
    expect(html).toContain("add-label: a.kicad_sch");
  });
});

describe("parallel threads", () => {
  it("marks busy and queued threads in the picker entries and leaves idle ones unmarked", () => {
    const cs = [t("main", "Main chat"), t("0a1b2c3d", "Fix LED"), t("11223344", "Other")];
    const e = threadEntries(cs, "main", { main: "running", "0a1b2c3d": "queued" }, "");
    expect(e.map((x) => x.state)).toEqual(["running", "queued", null]);
    expect(e.map((x) => x.current)).toEqual([true, false, false]);
  });

  it("says queued only for the current thread's waiting turn", () => {
    expect(turnNotice({ main: "queued" }, "main")).toContain("Queued");
    expect(turnNotice({ main: "running" }, "main")).toBe("");
    expect(turnNotice({ other: "queued" }, "main")).toBe("");
    expect(turnNotice(undefined, "main")).toBe("");
  });

  it("a stale ghost offers Re-run and Dismiss, never Apply", () => {
    const base = { id: "g1", ts: "", kind: "sch", file: "a.kicad_sch", op: "move-items", class: "small" as const, reason: "move", ghost: {} };
    const stale = ghostCard({ ...base, status: "stale", stale_reason: "symbol <R1> was changed" });
    expect(stale).toContain('data-action="rerun"');
    expect(stale).toContain('data-action="dismiss"');
    expect(stale).not.toContain('data-action="apply"');
    expect(stale).toContain("symbol &lt;R1&gt; was changed");
    const pending = ghostCard({ ...base, status: "pending" });
    expect(pending).toContain('data-action="apply"');
    expect(pending).not.toContain("rerun");
    expect(ghostCard(base)).toBe(pending);
  });
});

describe("new chat", () => {
  it("labels the button with the platform shortcut", () => {
    expect(newChatLabel(true)).toBe("New chat (⌘⇧O)");
    expect(newChatLabel(false)).toBe("New chat (Ctrl+Shift+O)");
  });

  it("start view: a description and exactly three example prompts", () => {
    const html = startView();
    expect(html).toContain("ch-start");
    expect(html.match(/<button[^>]*data-prompt=/g)).toHaveLength(3);
    expect(html).not.toContain("No messages yet");
  });
});

const NOW = new Date("2026-05-01T12:00:00").getTime() / 1000;
function t(id: string, name: string, extra: Record<string, unknown> = {}) {
  return { id, label: id, count: 1, updated: null, last: "", name, last_activity: null, messages: 3, tokens: 1200, archived: false, ...extra };
}

describe("thread popover", () => {
  it("formats relative time compactly", () => {
    const at = (secs: number) => new Date((NOW - secs) * 1000).toISOString().slice(0, 19); // UTC text, parsed as local below
    const local = (secs: number) => { const d = new Date((NOW - secs) * 1000); const p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`; };
    void at;
    expect(relativeTime(local(10), NOW)).toBe("just now");
    expect(relativeTime(local(5 * 60), NOW)).toBe("5 min ago");
    expect(relativeTime(local(3 * 3600), NOW)).toBe("3 h ago");
    expect(relativeTime(local(2 * 86400), NOW)).toBe("2 d ago");
    expect(relativeTime(NOW - 300, NOW)).toBe("5 min ago"); // epoch seconds
    expect(relativeTime(null, NOW)).toBe("");
    expect(relativeTime("not a date", NOW)).toBe("");
    expect(relativeTime(NOW + 500, NOW)).toBe("just now"); // clock skew
  });

  it("filters by name, case-insensitively, and never lists archived threads", () => {
    const cs = [t("main", "Main chat"), t("a", "Route the LED net"), t("b", "led driver", { archived: true }), t("c", "Power")];
    expect(threadEntries(cs, "main", {}, "").map((x) => x.id)).toEqual(["main", "a", "c"]);
    expect(threadEntries(cs, "main", {}, "LED").map((x) => x.id)).toEqual(["a"]);
    expect(threadEntries(cs, "main", {}, "  pow ").map((x) => x.id)).toEqual(["c"]);
    expect(threadEntries(cs, "main", {}, "zzz")).toEqual([]);
  });

  it("entries carry name, counts and tokens", () => {
    const [e] = threadEntries([t("a", "Fix", { messages: 7, tokens: 1500 })], "a", {}, "");
    expect(e).toMatchObject({ name: "Fix", messages: 7, tokens: 1500, current: true });
  });

  it("names never contain the thread id, also for a new unsaved or older-server thread", () => {
    expect(threadName([], "0a1b2c3d")).toBe("New chat");
    expect(threadName([t("0a1b2c3d", "Fix LED")], "0a1b2c3d")).toBe("Fix LED");
    expect(threadName([{ id: "0a1b2c3d", label: "0a1b2c3d", count: 0, updated: null, last: "" }], "0a1b2c3d")).toBe("New chat");
    expect(threadName([{ id: "main", label: "main", count: 0, updated: null, last: "" }], "main")).toBe("Main chat");
    const e = threadEntries([{ id: "0a1b2c3d", label: "0a1b2c3d", count: 0, updated: null, last: "" }], "0a1b2c3d", {}, "");
    expect(JSON.stringify(e.map((x) => x.name))).not.toContain("0a1b2c3d");
  });
});

describe("thread actions", () => {
  afterEach(() => vi.unstubAllGlobals());
  const sent = () => {
    const f = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ ok: true }) }));
    vi.stubGlobal("fetch", f);
    return f as unknown as ReturnType<typeof vi.fn>;
  };
  const call = (f: ReturnType<typeof vi.fn>) => [f.mock.calls[0][0], JSON.parse(f.mock.calls[0][1].body)];

  it("rename posts the channel and the new name", async () => {
    const f = sent();
    await chatRename("ab12", "Power stage");
    expect(call(f)).toEqual(["/api/v1/chat/rename", { channel: "ab12", name: "Power stage" }]);
  });

  it("archive posts the channel and the archived flag", async () => {
    const f = sent();
    await chatArchive("ab12", true);
    expect(call(f)).toEqual(["/api/v1/chat/archive", { channel: "ab12", archived: true }]);
  });

  it("delete posts the channel", async () => {
    const f = sent();
    await chatDelete("ab12");
    expect(call(f)).toEqual(["/api/v1/chat/delete", { channel: "ab12" }]);
  });

  it("the main thread can only be renamed", () => {
    expect(threadActions("main")).toEqual({ rename: true, archive: false, delete: false });
    expect(threadActions("ab12")).toEqual({ rename: true, archive: true, delete: true });
  });
});

describe("relativeTime with the server clock-only stamp", () => {
  const now = new Date(2026, 11, 6, 12, 0, 0).getTime() / 1000;
  it("reads HH:MM:SS as today, or yesterday when it lies ahead", () => {
    expect(relativeTime("11:55:00", now)).toBe("5 min ago");
    expect(relativeTime("11:59:50", now)).toBe("just now");
    expect(relativeTime("23:00:00", now)).toBe("13 h ago");
  });
});
