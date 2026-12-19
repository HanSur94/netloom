// Assembly maths and edits without DOM or three.js (#426). The placement rule is
// the one of scripts/netloom/assembly.py: the centre of a board's outline goes to
// (x, y) in assembly millimetres (y down, as in KiCad), the board turns by `rot`
// degrees about it (positive: counter-clockwise on screen) and `z` is the height of
// its bottom face.

import type { AsmBoardInfo, AsmCable, AsmCableType, AsmConnector, AsmEnd, AsmExit, AsmFinding, AsmPad, AsmPlace, AsmResolved, AsmWire, Assembly } from "../api/types";

export type Vec3 = [number, number, number];

type M3 = [number, number, number, number, number, number, number, number, number];

/** The board's turn as a row-major 3x3 matrix in a right-handed frame with y up the screen
 *  (x, -y, z of the assembly): `rot` about z, then `ry` about y, then `rx` about x. The
 *  order of FreeCAD's Rotation(yaw, pitch, roll) and of assembly.rotation() on the server. */
export function rotation(place: AsmPlace): M3 {
  const r = (d: number | undefined) => ((d ?? 0) * Math.PI) / 180;
  const [a, b, c] = [r(place.rot), r(place.ry), r(place.rx)];
  const [ca, sa, cb, sb, cc, sc] = [Math.cos(a), Math.sin(a), Math.cos(b), Math.sin(b), Math.cos(c), Math.sin(c)];
  return [
    ca * cb, ca * sb * sc - sa * cc, ca * sb * cc + sa * sc,
    sa * cb, sa * sb * sc + ca * cc, sa * sb * cc - ca * sc,
    -sb, cb * sc, cb * cc,
  ];
}

const apply = (m: M3, v: Vec3): Vec3 => [
  m[0] * v[0] + m[1] * v[1] + m[2] * v[2],
  m[3] * v[0] + m[4] * v[1] + m[5] * v[2],
  m[6] * v[0] + m[7] * v[1] + m[8] * v[2],
];

/** Board millimetres (and height above the board's bottom) -> assembly millimetres. The
 *  board turns about its outline centre on its bottom face. */
export function toAssembly(info: Pick<AsmBoardInfo, "center">, place: AsmPlace, x: number, y: number, z = 0): Vec3 {
  const r = apply(rotation(place), [x - info.center[0], info.center[1] - y, z]);
  return [place.x + r[0], place.y - r[1], place.z + r[2]];
}

/** A direction in the board's frame (x right, y down as in KiCad, z up) -> assembly. */
export function toAssemblyDir(place: AsmPlace, v: Vec3): Vec3 {
  const r = apply(rotation(place), [v[0], -v[1], v[2]]);
  return [r[0], -r[1], r[2]];
}

/** three.js world transform of a board's glTF (board coordinates in metres, X = x, Z = y,
 *  Y up from the board's bottom): first `offset`, then the row-major turn `matrix`, then
 *  `position`. three.js axes are (x, z, -y) of the frame `rotation` works in. */
export function worldTransform(info: Pick<AsmBoardInfo, "center">, place: AsmPlace): { offset: Vec3; matrix: M3; position: Vec3 } {
  const m = rotation(place);
  // P m P^T with P: (x, y, z) -> (x, z, -y)
  return {
    offset: [-info.center[0] / 1000, 0, -info.center[1] / 1000],
    matrix: [m[0], m[2], -m[1], m[6], m[8], -m[7], -m[3], -m[5], m[4]],
    position: [place.x / 1000, place.z / 1000, place.y / 1000],
  };
}

/** The turn of a three.js row-major matrix (as `worldTransform` makes it) back to the
 *  board's rot, ry and rx in degrees, rounded to 0.1. */
