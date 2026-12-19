// Per-browser accent colour. The choice is remembered under netloom.accent and
// applied as inline CSS variables on <html> (--accent, --accent-dim, --sel,
// --on-accent), so it survives theme switches (data-theme only changes the
// stylesheet values underneath). No choice = the theme's own accent: the inline
// variables are removed and styles.css applies. Canvases do not read the accent.

export interface AccentPreset {
  label: string;
  /** null = the theme's own accent */
  color: string | null;
}

// all six reach 4.5:1 against their computed on-accent text
export const ACCENT_PRESETS: readonly AccentPreset[] = [
  { label: "Default", color: null },
  { label: "Teal", color: "#00897b" },
  { label: "Green", color: "#43a047" },
  { label: "Amber", color: "#ffb300" },
  { label: "Violet", color: "#7e57c2" },
  { label: "Rose", color: "#e91e63" },
];

export type AccentResult = { ok: true } | { ok: false; reason: string };

const KEY = "netloom.accent";
const VARS = ["--accent", "--accent-dim", "--sel", "--on-accent"];
const hasDom = typeof document !== "undefined";
const listeners = new Set<() => void>();

const DARK_TEXT = "#08111f";
const LIGHT_TEXT = "#ffffff";
const MIN_CONTRAST = 4.5;

/** "#rgb" / "#rrggbb" (any case) -> "#rrggbb", else null */
export function normalize(v: string): string | null {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v.trim());
  if (!m) return null;
  const h = m[1].toLowerCase();
  return "#" + (h.length === 3 ? [...h].map((c) => c + c).join("") : h);
}

function rgb(hex: string): [number, number, number] {
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as [number, number, number];
}

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** Readable text on `bg`: the theme's dark ink or white, pure black when neither reaches 4.5:1. */
export function onAccentText(bg: string): string {
  const best = [DARK_TEXT, LIGHT_TEXT].sort((x, y) => contrast(bg, y) - contrast(bg, x))[0];
  return contrast(bg, best) >= MIN_CONTRAST ? best : "#000000";
}

function load(): string | null {
  try {
    const v = typeof localStorage !== "undefined" ? localStorage.getItem(KEY) : null;
    return v ? normalize(v) : null;
  } catch {
    return null; // storage blocked
  }
}

let current: string | null = load();

export function currentAccent(): string | null {
  return current;
}

function apply(): void {
  if (hasDom) {
    const style = document.documentElement.style;
    if (current === null) {
      VARS.forEach((k) => style.removeProperty(k));
    } else {
      const [r, g, b] = rgb(current);
      style.setProperty("--accent", current);
      style.setProperty("--accent-dim", `rgba(${r}, ${g}, ${b}, 0.14)`);
      style.setProperty("--sel", current);
      style.setProperty("--on-accent", onAccentText(current));
    }
  }
  listeners.forEach((fn) => fn());
}

/** Set a hex colour; null resets to the theme's own accent. Invalid input changes nothing. */
export function setAccent(color: string | null): AccentResult {
  if (color === null) {
    resetAccent();
    return { ok: true };
  }
  const hex = normalize(color);
  if (!hex) return { ok: false, reason: "Enter a colour as hex, like #3a7bd5." };
  current = hex;
  try {
    localStorage.setItem(KEY, hex);
  } catch {
    // not persisted; still applied for this page
  }
  apply();
  return { ok: true };
}

export function resetAccent(): void {
  current = null;
  try {
    localStorage.removeItem(KEY);
  } catch {
    // storage blocked
  }
  apply();
}

export function onAccentChange(fn: () => void): void {
  listeners.add(fn);
}

if (current !== null) apply();
