import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { chromeNote, chromeRowsHtml, canvasNote, effectiveChromeColour, fabChoiceHint, fabChoiceRow, nextFabChoice, accentNote, activePreset, cacheEmptiedText, cacheErrorText, themeHint, discoveryView, LatestOnly, nextModel, statusLine } from "../src/app/settings";
import type { SettingsState } from "../src/api/client";

const state = (over: Partial<SettingsState> = {}): SettingsState => ({
  ok: true, backend: "agent", harness: "native", model: "", base_url: "", provider: "deepseek",
  providers: [
    { id: "deepseek", label: "DeepSeek", base_url: "https://api.deepseek.com/v1", models: ["deepseek-chat"] },
    { id: "ollama", label: "Ollama (local, no key)", base_url: "http://localhost:11434/v1", models: [], keyless: true },
  ],
  key_set: false, key_hint: "", source: null, agent_ready: false, models: [], ...over,
});

describe("discovery view", () => {
  it("lists the installed models", () => {
    expect(discoveryView({ ok: true, reachable: true, models: ["llama3", "qwen"] })).toEqual({ models: ["llama3", "qwen"], note: "" });
  });

  it("shows the server's sentence and an empty list when nothing answers", () => {
    const v = discoveryView({ ok: false, reachable: false, error: "No server answered at http://localhost:11434/v1 — is Ollama running?" });
    expect(v).toEqual({ models: [], note: "No server answered at http://localhost:11434/v1 — is Ollama running?" });
  });

  it("falls back to a plain sentence, never raw error text", () => {
    const v = discoveryView({ ok: false });
    expect(v.models).toEqual([]);
    expect(v.note).not.toMatch(/Error|undefined|at \w+\./);
    expect(v.note.length).toBeGreaterThan(10);
  });
});

describe("model choice", () => {
  it("fills an empty field with the first model", () => {
    expect(nextModel("", ["llama3", "qwen"])).toBe("llama3");
  });
  it("replaces another provider's model", () => {
    expect(nextModel("deepseek-chat", ["llama3"])).toBe("llama3");
  });
  it("keeps an installed model", () => {
    expect(nextModel("qwen", ["llama3", "qwen"])).toBe("qwen");
  });
  it("leaves the field alone when nothing is listed", () => {
    expect(nextModel("x", [])).toBe("x");
  });
});

describe("late answers", () => {
  it("accepts only the latest request", () => {
    const g = new LatestOnly();
    const a = g.next();
    const b = g.next();
    expect(g.current(a)).toBe(false);
    expect(g.current(b)).toBe(true);
    g.next();                            // switching to a hosted provider cancels too
    expect(g.current(b)).toBe(false);
  });
});

