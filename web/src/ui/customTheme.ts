// Per-mode custom chrome colours (--bg, --surface, --surface2, --t1). Stored
// under netloom.theme.custom as {dark: {...}, light: {...}} and applied as
// inline custom properties on <html> for the active mode; switching mode swaps
// in that mode's set. Reset removes the entry and the inline properties. The
// accent (accent.ts) is independent and never touched here.

import { contrast, normalize as normalizeHex } from "./accent";
import { isDark, onThemeChange } from "./themeMode";

export const CHROME_VARS = ["--bg", "--surface", "--surface2", "--t1"] as const;
export type ChromeVar = (typeof CHROME_VARS)[number];
export type ChromeResult = { ok: true } | { ok: false; reason: string };

type ModeColours = Partial<Record<ChromeVar, string>>;
type Stored = { dark?: ModeColours; light?: ModeColours };

const KEY = "netloom.theme.custom";
const MIN_CONTRAST = 4.5;
// the stylesheet's own --bg per theme, used when no custom --bg is stored
const DEFAULT_BG = { dark: "#0e1014", light: "#f4f3ee" } as const;
const hasDom = typeof document !== "undefined";
const listeners = new Set<() => void>();

function clean(v: unknown): ModeColours {
  const out: ModeColours = {};
  if (typeof v !== "object" || v === null) return out;
  for (const k of CHROME_VARS) {
    const c = (v as Record<string, unknown>)[k];
    const hex = typeof c === "string" ? normalizeHex(c) : null;
    if (hex) out[k] = hex;
  }
  return out;
}

function load(): Stored {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(KEY) : null;
    const v = raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
    if (!v || typeof v !== "object") return {};
    return { dark: clean(v.dark), light: clean(v.light) };
  } catch {
    return {}; // storage blocked or corrupt
  }
}

let current: Stored = load();

// ---- canvas colours (KiCad import) ----
// A KiCad colour theme is imported per mode and stored under netloom.theme.canvas;
// schTheme()/pcbTheme() merge the current mode's import over their built-in
// palettes. This module must not import those palettes (they import it).
export type CanvasColours = { sch: Readonly<Record<string, string>>; pcb: Readonly<Record<string, string>> };
type CanvasStored = { dark?: CanvasColours; light?: CanvasColours };

const CANVAS_KEY = "netloom.theme.canvas";
const NONE: CanvasColours = { sch: {}, pcb: {} };
// KiCad theme key -> palette key
const SCH_MAP: Record<string, string> = {
  wire: "wire", pin_name: "pinName", label_global: "globalLabel",
  component_outline: "body", sheet_background: "sheetFill",
};
const PCB_MAP: Record<string, string> = { f: "F.Cu", b: "B.Cu", in1: "In1.Cu", in2: "In2.Cu" };

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function pick(src: unknown, map: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  if (!isObj(src)) return out;
  for (const [from, to] of Object.entries(map)) {
    const c = src[from];
    if (typeof c === "string" && c.trim()) out[to] = c;
  }
  return out;
}

// stored form is already keyed by palette names; keep only known string entries
function cleanCanvas(v: unknown): CanvasColours | undefined {
  if (!isObj(v)) return undefined;
  const s = isObj(v.sch) ? v.sch : {};
  const p = isObj(v.pcb) ? v.pcb : {};
  const sch: Record<string, string> = {};
  const pcb: Record<string, string> = {};
  for (const k of Object.values(SCH_MAP)) if (typeof s[k] === "string") sch[k] = s[k] as string;
  for (const k of Object.values(PCB_MAP)) if (typeof p[k] === "string") pcb[k] = p[k] as string;
  return { sch, pcb };
}

function loadCanvas(): CanvasStored {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(CANVAS_KEY) : null;
    const v = raw ? JSON.parse(raw) : null;
    if (!isObj(v)) return {};
    const out: CanvasStored = {};
    const d = cleanCanvas(v.dark);
    const l = cleanCanvas(v.light);
    if (d) out.dark = d;
    if (l) out.light = l;
    return out;
  } catch {
    return {}; // storage blocked or corrupt
  }
}

let canvas: CanvasStored = loadCanvas();

const modeKey = (): "dark" | "light" => (isDark() ? "dark" : "light");

function apply(): void {
  if (!hasDom) return;
  const style = document.documentElement.style;
  const set = current[modeKey()] ?? {};
  for (const k of CHROME_VARS) {
    const c = set[k];
    if (c) style.setProperty(k, c);
    else style.removeProperty(k);
  }
}

function persist(): void {
  try {
    if (!current.dark && !current.light) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, JSON.stringify(current));
  } catch {
    // not persisted; still applied for this page
  }
}

/** Set one chrome colour (hex) for the active mode. Refused input changes nothing. */
export function setChromeColour(name: ChromeVar, value: string): ChromeResult {
  if (!CHROME_VARS.includes(name)) return { ok: false, reason: `Unknown colour ${name}.` };
  const hex = normalizeHex(value);
  if (!hex) return { ok: false, reason: "Enter a colour as hex, like #3a7bd5." };
  const mode = modeKey();
  const set = current[mode] ?? {};
  if (name === "--t1") {
    const bg = set["--bg"] ?? DEFAULT_BG[mode];
    const ratio = contrast(hex, bg);
    if (ratio < MIN_CONTRAST) {
      return {
        ok: false,
        reason: `Text colour contrast is ${ratio.toFixed(1)}:1 against the background; it needs at least 4.5:1.`,
      };
    }
  }
  current = { ...current, [mode]: { ...set, [name]: hex } };
  persist();
  apply();
  listeners.forEach((fn) => fn());
  return { ok: true };
}

/** Remove all custom chrome colours of both modes. */
export function resetChromeColours(): void {
  current = {};
  persist();
  apply();
  listeners.forEach((fn) => fn());
}

function persistCanvas(): void {
  try {
    if (!canvas.dark && !canvas.light) localStorage.removeItem(CANVAS_KEY);
    else localStorage.setItem(CANVAS_KEY, JSON.stringify(canvas));
  } catch {
    // not persisted; still applied for this page
  }
}

/** Import a KiCad colour theme (JSON text) for the active mode. Refused input changes nothing. */
export function importKiCadTheme(text: string): ChromeResult {
  const refused = { ok: false, reason: "Not a KiCad colour theme" } as const;
  let json: unknown;
  try {
    json = JSON.parse(text);
  } catch {
    return refused;
  }
  if (!isObj(json) || (!isObj(json.schematic) && !isObj(json.board))) return refused;
  const board = isObj(json.board) ? json.board : {};
  const colours: CanvasColours = {
    sch: pick(json.schematic, SCH_MAP),
    pcb: pick(board.copper, PCB_MAP),
  };
  canvas = { ...canvas, [modeKey()]: colours };
  persistCanvas();
  listeners.forEach((fn) => fn());
  return { ok: true };
}

/** Remove the imported canvas colours of the active mode. */
export function resetCanvasColours(): void {
  canvas = { ...canvas };
  delete canvas[modeKey()];
  persistCanvas();
  listeners.forEach((fn) => fn());
}

/** The imported canvas colours of the active mode (empty when none). */
export function canvasColours(): CanvasColours {
  return canvas[modeKey()] ?? NONE;
}

/** The stored colours of the active mode. */
export function currentChromeColours(): Readonly<ModeColours> {
  return { ...(current[modeKey()] ?? {}) };
}

export function onCustomThemeChange(fn: () => void): void {
  listeners.add(fn);
}

onThemeChange(apply);
apply();
