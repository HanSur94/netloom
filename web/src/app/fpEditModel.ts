// Footprint editor: the description and its edits, and the drawing — no DOM.
// Board coordinates: mm, Y down.

import type { FpDesc, FpGraphic, FpPad, LibFinding, Pt } from "../api/types";

export const FP_GRID = 0.05;
export type FpSel = { kind: "pad" | "graphic"; index: number } | null;

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const f = (n: number) => +n.toFixed(4);

export const snap = (v: number, grid = FP_GRID) => +(Math.round(v / grid) * grid).toFixed(4);

export function emptyFootprint(name = "NEW_FOOTPRINT"): FpDesc {
  return { name, descr: "", tags: "", attr: "smd", pads: [], graphics: [] };
}

export const SMD_LAYERS = ["F.Cu", "F.Paste", "F.Mask"];
export const THT_LAYERS = ["*.Cu", "*.Mask"];

export function defaultPad(number: string, at: Pt, like?: FpPad): FpPad {
  const base: FpPad = like ?? { number, type: "smd", shape: "roundrect", at, angle: 0, size: [1, 1], drill: null, layers: [...SMD_LAYERS], rratio: 0.25, zone_connect: null, property: "" };
  return { ...base, layers: [...base.layers], size: [...base.size] as Pt, number, at };
}

/** The number after the highest one in use ("A3" style numbers count by their digits). */
export function nextPadNumber(fp: FpDesc): string {
  let best = 0;
  for (const p of fp.pads) {
    const m = /^(\d+)$/.exec(p.number);
    if (m) best = Math.max(best, Number(m[1]));
  }
  return String(best + 1);
}

/** A pad at a point, shaped like the selected pad (or a 1 mm SMD pad). */
export function addPad(fp: FpDesc, at: Pt, like?: FpPad): FpDesc {
  const p: Pt = [snap(at[0]), snap(at[1])];
  return { ...fp, pads: [...fp.pads, defaultPad(nextPadNumber(fp), p, like)] };
}

/** One pad field edited. Switching between SMD and through-hole brings the matching layers and a drill. */
export function editPad(fp: FpDesc, index: number, patch: Partial<FpPad>): FpDesc {
  const old = fp.pads[index];
  if (!old) return fp;
  const next: FpPad = { ...old, ...patch };
  if (patch.type && patch.type !== old.type) {
    const holed = patch.type === "thru_hole" || patch.type === "np_thru_hole";
    next.layers = holed ? [...THT_LAYERS] : [...SMD_LAYERS];
    next.drill = holed ? (old.drill ?? +(Math.min(next.size[0], next.size[1]) * 0.6).toFixed(3)) : null;
    if (holed && next.shape === "roundrect") next.shape = "circle";
  }
  return { ...fp, pads: fp.pads.map((p, i) => (i === index ? next : p)) };
}

export function moveSel(fp: FpDesc, sel: FpSel, delta: Pt): FpDesc {
  if (!sel) return fp;
  const d: Pt = [snap(delta[0]), snap(delta[1])];
  if (!d[0] && !d[1]) return fp;
  const add = (p: Pt): Pt => [f(p[0] + d[0]), f(p[1] + d[1])];
  if (sel.kind === "pad") return editPad(fp, sel.index, { at: add(fp.pads[sel.index].at) });
  const g = fp.graphics[sel.index];
  if (!g) return fp;
  const moved: FpGraphic = { ...g };
  if (g.a) moved.a = add(g.a);
  if (g.b) moved.b = add(g.b);
  if (g.c) moved.c = add(g.c);
  if (g.pts) moved.pts = g.pts.map(add);
  return { ...fp, graphics: fp.graphics.map((x, i) => (i === sel.index ? moved : x)) };
}

export function removeSel(fp: FpDesc, sel: FpSel): FpDesc {
  if (!sel) return fp;
  if (sel.kind === "pad") return { ...fp, pads: fp.pads.filter((_p, i) => i !== sel.index) };
  return { ...fp, graphics: fp.graphics.filter((_g, i) => i !== sel.index) };
}

