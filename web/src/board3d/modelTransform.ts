// Maths for the 3D model transform of a footprint (offset / rotate / scale) and for auto-align.
// Pure: no DOM, no renderer.
//
// Coordinate systems
//  - Export: metres, X = board x, Z = board y (board y points down), Y up. The board's bottom
//    surface is at Y = 0, its top surface at Y = thickness (as in view3d.ts).
//  - Footprint ("own") system: millimetres, origin = footprint position on the footprint's board
//    surface, x right, y UP (the KiCad model frame, i.e. file footprint y negated), z pointing
//    away from the board on the footprint's side. Model offsets live in this system.
//  - Footprint -> board (mm, relative to the position): (s*x, -y) rotated by `rotation` degrees,
//    where positive rotation is counter-clockwise on screen (board y down):
//        bx = c*u + s*v,  by = -s*u + c*v   with (u, v) = (sx*x, -y).
//    Bottom side (B): x is mirrored (sx = -1) and z points to -Y; on F sx = +1.
//    The mirror axis for B is an assumption; check against a real export when wiring in.
//  - Model matrix (KiCad 3D viewer): M = T(offset) * Rz(-rz) * Ry(-ry) * Rx(-rx) * S(scale),
//    i.e. x is rotated first, then y, then z, every angle negated (right-handed rotations).
//
// Bounding boxes converted by modelBoxToFootprint are the axis-aligned box of the eight
// transformed corners; exact for multiples of 90 degrees, a (larger) enclosing box otherwise.

export type Vec3 = [number, number, number];
export type Vec2 = [number, number];
/** Row-major 4x4 affine matrix. */
export type Mat4 = number[];

export interface ModelTransform {
  offset: Vec3; // mm
  rotate: Vec3; // degrees
  scale: Vec3;
}
export interface Placement {
  x: number; // mm
  y: number; // mm
  rotation: number; // degrees
  side: "F" | "B";
  thickness: number; // mm
}
export interface Box3 {
  min: Vec3;
  max: Vec3;
}

const RAD = Math.PI / 180;
const IDENTITY: Mat4 = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];

function mul(a: Mat4, b: Mat4): Mat4 {
  const r = new Array<number>(16).fill(0);
  for (let i = 0; i < 4; i++)
    for (let j = 0; j < 4; j++) for (let k = 0; k < 4; k++) r[i * 4 + j] += a[i * 4 + k] * b[k * 4 + j];
  return r;
}

/** Inverse of an affine matrix (last row 0 0 0 1). */
function invert(m: Mat4): Mat4 {
  const [a, b, c, , d, e, f, , g, h, i] = m;
  const A = e * i - f * h, B = f * g - d * i, C = d * h - e * g;
  const det = a * A + b * B + c * C;
  const r = [
    A, c * h - b * i, b * f - c * e,
    B, a * i - c * g, c * d - a * f,
    C, b * g - a * h, a * e - b * d,
  ].map((v) => v / det);
  const t = [m[3], m[7], m[11]];
  const row = (k: number) => -(r[k * 3] * t[0] + r[k * 3 + 1] * t[1] + r[k * 3 + 2] * t[2]);
  return [r[0], r[1], r[2], row(0), r[3], r[4], r[5], row(1), r[6], r[7], r[8], row(2), 0, 0, 0, 1];
}

export function applyMat4(m: Mat4, p: Vec3): Vec3 {
  return [
    m[0] * p[0] + m[1] * p[1] + m[2] * p[2] + m[3],
    m[4] * p[0] + m[5] * p[1] + m[6] * p[2] + m[7],
    m[8] * p[0] + m[9] * p[1] + m[10] * p[2] + m[11],
  ];
}

function rot(axis: 0 | 1 | 2, deg: number): Mat4 {
  const c = Math.cos(deg * RAD), s = Math.sin(deg * RAD);
  const m = IDENTITY.slice();
  const i = (axis + 1) % 3, j = (axis + 2) % 3;
  m[i * 4 + i] = c; m[i * 4 + j] = -s;
  m[j * 4 + i] = s; m[j * 4 + j] = c;
  return m;
}

