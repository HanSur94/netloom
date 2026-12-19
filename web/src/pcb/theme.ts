// Board palettes. Layer colours follow KiCad's roles; the light theme darkens
// them so thin silk and fab lines stay readable on a pale background.

import { canvasColours } from "../ui/customTheme";
import { isDark } from "../ui/themeMode";

const darkLayers: Record<string, string> = {
  "F.Cu": "#c83434", "B.Cu": "#4d7fc4", "In1.Cu": "#7fc87f", "In2.Cu": "#ce7d2c",
  "In3.Cu": "#4fcbcb", "In4.Cu": "#db628b", "In5.Cu": "#a7a5c6", "In6.Cu": "#28ccd9",
  "F.SilkS": "#f2eda1", "B.SilkS": "#e8b2a7",
  "F.Mask": "#d864ff", "B.Mask": "#02ffee", "F.Paste": "#b4a0a0", "B.Paste": "#00c2c2",
  "F.Fab": "#afafaf", "B.Fab": "#5858ff", "F.CrtYd": "#ff26e2", "B.CrtYd": "#26e9ff",
  "Edge.Cuts": "#d0d2cd", "Margin": "#ff26e2", "Dwgs.User": "#c2c2c2", "Cmts.User": "#5994dc",
};

const lightLayers: Record<string, string> = {
  "F.Cu": "#b3261e", "B.Cu": "#1f5bb8", "In1.Cu": "#2e8b3e", "In2.Cu": "#b5651d",
  "In3.Cu": "#138a8a", "In4.Cu": "#b23a6a", "In5.Cu": "#a7a5c6", "In6.Cu": "#28ccd9",
  "F.SilkS": "#7a6a00", "B.SilkS": "#8a4a3a",
  "F.Mask": "#8e2fb3", "B.Mask": "#00897b", "F.Paste": "#7b6262", "B.Paste": "#00838f",
  "F.Fab": "#6d6d6d", "B.Fab": "#3a3ab8", "F.CrtYd": "#b0129c", "B.CrtYd": "#0e87a8",
  "Edge.Cuts": "#202020", "Margin": "#b0129c", "Dwgs.User": "#5a5a5a", "Cmts.User": "#2c5ea8",
};

const ALIASES: Record<string, string> = {
  "F.Silkscreen": "F.SilkS", "B.Silkscreen": "B.SilkS",
  "F.Courtyard": "F.CrtYd", "B.Courtyard": "B.CrtYd",
  "User.Drawings": "Dwgs.User", "User.Comments": "Cmts.User",
};

export function pcbTheme() {
  const dark = isDark();
  const over = canvasColours().pcb;
  return {
    dark,
    background: dark ? "#0b0d11" : "#eceae3",
    board: dark ? "rgba(40,70,40,0.25)" : "rgba(60,120,60,0.10)",
    grid: dark ? "rgba(255,255,255,0.07)" : "rgba(0,0,0,0.14)",
    hole: dark ? "#0b0c0f" : "#fdfdf8",
    pth: dark ? "#c9a86d" : "#a07a2c",
    via: dark ? "#b9b9b9" : "#7d7d7d",
    ratsnest: dark ? "rgba(235,235,255,0.7)" : "rgba(30,30,80,0.75)",
    select: dark ? "#4da3ff" : "#1565c0",
    hover: dark ? "rgba(77,163,255,0.6)" : "rgba(21,101,192,0.6)",
    net: dark ? "#ffd24d" : "#d48a00",
    bad: "#ff3b3b",
    marker: dark ? "#ff5c8a" : "#d01060",
    changed: dark ? "#ff7ad9" : "#c2188f",
    layer(name: string): string {
      const key = ALIASES[name] || name;
      return over[key] || (dark ? darkLayers : lightLayers)[key] || (dark ? "#9aa0a8" : "#555b63");
    },
  };
}

export type PcbTheme = ReturnType<typeof pcbTheme>;

/** Canonical (short) layer name. */
export const canonLayer = (name: string) => ALIASES[name] || name;