/** Pads of an array added to the footprint (the template pad itself is replaced when asked). */
export function addArray(fp: FpDesc, pads: FpPad[], replace: number | null = null): FpDesc {
  const kept = replace === null ? fp.pads : fp.pads.filter((_p, i) => i !== replace);
  return { ...fp, pads: [...kept, ...pads] };
}

/** A courtyard rectangle around everything, 0.25 mm out, on a 0.01 mm grid (replaces an existing one). */
export function withCourtyard(fp: FpDesc, margin = 0.25): FpDesc {
  const others = fp.graphics.filter((g) => g.layer !== "F.CrtYd");
  const [x0, y0, x1, y1] = extent({ ...fp, graphics: others.filter((g) => g.layer === "F.Fab") });
  const up = (v: number) => +(Math.ceil((v + margin) / 0.01 - 1e-9) * 0.01).toFixed(2);
  const x = up(Math.max(Math.abs(x0), Math.abs(x1)));
  const y = up(Math.max(Math.abs(y0), Math.abs(y1)));
  return { ...fp, graphics: [...others, { kind: "rect", layer: "F.CrtYd", width: 0.05, a: [-x, -y], b: [x, y], fill: false }] };
}

function padBox(p: FpPad): [number, number, number, number] {
  const a = (p.angle * Math.PI) / 180;
  const w = Math.abs(p.size[0] * Math.cos(a)) + Math.abs(p.size[1] * Math.sin(a));
  const h = Math.abs(p.size[0] * Math.sin(a)) + Math.abs(p.size[1] * Math.cos(a));
  return [p.at[0] - w / 2, p.at[1] - h / 2, p.at[0] + w / 2, p.at[1] + h / 2];
}

/** [x0, y0, x1, y1] of pads and graphics; a 2 mm square when empty. */
export function extent(fp: FpDesc): [number, number, number, number] {
  const xs: number[] = [];
  const ys: number[] = [];
  for (const p of fp.pads) {
    const b = padBox(p);
    xs.push(b[0], b[2]);
    ys.push(b[1], b[3]);
  }
  for (const g of fp.graphics) {
    const pts: Pt[] = g.kind === "circle" && g.c && g.r ? [[g.c[0] - g.r, g.c[1] - g.r], [g.c[0] + g.r, g.c[1] + g.r]] : (g.pts ?? [g.a!, g.b!]);
    for (const p of pts) {
      xs.push(p[0]);
      ys.push(p[1]);
    }
  }
  if (!xs.length) return [-1, -1, 1, 1];
  return [f(Math.min(...xs)), f(Math.min(...ys)), f(Math.max(...xs)), f(Math.max(...ys))];
}

export function viewBox(fp: FpDesc): [number, number, number, number] {
  const [x0, y0, x1, y1] = extent(fp);
  const m = Math.max(x1 - x0, y1 - y0) * 0.12 + 0.6;
  return [f(x0 - m), f(y0 - m), f(x1 + m), f(y1 + m)];
}

export interface FpColors {
  layer(name: string): string;
  copper: string;
  pth: string;
  hole: string;
  text: string;
  sel: string;
  bad: string;
  grid: string;
}

export const FP_COLORS: FpColors = {
  layer: (name) => (/SilkS|Silkscreen/.test(name) ? "#e8e8d0" : /CrtYd|Courtyard/.test(name) ? "#d94fd9" : /Fab/.test(name) ? "#a3a3a3" : /Cu$/.test(name) ? "#c83c3c" : "#888"),
  copper: "#c83c3c", pth: "#c8a03c", hole: "#11151c", text: "#fff", sel: "#7ab0f5", bad: "#ff6b6b", grid: "rgba(128,128,128,0.25)",
};

