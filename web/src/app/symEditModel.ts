// Symbol editor: the description and its edits, and the drawing — no DOM.
// Library coordinates are mm with Y up; the drawing flips Y.

import type { LibFinding, Pt, SymDesc, SymGraphic, SymPin } from "../api/types";

export const SYM_GRID = 1.27;
export type SymSel = { kind: "pin" | "graphic"; index: number } | null;

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const f = (n: number) => +n.toFixed(3);

export const snap = (v: number, grid = SYM_GRID) => +(Math.round(v / grid) * grid).toFixed(4);
export const snapPt = (p: Pt, grid = SYM_GRID): Pt => [snap(p[0], grid), snap(p[1], grid)];

export function emptySymbol(name = "NEW_SYMBOL"): SymDesc {
  return {
    name, power: false, units: 1, fields: { Reference: "U", Value: name, Footprint: "", Datasheet: "" },
    pin_names: { offset: 1.016, hide: false }, pin_numbers: { hide: false },
    pins: [], graphics: [{ unit: 0, kind: "rect", a: [-5.08, 5.08], b: [5.08, -5.08], fill: "background", width: 0.254 }],
  };
}

/** What a unit tab shows: that unit's items and the ones shared by all units. */
export const inUnit = (item: { unit: number }, unit: number) => item.unit === unit || item.unit === 0;

/** The lowest positive pin number not in use. */
export function nextNumber(sym: SymDesc): string {
  const used = new Set(sym.pins.map((p) => p.number));
  let n = 1;
  while (used.has(String(n))) n++;
  return String(n);
}

/** A pin at a point: it points right when left of the origin, else left. */
export function addPin(sym: SymDesc, at: Pt, unit: number): SymDesc {
  const p = snapPt(at);
  const number = nextNumber(sym);
  const pin: SymPin = { unit, number, name: `P${number}`, type: "passive", shape: "line", at: p, angle: p[0] > 0 ? 180 : 0, length: 2.54, hidden: false };
  return { ...sym, pins: [...sym.pins, pin] };
}

export function editPin(sym: SymDesc, index: number, patch: Partial<SymPin>): SymDesc {
  if (!sym.pins[index]) return sym;
  return { ...sym, pins: sym.pins.map((p, i) => (i === index ? { ...p, ...patch } : p)) };
}

export function addRect(sym: SymDesc, a: Pt, b: Pt, unit: number): SymDesc {
  const [p, q] = [snapPt(a), snapPt(b)];
  if (p[0] === q[0] || p[1] === q[1]) return sym;
  return { ...sym, graphics: [...sym.graphics, { unit, kind: "rect", a: p, b: q, fill: "background", width: 0.254 }] };
}

export function addPoly(sym: SymDesc, pts: Pt[], unit: number): SymDesc {
  const clean = pts.map((p) => snapPt(p)).filter((p, i, all) => i === 0 || p[0] !== all[i - 1][0] || p[1] !== all[i - 1][1]);
  if (clean.length < 2) return sym;
  return { ...sym, graphics: [...sym.graphics, { unit, kind: "poly", pts: clean, fill: "none", width: 0.254 }] };
}

/** Move the selected item by a whole number of grid steps. */
export function moveSel(sym: SymDesc, sel: SymSel, delta: Pt): SymDesc {
  if (!sel) return sym;
  const d = snapPt(delta);
  if (!d[0] && !d[1]) return sym;
  const add = (p: Pt): Pt => [+(p[0] + d[0]).toFixed(4), +(p[1] + d[1]).toFixed(4)];
  if (sel.kind === "pin") return editPin(sym, sel.index, { at: add(sym.pins[sel.index].at) });
  const g = sym.graphics[sel.index];
  if (!g || g.locked) return sym;
  const moved: SymGraphic = g.kind === "rect" ? { ...g, a: add(g.a!), b: add(g.b!) } : { ...g, pts: g.pts!.map(add) };
  return { ...sym, graphics: sym.graphics.map((x, i) => (i === sel.index ? moved : x)) };
}

export function removeSel(sym: SymDesc, sel: SymSel): SymDesc {
  if (!sel) return sym;
  if (sel.kind === "pin") return { ...sym, pins: sym.pins.filter((_p, i) => i !== sel.index) };
  return { ...sym, graphics: sym.graphics.filter((_g, i) => i !== sel.index) };
}

/** One more unit, or one less: the last unit's own items go with it. */
export function setUnits(sym: SymDesc, units: number): SymDesc {
  const n = Math.max(1, Math.min(64, Math.round(units)));
  return { ...sym, units: n, pins: sym.pins.filter((p) => p.unit <= n), graphics: sym.graphics.filter((g) => g.unit <= n) };
}

