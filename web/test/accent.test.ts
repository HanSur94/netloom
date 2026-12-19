import { beforeEach, describe, expect, it, vi } from "vitest";

// the suite runs in node: a minimal document/localStorage stand-in
function setup(stored?: string, blocked = false) {
  const props = new Map<string, string>();
  const store = new Map<string, string>();
  if (stored !== undefined) store.set("netloom.accent", stored);
  const root = {
    dataset: {} as Record<string, string>,
    style: {
      colorScheme: "",
      setProperty: (k: string, v: string) => void props.set(k, v),
      removeProperty: (k: string) => void props.delete(k),
      getPropertyValue: (k: string) => props.get(k) ?? "",
    },
  };
  vi.stubGlobal("document", { documentElement: root });
  vi.stubGlobal("window", { matchMedia: () => ({ matches: false, addEventListener() {} }) });
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => {
      if (blocked) throw new Error("blocked");
      return store.get(k) ?? null;
    },
    setItem: (k: string, v: string) => {
      if (blocked) throw new Error("blocked");
      store.set(k, v);
    },
    removeItem: (k: string) => {
      if (blocked) throw new Error("blocked");
      store.delete(k);
    },
  });
  return { props, store };
}

async function load(stored?: string, blocked = false) {
  vi.resetModules();
  const env = setup(stored, blocked);
  const accent = await import("../src/ui/accent");
  const theme = await import("../src/ui/themeMode");
  return { ...env, accent, theme };
}

function lum(hex: string): number {
  const c = [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function full(hex: string): string {
  return hex.length === 4 ? "#" + [1, 2, 3].map((i) => hex[i] + hex[i]).join("") : hex;
}
function ratio(a: string, b: string): number {
  const [x, y] = [lum(full(a)), lum(full(b))].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

beforeEach(() => vi.unstubAllGlobals());

describe("accent presets", () => {
  it("has six presets, the first is Default", async () => {
    const { accent } = await load();
    expect(accent.ACCENT_PRESETS).toHaveLength(6);
    expect(accent.ACCENT_PRESETS[0].label).toBe("Default");
    expect(accent.ACCENT_PRESETS[0].color).toBeNull();
  });

  it("every preset reaches 4.5:1 with its on-accent text", async () => {
    const { accent, props } = await load();
    for (const p of accent.ACCENT_PRESETS.slice(1)) {
      expect(accent.setAccent(p.color).ok).toBe(true);
      expect(ratio(props.get("--accent")!, props.get("--on-accent")!)).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("choosing the Default preset resets", async () => {
    const { accent, props } = await load("#2e7d32");
    accent.setAccent(accent.ACCENT_PRESETS[0].color);
    expect(props.has("--accent")).toBe(false);
  });
});

describe("setAccent", () => {
  it("stores, applies and derives the variables", async () => {
    const { accent, props, store } = await load();
    const r = accent.setAccent("#E91E63");
    expect(r.ok).toBe(true);
    expect(store.get("netloom.accent")).toBe("#e91e63");
    expect(props.get("--accent")).toBe("#e91e63");
    expect(props.get("--accent-dim")).toContain("233, 30, 99");
    expect(props.get("--sel")).toBe("#e91e63");
    expect(props.get("--on-accent")).toBeTruthy();
    expect(accent.currentAccent()).toBe("#e91e63");
  });

  it("accepts short hex", async () => {
    const { accent, props } = await load();
    accent.setAccent("#f00");
    expect(props.get("--accent")).toBe("#ff0000");
  });

  it("rejects malformed colours with a reason and changes nothing", async () => {
    const { accent, props, store } = await load();
    for (const bad of ["red", "#12", "#gggggg", "", "#12345678"]) {
      const r = accent.setAccent(bad);
      expect(r.ok).toBe(false);
      expect(r.ok ? "" : r.reason.length).toBeGreaterThan(0);
    }
    expect(props.has("--accent")).toBe(false);
    expect(store.has("netloom.accent")).toBe(false);
  });

  it("notifies listeners", async () => {
    const { accent } = await load();
    const fn = vi.fn();
    accent.onAccentChange(fn);
    accent.setAccent("#2e7d32");
    accent.resetAccent();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("does not throw when storage is blocked and still applies", async () => {
    const { accent, props } = await load(undefined, true);
    expect(() => accent.setAccent("#2e7d32")).not.toThrow();
    expect(props.get("--accent")).toBe("#2e7d32");
    expect(() => accent.resetAccent()).not.toThrow();
  });
});

describe("on-accent contrast", () => {
  it("reaches 4.5:1 for a spread of custom colours", async () => {
    const { accent, props } = await load();
    const spread = ["#ffffff", "#fefefe", "#ffff00", "#000000", "#010101", "#808080", "#777777", "#767676",
      "#888888", "#959595", "#ff0000", "#00ff00", "#0000ff", "#5b9df5", "#1565c0", "#ff8800", "#7a7a7a", "#8c8c8c"];
    for (const c of spread) {
      expect(accent.setAccent(c).ok).toBe(true);
      expect(ratio(props.get("--accent")!, props.get("--on-accent")!)).toBeGreaterThanOrEqual(4.5);
    }
    for (let v = 0; v < 256; v += 5) {
      const h = v.toString(16).padStart(2, "0");
      expect(accent.setAccent("#" + h + h + h).ok).toBe(true);
      expect(ratio(props.get("--accent")!, props.get("--on-accent")!)).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("persistence and reset", () => {
  it("applies a stored accent on load", async () => {
    const { props } = await load("#2e7d32");
    expect(props.get("--accent")).toBe("#2e7d32");
  });

  it.each(["", "banana", "#12", "rgb(1,2,3)"])("ignores stored %j", async (v) => {
    const { props } = await load(v);
    expect(props.has("--accent")).toBe(false);
    expect(props.has("--sel")).toBe(false);
  });

  it("reset removes storage and the inline overrides", async () => {
    const { accent, props, store } = await load("#2e7d32");
    accent.resetAccent();
    expect(store.has("netloom.accent")).toBe(false);
    for (const k of ["--accent", "--accent-dim", "--sel", "--on-accent"]) expect(props.has(k)).toBe(false);
    expect(accent.currentAccent()).toBeNull();
  });

  it("keeps the accent across theme switches; default follows the theme", async () => {
    const { accent, theme, props } = await load();
    accent.setAccent("#e91e63");
    theme.setThemeMode("light");
    expect(props.get("--accent")).toBe("#e91e63");
    theme.cycleThemeMode();
    expect(props.get("--accent")).toBe("#e91e63");
    accent.resetAccent();
    theme.setThemeMode("dark");
    expect(props.has("--accent")).toBe(false);
  });
});