/** The footprint as SVG. Items carry data-pad / data-graphic with their index. */
export function footprintEditSvg(fp: FpDesc, sel: FpSel, flagged: Set<number> = new Set(), colors: FpColors = FP_COLORS, box?: [number, number, number, number]): string {
  const [x0, y0, x1, y1] = box ?? viewBox(fp);
  const out: string[] = [];
  out.push(`<path d="M${f(x0)} 0H${f(x1)}M0 ${f(y0)}V${f(y1)}" stroke="${colors.grid}" stroke-width="${f((x1 - x0) / 600)}" fill="none"/>`);
  fp.graphics.forEach((g, i) => {
    const on = sel?.kind === "graphic" && sel.index === i;
    const c = on ? colors.sel : colors.layer(g.layer);
    const common = `data-graphic="${i}" stroke="${c}" stroke-width="${f(Math.max(g.width, 0.05))}" stroke-linecap="round" stroke-linejoin="round" fill="${g.fill ? c : "none"}"`;
    if (g.kind === "line" && g.a && g.b) out.push(`<line x1="${f(g.a[0])}" y1="${f(g.a[1])}" x2="${f(g.b[0])}" y2="${f(g.b[1])}" ${common}/>`);
    else if (g.kind === "rect" && g.a && g.b) out.push(`<rect x="${f(Math.min(g.a[0], g.b[0]))}" y="${f(Math.min(g.a[1], g.b[1]))}" width="${f(Math.abs(g.b[0] - g.a[0]))}" height="${f(Math.abs(g.b[1] - g.a[1]))}" ${common}/>`);
    else if (g.kind === "circle" && g.c && g.r) out.push(`<circle cx="${f(g.c[0])}" cy="${f(g.c[1])}" r="${f(g.r)}" ${common}/>`);
    else if (g.pts) out.push(`<polygon points="${g.pts.map((p) => `${f(p[0])},${f(p[1])}`).join(" ")}" ${common}/>`);
  });
  fp.pads.forEach((p, i) => {
    const on = sel?.kind === "pad" && sel.index === i;
    const holed = p.type === "thru_hole" || p.type === "np_thru_hole";
    const fill = p.type === "np_thru_hole" ? "none" : holed ? colors.pth : colors.copper;
    const [w, h] = p.size;
    const stroke = on ? colors.sel : flagged.has(i) ? colors.bad : "none";
    const sw = f(Math.max(Math.min(w, h) * 0.12, 0.04));
    const rx = p.shape === "roundrect" ? Math.min(w, h) * p.rratio : p.shape === "oval" ? Math.min(w, h) / 2 : 0;
    const shape = p.shape === "circle"
      ? `<circle cx="0" cy="0" r="${f(w / 2)}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      : `<rect x="${f(-w / 2)}" y="${f(-h / 2)}" width="${f(w)}" height="${f(h)}" rx="${f(rx)}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`;
    const hole = holed && p.drill ? `<circle cx="0" cy="0" r="${f(p.drill / 2)}" fill="${colors.hole}"/>` : "";
    const size = f(Math.max(0.18, Math.min(w, h) * 0.45));
    out.push(`<g data-pad="${i}" transform="translate(${f(p.at[0])} ${f(p.at[1])})${p.angle ? ` rotate(${f(-p.angle)})` : ""}">${shape}${hole}</g>` +
      (p.number ? `<text data-pad="${i}" x="${f(p.at[0])}" y="${f(p.at[1])}" font-size="${size}" text-anchor="middle" dominant-baseline="central" fill="${colors.text}" pointer-events="none">${esc(p.number)}</text>` : ""));
  });
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${f(x0)} ${f(y0)} ${f(x1 - x0)} ${f(y1 - y0)}" preserveAspectRatio="xMidYMid meet" font-family="ui-monospace, Menlo, monospace" role="img" aria-label="${esc(fp.name)}">${out.join("")}</svg>`;
}

export function flaggedPads(checks: LibFinding[]): Set<number> {
  const out = new Set<number>();
  for (const c of checks) for (const i of c.pads ?? []) out.add(i);
  return out;
}

