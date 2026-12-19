// Multi-selection helpers shared by the schematic and board editors: box
// rules (KiCad: drag right = window, items fully inside; drag left =
// crossing, items touched), the selection's centre, and the clipboard.

import type { Box, Pt } from "../api/types";

export interface SelBox {
  a: Pt;
  b: Pt;
}

export const normBox = (s: SelBox): Box => [Math.min(s.a[0], s.b[0]), Math.min(s.a[1], s.b[1]), Math.max(s.a[0], s.b[0]), Math.max(s.a[1], s.b[1])];

/** Dragged right to left: anything touched counts. */
export const isCrossing = (s: SelBox): boolean => s.b[0] < s.a[0];

export function boxInside(inner: Box, outer: Box): boolean {
  return inner[0] >= outer[0] && inner[1] >= outer[1] && inner[2] <= outer[2] && inner[3] <= outer[3];
}

export function boxTouches(a: Box, b: Box): boolean {
  return a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];
}

/** Does segment p-q touch the box? (Liang–Barsky clip) */
export function segmentTouches(p: Pt, q: Pt, b: Box): boolean {
  let t0 = 0;
  let t1 = 1;
  const dx = q[0] - p[0];
  const dy = q[1] - p[1];
  const edges: [number, number][] = [[-dx, p[0] - b[0]], [dx, b[2] - p[0]], [-dy, p[1] - b[1]], [dy, b[3] - p[1]]];
  for (const [pp, qq] of edges) {
    if (pp === 0) {
      if (qq < 0) return false;
    } else {
      const r = qq / pp;
      if (pp < 0) t0 = Math.max(t0, r);
      else t1 = Math.min(t1, r);
      if (t0 > t1) return false;
    }
  }
  return true;
}

/** Item with a bbox and, for wires / tracks, its segments. */
export function selects(box: Box, crossing: boolean, bbox: Box, segments?: [Pt, Pt][]): boolean {
  if (!crossing) return boxInside(bbox, box);
  if (segments) return segments.some(([p, q]) => segmentTouches(p, q, box));
  return boxTouches(bbox, box);
}

/** Even-odd point-in-polygon; the polyline closes from its last point to its first. */
export function pointInPolygon(p: Pt, poly: Pt[]): boolean {
  if (poly.length < 3) return false;
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    if (yi > p[1] !== yj > p[1] && p[0] < ((xj - xi) * (p[1] - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Lasso rule: an item is picked when its bounding-box centre is inside the polygon. */
export const lassoSelects = (poly: Pt[], bbox: Box): boolean => pointInPolygon([(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2], poly);

export function centerOf(boxes: Box[], grid: number): Pt {
  const x0 = Math.min(...boxes.map((b) => b[0]));
  const y0 = Math.min(...boxes.map((b) => b[1]));
  const x1 = Math.max(...boxes.map((b) => b[2]));
  const y1 = Math.max(...boxes.map((b) => b[3]));
  return [Math.round((x0 + x1) / 2 / grid) * grid, Math.round((y0 + y1) / 2 / grid) * grid];
}

export interface Clip {
  kind: "sch" | "pcb";
  file: string;
  uuids: string[];
  center: Pt;
  /** Cmd+X: the items stay where they are until the paste moves them. */
  cut?: boolean;
}

let clip: Clip | null = null;
export const clipboard = {
  get: (kind: "sch" | "pcb"): Clip | null => (clip && clip.kind === kind ? clip : null),
  set: (c: Clip) => (clip = c),
};

/** What a cut pasted into another file needs from the editor it is pasted in. */
export interface MoveHost {
  commit(cmds: ({ op: string } & Record<string, unknown>)[], label: string): Promise<Record<string, unknown>[] | null>;
  status(text: string): void;
  file?(): string;
  removeFrom?(file: string, uuids: string[]): Promise<string | null>;
}

/**
 * A cut pasted into another file: paste here, then take the originals out of their file.
 * Each file has its own undo, so taking the move back needs one undo in each.
 */
export async function moveCutHere(host: MoveHost, select: (uuids: string[]) => void, c: Clip, d: Pt): Promise<void> {
  const n = c.uuids.length;
  const items = `${n} item${n > 1 ? "s" : ""}`;
  const res = await host.commit([{ op: "paste", from_file: c.file, uuids: c.uuids, dx: d[0], dy: d[1] }], `pasted ${items}`);
  const fresh = res?.[0]?.uuids as string[] | undefined;
  if (!fresh?.length) return; // refused: nothing was pasted, the cut still stands
  select(fresh);
  // from now on the items live here: a further paste copies them from this file
  if (clip === c) clip = { kind: c.kind, file: host.file?.() || "", uuids: fresh, center: [c.center[0] + d[0], c.center[1] + d[1]], cut: false };
  const failed = host.removeFrom ? await host.removeFrom(c.file, c.uuids) : "this view cannot edit another file";
  if (failed) host.status(`pasted ${items}, but the originals are still in ${c.file}: ${failed}`);
  else host.status(`moved ${items} here from ${c.file}; undo in both files takes it back`);
}
