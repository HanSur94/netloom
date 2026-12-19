import { beforeEach, describe, expect, it, vi } from "vitest";

// the suite runs in node: a minimal document/localStorage stand-in
function setup(stored?: unknown, accent?: string) {
  const props = new Map<string, string>();
  const store = new Map<string, string>();
  if (stored !== undefined) store.set("netloom.theme.custom", JSON.stringify(stored));
  if (accent) store.set("netloom.accent", accent);
  const root = {
    dataset: {} as Record<string, string>,
    style: {
      colorScheme: "",
      setProperty: (k: string, v: string) => void props.set(k, v),
      removeProperty: (k: string) => void props.delete(k),
    },
  };
  vi.stubGlobal("document", { documentElement: root });
  vi.stubGlobal("window", { matchMedia: () => ({ matches: false, addEventListener() {} }) });
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  });
  return { props, store };
}

async function load(stored?: unknown, mode?: "dark" | "light", accent?: string) {
  vi.resetModules();
  const env = setup(stored, accent);
  if (mode) env.store.set("netloom.theme", mode);
  const ct = await import("../src/ui/customTheme");
  const theme = await import("../src/ui/themeMode");
  const acc = await import("../src/ui/accent");
  return { ...env, ct, theme, acc };
}

const stored = (s: Map<string, string>) => JSON.parse(s.get("netloom.theme.custom") ?? "null");

beforeEach(() => vi.unstubAllGlobals());

