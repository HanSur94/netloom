// How the Design navigator sorts nets: Power / Ground / Signal, and which board net class a net is in.

export type NetGroup = "power" | "ground" | "signal";

const GROUND = /^(gnd|agnd|dgnd|pgnd|gnda|gndd|vss|0v|earth)$/i;
const POWER = /^(\+|vcc|vdd|vbus|vin|vbat)/i;

const bare = (name: string) => name.replace(/^\//, ""); // hierarchical prefix

export function isGroundName(name: string): boolean {
  return GROUND.test(bare(name));
}

/** Board nets carry no symbols, so the name decides: supply prefixes are Power. */
export function boardNetGroup(name: string): NetGroup {
  if (isGroundName(name)) return "ground";
  return POWER.test(bare(name)) ? "power" : "signal";
}

/** Schematic nets: a power symbol (#PWR, or a power-true symbol) on the net makes it Power, or Ground by name. PWR_FLAGs (#FLG) do not count. */
export function schematicNetGroup(name: string, pins: { ref: string; power?: boolean }[]): NetGroup {
  if (isGroundName(name)) return "ground";
  return pins.some((p) => p.ref.startsWith("#PWR") || p.power === true) ? "power" : "signal";
}

/** A net of the Design outline: its group, board net class (null: Default or none) and DRC error count. */
export interface OutlineNet {
  name: string;
  pins: number | null;
  group: NetGroup;
  cls: string | null;
  drc: number;
}

const SECTIONS: { group: NetGroup; title: string }[] = [
  { group: "power", title: "Power" },
  { group: "ground", title: "Ground" },
  { group: "signal", title: "Signal" },
];

/** The navigator's net sections in fixed order; a group without nets is left out. */
export function netSections(nets: OutlineNet[]): { title: string; nets: OutlineNet[] }[] {
  return SECTIONS.map((s) => ({ title: s.title, nets: nets.filter((n) => n.group === s.group) })).filter((s) => s.nets.length);
}

/** fnmatch-style: * and ? only, case-sensitive, the whole name. */
export function globMatch(pattern: string, name: string): boolean {
  const re = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${re}$`, "s").test(name);
}

/** The class of the first pattern (in netclass_patterns order) matching the net, mirroring board_rules._class_for; null for Default or none. */
export function classForNet(patterns: { pattern: string; netclass: string }[], net: string): string | null {
  for (const p of patterns) if (globMatch(p.pattern, net)) return p.netclass === "Default" ? null : p.netclass;
  return null;
}

/** Accessible name of a net row: "USB_D+ · class USB_90R · 2 DRC errors". */
export function netRowLabel(n: OutlineNet): string {
  return [n.name, n.cls ? `class ${n.cls}` : "", n.drc > 0 ? `${n.drc} DRC error${n.drc === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
}