export function anglesOf(t: M3): { rot: number; ry: number; rx: number } {
  // undo P m P^T: m[0]=t0, m[1]=-t2, m[2]=t1, m[3]=-t6, m[4]=t8, m[5]=-t7, m[6]=t3, m[7]=-t5, m[8]=t4
  const m = [t[0], -t[2], t[1], -t[6], t[8], -t[7], t[3], -t[5], t[4]];
  const deg = (r: number) => Math.round(((r * 180) / Math.PI) * 10) / 10 + 0;
  const ry = Math.asin(Math.max(-1, Math.min(1, -m[6])));
  if (Math.abs(m[6]) > 0.99999) {       // tilted straight up or down: put the turn into rot
    return { rot: deg(Math.atan2(-m[1], m[4])), ry: deg(ry), rx: 0 };
  }
  return { rot: deg(Math.atan2(m[3], m[0])), ry: deg(ry), rx: deg(Math.atan2(m[7], m[8])) };
}

/** Assembly millimetres -> three.js world metres. */
export const toWorld = (p: Vec3): Vec3 => [p[0] / 1000, p[2] / 1000, p[1] / 1000];
/** An assembly direction -> three.js world (no scaling). */
export const toWorldDir = (v: Vec3): Vec3 => [v[0], v[2], v[1]];

const add = (a: Vec3, b: Vec3, k = 1): Vec3 => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const norm = (v: Vec3): Vec3 => {
  const l = Math.hypot(...v) || 1;
  return [v[0] / l, v[1] / l, v[2] / l];
};

/** Where a mated plug starts above the board (`height`, mm) and how long it is (`plug`):
 *  a plug slides over a pin header down to its plastic spacer, into a JST shroud nearly to
 *  the board, and onto the top of a pin socket. By footprint name. */
export function connectorSize(lib: string): { height: number; plug: number; pitch: number } {
  const pitch = Number(/[_-]P(\d+(?:\.\d+)?)mm/i.exec(lib)?.[1] ?? 2.54);
  if (/JST[_ -]?SH|Qwiic|STEMMA/i.test(lib)) return { height: 0.6, plug: 4.5, pitch };
  if (/JST[_ -]?GH|PicoBlade/i.test(lib)) return { height: 0.8, plug: 5.5, pitch };
  if (/JST[_ -]?PH/i.test(lib)) return { height: 1, plug: 7, pitch };
  if (/JST[_ -]?XH/i.test(lib)) return { height: 1, plug: 8, pitch };
  if (/IDC|Box_?Header/i.test(lib)) return { height: 3, plug: 9, pitch };
  if (/PinSocket/i.test(lib)) return { height: 8.5, plug: 8, pitch };
  if (/PinHeader/i.test(lib)) return { height: 2.6, plug: 14, pitch };
  return { height: 3, plug: 5, pitch };
}

const SIDE: Record<string, Vec3> = { right: [1, 0, 0], left: [-1, 0, 0], top: [0, -1, 0], bottom: [0, 1, 0] };

/** The exit an "auto" end takes: up (down for a part on the back), or for a right-angle
 *  connector toward the board edge nearest to it. */
export function autoExit(info: AsmBoardInfo, con: AsmConnector, at: [number, number]): Exclude<AsmExit, "auto"> {
  if (/Horizontal|Right_?Angle|_RA\b/i.test(con.lib)) {
    const [x0, y0, x1, y1] = info.outline;
    const d = { right: x1 - at[0], left: at[0] - x0, top: at[1] - y0, bottom: y1 - at[1] };
    return (Object.entries(d).sort((a, b) => a[1] - b[1])[0][0]) as Exclude<AsmExit, "auto">;
  }
  return con.side === "B" ? "down" : "up";
}

export interface CableEnd {
  start: Vec3;                 // where the wires leave the plug (assembly mm)
  dir: Vec3;                   // the way they leave
  across: Vec3;                // along the pin row
  exit: Exclude<AsmExit, "auto">;
  plug: { center: Vec3; size: Vec3; gender: "female" | "male" | null };   // size: along, across, thick
}

/** The cable's plug on a connector and where its wires leave it, or null when the board or
 *  part is unknown. The plug sits on top of the connector (or beside it, for a side exit). */
