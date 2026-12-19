// Schematic palettes: KiCad's colour roles, one set per UI theme.

import { canvasColours } from "../ui/customTheme";
import { isDark } from "../ui/themeMode";

const dark = {
  background: "#0b0d11",
  paper: "#181b21",
  paperEdge: "#2a2f38",
  grid: "rgba(255,255,255,0.08)",
  wire: "#4fb37a",
  bus: "#4a86d8",
  junction: "#4fb37a",
  noConnect: "#6b82ff",
  body: "#d0705f",
  bodyFill: "rgba(208,112,95,0.09)",
  pin: "#d0705f",
  pinName: "#63b9c9",
  pinNumber: "#a8836f",
  reference: "#6fc4b0",
  value: "#6fc4b0",
  field: "#8c94a0",
  label: "#e4e6ea",
  globalLabel: "#e0a83a",
  hierLabel: "#c08ae6",
  sheet: "#b28de0",
  sheetFill: "rgba(178,141,224,0.05)",
  note: "#99a1ad",
  missing: "#ff5c5c",
  hover: "rgba(77,163,255,0.55)",
  select: "#4da3ff",
  net: "#ffd24d",
  changed: "#ff7ad9",
  ghost: "rgba(77,163,255,0.8)",
};

export type Theme = typeof dark;

const light: Theme = {
  background: "#eceae3",
  paper: "#fffffb",
  paperEdge: "#c9c6bb",
  grid: "rgba(0,0,0,0.16)",
  wire: "#11893d",
  bus: "#1f45c4",
  junction: "#11893d",
  noConnect: "#2c3fd1",
  body: "#8a0d0d",
  bodyFill: "#fdfbd0",
  pin: "#8a0d0d",
  pinName: "#00666a",
  pinNumber: "#a2241d",
  reference: "#00666a",
  value: "#00666a",
  field: "#7b7f86",
  label: "#141414",
  globalLabel: "#9a4d00",
  hierLabel: "#6a3aa5",
  sheet: "#7a2b77",
  sheetFill: "rgba(122,43,119,0.04)",
  note: "#36508f",
  missing: "#d01010",
  hover: "rgba(21,101,192,0.55)",
  select: "#1565c0",
  net: "#d48a00",
  changed: "#c2188f",
  ghost: "rgba(21,101,192,0.8)",
};

/** Current palette (read at draw time). */
export function schTheme(): Theme {
  const base = isDark() ? dark : light;
  const over = canvasColours().sch;
  if (over === merged.over && base === merged.base) return merged.theme;
  merged = { base, over, theme: Object.keys(over).length ? { ...base, ...over } : base };
  return merged.theme;
}

// merged palette, rebuilt only when the mode or the imported colours change
let merged: { base: Theme; over: object; theme: Theme } = { base: dark, over: {}, theme: dark };