export function pinEnd(p: SymPin): Pt {
  const a = (p.angle * Math.PI) / 180;
  return [+(p.at[0] + p.length * Math.cos(a)).toFixed(4), +(p.at[1] + p.length * Math.sin(a)).toFixed(4)];
}

/** [x0, y0, x1, y1] in drawing coordinates (Y down) of what a unit shows, with a margin. */
export function viewBox(sym: SymDesc, unit: number): [number, number, number, number] {
  const pts: Pt[] = [];
  for (const p of sym.pins) if (inUnit(p, unit)) pts.push(p.at, pinEnd(p));
  for (const g of sym.graphics) {
    if (!inUnit(g, unit)) continue;
    if (g.kind === "rect" && g.a && g.b) pts.push(g.a, g.b);
    else if (g.pts) pts.push(...g.pts);
    else if (g.data) {
      const d = g.data as { center?: Pt; radius?: number; start?: Pt; mid?: Pt; end?: Pt; at?: Pt; pts?: Pt[] };
      if (d.center && d.radius) pts.push([d.center[0] - d.radius, d.center[1] - d.radius], [d.center[0] + d.radius, d.center[1] + d.radius]);
      for (const q of [d.start, d.mid, d.end, d.at]) if (q) pts.push(q);
      if (d.pts) pts.push(...d.pts);
    }
  }
  if (!pts.length) pts.push([-7.62, -7.62], [7.62, 7.62]);
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => -p[1]);
  const m = 5.08;
  return [f(Math.min(...xs) - m), f(Math.min(...ys) - m), f(Math.max(...xs) + m), f(Math.max(...ys) + m)];
}

const C = { body: "#840000", fill: "#ffffc2", pin: "#840000", name: "#006464", num: "#a90000", sel: "#1565c0", bad: "#c62828", grid: "rgba(0,0,0,0.13)", locked: "#84000099" };

