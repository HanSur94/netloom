// Settings dialog: the in-app agent's backend, model provider, model and key.
// A provider is a preset for an OpenAI-compatible endpoint, or "claude": the
// user's Claude subscription through Claude Code, which stores no key here.
// The key is write-only — the server answers with a 4-character hint only.

import { ApiError, FabChoice, boardRepoCacheClear, discoverModels, getSettings, saveSettings, testSettings, ModelsResult, SettingsState, WebAccess, MouserKey } from "../api/client";
import { ACCENT_PRESETS, contrast, currentAccent, onAccentChange, onAccentText, setAccent } from "../ui/accent";
import { ChromeVar, currentChromeColours, importKiCadTheme, onCustomThemeChange, resetCanvasColours, resetChromeColours, setChromeColour } from "../ui/customTheme";
import { isDark, onThemeChange, setThemeMode, themeMode, ThemeMode } from "../ui/themeMode";
import { keyLabel, quickKeyProblem, setQuickKeys, QuickKey } from "./quickPlace";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** What the dialog shows for a model-discovery answer: the list and one plain sentence (empty when all is well). */
export function discoveryView(res: ModelsResult): { models: string[]; note: string } {
  if (res.ok && res.models) {
    return { models: res.models, note: res.models.length ? "" : "The server answers but has no model installed yet." };
  }
  return { models: [], note: res.error || "No model server answered — is it running?" };
}

/** Keep the model if the server has it; otherwise (empty, or another provider's) take the first one. */
export function nextModel(current: string, installed: string[]): string {
  if (!installed.length || installed.includes(current.trim())) return current;
  return installed[0];
}

/** Tickets for async answers: only the newest request may still write into the dialog. */
/** True when Tab can really land on the element: not hidden, disabled, tabindex=-1 or inside an inert subtree. */
export function tabbable(n: Pick<HTMLElement, "hidden" | "getAttribute" | "closest"> & { disabled?: boolean }): boolean {
  if (n.hidden || n.disabled) return false;
  const ti = n.getAttribute("tabindex");
  if (ti !== null && Number(ti) < 0) return false;
  return !n.closest("[inert]");
}

export class LatestOnly {
  private n = 0;
  next(): number {
    return ++this.n;
  }
  current(ticket: number): boolean {
    return ticket === this.n;
  }
}

/** One line under the fields: is this provider ready to answer? */
export function statusLine(st: SettingsState | null, id: string): string {
  if (!st) return "";
  if (id === "claude") {
    if (st.harnesses?.claude === false) return "Claude Code is not installed on this machine (or set NETLOOM_CLAUDE_CLI)";
    const who = st.claude_login;
    if (who?.logged_in === false) return "Claude Code is installed but not signed in — run “claude auth login” in a terminal";
    const plan = who?.logged_in ? `signed in${who.plan ? `, ${who.plan} plan` : ""}, ` : "";
    return `${plan}each turn runs through Claude Code with this project's EDA tools only and counts against your Claude usage; edits are staged for your Apply`;
  }
  if (id === "codex") {
    if (st.harnesses?.codex === false) return "Codex is not installed on this machine (or set NETLOOM_CODEX_CLI)";
    if (st.codex_login?.logged_in === false) return "Codex is installed but not signed in — run “codex login” in a terminal";
    return "each turn runs through your Codex CLI with this project's EDA tools only; edits are staged for your Apply";
  }
  if (id === st.provider && st.agent_ready) return `ready, source: ${st.source ?? "settings"}`;
  if (st.providers?.find((p) => p.id === id)?.keyless) return "local server — no key needed";
  return "needs an API key for this provider";
}

