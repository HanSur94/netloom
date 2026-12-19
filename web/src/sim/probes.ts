// Simulation probes: which net voltages / part currents the plot shows.
// Probes are kept by net name and reference (stable across edits; net ids
// are renumbered on every reload) and resolved against the current document.

import type { Pt, SchDocument, SimTrace } from "../api/types";
import type { PointerInfo, Tool } from "../editor/canvasView";
import type { SchEditor } from "../sch/editor";
import type { Hit } from "../sch/scene";

export type Probe = { kind: "v"; net: string } | { kind: "i"; ref: string };

export const PROBE_COLORS = ["#4da3ff", "#ff7a59", "#3fbf7f", "#e0a83a", "#c58ae6", "#3fb8c4", "#ff6fae", "#9aae3c"];
const GROUND = new Set(["0", "GND", "GNDA", "AGND", "DGND"]);

export const probeKey = (p: Probe) => (p.kind === "v" ? `v:${p.net}` : `i:${p.ref}`);

/** The list with `p` in it: unchanged when that probe is already there. */
export const addProbe = (list: Probe[], p: Probe): Probe[] =>
  list.some((x) => probeKey(x) === probeKey(p)) ? list : [...list, p];
export const probeLabel = (p: Probe) => (p.kind === "v" ? `V(${p.net.replace(/^\//, "")})` : `I(${p.ref})`);
export const isGround = (net: string) => GROUND.has(net);

export function matches(p: Probe, t: SimTrace): boolean {
  return p.kind === "v" ? t.net_name === p.net : t.ref === p.ref;
}

/** Probe for what was clicked: a wire / pin / label measures its net, a part its current. */
export function probeFor(doc: SchDocument, hit: Hit): Probe | null {
  if (hit.kind === "symbol" && hit.sym) return hit.sym.power ? null : { kind: "i", ref: hit.sym.ref };
  if (hit.net === null) return null;
  const net = doc.nets.find((n) => n.id === hit.net);
  return net && !isGround(net.name) ? { kind: "v", net: net.name } : null;
}

/** Nets worth plotting when the user has not probed anything: named ones. */
export function defaultProbes(doc: SchDocument): Probe[] {
  const named = doc.nets.filter((n) => !isGround(n.name) && !/^(Net-|unconnected-)/.test(n.name) && n.pins.length);
  return named.slice(0, 8).map((n) => ({ kind: "v", net: n.name }));
}

/** Where a net's call-out goes: the middle of its longest wire (labels keep
 * their own text readable), else its label, else a pin. */
export function netAnchor(doc: SchDocument, netId: number): Pt | null {
  let best: Pt | null = null;
  let len = -1;
  for (const w of doc.wires) {
    if (w.net !== netId) continue;
    for (let k = 1; k < w.pts.length; k++) {
      const [a, b] = [w.pts[k - 1], w.pts[k]];
      const l = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (l > len) {
        len = l;
        best = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      }
    }
  }
  if (best) return best;
  const label = doc.labels.find((l) => l.net === netId);
  if (label) return label.at;
  for (const s of doc.symbols) for (const p of s.pins) if (p.net === netId) return p.at;
  return null;
}

export function partAnchor(doc: SchDocument, ref: string): Pt | null {
  const s = doc.symbols.find((x) => x.ref === ref);
  return s ? [s.bbox[2], s.bbox[1]] : null;
}

/** Click a wire for its voltage, a part for its current. */
export class ProbeTool implements Tool {
  readonly name = "probe";

  constructor(private ed: SchEditor, private onProbe: (hit: Hit) => void) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const hit = this.ed.hitAt(e.world);
    if (hit) this.onProbe(hit);
  }

  move(e: PointerInfo): void {
    this.ed.setHover(this.ed.hitAt(e.world));
  }

  up(): void {}

  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") {
      this.ed.use("select");
      return true;
    }
    return false;
  }

  cancel(): void {
    this.ed.setHover(null);
  }
}