/** The unit as SVG. Items carry data-pin / data-graphic with their index; `flagged` pins are drawn in the error colour. */
export function symbolEditSvg(sym: SymDesc, unit: number, sel: SymSel, flagged: Set<number> = new Set(), draft: { kind: "rect" | "poly"; pts: Pt[] } | null = null, box?: [number, number, number, number]): string {
  const [x0, y0, x1, y1] = box ?? viewBox(sym, unit);
  const out: string[] = [];
  // grid dots
  const gx0 = Math.ceil(x0 / SYM_GRID) * SYM_GRID;
  const gy0 = Math.ceil(y0 / SYM_GRID) * SYM_GRID;
  const dots: string[] = [];
  if ((x1 - x0) / SYM_GRID < 120 && (y1 - y0) / SYM_GRID < 120) {
    for (let x = gx0; x <= x1; x += SYM_GRID) for (let y = gy0; y <= y1; y += SYM_GRID) dots.push(`M${f(x)} ${f(y)}h0`);
    out.push(`<path d="${dots.join("")}" stroke="${C.grid}" stroke-width="0.18" stroke-linecap="round" fill="none"/>`);
  }
  out.push(`<path d="M${f(x0)} 0H${f(x1)}M0 ${f(y0)}V${f(y1)}" stroke="${C.grid}" stroke-width="0.08" fill="none"/>`);
  sym.graphics.forEach((g, i) => {
    if (!inUnit(g, unit)) return;
    const on = sel?.kind === "graphic" && sel.index === i;
    const stroke = on ? C.sel : g.locked ? C.locked : C.body;
    const fill = g.fill === "background" ? C.fill : g.fill === "outline" ? C.body : "none";
    const common = `data-graphic="${i}" stroke="${stroke}" stroke-width="${f(Math.max(g.width ?? 0.254, 0.2))}" stroke-linejoin="round" stroke-linecap="round"`;
    if (g.kind === "rect" && g.a && g.b) {
      out.push(`<rect x="${f(Math.min(g.a[0], g.b[0]))}" y="${f(Math.min(-g.a[1], -g.b[1]))}" width="${f(Math.abs(g.b[0] - g.a[0]))}" height="${f(Math.abs(g.b[1] - g.a[1]))}" fill="${fill}" ${common}/>`);
    } else if (g.kind === "poly" && g.pts) {
      out.push(`<polyline points="${g.pts.map((p) => `${f(p[0])},${f(-p[1])}`).join(" ")}" fill="${fill}" ${common}/>`);
    } else if (g.data) {
      const d = g.data as { center?: Pt; radius?: number; start?: Pt; mid?: Pt; end?: Pt; at?: Pt; text?: string; pts?: Pt[] };
      if (d.center && d.radius) out.push(`<circle cx="${f(d.center[0])}" cy="${f(-d.center[1])}" r="${f(d.radius)}" fill="none" ${common}/>`);
      else if (d.start && d.mid && d.end) out.push(`<path d="M${f(d.start[0])} ${f(-d.start[1])}Q${f(2 * d.mid[0] - (d.start[0] + d.end[0]) / 2)} ${f(-(2 * d.mid[1] - (d.start[1] + d.end[1]) / 2))} ${f(d.end[0])} ${f(-d.end[1])}" fill="none" ${common}/>`);
      else if (d.pts) out.push(`<polyline points="${d.pts.map((p) => `${f(p[0])},${f(-p[1])}`).join(" ")}" fill="none" ${common}/>`);
      else if (d.at && d.text) out.push(`<text data-graphic="${i}" x="${f(d.at[0])}" y="${f(-d.at[1])}" font-size="1.4" fill="${stroke}" text-anchor="middle" dominant-baseline="central">${esc(d.text)}</text>`);
    }
  });
  sym.pins.forEach((p, i) => {
    if (!inUnit(p, unit)) return;
    const on = sel?.kind === "pin" && sel.index === i;
    const color = on ? C.sel : flagged.has(i) ? C.bad : C.pin;
    const e = pinEnd(p);
    const horizontal = p.angle === 0 || p.angle === 180;
    const dir = p.angle === 0 ? 1 : p.angle === 180 ? -1 : 0;
    const vdir = p.angle === 90 ? -1 : p.angle === 270 ? 1 : 0;       // drawing Y is down
    const mid: Pt = [(p.at[0] + e[0]) / 2, -(p.at[1] + e[1]) / 2];
    const nameAt: Pt = [e[0] + dir * 0.8, -e[1] + vdir * 0.8];
    const anchor = horizontal ? (dir > 0 ? "start" : "end") : "middle";
    const base = horizontal ? "central" : vdir > 0 ? "hanging" : "alphabetic";
    out.push(`<g data-pin="${i}" opacity="${p.hidden ? 0.45 : 1}">` +
      `<line x1="${f(p.at[0])}" y1="${f(-p.at[1])}" x2="${f(e[0])}" y2="${f(-e[1])}" stroke="${color}" stroke-width="${on ? 0.36 : 0.2}" stroke-linecap="round"/>` +
      `<line x1="${f(p.at[0])}" y1="${f(-p.at[1])}" x2="${f(e[0])}" y2="${f(-e[1])}" stroke="transparent" stroke-width="1.6"/>` +
      `<circle cx="${f(p.at[0])}" cy="${f(-p.at[1])}" r="0.42" fill="none" stroke="${color}" stroke-width="0.14"/>` +
      (p.shape.includes("inverted") ? `<circle cx="${f(e[0] - dir * 0.5)}" cy="${f(-e[1] - vdir * 0.5)}" r="0.5" fill="${C.fill}" stroke="${color}" stroke-width="0.16"/>` : "") +
      (sym.pin_names?.hide ? "" : `<text x="${f(nameAt[0])}" y="${f(nameAt[1])}" font-size="1.25" fill="${on ? C.sel : C.name}" text-anchor="${anchor}" dominant-baseline="${base}">${esc(p.name.replace(/[{}~]/g, ""))}</text>`) +
      (sym.pin_numbers?.hide ? "" : `<text x="${f(mid[0] + (horizontal ? 0 : -0.5))}" y="${f(mid[1] - (horizontal ? 0.5 : 0))}" font-size="1.05" fill="${on ? C.sel : C.num}" text-anchor="${horizontal ? "middle" : "end"}" dominant-baseline="${horizontal ? "alphabetic" : "central"}">${esc(p.number)}</text>`) +
      `</g>`);
  });
  if (draft && draft.pts.length) {
    const pts = draft.pts;
    if (draft.kind === "rect" && pts.length === 2) {
      out.push(`<rect x="${f(Math.min(pts[0][0], pts[1][0]))}" y="${f(Math.min(-pts[0][1], -pts[1][1]))}" width="${f(Math.abs(pts[1][0] - pts[0][0]))}" height="${f(Math.abs(pts[1][1] - pts[0][1]))}" fill="none" stroke="${C.sel}" stroke-width="0.2" stroke-dasharray="0.6 0.4"/>`);
    } else {
      out.push(`<polyline points="${pts.map((p) => `${f(p[0])},${f(-p[1])}`).join(" ")}" fill="none" stroke="${C.sel}" stroke-width="0.2" stroke-dasharray="0.6 0.4"/>`);
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${f(x0)} ${f(y0)} ${f(x1 - x0)} ${f(y1 - y0)}" preserveAspectRatio="xMidYMid meet" font-family="ui-monospace, Menlo, monospace" role="img" aria-label="${esc(sym.name)}">${out.join("")}</svg>`;
}

/** Indexes of the pins a list of findings names. */
export function flaggedPins(checks: LibFinding[]): Set<number> {
  const out = new Set<number>();
  for (const c of checks) for (const i of c.pins ?? []) out.add(i);
  return out;
}