describe("customTheme", () => {
  it("stores a normalised colour under the active mode only", async () => {
    const { ct, store, props } = await load({ light: { "--bg": "#ffffff" } }, "dark");
    expect(ct.setChromeColour("--surface", "#ABC")).toEqual({ ok: true });
    expect(stored(store)).toEqual({ dark: { "--surface": "#aabbcc" }, light: { "--bg": "#ffffff" } });
    expect(props.get("--surface")).toBe("#aabbcc");
  });

  it("refuses non-hex input and unknown properties, changing nothing", async () => {
    const { ct, store, props } = await load(undefined, "dark");
    for (const v of ["red", "#12", "rgb(1,2,3)", "#gggggg", ""]) {
      const r = ct.setChromeColour("--bg", v);
      expect(r.ok).toBe(false);
      if (!r.ok) expect(r.reason).toBeTruthy();
    }
    expect(ct.setChromeColour("--accent" as never, "#fff").ok).toBe(false);
    expect(store.has("netloom.theme.custom")).toBe(false);
    expect(props.size).toBe(0);
  });

  it("applies stored colours of the active mode at load", async () => {
    const { props } = await load({ dark: { "--bg": "#101010" }, light: { "--bg": "#eeeeee" } }, "light");
    expect(props.get("--bg")).toBe("#eeeeee");
  });

  it("swaps the set on mode change and removes properties when the mode has none", async () => {
    const { props, theme } = await load({ dark: { "--bg": "#101010", "--surface": "#202020" } }, "dark");
    expect(props.get("--surface")).toBe("#202020");
    theme.setThemeMode("light");
    expect(props.has("--bg")).toBe(false);
    expect(props.has("--surface")).toBe(false);
    theme.setThemeMode("dark");
    expect(props.get("--bg")).toBe("#101010");
  });

  it("refuses a --t1 below 4.5:1 against the default bg and keeps the old one", async () => {
    const { ct, props, store } = await load(undefined, "dark");
    expect(ct.setChromeColour("--t1", "#e0e0e0").ok).toBe(true);
    const r = ct.setChromeColour("--t1", "#222222"); // vs #0e1014
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toMatch(/contrast/i);
    expect(props.get("--t1")).toBe("#e0e0e0");
    expect(stored(store).dark["--t1"]).toBe("#e0e0e0");
  });

  it("uses the light default bg and the custom bg of the mode for the contrast check", async () => {
    const light = await load(undefined, "light");
    expect(light.ct.setChromeColour("--t1", "#f0f0f0").ok).toBe(false); // vs #f4f3ee
    expect(light.ct.setChromeColour("--t1", "#222222").ok).toBe(true);
    const dark = await load({ dark: { "--bg": "#ffffff" } }, "dark");
    expect(dark.ct.setChromeColour("--t1", "#f0f0f0").ok).toBe(false); // vs custom bg
    expect(dark.ct.setChromeColour("--t1", "#111111").ok).toBe(true);
  });

  it("reset removes the entry and inline chrome properties, leaving the accent", async () => {
    const { ct, store, props, acc } = await load(
      { dark: { "--bg": "#101010" }, light: { "--bg": "#eeeeee" } },
      "dark",
      "#00897b",
    );
    expect(props.get("--accent")).toBe("#00897b");
    ct.resetChromeColours();
    expect(store.has("netloom.theme.custom")).toBe(false);
    expect(props.has("--bg")).toBe(false);
    expect(store.get("netloom.accent")).toBe("#00897b");
    expect(props.get("--accent")).toBe("#00897b");
    expect(acc.currentAccent()).toBe("#00897b");
  });

  it("notifies subscribers on set and reset, not on refused input", async () => {
    const { ct } = await load(undefined, "dark");
    const fn = vi.fn();
    ct.onCustomThemeChange(fn);
    ct.setChromeColour("--bg", "#111111");
    expect(fn).toHaveBeenCalledTimes(1);
    ct.setChromeColour("--bg", "nope");
    expect(fn).toHaveBeenCalledTimes(1);
    ct.resetChromeColours();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("ignores corrupt stored data", async () => {
    const { props } = await load({ dark: { "--bg": "red", "--x": "#fff" }, light: 5 }, "dark");
    expect(props.size).toBe(0);
  });
});

const KICAD = JSON.stringify({
  meta: { name: "x" },
  schematic: {
    wire: "rgb(1, 2, 3)", pin_name: "rgb(4, 5, 6)", label_global: "rgba(7, 8, 9, 0.5)",
    component_outline: "rgb(10, 11, 12)", sheet_background: "rgba(13, 14, 15, 0.1)", bogus: "red",
  },
  board: { copper: { f: "rgb(20, 0, 0)", b: "rgb(0, 20, 0)", in1: "rgb(0, 0, 20)", in2: "rgb(20, 20, 0)", in3: "x" }, bogus: 1 },
});
const canvas = (s: Map<string, string>) => JSON.parse(s.get("netloom.theme.canvas") ?? "null");

async function loadPalettes(mode: "dark" | "light") {
  const env = await load(undefined, mode);
  const sch = await import("../src/sch/theme");
  const pcb = await import("../src/pcb/theme");
  return { ...env, sch, pcb };
}

describe("canvas colours (KiCad import)", () => {
  it("maps KiCad keys and stores them for the current mode only", async () => {
    const { ct, store } = await loadPalettes("dark");
    expect(ct.importKiCadTheme(KICAD)).toEqual({ ok: true });
    expect(canvas(store)).toEqual({
      dark: {
        sch: { wire: "rgb(1, 2, 3)", pinName: "rgb(4, 5, 6)", globalLabel: "rgba(7, 8, 9, 0.5)", body: "rgb(10, 11, 12)", sheetFill: "rgba(13, 14, 15, 0.1)" },
        pcb: { "F.Cu": "rgb(20, 0, 0)", "B.Cu": "rgb(0, 20, 0)", "In1.Cu": "rgb(0, 0, 20)", "In2.Cu": "rgb(20, 20, 0)" },
      },
    });
  });

  it("keeps the other mode's import", async () => {
    const { ct, store, theme } = await loadPalettes("dark");
    ct.importKiCadTheme(JSON.stringify({ schematic: { wire: "rgb(1,1,1)" } }));
    theme.setThemeMode("light");
    ct.importKiCadTheme(JSON.stringify({ schematic: { wire: "rgb(2,2,2)" } }));
    expect(canvas(store).dark.sch.wire).toBe("rgb(1,1,1)");
    expect(canvas(store).light.sch.wire).toBe("rgb(2,2,2)");
  });

  it("refuses invalid files and leaves stored colours unchanged", async () => {
    const { ct, store } = await loadPalettes("dark");
    ct.importKiCadTheme(KICAD);
    const before = store.get("netloom.theme.canvas");
    for (const t of ["not json", "[]", "null", "{}", '{"meta":{}}', '{"schematic":5}']) {
      expect(ct.importKiCadTheme(t)).toEqual({ ok: false, reason: "Not a KiCad colour theme" });
    }
    expect(store.get("netloom.theme.canvas")).toBe(before);
  });

  it("merges into schTheme without mutating the built-in palettes", async () => {
    const { ct, sch, theme } = await loadPalettes("dark");
    const builtin = { ...sch.schTheme() };
    ct.importKiCadTheme(KICAD);
    const t = sch.schTheme();
    expect(t.wire).toBe("rgb(1, 2, 3)");
    expect(t.body).toBe("rgb(10, 11, 12)");
    expect(t.bus).toBe(builtin.bus);
    theme.setThemeMode("light");
    expect(sch.schTheme().wire).not.toBe("rgb(1, 2, 3)");
    theme.setThemeMode("dark");
    ct.resetCanvasColours();
    expect(sch.schTheme()).toEqual(builtin);
  });

  it("merges into pcbTheme layers, including through the alias path", async () => {
    const { ct, pcb } = await loadPalettes("light");
    const builtin = pcb.pcbTheme().layer("F.Cu");
    ct.importKiCadTheme(KICAD);
    const t = pcb.pcbTheme();
    expect(t.layer("F.Cu")).toBe("rgb(20, 0, 0)");
    expect(t.layer(pcb.canonLayer("F.Cu"))).toBe("rgb(20, 0, 0)");
    expect(t.layer("In2.Cu")).toBe("rgb(20, 20, 0)");
    expect(t.layer("In3.Cu")).not.toBe("x");
    expect(t.layer("F.SilkS")).toBe("#7a6a00");
    ct.resetCanvasColours();
    expect(pcb.pcbTheme().layer("F.Cu")).toBe(builtin);
  });

  it("reset removes only the current mode's import and notifies", async () => {
    const { ct, store, theme } = await loadPalettes("dark");
    const fn = vi.fn();
    ct.onCustomThemeChange(fn);
    ct.importKiCadTheme(KICAD);
    theme.setThemeMode("light");
    ct.importKiCadTheme(KICAD);
    expect(fn).toHaveBeenCalledTimes(2);
    ct.resetCanvasColours();
    expect(fn).toHaveBeenCalledTimes(3);
    expect(Object.keys(canvas(store))).toEqual(["dark"]);
    ct.importKiCadTheme("nope");
    expect(fn).toHaveBeenCalledTimes(3);
    theme.setThemeMode("dark");
    ct.resetCanvasColours();
    expect(store.has("netloom.theme.canvas")).toBe(false);
  });

  it("loads stored imports at start and ignores corrupt ones", async () => {
    vi.resetModules();
    const env = setup();
    env.store.set("netloom.theme", "dark");
    env.store.set("netloom.theme.canvas", JSON.stringify({ dark: { sch: { wire: "red", zzz: "blue", bus: 5 }, pcb: 3 }, light: 9 }));
    const sch = await import("../src/sch/theme");
    await import("../src/ui/customTheme");
    expect(sch.schTheme().wire).toBe("red");
    expect((sch.schTheme() as Record<string, unknown>).zzz).toBeUndefined();
    expect(sch.schTheme().bus).toBe("#4a86d8");
  });
});