/** Model space (mm) -> footprint system (mm). */
export function modelMatrix(t: ModelTransform): Mat4 {
  const tr = IDENTITY.slice();
  tr[3] = t.offset[0]; tr[7] = t.offset[1]; tr[11] = t.offset[2];
  const sc = IDENTITY.slice();
  sc[0] = t.scale[0]; sc[5] = t.scale[1]; sc[10] = t.scale[2];
  // negated angles: Rz(-rz) Ry(-ry) Rx(-rx)
  const r = mul(rot(2, -t.rotate[2]), mul(rot(1, -t.rotate[1]), rot(0, -t.rotate[0])));
  return mul(tr, mul(r, sc));
}

/** Footprint system (mm) -> export coordinates (m). */
function footprintToExport(p: Placement): Mat4 {
  const c = Math.cos(p.rotation * RAD), s = Math.sin(p.rotation * RAD);
  const sx = p.side === "F" ? 1 : -1;
  const sz = p.side === "F" ? 1 : -1;
  // (u, v) = (sx*x, -y); bx = c*u + s*v; by = -s*u + c*v
  return [
    (c * sx) / 1000, -s / 1000, 0, p.x / 1000,
    0, 0, sz / 1000, p.side === "F" ? p.thickness / 1000 : 0,
    (-s * sx) / 1000, (c * -1) / 1000, 0, p.y / 1000,
    0, 0, 0, 1,
  ];
}

/**
 * Transform (export coordinates, metres) to apply to a model exported with `from` so it sits
 * where KiCad would put it with `to`.
 */
export function modelCorrection(p: Placement, from: ModelTransform, to: ModelTransform): Mat4 {
  const a = footprintToExport(p);
  return mul(a, mul(modelMatrix(to), mul(invert(modelMatrix(from)), invert(a))));
}

function boundsOf(points: Vec3[]): Box3 {
  return {
    min: [0, 1, 2].map((k) => Math.min(...points.map((q) => q[k]))) as Vec3,
    max: [0, 1, 2].map((k) => Math.max(...points.map((q) => q[k]))) as Vec3,
  };
}

/** Box in export coordinates (m) -> box in the footprint system (mm). */
export function modelBoxToFootprint(p: Placement, box: Box3): Box3 {
  const inv = invert(footprintToExport(p));
  const corners: Vec3[] = [];
  for (const x of [box.min[0], box.max[0]])
    for (const y of [box.min[1], box.max[1]]) for (const z of [box.min[2], box.max[2]]) corners.push(applyMat4(inv, [x, y, z]));
  return boundsOf(corners);
}

/** Board points (mm) -> footprint-system plan points (mm). */
export function boardPointsToFootprint(p: Placement, pts: Vec2[]): Vec2[] {
  const inv = invert(footprintToExport(p));
  return pts.map(([bx, by]) => {
    const q = applyMat4(inv, [bx / 1000, 0, by / 1000]);
    return [q[0], q[1]];
  });
}

/**
 * New transform with the model's bottom at z = 0 and the plan-view centre of `box` (the model as
 * currently placed with `t`, footprint system) over the centre of the pads' bounding box, or over
 * the footprint origin without pads. Rotation and scale are unchanged.
 */
export function autoAlign(box: Box3, t: ModelTransform, pads: Vec2[]): ModelTransform {
  let cx = 0, cy = 0;
  if (pads.length) {
    const xs = pads.map((q) => q[0]), ys = pads.map((q) => q[1]);
    cx = (Math.min(...xs) + Math.max(...xs)) / 2;
    cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  }
  return {
    offset: [
      t.offset[0] + cx - (box.min[0] + box.max[0]) / 2,
      t.offset[1] + cy - (box.min[1] + box.max[1]) / 2,
      t.offset[2] - box.min[2],
    ],
    rotate: [...t.rotate],
    scale: [...t.scale],
  };
}