const THEME_CHOICES: [ThemeMode, string][] = [["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]];
const DEFAULT_NOTE = "Applies at once and is kept in this browser.";

/** Index of the preset that matches the accent (Default for none), or -1 for a custom colour. */
export function activePreset(accent: string | null): number {
  return ACCENT_PRESETS.findIndex((p) => p.color === accent);
}

/** The hint after the theme segments: only while Auto is chosen. */
export function themeHint(mode: ThemeMode, dark: boolean): string {
  return mode === "auto" ? `follows the system: ${dark ? "dark" : "light"} now` : "";
}

/** The note under the preview. `picked` is the colour the user chose, `accent` what is now in effect. */
export function accentNote(accent: string | null, picked: string | null = accent, rejection = ""): { text: string; bad: boolean } {
  if (rejection) return { text: rejection, bad: true };
  if (accent === null || activePreset(accent) >= 0) return { text: DEFAULT_NOTE, bad: false };
  if (picked && picked.toLowerCase() !== accent) return { text: `${picked.toLowerCase()} was adjusted to ${accent} so button text stays readable.`, bad: false };
  const text = onAccentText(accent);
  return { text: `Custom colour ${accent}: button text is ${text === "#ffffff" ? "white" : "dark"} on it (${contrast(accent, text).toFixed(1)}:1).`, bad: false };
}

const CHROME_ROWS: [ChromeVar, string, string, string][] = [
  ["--bg", "chrome_bg", "Background", "Background colour"],
  ["--surface", "chrome_surface", "Surface", "Surface colour"],
  ["--surface2", "chrome_surface2", "Surface 2", "Surface 2 colour"],
  ["--t1", "chrome_t1", "Text", "Text colour"],
];

/** The colour shown for a chrome variable: the stored one, else the theme's own default, as #rrggbb. */
export function effectiveChromeColour(stored: string | undefined, computed: string): string {
  const raw = (stored ?? computed).trim().toLowerCase();
  const rgb = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/.exec(raw);
  if (rgb) return "#" + [1, 2, 3].map((i) => Math.min(255, Number(rgb[i])).toString(16).padStart(2, "0")).join("");
  const short = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/.exec(raw);
  return short ? `#${short[1]}${short[1]}${short[2]}${short[2]}${short[3]}${short[3]}` : raw;
}

/** The four colour rows of Settings > Appearance. */
export function chromeRowsHtml(): string {
  return CHROME_ROWS.map(([v, name, label, aria]) =>
    `<div class="row"><span>${label}</span><div class="ap-chrome"><input type="color" name="${name}" data-chrome="${v}" aria-label="${aria}"><code data-chrome-hex></code><span class="ap-tag" data-chrome-tag></span></div></div>`).join("");
}

/** The note under the colour rows: normal text, or the refusal reason. */
export function chromeNote(dark: boolean, rejection = ""): { text: string; bad: boolean } {
  if (rejection) return { text: rejection, bad: true };
  return { text: `Colours for ${dark ? "dark" : "light"} mode, kept in this browser. ${dark ? "Light" : "Dark"} mode keeps its own.`, bad: false };
}

/** The note under the canvas buttons: default text, or a refusal. */
export function canvasNote(dark: boolean, refusal = ""): { text: string; bad: boolean } {
  if (refusal) return { text: refusal, bad: true };
  return { text: `Schematic and PCB colours for ${dark ? "dark" : "light"} mode. Import a colour theme file from KiCad to change them.`, bad: false };
}

/** Bytes in human units: whole bytes, then one decimal from kB up. */
const sizeText = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["kB", "MB", "GB", "TB"];
  let v = bytes / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(1)} ${units[i]}`;
};

/** The line after emptying the BoardRepo cache. */
export function cacheEmptiedText(r: { files: number; bytes: number; closed_preview: boolean }): string {
  return `Emptied the BoardRepo cache: ${r.files} ${r.files === 1 ? "file" : "files"}, ${sizeText(r.bytes)}.${r.closed_preview ? " The open preview was closed." : ""}`;
}

/** The line when emptying failed: words, never the raw code. */
export function cacheErrorText(err: unknown): string {
  const busy = err instanceof ApiError && (err.code === "busy" || err.code === "clone_running");
  const why = busy ? "a clone is still running. Try again when it has finished." : err instanceof ApiError ? err.message : String(err);
  return `Could not empty the BoardRepo cache: ${why}`;
}

export interface SettingsHost {
  toast(text: string, bad?: boolean): void;
  /** Called after a successful save (the chat re-reads its mode). */
  saved(): void;
  /** The cache was emptied while a cached board was previewed: go back to the previous project. */
  previewClosed(): void;
}

/** The per-run budgets (tokens, US dollars) and, for Claude Code only, the usage-limit pause threshold. `budgets` is false for Codex, which has none. */
export function claudeLimitRows(st: SettingsState | null, claude: boolean, budgets = true): string {
  const hide = claude ? "" : " hidden";
  const hideBudget = budgets ? "" : " hidden";
  return `<label class="row" data-claude${hide}><span>Pause at usage (%)</span>
          <input name="limit_threshold" type="number" min="1" max="100" step="1" value="${esc(st?.limit_threshold ?? 90)}"
                 title="Claude Code hands off and pauses when this share of the subscription limit is used"></label>
        <label class="row" data-budget${hideBudget}><span>Token budget per run</span>
          <input name="token_budget" type="number" min="0" step="1" value="${esc(st?.token_budget ?? 2000000)}"
                 title="Most tokens one agent run may use; 0 = no budget"></label>
        <label class="row" data-budget${hideBudget}><span>Cost budget (USD, 0 = none)</span>
          <input name="cost_budget" type="number" min="0" step="0.01" value="${esc(st?.cost_budget ?? 0)}"
                 title="Most one agent run may cost, in US dollars; 0 = no budget"></label>`;
}

/** The numeric limit fields as the settings API wants them; a blank or non-numeric field is left out. The pause threshold is Claude Code's only. */
export function claudeLimitValues(read: (name: string) => string, claude = true): Record<string, number> {
  const out: Record<string, number> = {};
  for (const name of claude ? ["limit_threshold", "token_budget", "cost_budget"] : ["token_budget", "cost_budget"]) {
    const raw = read(name).trim();
    if (raw !== "" && Number.isFinite(Number(raw))) out[name] = Number(raw);
  }
  return out;
}

/** The long-thread token threshold row: a positive whole number, or empty for off. */
export function longThreadRow(st: SettingsState | null): string {
  const v = st?.long_thread_tokens;
  return `<label class="row"><span>Long-thread tokens</span>
          <input name="long_thread_tokens" type="number" min="1" step="1" value="${esc(typeof v === "number" ? v : "")}"
                 placeholder="off" title="Warn when a chat thread grows past this many tokens; empty = off"></label>`;
}

/** The threshold as the settings API wants it: a positive whole number, null for an empty field (off), or an error text. */
export function longThreadValue(raw: string): { value: number | null } | { error: string } {
  const t = raw.trim();
  if (t === "") return { value: null };
  const n = Number(t);
  if (!Number.isInteger(n) || n < 1) return { error: "Long-thread tokens must be a positive whole number, or empty (off)." };
  return { value: n };
}

const FAB_HINTS: Record<FabChoice, string> = {
  oshpark: "OSH Park: the quote dialog shows a price estimate and uploads the fab package to OSH Park after you confirm.",
  other: "Other: Send to quote shows the fab ZIP in Finder and opens the quote page below.",
};
const FAB_LABELS: Record<FabChoice, string> = { oshpark: "OSH Park", other: "Other" };

export const fabChoiceHint = (c: FabChoice) => FAB_HINTS[c];

/** Arrow keys move the choice between the two segments. */
export function nextFabChoice(c: FabChoice, key: string): FabChoice {
  if (key !== "ArrowLeft" && key !== "ArrowRight" && key !== "ArrowUp" && key !== "ArrowDown") return c;
  return c === "oshpark" ? "other" : "oshpark";
}

/** The "Fab house" row: a radio group of two segments and the hint for the chosen one. */
export function fabChoiceRow(stored: FabChoice | undefined): string {
  const c: FabChoice = stored === "oshpark" ? "oshpark" : "other";
  const seg = (id: FabChoice) =>
    `<button type="button" role="radio" class="${id === c ? "sel" : ""}" data-fab="${id}" aria-checked="${id === c}" tabindex="${id === c ? 0 : -1}">${FAB_LABELS[id]}</button>`;
  return `<div class="row"><span id="set-fab-label">Fab house</span>
          <div class="seg" role="radiogroup" aria-labelledby="set-fab-label" data-fab-choice>${seg("oshpark")}${seg("other")}</div></div>
        <p class="hint" data-fab-hint>${esc(FAB_HINTS[c])}</p>`;
}

/** The "Extra skill folders" row: one folder per line. */
export function skillFoldersRow(st: SettingsState | null): string {
  return `<label class="row"><span>Extra skill folders</span>
          <textarea name="extra_skill_folders" class="mono" rows="3" spellcheck="false" autocomplete="off"
                    placeholder="one folder per line, e.g. ~/my-skills">${esc((st?.extra_skill_folders ?? []).join("\n"))}</textarea></label>`;
}

/** The folders as the settings API wants them: one per non-blank line. */
export function skillFoldersValue(text: string): string[] {
  return text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
}

const WEB_PROVIDERS: [string, string][] = [["none", "None"], ["brave", "Brave Search"], ["tavily", "Tavily"], ["searxng", "SearXNG (self-hosted)"]];

/** The SearXNG URL is only asked for when SearXNG is the provider. */
export const searxngVisible = (provider: string): boolean => provider === "searxng";

/** The plain sentence shown while web search cannot work (empty when a provider and a key are set). */
export function webNotice(web: WebAccess | undefined): string {
  if (web && web.search_provider !== "none" && web.key_set) return "";
  return "No search provider and key are set: only the Claude Code harness can search the web, with its own search. Reading web pages still works.";
}

/** The Web access fieldset's rows. The key field is never filled: only the hint goes into its placeholder. */
export function webAccessRows(web: WebAccess | undefined): string {
  const w: WebAccess = web ?? { enabled: true, search_provider: "none", searxng_url: "", key_set: false, key_hint: "", key_source: null };
  const notice = webNotice(w);
  const keyText = w.key_set ? `saved ····${esc(w.key_hint.replace("…", ""))}${w.key_source === "env" ? " (from NETLOOM_SEARCH_API_KEY)" : ""}` : "not set";
  return `<label class="row"><span>Web access</span>
          <input name="web_enabled" type="checkbox"${w.enabled ? " checked" : ""} title="Let the agent read web pages and search the web"></label>
        <label class="row"><span>Search provider</span>
          <select name="web_provider">${WEB_PROVIDERS.map(([id, label]) =>
            `<option value="${id}"${id === w.search_provider ? " selected" : ""}>${label}</option>`).join("")}</select></label>
        ${searxngVisible(w.search_provider) ? `<label class="row" data-web-searxng><span>SearXNG URL</span>
          <input name="web_searxng_url" class="mono" spellcheck="false" autocomplete="off"
                 placeholder="http://localhost:8080" value="${esc(w.searxng_url)}"></label>` : ""}
        <label class="row"><span>Search key</span>
          <input name="web_key" type="password" class="mono" autocomplete="off" spellcheck="false"
                 placeholder="${keyText}"></label>
        ${notice ? `<p class="hint" data-webnotice>${esc(notice)}</p>` : ""}
        ${w.key_set ? `<div class="actions"><button class="btn" data-act="clear-web-key">Remove search key</button></div>` : ""}`;
}

/** The Mouser key row (and its remove button, only for a key saved in Settings). The key is never rendered: only the hint. */
export function mouserRows(mouser: MouserKey | undefined): string {
  const set = !!mouser?.key_set;
  const text = set ? `saved ····${esc((mouser?.key_hint ?? "").replace("…", ""))}${mouser?.key_source === "env" ? " (from MOUSER_API_KEY)" : ""}` : "not set";
  return `<label class="row"><span>Mouser API key</span>
          <input name="mouser_key" type="password" class="mono" autocomplete="off" spellcheck="false"
                 placeholder="${text}"></label>
        ${set && mouser?.key_source === "settings" ? `<div class="actions"><button class="btn" data-act="clear-mouser-key">Remove Mouser key</button></div>` : ""}`;
}

/** The Mouser part of the settings patch: a key only when one was typed (absent = keep). */
export function mouserValues(read: (name: string) => string): { mouser_key?: string } {
  const key = read("mouser_key").trim();
  return key ? { mouser_key: key } : {};
}

/** Removes the key stored in Settings; the returned state re-renders the row. */
export const clearMouserKey = (): Promise<SettingsState> => saveSettings({ mouser_key: "" });

/** The web part of the settings patch: a key only when one was typed (absent = keep), the URL only for SearXNG. */
/** The "Extra skill folders" textarea as a list: one folder per line, blanks dropped. */
export const skillFolders = (text: string): string[] => text.split("\n").map((l) => l.trim()).filter(Boolean);

export function webValues(read: (name: string) => string, enabled: boolean): Record<string, string | boolean> {
  const provider = read("web_provider");
  const out: Record<string, string | boolean> = { enabled, search_provider: provider };
  if (searxngVisible(provider)) out.searxng_url = read("web_searxng_url").trim();
  const key = read("web_key").trim();
  if (key) out.search_key = key;
  return out;
}

export class SettingsDialog {
  private el: HTMLElement;
  private state: SettingsState | null = null;
  private busy = false;
  private latest = new LatestOnly();

  constructor(parent: HTMLElement, private host: SettingsHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "settings";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg set" role="dialog" aria-modal="true" aria-label="Settings" tabindex="-1">
      <div class="dlg-head"><b>Settings</b><button class="x" data-close title="Close (Esc)">×</button></div>
      <div class="dlg-body"><div class="set-appearance"></div><div class="set-rest"></div></div>
    </div>`;
    this.buildAppearance();
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      if (e.target === this.el || (e.target as HTMLElement).dataset.close !== undefined) this.close();
    });
    // keys are caught on the document: render() replaces the focused input, so
    // an element-scoped listener would stop hearing Esc after a save
    document.addEventListener("keydown", (e) => {
      if (!this.isOpen) return;
      this.onKey(e);
    });
    this.el.addEventListener("click", (e) => void this.onClick(e));
    this.el.addEventListener("click", (e) => {
      const c = (e.target as HTMLElement).closest<HTMLElement>("[data-fab]")?.dataset.fab;
      if (c === "oshpark" || c === "other") this.setFabChoice(c);
    });
    this.el.addEventListener("keydown", (e) => {
      if (!(e.target as HTMLElement).closest("[data-fab]")) return;
      const cur = this.fabChoice();
      const next = nextFabChoice(cur, e.key);
      if (next === cur) return;
      e.preventDefault();
      this.setFabChoice(next, true);
    });
    onThemeChange(() => this.syncAppearance());
    onAccentChange(() => this.syncAppearance());
    onCustomThemeChange(() => this.syncAppearance());
    // picking a provider swaps the rows and fills in its preset at once, not
    // only after a save
    this.el.addEventListener("change", (e) => {
      const sel = e.target as HTMLSelectElement;
      if (sel.name === "provider") this.pickProvider(sel.value);
      if (sel.name === "web_provider") this.pickWebProvider(sel.value);
    });
  }

  private accentPick = { picked: null as string | null, rejection: "" };

  /** Rendered once: it needs no server data and must survive every render() of the rest. */
  private buildAppearance(): void {
    const host = this.el.querySelector(".set-appearance") as HTMLElement;
    host.innerHTML = `<fieldset data-appearance><legend>Appearance</legend>
        <div class="row"><span>Theme</span>
          <div class="ap-theme"><div class="seg" role="group" aria-label="Theme">${THEME_CHOICES.map(([id, label]) =>
            `<button type="button" data-theme-mode="${id}">${label}</button>`).join("")}</div>
            <span class="ap-hint" data-theme-hint></span></div></div>
        <div class="row"><span>Accent</span>
          <div class="ap-swatches" role="group" aria-label="Accent colour">${ACCENT_PRESETS.map((p, i) =>
            `<button type="button" class="ap-sw" data-swatch="${i}"><i class="ap-dot"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg></i><em>${esc(p.label)}</em></button>`).join("")}</div></div>
        <div class="row"><span></span>
          <div class="ap-custom">
            <button type="button" class="btn" data-custom><i class="ap-cdot"></i>Custom…</button>
            <code data-custom-hex></code>
            <button type="button" class="ap-reset" data-reset>Reset to default</button>
            <input type="color" name="accent_custom" class="ap-color" aria-label="Custom accent colour" tabindex="-1">
          </div></div>
        <div class="row"><span>Preview</span>
          <div class="ap-preview" aria-hidden="true" inert>
            <button type="button" class="btn primary" tabindex="-1">Place part</button>
            <span class="ap-item"><span class="mono">R12</span> <b>10 kΩ</b></span>
            <a class="ap-link">Open datasheet</a>
          </div></div>
        <p class="hint" data-accent-note></p>
        <hr class="ap-sep">
        ${chromeRowsHtml()}
        <p class="hint" data-chrome-note id="chrome-note" aria-live="polite"></p>
        <div class="actions"><button type="button" class="btn" data-chrome-reset>Reset colours</button></div>
        <hr class="ap-sep">
        <div class="row"><span>Canvas</span>
          <div class="actions ap-canvas-actions">
            <button type="button" class="btn" data-import><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/></svg>Import KiCad theme (.json)</button>
            <button type="button" class="btn" data-canvas-reset>Reset canvas colours</button>
            <input type="file" class="ap-file" accept=".json,application/json" tabindex="-1" aria-hidden="true" data-import-file>
          </div></div>
        <p class="hint" data-canvas-note aria-live="polite"></p>
      </fieldset>`;
    const colour = host.querySelector("input[name=accent_custom]") as HTMLInputElement;
    host.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const mode = t.closest<HTMLElement>("[data-theme-mode]")?.dataset.themeMode as ThemeMode | undefined;
      const sw = t.closest<HTMLElement>("[data-swatch]");
      if (mode) setThemeMode(mode);
      else if (sw) this.pickAccent(ACCENT_PRESETS[Number(sw.dataset.swatch)].color);
      else if (t.closest("[data-custom]")) {
        colour.value = currentAccent() ?? (isDark() ? "#5b9df5" : "#1565c0");
        if (colour.showPicker) colour.showPicker();
        else colour.click();
      } else if (t.closest("[data-reset]")) this.pickAccent(null);
      else if (t.closest("[data-chrome-reset]")) {
        this.chromeRejection = "";
        resetChromeColours();
      } else if (t.closest("[data-canvas-reset]")) {
        this.canvasRefusal = this.canvasImported = "";
        resetCanvasColours();
      } else if (t.closest("[data-import]")) {
        file.value = "";
        file.click();
      }
    });
    const file = host.querySelector("[data-import-file]") as HTMLInputElement;
    file.addEventListener("change", () => void this.importFile(file));
    host.querySelectorAll<HTMLInputElement>("input[data-chrome]").forEach((inp) => {
      const v = inp.dataset.chrome as ChromeVar;
      // Text applies on commit only, so passing unreadable values never flash the refusal
      inp.addEventListener(v === "--t1" ? "change" : "input", () => this.pickChrome(v, inp.value));
    });
    colour.addEventListener("input", () => this.pickAccent(colour.value));
    colour.addEventListener("change", () => this.pickAccent(colour.value));
    this.syncAppearance();
  }

  private chromeRejection = "";
  private canvasRefusal = "";
  private canvasImported = "";

  private pickChrome(v: ChromeVar, value: string): void {
    const res = setChromeColour(v, value);
    this.chromeRejection = res.ok ? "" : res.reason;
    // an accepted change re-syncs through onCustomThemeChange; a refusal does not notify
    if (!res.ok) this.syncAppearance();
  }

  private async importFile(input: HTMLInputElement): Promise<void> {
    const f = input.files?.[0];
    if (!f) return;
    let res: { ok: boolean; reason?: string };
    try {
      res = importKiCadTheme(await f.text());
    } catch {
      res = { ok: false, reason: "Not a KiCad colour theme" };
    }
    this.canvasRefusal = res.ok ? "" : (res.reason ?? "");
    this.canvasImported = res.ok ? f.name : "";
    this.syncAppearance();
  }

  private pickAccent(color: string | null): void {
    this.accentPick = { picked: color, rejection: "" };
    const res = setAccent(color);
    if (!res.ok) {
      this.accentPick.rejection = res.reason;
      this.syncAppearance();
    }
  }

  /** Make the controls show the theme and accent now in effect. */
  private syncAppearance(): void {
    const host = this.el.querySelector(".set-appearance") as HTMLElement;
    const mode = themeMode();
    host.querySelectorAll<HTMLElement>("[data-theme-mode]").forEach((b) => {
      const on = b.dataset.themeMode === mode;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-pressed", String(on));
    });
    (host.querySelector("[data-theme-hint]") as HTMLElement).textContent = themeHint(mode, isDark());
    const accent = currentAccent();
    const active = activePreset(accent);
    const defaultColor = isDark() ? "#5b9df5" : "#1565c0";
    host.querySelectorAll<HTMLElement>("[data-swatch]").forEach((b, i) => {
      const color = ACCENT_PRESETS[i].color ?? defaultColor;
      const name = `${ACCENT_PRESETS[i].label} ${color}`;
      b.classList.toggle("on", i === active);
      b.setAttribute("aria-pressed", String(i === active));
      b.setAttribute("aria-label", name);
      b.title = name;
      b.style.setProperty("--sw", color);
      b.style.setProperty("--sw-on", onAccentText(color));
    });
    const custom = accent !== null && active < 0;
    const cb = host.querySelector("[data-custom]") as HTMLElement;
    cb.classList.toggle("on", custom);
    cb.style.setProperty("--sw", accent ?? "transparent");
    (host.querySelector("[data-custom-hex]") as HTMLElement).textContent = custom ? accent : "";
    const note = accentNote(accent, this.accentPick.picked ?? accent, this.accentPick.rejection);
    const el = host.querySelector("[data-accent-note]") as HTMLElement;
    el.textContent = note.text;
    el.classList.toggle("bad", note.bad);
    this.syncChrome(host);
  }

  private syncChrome(host: HTMLElement): void {
    const stored = currentChromeColours();
    const root = document.documentElement;
    host.querySelectorAll<HTMLInputElement>("input[data-chrome]").forEach((inp) => {
      const v = inp.dataset.chrome as ChromeVar;
      let computed = "";
      if (!stored[v]) {
        // the stylesheet default, read with no inline override in place
        const inline = root.style.getPropertyValue(v);
        root.style.removeProperty(v);
        computed = getComputedStyle(root).getPropertyValue(v);
        if (inline) root.style.setProperty(v, inline);
      }
      const hex = effectiveChromeColour(stored[v], computed);
      inp.value = hex;
      const row = inp.closest(".ap-chrome") as HTMLElement;
      (row.querySelector("[data-chrome-hex]") as HTMLElement).textContent = hex;
      const tag = row.querySelector("[data-chrome-tag]") as HTMLElement;
      tag.textContent = stored[v] ? "custom" : "theme default";
      tag.classList.toggle("on", !!stored[v]);
      if (v === "--t1") {
        if (this.chromeRejection) {
          inp.setAttribute("aria-invalid", "true");
          inp.setAttribute("aria-describedby", "chrome-note");
        } else {
          inp.removeAttribute("aria-invalid");
          inp.removeAttribute("aria-describedby");
        }
      }
    });
    const dark = isDark();
    const cn = chromeNote(dark, this.chromeRejection);
    const el = host.querySelector("[data-chrome-note]") as HTMLElement;
    el.textContent = cn.text;
    el.classList.toggle("bad", cn.bad);
    const kn = canvasNote(dark, this.canvasRefusal);
    const ce = host.querySelector("[data-canvas-note]") as HTMLElement;
    if (this.canvasImported && !kn.bad) {
      const m = document.createElement("span");
      m.style.fontFamily = "var(--mono)";
      m.textContent = this.canvasImported;
      ce.replaceChildren("Imported ", m, ": schematic and PCB colours updated.");
    } else ce.textContent = kn.text;
    ce.classList.toggle("bad", kn.bad);
  }

  private preset(id: string) {
    return this.state?.providers?.find((p) => p.id === id);
  }

  /** Show the rows of this provider; a preset brings its URL and first model. */
  private pickProvider(id: string): void {
    this.latest.next();                  // an answer still on its way is for the old choice
    const claude = id === "claude";
    const cli = claude || id === "codex";   // its own login: no model, URL or key rows
    const local = !!this.preset(id)?.keyless;
    this.el.querySelectorAll<HTMLElement>("[data-keyed]").forEach((row) => (row.hidden = cli));
    this.el.querySelectorAll<HTMLElement>("[data-key]").forEach((row) => (row.hidden = cli || local));
    this.el.querySelectorAll<HTMLElement>("[data-claude]").forEach((row) => (row.hidden = !claude));
    this.el.querySelectorAll<HTMLElement>("[data-budget]").forEach((row) => (row.hidden = id === "codex"));
    const hint = this.el.querySelector("[data-status]") as HTMLElement | null;
    if (hint) hint.textContent = statusLine(this.state, id);
    this.note("");
    if (cli) return;
    const preset = this.preset(id);
    const url = this.el.querySelector("input[name=base_url]") as HTMLInputElement;
    const model = this.el.querySelector("input[name=model]") as HTMLInputElement;
    const list = this.el.querySelector("#set-models") as HTMLElement;
    const moved = !!preset?.base_url && url.value.trim() !== preset.base_url;
    if (preset?.base_url) url.value = preset.base_url;
    if (id === "custom" && this.state?.provider !== "custom") url.value = "";
    list.innerHTML = (preset?.models ?? []).map((m) => `<option value="${esc(m)}">`).join("");
    model.placeholder = preset?.models[0] ?? "model id";
    if (moved || id === "custom") model.value = id === "custom" ? "" : (preset?.models[0] ?? "");
    if (local) void this.discover(id);
    else if (moved && this.state?.key_set) this.note(`enter your ${preset?.label ?? "provider"} key — a saved key is not carried over to another provider`);
  }

  /** The SearXNG URL row and the unavailable notice follow the chosen search provider at once. */
  private pickWebProvider(id: string): void {
    const web = this.state?.web;
    const row = this.el.querySelector("[data-web-searxng]") as HTMLElement | null;
    if (searxngVisible(id) && !row) {
      const tmp = document.createElement("div");
      tmp.innerHTML = webAccessRows({ ...(web ?? { enabled: true, searxng_url: "", key_set: false, key_hint: "", key_source: null }), search_provider: id as WebAccess["search_provider"] });
      const fresh = tmp.querySelector("[data-web-searxng]");
      if (fresh) this.el.querySelector("[name=web_key]")?.closest("label")?.before(fresh);
    } else if (!searxngVisible(id)) row?.remove();
    const text = webNotice(web && { ...web, search_provider: id as WebAccess["search_provider"] }) || "";
    let notice = this.el.querySelector("[data-webnotice]") as HTMLElement | null;
    if (text && !notice) {
      notice = document.createElement("p");
      notice.className = "hint";
      notice.setAttribute("data-webnotice", "");
      this.el.querySelector("[name=web_key]")?.closest("label")?.after(notice);
    }
    if (notice) text ? (notice.textContent = text) : notice.remove();
  }

  /** Ask the local server which models it has, once; a late answer for another provider is dropped. */
  private async discover(id: string): Promise<void> {
    const ticket = this.latest.next();
    const url = this.el.querySelector("input[name=base_url]") as HTMLInputElement;
    this.note("looking for installed models…");
    const view = discoveryView(await discoverModels(id, url.value.trim()));
    if (!this.latest.current(ticket)) return;
    const model = this.el.querySelector("input[name=model]") as HTMLInputElement;
    (this.el.querySelector("#set-models") as HTMLElement).innerHTML = view.models.map((m) => `<option value="${esc(m)}">`).join("");
    model.placeholder = view.models[0] ?? "model id";
    model.value = nextModel(model.value, view.models);
    this.note(view.note, !!view.note);
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  async open(): Promise<void> {
    this.el.hidden = false;
    this.state = null;
    this.render("loading…");
    this.accentPick = { picked: null, rejection: "" };
    this.syncAppearance();
    this.focusTheme();
    try {
      this.state = await getSettings();
    } catch (err) {
      this.render(`could not read settings: ${err instanceof Error ? err.message : err}`);
      this.focusTheme();
      return;
    }
    this.render();
    const saved = this.state.provider ?? "";
    if (this.preset(saved)?.keyless) void this.discover(saved);
    (this.el.querySelector("input[name=model]") as HTMLInputElement | null)?.focus();
  }

  /** Without server data the first thing to focus is the chosen theme segment. */
  private focusTheme(): void {
    (this.el.querySelector("[data-theme-mode].sel") as HTMLElement | null)?.focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  /** Tab stays inside the dialog; Esc closes it. */
  private onKey(e: KeyboardEvent): void {
    if (e.key === "Escape") {
      e.stopPropagation();
      e.preventDefault();
      this.close();
      return;
    }
    if (e.key !== "Tab") return;
    const focusable = [...this.el.querySelectorAll<HTMLElement>("input, textarea, button, select")].filter(tabbable);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  private render(note = ""): void {
    const st = this.state;
    const body = this.el.querySelector(".set-rest") as HTMLElement;
    const key = st?.key_set ? `saved ····${esc(st.key_hint.replace("…", ""))}` : "not set";
    if (!st) {                           // nothing to edit until the state is here
      body.innerHTML = `<p class="hint" data-note>${esc(note)}</p>`;
      return;
    }
    const pid = st.provider ?? "deepseek";
    const claude = pid === "claude";
    const cli = claude || pid === "codex";
    const preset = this.preset(pid);
    const models = preset?.models.length ? preset.models : (st?.models ?? []);
    body.innerHTML = `
      <fieldset><legend>Agent</legend>
        <label class="row"><span>Backend</span>
          <select name="backend">
            <option value="agent"${st?.backend !== "hermes" ? " selected" : ""}>In-app agent (tools, ghosted edits)</option>
            <option value="hermes"${st?.backend === "hermes" ? " selected" : ""}>Hermes (inbox → kanban)</option>
          </select></label>
        <label class="row"><span>Provider</span>
          <select name="provider">${(st?.providers ?? []).map((p) =>
            `<option value="${esc(p.id)}"${p.id === pid ? " selected" : ""}>${esc(p.label)}${(p.id === "claude" && st?.harnesses?.claude === false) || (p.id === "codex" && st?.harnesses?.codex === false) ? " — not installed here" : ""}</option>`).join("")}
          </select></label>
        <label class="row" data-claude${claude ? "" : " hidden"}><span>Claude model</span>
          <input name="claude_model" class="mono" list="set-claude-models" spellcheck="false"
                 placeholder="Claude Code's default" value="${esc(st?.claude_model ?? "")}">
          <datalist id="set-claude-models">${(this.preset("claude")?.models ?? []).map((m) => `<option value="${esc(m)}">`).join("")}</datalist></label>
        ${claudeLimitRows(st, claude, pid !== "codex")}
        ${longThreadRow(st)}
        <label class="row" data-keyed${cli ? " hidden" : ""}><span>Harness</span>
          <select name="harness">
            <option value="native"${st?.harness !== "deepagents" ? " selected" : ""}>Native loop (fast, no extras)</option>
            <option value="deepagents"${st?.harness === "deepagents" ? " selected" : ""}>DeepAgents (planning, LangGraph)${st?.harness_available === false ? " — not installed here" : ""}</option>
          </select></label>
        <label class="row" data-keyed${cli ? " hidden" : ""}><span>Model</span>
          <input name="model" class="mono" list="set-models" spellcheck="false"
                 placeholder="${esc(models[0] ?? "model id")}" value="${esc(st?.model ?? "")}">
          <datalist id="set-models">${models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist></label>
        <label class="row" data-keyed${cli ? " hidden" : ""}><span>Base URL</span>
          <input name="base_url" class="mono" spellcheck="false"
                 placeholder="https://api.deepseek.com/v1" value="${esc(st?.base_url || preset?.base_url || "")}"></label>
        <label class="row" data-keyed data-key${cli || preset?.keyless ? " hidden" : ""}><span>API key</span>
          <input name="key" type="password" class="mono" autocomplete="off" spellcheck="false"
                 placeholder="${key}"></label>
        <p class="hint" data-status>${esc(statusLine(st, pid))}</p>
        <div class="actions">
          <button class="btn primary" data-act="save">Save</button>
          <button class="btn" data-act="test">Test</button>
          ${st?.key_set ? `<button class="btn" data-act="clear">Remove key</button>` : ""}
        </div>
        <p class="hint" data-note>${esc(note)}</p>
      </fieldset>
      <fieldset data-web><legend>Web access</legend>
        ${webAccessRows(st.web)}
        <div data-mouser>${mouserRows(st.mouser)}</div>
      </fieldset>
      <fieldset><legend>Outputs</legend>
        ${fabChoiceRow(st?.fab_choice)}
        <label class="row"><span>Fab house quote page</span>
          <input name="fab_quote_url" class="mono" spellcheck="false" autocomplete="off"
                 placeholder="https://… (opened by “Send fab package to fab house quote”)" value="${esc(st?.fab_quote_url ?? "")}"></label>
        <p class="hint">Used when the fab house is Other. Saved with the Save button above; leave empty to clear it.</p>
      </fieldset>
      <fieldset><legend>Skills</legend>
        ${skillFoldersRow(st)}
        <p class="hint">Folders with extra agent skills, besides the built-in ones. Saved with the Save button above.</p>
      </fieldset>
      <fieldset data-boardrepo><legend>BoardRepo</legend>
        <p class="hint">Boards you open from BoardRepo are kept in a local cache, so they open again without web access. Emptying the cache does not touch projects you cloned.</p>
        <div class="actions"><button type="button" class="btn" data-act="empty-cache">Empty BoardRepo cache</button></div>
        <p class="hint" data-cache-result aria-live="polite"></p>
      </fieldset>
      <fieldset data-keys><legend>Quick-place keys (schematic)</legend>
        <p class="hint">Press the key over the schematic to start placing the part. A capital letter means Shift.</p>
        <div class="qk-rows">${(st.quick_place ?? []).map((r) => this.keyRow(r)).join("")}</div>
        <div class="actions">
          <button class="btn" data-act="add-key">Add key</button>
          <button class="btn primary" data-act="save-keys">Save keys</button>
          <button class="btn" data-act="reset-keys">Defaults</button>
        </div>
        <p class="hint" data-keynote></p>
      </fieldset>
      <p class="hint">Stored in ~/.netloom/settings.json (0600). The key is never shown again after saving.</p>`;
  }

  private keyRow(r: QuickKey): string {
    return `<div class="qk-row">
      <input name="qk-key" class="mono" maxlength="1" spellcheck="false" aria-label="Key" title="${esc(keyLabel(r.key || "?"))}" value="${esc(r.key)}">
      <input name="qk-lib" class="mono" spellcheck="false" aria-label="Symbol" placeholder="Library:Symbol" value="${esc(r.lib_id)}">
      <input name="qk-value" class="mono" spellcheck="false" aria-label="Value" placeholder="value (optional)" value="${esc(r.value)}">
      <button class="x" data-act="del-key" title="Remove this key" aria-label="Remove this key">×</button>
    </div>`;
  }

  private keyRows(): QuickKey[] {
    return [...this.el.querySelectorAll<HTMLElement>(".qk-row")].map((row) => {
      const v = (n: string) => (row.querySelector(`input[name=${n}]`) as HTMLInputElement).value.trim();
      return { key: v("qk-key"), lib_id: v("qk-lib"), value: v("qk-value") };
    });
  }

  private keyNote(text: string, bad = false): void {
    const el = this.el.querySelector("[data-keynote]") as HTMLElement | null;
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("bad", bad);
  }

  private fabChoice(): FabChoice {
    return this.el.querySelector("[data-fab][aria-checked=true]")?.getAttribute("data-fab") === "oshpark" ? "oshpark" : "other";
  }

  private setFabChoice(c: FabChoice, focus = false): void {
    for (const b of this.el.querySelectorAll<HTMLElement>("[data-fab]")) {
      const on = b.dataset.fab === c;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
      if (on && focus) b.focus();
    }
    const hint = this.el.querySelector("[data-fab-hint]");
    if (hint) hint.textContent = FAB_HINTS[c];
  }

  private values(): Record<string, unknown> {
    const q = (n: string) => (this.el.querySelector(`input[name=${n}], select[name=${n}]`) as HTMLInputElement | HTMLSelectElement | null)?.value ?? "";
    const provider = q("provider");
    // the Claude subscription keeps the key provider's fields as they are, so
    // switching back needs no retyping
    const fab_quote_url = q("fab_quote_url").trim();
    const fab_choice = this.fabChoice();
    const extra_skill_folders = skillFolders((this.el.querySelector("textarea[name=extra_skill_folders]") as HTMLTextAreaElement | null)?.value ?? "");
    const web = webValues(q, (this.el.querySelector("input[name=web_enabled]") as HTMLInputElement | null)?.checked ?? true);
    const long = longThreadValue(q("long_thread_tokens"));
    const long_thread_tokens = "value" in long ? long.value : null;   // an invalid field is stopped before the save
    if (provider === "claude") return { backend: q("backend"), provider, claude_model: q("claude_model").trim(), fab_quote_url, fab_choice, web, extra_skill_folders, long_thread_tokens, ...claudeLimitValues(q), ...mouserValues(q) };
    if (provider === "codex") return { backend: q("backend"), provider, fab_quote_url, fab_choice, web, extra_skill_folders, long_thread_tokens, ...mouserValues(q) };
    const out: Record<string, unknown> = {
      backend: q("backend"), provider, harness: q("harness"),
      model: q("model").trim(), base_url: q("base_url").trim(), fab_quote_url, fab_choice, web, extra_skill_folders, long_thread_tokens,
      ...claudeLimitValues(q, false), ...mouserValues(q),
    };
    const key = q("key").trim();
    if (key && !this.preset(provider)?.keyless) out.key = key;              // absent = keep the stored key
    return out;
  }

  private note(text: string, bad = false): void {
    const el = this.el.querySelector("[data-note]") as HTMLElement | null;
    if (el) {
      el.textContent = text;
      el.classList.toggle("bad", bad);
    }
  }

  private async emptyCache(btn: HTMLElement): Promise<void> {
    const out = this.el.querySelector("[data-cache-result]") as HTMLElement;
    this.busy = true;
    btn.textContent = "Emptying…";
    btn.setAttribute("aria-disabled", "true");
    btn.classList.add("busy");
    out.textContent = "";
    out.classList.remove("bad");
    try {
      const res = await boardRepoCacheClear();
      out.textContent = cacheEmptiedText(res);
      if (res.closed_preview) this.host.previewClosed();
    } catch (err) {
      out.textContent = cacheErrorText(err);
      out.classList.add("bad");
    } finally {
      this.busy = false;
      btn.textContent = "Empty BoardRepo cache";
      btn.removeAttribute("aria-disabled");
      btn.classList.remove("busy");
    }
  }

  private async onClick(e: Event): Promise<void> {
    const act = (e.target as HTMLElement).dataset.act;
    if (!act || this.busy) return;
    if (act === "empty-cache") return this.emptyCache(e.target as HTMLElement);
    if (act === "add-key") {
      this.el.querySelector(".qk-rows")?.insertAdjacentHTML("beforeend", this.keyRow({ key: "", lib_id: "", value: "" }));
      (this.el.querySelector(".qk-row:last-child input") as HTMLInputElement | null)?.focus();
      return;
    }
    if (act === "del-key") {
      (e.target as HTMLElement).closest(".qk-row")?.remove();
      return;
    }
    if (act === "save-keys" || act === "reset-keys") {
      const rows = act === "reset-keys" ? null : this.keyRows();
      const problem = rows ? quickKeyProblem(rows, this.state?.quick_place_reserved ?? "") : "";
      if (problem) return this.keyNote(problem, true);
      this.busy = true;
      try {
        this.state = await saveSettings({ quick_place: rows });
        setQuickKeys(this.state.quick_place);
        this.render();
        this.keyNote(rows ? "keys saved" : "default keys restored");
      } catch (err) {
        this.keyNote(err instanceof ApiError ? err.message : String(err), true);
      } finally {
        this.busy = false;
      }
      return;
    }
    this.busy = true;
    try {
      if (act === "save") {
        const long = longThreadValue((this.el.querySelector("input[name=long_thread_tokens]") as HTMLInputElement | null)?.value ?? "");
        if ("error" in long) {
          this.note(long.error, true);
          return;
        }
        this.state = await saveSettings(this.values());
        this.render("saved");
        this.host.saved();
      } else if (act === "test") {
        this.note("testing…");
        const out = await testSettings();
        this.note(out.ok ? `ok, ${out.ms ?? "?"} ms, ${out.model ?? ""}, “${out.reply ?? ""}”` : `failed: ${out.error ?? "unknown"}`, !out.ok);
      } else if (act === "clear") {
        this.state = await saveSettings({ key: "" });
        this.render("key removed");
        this.host.saved();
      } else if (act === "clear-mouser-key") {
        const btn = e.target as HTMLElement;
        btn.setAttribute("aria-disabled", "true");
        btn.classList.add("busy");
        this.state = await clearMouserKey();
        this.render("Mouser key removed");
        this.host.saved();
      } else if (act === "clear-web-key") {
        this.state = await saveSettings({ web: { search_key: "" } });
        this.render("search key removed");
        this.host.saved();
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : String(err);
      this.note(msg, true);
      if (act === "clear-mouser-key") {
        (e.target as HTMLElement).removeAttribute("aria-disabled");
        (e.target as HTMLElement).classList.remove("busy");
      }
      if (act === "save") this.host.toast(`settings: ${msg}`, true);
    } finally {
      this.busy = false;
    }
  }
}