describe("status line", () => {
  it("never asks a local provider for a key", () => {
    expect(statusLine(state(), "ollama")).not.toMatch(/API key/);
    expect(statusLine(state(), "ollama")).toMatch(/no key/i);
  });
  it("keeps the hint for a hosted provider", () => {
    expect(statusLine(state(), "deepseek")).toBe("needs an API key for this provider");
  });
  it("says whether Codex is ready, missing or signed out", () => {
    const base = state();
    const missing = { ...base, harnesses: { native: true, deepagents: false, claude: false, codex: false } };
    expect(statusLine(missing, "codex")).toMatch(/not installed.*NETLOOM_CODEX_CLI/);
    const out = { ...base, harnesses: { native: true, deepagents: false, claude: false, codex: true }, codex_login: { logged_in: false, method: "" } };
    expect(statusLine(out, "codex")).toMatch(/not signed in.*codex login/);
    const ready = { ...out, codex_login: { logged_in: true, method: "chatgpt" } };
    expect(statusLine(ready, "codex")).toMatch(/Codex CLI with this project's EDA tools only.*staged/);
  });
});

import { claudeLimitRows, claudeLimitValues, searxngVisible, webAccessRows, webNotice, webValues } from "../src/app/settings";
import type { WebAccess } from "../src/api/client";

describe("Claude Code usage-limit settings", () => {
  it("shows threshold and token budget, hidden unless the provider is claude", () => {
    const st = state({ limit_threshold: 85, token_budget: 1500000 });
    const shown = claudeLimitRows(st, true);
    expect(shown).toContain('name="limit_threshold"');
    expect(shown).toContain('value="85"');
    expect(shown).toContain('name="token_budget"');
    expect(shown).toContain('value="1500000"');
    expect(shown).not.toContain(" hidden");
    expect(claudeLimitRows(st, false)).toContain(" hidden");
  });
  it("sends numbers, and nothing for a blank or non-numeric field", () => {
    const read = (m: Record<string, string>) => (n: string) => m[n] ?? "";
    expect(claudeLimitValues(read({ limit_threshold: "80", token_budget: "0" }))).toEqual({ limit_threshold: 80, token_budget: 0 });
    expect(claudeLimitValues(read({ limit_threshold: "", token_budget: "x", cost_budget: " " }))).toEqual({});
  });
  it("renders cost_budget from the state, 0 when missing, with neutral labels", () => {
    const shown = claudeLimitRows(state({ cost_budget: 12.5 }), false);
    expect(shown).toContain("Cost budget (USD, 0 = none)");
    expect(shown).toMatch(/name="cost_budget" type="number" min="0" step="0.01" value="12.5"/);
    expect(claudeLimitRows(state(), false)).toMatch(/name="cost_budget"[^>]*value="0"/);
    expect(shown.split("data-budget").slice(1).join("")).not.toMatch(/Claude Code|CLI/);
  });
  it("shows the budget rows for a keyed provider but not the pause row, and none for Codex", () => {
    const rows = (html: string) => html.split("</label>").filter((r) => r.trim());
    const head = (r: string) => r.split(">")[0];
    const keyed = rows(claudeLimitRows(state(), false, true));
    expect(keyed.filter((r) => / hidden/.test(head(r))).length).toBe(1);
    expect(head(keyed.find((r) => r.includes("limit_threshold"))!)).toContain("hidden");
    expect(rows(claudeLimitRows(state(), false, false)).every((r) => / hidden/.test(head(r)))).toBe(true);
  });
  it("puts token and cost budget in a keyed patch, without the pause threshold", () => {
    const read = (m: Record<string, string>) => (n: string) => m[n] ?? "";
    const m = { limit_threshold: "80", token_budget: "5", cost_budget: "1.25" };
    expect(claudeLimitValues(read(m), false)).toEqual({ token_budget: 5, cost_budget: 1.25 });
    expect(claudeLimitValues(read(m))).toEqual({ limit_threshold: 80, token_budget: 5, cost_budget: 1.25 });
  });
});

import { longThreadRow, longThreadValue } from "../src/app/settings";

describe("Long-thread token threshold", () => {
  it("is pre-filled from the saved value and empty when off or unset", () => {
    expect(longThreadRow(state({ long_thread_tokens: 150000 }))).toContain('name="long_thread_tokens"');
    expect(longThreadRow(state({ long_thread_tokens: 150000 }))).toContain('value="150000"');
    expect(longThreadRow(state({ long_thread_tokens: "off" }))).toContain('value=""');
    expect(longThreadRow(state({ long_thread_tokens: null }))).toContain('value=""');
    expect(longThreadRow(state())).toContain('value=""');
  });
  it("sends a positive whole number, null for an empty field, and rejects the rest", () => {
    expect(longThreadValue("200000")).toEqual({ value: 200000 });
    expect(longThreadValue(" 5 ")).toEqual({ value: 5 });
    expect(longThreadValue("")).toEqual({ value: null });
    for (const bad of ["abc", "0", "-3", "1.5"]) expect(longThreadValue(bad)).toHaveProperty("error");
  });
});

import { skillFoldersRow, skillFoldersValue } from "../src/app/settings";

describe("Extra skill folders", () => {
  it("shows a row with the stored folders, one per line", () => {
    const html = skillFoldersRow(state({ extra_skill_folders: ["~/skills", "/opt/team <skills>"] }));
    expect(html).toContain("Extra skill folders");
    expect(html).toContain('name="extra_skill_folders"');
    expect(html).toContain("~/skills\n/opt/team &lt;skills&gt;");
    expect(skillFoldersRow(state())).toContain("Extra skill folders");
  });
  it("sends the edited lines as a list, without blanks", () => {
    expect(skillFoldersValue(" ~/a \n\n/b\r\n  \n")).toEqual(["~/a", "/b"]);
    expect(skillFoldersValue("")).toEqual([]);
  });
});

describe("web access section", () => {
  const web = (over: Partial<WebAccess> = {}): WebAccess => ({
    enabled: true, search_provider: "none", searxng_url: "", key_set: false, key_hint: "", key_source: null, ...over,
  });
  const read = (m: Record<string, string>) => (n: string) => m[n] ?? "";

  it("shows the unavailable notice with no provider or no key, never with both", () => {
    expect(webNotice(web())).toMatch(/only the Claude Code harness/i);
    expect(webNotice(web())).toMatch(/reading/i);
    expect(webNotice(web({ search_provider: "brave" }))).toMatch(/only the Claude Code harness/i);
    expect(webNotice(web({ key_set: true }))).toMatch(/only the Claude Code harness/i);
    expect(webNotice(web({ search_provider: "brave", key_set: true, key_hint: "…abcd" }))).toBe("");
    expect(webAccessRows(web())).toContain("data-webnotice");
    expect(webAccessRows(web({ search_provider: "brave", key_set: true }))).not.toMatch(/only the Claude Code harness/i);
  });

  it("renders the SearXNG URL field only for searxng", () => {
    expect(webAccessRows(web({ search_provider: "brave" }))).not.toContain('name="web_searxng_url"');
    expect(webAccessRows(web({ search_provider: "searxng", searxng_url: "http://localhost:8080" }))).toContain('name="web_searxng_url"');
    expect(searxngVisible("searxng")).toBe(true);
    expect(searxngVisible("tavily")).toBe(false);
  });

  it("offers all providers and the on/off switch", () => {
    for (const p of ["none", "brave", "tavily", "searxng"]) expect(webAccessRows(web())).toContain(`value="${p}"`);
    expect(webAccessRows(web())).toMatch(/name="web_enabled"[^>]*checked/);
    expect(webAccessRows(web({ enabled: false }))).not.toMatch(/name="web_enabled"[^>]*checked/);
  });

  it("never renders the key: empty password field, hint only", () => {
    const html = webAccessRows(web({ search_provider: "brave", key_set: true, key_hint: "…wxyz", key_source: "settings" }));
    expect(html).toMatch(/name="web_key" type="password"[^>]*placeholder="[^"]*wxyz"/);
    expect(html).not.toMatch(/name="web_key"[^>]*\svalue=/);
    expect(html).toContain('data-act="clear-web-key"');
    expect(webAccessRows(web())).not.toContain('data-act="clear-web-key"');
  });

  it("builds the patch: key only when typed, URL only for searxng", () => {
    expect(webValues(read({ web_provider: "brave", web_key: " ", web_searxng_url: "http://x" }), true))
      .toEqual({ enabled: true, search_provider: "brave" });
    expect(webValues(read({ web_provider: "tavily", web_key: " k1 " }), false))
      .toEqual({ enabled: false, search_provider: "tavily", search_key: "k1" });
    expect(webValues(read({ web_provider: "searxng", web_searxng_url: " http://s:8080 " }), true))
      .toEqual({ enabled: true, search_provider: "searxng", searxng_url: "http://s:8080" });
  });
});

import { skillFolders } from "../src/app/settings";
describe("skillFolders", () => {
  it("is one folder per line without blanks", () => {
    expect(skillFolders(" /tmp/x/myskills \n\n~/s\n")).toEqual(["/tmp/x/myskills", "~/s"]);
    expect(skillFolders("")).toEqual([]);
  });
});

describe("appearance helpers", () => {
  it("marks Default for no accent, the preset for its colour, none for a custom colour", () => {
    expect(activePreset(null)).toBe(0);
    expect(activePreset("#00897b")).toBe(1);
    expect(activePreset("#123456")).toBe(-1);
  });

  it("shows the system hint only while Auto is chosen", () => {
    expect(themeHint("auto", true)).toBe("follows the system: dark now");
    expect(themeHint("auto", false)).toBe("follows the system: light now");
    expect(themeHint("dark", true)).toBe("");
  });

  it("says in plain words when a colour was adjusted or rejected", () => {
    expect(accentNote(null).bad).toBe(false);
    expect(accentNote("#c2410c").text).toMatch(/^Custom colour #c2410c: button text is white on it \(\d\.\d:1\)\.$/);
    expect(accentNote("#737373", "#777777").text).toBe("#777777 was adjusted to #737373 so button text stays readable.");
    expect(accentNote("#00897b", "#00897b", "Enter a colour as hex.")).toEqual({ text: "Enter a colour as hex.", bad: true });
  });

  it("accent note no longer claims the canvases stay as they are", () => {
    expect(accentNote(null).text).toBe("Applies at once and is kept in this browser.");
  });
});

describe("chrome colour rows", () => {
  it("prefers the stored colour, else the computed default as #rrggbb", () => {
    expect(effectiveChromeColour("#ABCDEF", "#000000")).toBe("#abcdef");
    expect(effectiveChromeColour(undefined, "#0E1014")).toBe("#0e1014");
    expect(effectiveChromeColour(undefined, "rgb(14, 16, 20)")).toBe("#0e1014");
    expect(effectiveChromeColour(undefined, " #fc0 ")).toBe("#ffcc00");
  });
  it("renders four labelled rows", () => {
    const h = chromeRowsHtml();
    for (const n of ["chrome_bg", "chrome_surface", "chrome_surface2", "chrome_t1"]) expect(h).toContain(`name="${n}"`);
    for (const l of ["Background", "Surface", "Surface 2", "Text"]) expect(h).toContain(`<span>${l}</span>`);
    expect(h).toContain('aria-label="Surface 2 colour"');
  });
  it("names the mode in the notes and shows a refusal as bad", () => {
    expect(chromeNote(true)).toEqual({ text: "Colours for dark mode, kept in this browser. Light mode keeps its own.", bad: false });
    expect(chromeNote(false).text).toMatch(/^Colours for light mode/);
    expect(chromeNote(true, "too dark")).toEqual({ text: "too dark", bad: true });
    expect(canvasNote(false)).toEqual({ text: "Schematic and PCB colours for light mode. Import a colour theme file from KiCad to change them.", bad: false });
    expect(canvasNote(true, "Not a KiCad colour theme")).toEqual({ text: "Not a KiCad colour theme", bad: true });
  });
});

import { tabbable } from "../src/app/settings";
describe("focus-trap tabbable filter", () => {
  const el = (o: { hidden?: boolean; disabled?: boolean; tabindex?: string; inert?: boolean } = {}) => ({
    hidden: !!o.hidden, disabled: o.disabled,
    getAttribute: (k: string) => (k === "tabindex" ? (o.tabindex ?? null) : null),
    closest: (sel: string) => (sel === "[inert]" && o.inert ? {} : null),
  }) as never;
  it("accepts a plain control", () => expect(tabbable(el())).toBe(true));
  it("skips tabindex=-1 (the colour input)", () => expect(tabbable(el({ tabindex: "-1" }))).toBe(false));
  it("skips controls inside an inert preview", () => expect(tabbable(el({ inert: true }))).toBe(false));
  it("skips hidden and disabled controls", () => {
    expect(tabbable(el({ hidden: true }))).toBe(false);
    expect(tabbable(el({ disabled: true }))).toBe(false);
  });
});

describe("BoardRepo cache result", () => {
  const r = (files: number, bytes: number, closed_preview = false) => ({ ok: true, files, bytes, closed_preview });
  it("reports files and size", () => {
    expect(cacheEmptiedText(r(12, 3.4 * 1024 * 1024))).toBe("Emptied the BoardRepo cache: 12 files, 3.4 MB.");
  });
  it("says 1 file and uses bytes below 1 kB", () => {
    expect(cacheEmptiedText(r(1, 512))).toBe("Emptied the BoardRepo cache: 1 file, 512 B.");
    expect(cacheEmptiedText(r(0, 0))).toBe("Emptied the BoardRepo cache: 0 files, 0 B.");
  });
  it("uses one decimal from kB up", () => {
    expect(cacheEmptiedText(r(2, 1536))).toContain("1.5 kB");
    expect(cacheEmptiedText(r(2, 2 * 1024 ** 3))).toContain("2.0 GB");
  });
  it("adds that the preview was closed", () => {
    expect(cacheEmptiedText(r(3, 2048, true))).toBe("Emptied the BoardRepo cache: 3 files, 2.0 kB. The open preview was closed.");
  });
  it("turns errors into readable words", () => {
    expect(cacheErrorText(new ApiError(409, "x", "busy"))).toBe("Could not empty the BoardRepo cache: a clone is still running. Try again when it has finished.");
    expect(cacheErrorText(new ApiError(500, "disk is full"))).toBe("Could not empty the BoardRepo cache: disk is full");
  });
});

describe("fab house choice", () => {
  const checked = (h: string) => /data-fab="(\w+)"[^>]*aria-checked="true"/.exec(h)?.[1];
  it("shows the stored choice as the checked segment, default Other", () => {
    expect(checked(fabChoiceRow("oshpark"))).toBe("oshpark");
    expect(checked(fabChoiceRow("other"))).toBe("other");
    expect(checked(fabChoiceRow(undefined))).toBe("other");
  });
  it("the hint names what the choice does", () => {
    expect(fabChoiceHint("oshpark")).toContain("uploads the fab package to OSH Park after you confirm");
    expect(fabChoiceHint("other")).toContain("Send to quote shows the fab ZIP in Finder");
  });
  it("arrow keys move the choice", () => {
    expect(nextFabChoice("other", "ArrowLeft")).toBe("oshpark");
    expect(nextFabChoice("oshpark", "ArrowRight")).toBe("other");
    expect(nextFabChoice("oshpark", "a")).toBe("oshpark");
  });
});

const saveSettingsMock = vi.hoisted(() => vi.fn());
vi.mock("../src/api/client", async (orig) => ({ ...(await orig<typeof import("../src/api/client")>()), saveSettings: saveSettingsMock }));
import { clearMouserKey, mouserRows, mouserValues } from "../src/app/settings";

describe("Mouser API key row", () => {
  const read = (m: Record<string, string>) => (n: string) => m[n] ?? "";
  const set = { key_set: true, key_hint: "…wxyz", key_source: "settings" as const };

  it("says 'not set' without state or with key_set false, and has no remove button", () => {
    for (const m of [undefined, { key_set: false, key_hint: "", key_source: null }]) {
      const html = mouserRows(m);
      expect(html).toContain("Mouser API key");
      expect(html).toContain('placeholder="not set"');
      expect(html).not.toContain("clear-mouser-key");
    }
  });

  it("shows the hint for a key saved in Settings, with the remove button, never the key", () => {
    const html = mouserRows(set);
    expect(html).toContain('placeholder="saved ····wxyz"');
    expect(html).toContain('data-act="clear-mouser-key"');
    expect(html).toContain("Remove Mouser key");
    expect(html).toMatch(/name="mouser_key" type="password"/);
    expect(html).not.toMatch(/name="mouser_key"[^>]*\svalue=/);
  });

  it("names MOUSER_API_KEY for an env key and offers no remove button", () => {
    const html = mouserRows({ key_set: true, key_hint: "…q7r2", key_source: "env" });
    expect(html).toContain('placeholder="saved ····q7r2 (from MOUSER_API_KEY)"');
    expect(html).not.toContain("clear-mouser-key");
  });

  it("puts the patch field only for a typed key, trimmed", () => {
    expect(mouserValues(read({ mouser_key: " k1 " }))).toEqual({ mouser_key: "k1" });
    expect(mouserValues(read({ mouser_key: "" }))).toEqual({});
    expect(mouserValues(read({ mouser_key: "  " }))).toEqual({});
  });

  it("clears with mouser_key '' and returns the state for the re-render", async () => {
    saveSettingsMock.mockResolvedValue(state({ mouser: { key_set: false, key_hint: "", key_source: null } }));
    const st = await clearMouserKey();
    expect(saveSettingsMock).toHaveBeenCalledWith({ mouser_key: "" });
    expect(mouserRows(st.mouser)).toContain('placeholder="not set"');
  });
});