/** The request for a pad array from the dialog's fields; a text names the first problem. */
export function arrayRequest(v: { kind: string; rows: string; cols: string; pitch_x: string; pitch_y: string; numbering: string; count: string; radius: string; start_angle: string; rotate: boolean }, pad: FpPad): Record<string, unknown> | string {
  const num = (s: string) => Number(s);
  const tpl = { type: pad.type, shape: pad.shape, size: pad.size, drill: pad.drill, layers: pad.layers, rratio: pad.rratio, zone_connect: pad.zone_connect, property: pad.property, angle: pad.angle };
  if (v.kind === "grid") {
    const rows = num(v.rows);
    const cols = num(v.cols);
    if (!Number.isInteger(rows) || !Number.isInteger(cols) || rows < 1 || cols < 1 || rows > 50 || cols > 50) return "rows and columns must be 1 to 50";
    if (!(num(v.pitch_x) > 0) || !(num(v.pitch_y || v.pitch_x) > 0)) return "the pitch must be greater than 0";
    return { kind: "grid", rows, cols, pitch_x: num(v.pitch_x), pitch_y: num(v.pitch_y || v.pitch_x), numbering: v.numbering, pad: tpl };
  }
  const count = num(v.count);
  if (!Number.isInteger(count) || count < 1 || count > 360) return "the count must be 1 to 360";
  if (!(num(v.radius) > 0)) return "the radius must be greater than 0";
  return { kind: "circular", count, radius: num(v.radius), start_angle: num(v.start_angle) || 0, rotate: v.rotate, pad: tpl };
}

/** The kinds of the package generator, with their labels; "package" takes its names from the server. */
export const GEN_KINDS: Record<string, string> = { chip: "Chip (R, C, L)", soic: "SOIC", bga: "BGA", package: "Package (by name)" };

/** What the package picker needs from the server: the package names, and the KiCad stock footprint of one. */
export interface PackageApi {
  packages(): Promise<string[]>;
  stock(name: string): Promise<string | null>;
}

/**
 * The state of the generator's Package picker: the server's names, the picked one and
 * the stock footprint of the picked one. A reply that belongs to an earlier load or an
 * earlier pick is dropped, so the state is always the state of the visible name.
 */
export class PackagePicker {
  status: "idle" | "loading" | "ready" | "failed" = "idle";
  names: string[] = [];
  error = "";
  picked = "";
  stock: string | null = null;
  private loadSeq = 0;
  private stockSeq = 0;

  constructor(private api: PackageApi, private changed: () => void) {}

  /** Fetch the names (every time, nothing is cached) and pick the first one. */
  async load(): Promise<void> {
    const seq = ++this.loadSeq;
    this.stockSeq++;
    this.status = "loading";
    this.names = [];
    this.error = "";
    this.picked = "";
    this.stock = null;
    this.changed();
    let names: string[];
    try {
      names = await this.api.packages();
    } catch (err) {
      if (seq !== this.loadSeq) return;
      this.status = "failed";
      this.error = err instanceof Error ? err.message : String(err);
      this.changed();
      return;
    }
    if (seq !== this.loadSeq) return;
    this.status = "ready";
    this.names = names;
    this.pick(names[0] ?? "");
  }

  /** Pick a name: the stock button goes at once, and the lookup for this name starts. */
  pick(name: string): void {
    const seq = ++this.stockSeq;
    this.picked = name;
    this.stock = null;
    this.changed();
    if (!name) return;
    this.api.stock(name).then((id) => {
      if (seq !== this.stockSeq) return;
      this.stock = id;
      this.changed();
    }, () => { /* a failed lookup is silent: only Generate stays */ });
  }

  /** Drop every reply that is still on its way (the kind was switched or the panel closed). */
  cancel(): void {
    this.loadSeq++;
    this.stockSeq++;
    this.status = "idle";
  }
}