export function cableEnd(res: AsmResolved, end: AsmEnd): CableEnd | null {
  const board = res.assembly.boards.find((b) => b.id === end.board);
  const info = board && res.boards[board.id];
  if (!board || !info) return null;
  const con = info.connectors.find((c) => c.ref === end.ref);
  if (!con) return null;
  const pts = con.pads.length ? con.pads.map((p) => p.at) : [con.at];
  const at: [number, number] = [pts.reduce((s, p) => s + p[0], 0) / pts.length, pts.reduce((s, p) => s + p[1], 0) / pts.length];
  const size = connectorSize(con.lib);
  const exit = end.exit && end.exit !== "auto" ? end.exit : autoExit(info, con, at);
  const back = con.side === "B";
  const surface = back ? 0 : info.thickness;
  const up: Vec3 = [0, 0, back ? -1 : 1];
  // the pin row: first to last pad, or across the board when there is one pad
  const first = pts[0];
  const last = pts[pts.length - 1];
  let row: Vec3 = pts.length > 1 ? norm([last[0] - first[0], last[1] - first[1], 0]) : [1, 0, 0];
  const span = Math.max(Math.hypot(last[0] - first[0], last[1] - first[1]) + size.pitch, size.pitch * 1.5);
  let dir: Vec3;
  let base: Vec3;               // where the plug starts, board frame
  if (exit === "up" || exit === "down") {
    dir = [0, 0, exit === "up" ? 1 : -1];
    // on the connector's own side the plug sits on top of it; on the other side (pins
    // through the board) it starts at that face
    const own = (exit === "up") !== back;
    const z = exit === "up" ? (own ? surface + size.height : info.thickness) : (own ? -size.height : 0);
    base = [at[0], at[1], z];
  } else {
    dir = SIDE[exit];
    if (Math.abs(row[0] * dir[0] + row[1] * dir[1]) > 0.9) row = [-dir[1], dir[0], 0];   // the row runs across the exit
    base = add([at[0], at[1], surface + (up[2] * size.height) / 2], dir, size.pitch);
  }
  const centerB = add(base, dir, size.plug / 2);
  const startB = add(base, dir, size.plug);
  const P = (v: Vec3) => toAssembly(info, board.place, v[0], v[1], v[2]);
  const gender = end.plug ?? (con.gender === "male" ? "female" : con.gender === "female" ? "male" : null);
  return {
    start: P(startB),
    dir: norm(toAssemblyDir(board.place, dir)),
    across: norm(toAssemblyDir(board.place, row)),
    exit,
    plug: { center: P(centerB), size: [size.plug, span, size.pitch * 1.6 + 1], gender },
  };
}

/** How a cable bends: `reach` is the share of the span it runs straight out of each plug,
 *  `sag` the share of its slack it hangs down. A stiff cable keeps its shape. */
export const CABLE_STIFFNESS = { reach: 0.45, minReach: 10, maxReach: 60, slackReach: 0.5, sag: 0.1, spanSag: 0.04 };

/** Points of a cable between two ends (assembly mm): it leaves each plug straight along its
 *  exit, bends over in a wide arc and sags a little in the middle, more when it is longer
 *  than the straight line. */
export function cablePath(a: Vec3, da: Vec3, b: Vec3, db: Vec3, lengthMm: number | null, steps = 32): Vec3[] {
  const span = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
  const slack = lengthMm && lengthMm > span ? Math.sqrt(lengthMm * lengthMm - span * span) / 2 : span * 0.25;
  const k = CABLE_STIFFNESS;
  // extra length goes into a wider arc out of the plugs rather than into sag
  const reach = Math.max(k.minReach, Math.min(k.maxReach, span * k.reach + slack * k.slackReach));
  const sag = slack * k.sag + span * k.spanSag;
  const ctrl: Vec3[] = [a, add(a, da, reach), add(b, db, reach), b];
  const out: Vec3[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const u = 1 - t;
    const w = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
    const p: Vec3 = [0, 0, 0];
    for (let k = 0; k < 4; k++) for (let d = 0; d < 3; d++) p[d] += w[k] * ctrl[k][d];
    // gravity only in the middle: the ends stay straight out of the plugs
    p[2] -= Math.pow(Math.sin(Math.PI * t), 2) * sag;
    out.push(p);
  }
  out[0] = [...a];          // exactly at the plugs, without rounding residue
  out[steps] = [...b];
  return out;
}

