// Light / dark / auto. The mode is remembered per browser; "auto" follows
// the OS setting live. Chrome reads CSS variables (data-theme on <html>),
// canvases read the palette through `isDark()` and redraw on change.

export type ThemeMode = "auto" | "light" | "dark";

const KEY = "netloom.theme";
const hasDom = typeof window !== "undefined" && typeof document !== "undefined";
const media = hasDom ? window.matchMedia("(prefers-color-scheme: dark)") : null;
const listeners = new Set<() => void>();

function load(): ThemeMode {
  try {
    const v = hasDom ? localStorage.getItem(KEY) : null;
    if (v === "light" || v === "dark" || v === "auto") return v;
  } catch {
    // storage blocked: fall back to auto
  }
  return "auto";
}

let mode: ThemeMode = load();

export function themeMode(): ThemeMode {
  return mode;
}

export function isDark(): boolean {
  return mode === "dark" || (mode === "auto" && !!media?.matches);
}

function apply(): void {
  if (!hasDom) return;
  document.documentElement.dataset.theme = isDark() ? "dark" : "light";
  document.documentElement.style.colorScheme = isDark() ? "dark" : "light";
  listeners.forEach((fn) => fn());
}

export function setThemeMode(next: ThemeMode): void {
  mode = next;
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // not persisted; still applied for this page
  }
  apply();
}

export function cycleThemeMode(): ThemeMode {
  const order: ThemeMode[] = ["auto", "light", "dark"];
  setThemeMode(order[(order.indexOf(mode) + 1) % order.length]);
  return mode;
}

export function onThemeChange(fn: () => void): void {
  listeners.add(fn);
}

media?.addEventListener("change", () => {
  if (mode === "auto") apply();
});
apply();