/** The pin map with the far ends of two wires exchanged (the "crossed" fix). */
export function swapWires(cable: AsmCable, a: number, b: number): AsmCable {
  const wa = cable.wires.find((w) => w.n === a);
  const wb = cable.wires.find((w) => w.n === b);
  if (!wa || !wb) return cable;
  return {
    ...cable,
    wires: cable.wires.map((w) => (w.n === a ? { ...w, to: wb.to } : w.n === b ? { ...w, to: wa.to } : w)),
  };
}

/** Pin 1 to pin 1, 2 to 2 … as far as both connectors have the pin. */
export function straightWires(from: AsmPad[], to: AsmPad[]): AsmWire[] {
  const there = new Set(to.map((p) => p.number));
  return from.filter((p) => there.has(p.number)).map((p, i) => ({ n: i + 1, from: p.number, to: p.number }));
}

/** W1, W2 …: the first free cable id. */
/** The catalog entry of a cable's type, or undefined for free text. */
export function cableType(types: AsmCableType[], type: string): AsmCableType | undefined {
  return types.find((t) => t.id === type);
}

/** What the cable list shows for a type: the catalog label without its note, or the text. */
export function typeName(types: AsmCableType[], type: string): string {
  const t = cableType(types, type);
  return t ? t.label.replace(/ \(.*\)$/, "") : type;
}

/** Wire spacing and thickness in 3D: a ribbon lies flat at 1.27 mm, others as thick as a wire. */
export function wireLook(t: AsmCableType | undefined): { spacing: number; radius: number } {
  const dia = t?.dia_mm ?? 1.0;
  return { spacing: t?.id === "idc-ribbon" ? 1.27 : dia * 1.05, radius: dia / 2 };
}

export function nextCableId(asm: Assembly): string {
  const taken = new Set(asm.cables.map((c) => c.id));
  let n = 1;
  while (taken.has(`W${n}`)) n++;
  return `W${n}`;
}

/** Findings about one cable and, when given, one of its wires. */
export function findingsFor(checks: AsmFinding[], cable: string, wire?: number): AsmFinding[] {
  return checks.filter((f) => f.cable === cable && (wire === undefined || f.wire === wire || (f.wires ?? []).includes(wire)));
}

/** "+3V3=500, 5V=1000" <-> {"+3V3": 500, "5V": 1000}. Bad parts are dropped. */
export function parseMa(text: string): Record<string, number> {
  const out: Record<string, number> = {};
  for (const part of text.split(",")) {
    const m = /^\s*([^=\s][^=]*?)\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*(?:mA)?\s*$/i.exec(part);
    if (m) out[m[1]] = Number(m[2]);
  }
  return out;
}
export const formatMa = (m: Record<string, number> | undefined): string =>
  Object.entries(m ?? {}).map(([k, v]) => `${k}=${v}`).join(", ");

/** A deep copy to edit before saving. */
export const cloneAssembly = (a: Assembly): Assembly => JSON.parse(JSON.stringify(a)) as Assembly;

/** The schematic next to a board file, when the project has it. */
export function schematicOf(pcb: string, schFiles: string[]): string | null {
  const sch = pcb.replace(/\.kicad_pcb$/, ".kicad_sch");
  return schFiles.includes(sch) ? sch : null;
}

/** Severity counts for the list header. */
export function tally(checks: AsmFinding[]): { errors: number; warnings: number } {
  return {
    errors: checks.filter((f) => f.severity === "error").length,
    warnings: checks.filter((f) => f.severity === "warning").length,
  };
}

/** Wire colours: the usual ones for the first pins, then a cycle. */
export const WIRE_COLORS = ["#e5646a", "#c2c7cf", "#e0c341", "#5b9df5", "#4fb87f", "#c27ae6", "#e08a3a", "#9aa1ad"];
