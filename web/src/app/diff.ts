// What changed between two revisions of a document: item uuids plus a short
// human summary ("moved R3, added 2 tracks"). Drives the agent change
// flashes, the cursor fly-to and the activity feed.

import type { Box, PcbDocument, SchDocument } from "../api/types";
import { boxMerge, emptyBox } from "../core/geom";
import { graphicBox, imageBox } from "../sch/scene";
import { graphicBox as pcbGraphicBox, textBox, zoneBox } from "../pcb/scene";

export interface DocDiff {
  added: string[];
  removed: string[];
  changed: string[];
  summary: string;
  focus: Box | null; // world box around the changes
}

function index<T extends { uuid: string }>(items: T[]): Map<string, string> {
  const m = new Map<string, string>();
  for (const it of items) m.set(it.uuid, JSON.stringify(it));
  return m;
}

function compare(a: Map<string, string>, b: Map<string, string>) {
  const added: string[] = [];
  const removed: string[] = [];
  const changed: string[] = [];
  b.forEach((v, k) => {
    if (!a.has(k)) added.push(k);
    else if (a.get(k) !== v) changed.push(k);
  });
  a.forEach((_v, k) => {
    if (!b.has(k)) removed.push(k);
  });
  return { added, removed, changed };
}

function phrase(n: number, word: string): string {
  return n === 1 ? `1 ${word}` : `${n} ${word}s`;
}

export function diffSchematic(a: SchDocument, b: SchDocument): DocDiff {
  const parts: string[] = [];
  const out: DocDiff = { added: [], removed: [], changed: [], summary: "", focus: null };
  const sym = compare(index(a.symbols.map(({ uuid, ref, value, at, rot, mirror, fields }) => ({ uuid, ref, value, at, rot, mirror, fields }))),
    index(b.symbols.map(({ uuid, ref, value, at, rot, mirror, fields }) => ({ uuid, ref, value, at, rot, mirror, fields }))));
  const refOf = (doc: SchDocument, u: string) => doc.symbols.find((s) => s.uuid === u)?.ref || "?";
  if (sym.added.length) parts.push(`added ${sym.added.map((u) => refOf(b, u)).slice(0, 4).join(", ")}`);
  if (sym.removed.length) parts.push(`removed ${sym.removed.map((u) => refOf(a, u)).slice(0, 4).join(", ")}`);
  if (sym.changed.length) parts.push(`changed ${sym.changed.map((u) => refOf(b, u)).slice(0, 4).join(", ")}`);
  const wires = compare(index(a.wires), index(b.wires));
  if (wires.added.length) parts.push(`drew ${phrase(wires.added.length, "wire")}`);
  if (wires.removed.length) parts.push(`removed ${phrase(wires.removed.length, "wire")}`);
  const labels = compare(index(a.labels.map(({ uuid, text, at }) => ({ uuid, text, at }))), index(b.labels.map(({ uuid, text, at }) => ({ uuid, text, at }))));
  if (labels.added.length) parts.push(`labelled ${b.labels.filter((l) => labels.added.includes(l.uuid)).map((l) => l.text).slice(0, 3).join(", ")}`);
  const items = (doc: SchDocument) => [...doc.texts, ...doc.graphics, ...doc.images, ...doc.junctions, ...doc.no_connects];
  const other = compare(index(items(a)), index(items(b)));
  if (other.added.length) parts.push(`added ${phrase(other.added.length, "drawing")}`);
  if (other.removed.length) parts.push(`removed ${phrase(other.removed.length, "drawing")}`);
  if (other.changed.length) parts.push(`edited ${phrase(other.changed.length, "drawing")}`);
  for (const d of [sym, wires, labels, other]) {
    out.added.push(...d.added);
    out.removed.push(...d.removed);
    out.changed.push(...d.changed);
  }
  const box = emptyBox();
  for (const s of b.symbols) if (sym.added.includes(s.uuid) || sym.changed.includes(s.uuid)) boxMerge(box, s.bbox);
  for (const s of a.symbols) if (sym.removed.includes(s.uuid)) boxMerge(box, s.bbox);
  for (const w of b.wires) if (wires.added.includes(w.uuid)) w.pts.forEach((p) => boxMerge(box, [p[0], p[1], p[0], p[1]]));
  for (const l of b.labels) if (labels.added.includes(l.uuid)) boxMerge(box, [l.at[0], l.at[1], l.at[0], l.at[1]]);
  for (const doc of [a, b]) {
    for (const g of doc.graphics) if (other.added.includes(g.uuid) || other.changed.includes(g.uuid) || other.removed.includes(g.uuid)) boxMerge(box, graphicBox(g));
    for (const i of doc.images) if (other.added.includes(i.uuid) || other.changed.includes(i.uuid) || other.removed.includes(i.uuid)) boxMerge(box, imageBox(i));
    for (const t of [...doc.texts, ...doc.junctions, ...doc.no_connects]) {
      if (other.added.includes(t.uuid) || other.changed.includes(t.uuid) || other.removed.includes(t.uuid)) boxMerge(box, [t.at[0], t.at[1], t.at[0], t.at[1]]);
    }
  }
  out.focus = box[0] <= box[2] ? box : null;
  out.summary = parts.join("; ") || "edited the schematic";
  return out;
}

export function diffBoard(a: PcbDocument, b: PcbDocument): DocDiff {
  const parts: string[] = [];
  const out: DocDiff = { added: [], removed: [], changed: [], summary: "", focus: null };
  const fps = compare(index(a.footprints.map(({ uuid, ref, at, rot, side }) => ({ uuid, ref, at, rot, side }))),
    index(b.footprints.map(({ uuid, ref, at, rot, side }) => ({ uuid, ref, at, rot, side }))));
  const refOf = (doc: PcbDocument, u: string) => doc.footprints.find((f) => f.uuid === u)?.ref || "?";
  if (fps.changed.length) parts.push(`moved ${fps.changed.map((u) => refOf(b, u)).slice(0, 4).join(", ")}`);
  if (fps.added.length) parts.push(`added ${fps.added.map((u) => refOf(b, u)).slice(0, 4).join(", ")}`);
  if (fps.removed.length) parts.push(`removed ${fps.removed.map((u) => refOf(a, u)).slice(0, 4).join(", ")}`);
  const tracks = compare(index(a.tracks), index(b.tracks));
  if (tracks.added.length) parts.push(`routed ${phrase(tracks.added.length, "track")}${netsOf(b, tracks.added)}`);
  if (tracks.removed.length) parts.push(`removed ${phrase(tracks.removed.length, "track")}`);
  if (tracks.changed.length) parts.push(`moved ${phrase(tracks.changed.length, "track")}`);
  const vias = compare(index(a.vias), index(b.vias));
  if (vias.added.length) parts.push(`placed ${phrase(vias.added.length, "via")}`);
  if (vias.removed.length) parts.push(`removed ${phrase(vias.removed.length, "via")}`);
  // drawings (the board outline among them), texts and zones; a zone's fill is derived, so it is left out
  const graphics = compare(index(a.graphics), index(b.graphics));
  const texts = compare(index(a.texts), index(b.texts));
  const outlineOnly = (doc: PcbDocument) => doc.zones.map(({ uuid, net, layers, name, keepout, flags, outline }) => ({ uuid, net, layers, name, keepout, flags, outline }));
  const zones = compare(index(outlineOnly(a)), index(outlineOnly(b)));
  for (const [d, word] of [[graphics, "drawing"], [texts, "text"], [zones, "zone"]] as const) {
    if (d.added.length) parts.push(`added ${phrase(d.added.length, word)}`);
    if (d.removed.length) parts.push(`removed ${phrase(d.removed.length, word)}`);
    if (d.changed.length) parts.push(`changed ${phrase(d.changed.length, word)}`);
  }
  for (const d of [fps, tracks, vias, graphics, texts, zones]) {
    out.added.push(...d.added);
    out.removed.push(...d.removed);
    out.changed.push(...d.changed);
  }
  const box = emptyBox();
  for (const f of b.footprints) if (fps.added.includes(f.uuid) || fps.changed.includes(f.uuid)) boxMerge(box, f.bbox);
  for (const t of b.tracks) if (tracks.added.includes(t.uuid) || tracks.changed.includes(t.uuid)) {
    boxMerge(box, [Math.min(t.a[0], t.b[0]), Math.min(t.a[1], t.b[1]), Math.max(t.a[0], t.b[0]), Math.max(t.a[1], t.b[1])]);
  }
  for (const v of b.vias) if (vias.added.includes(v.uuid)) boxMerge(box, [v.at[0], v.at[1], v.at[0], v.at[1]]);
  const touched = (d: { added: string[]; changed: string[] }, u: string) => d.added.includes(u) || d.changed.includes(u);
  for (const g of b.graphics) if (touched(graphics, g.uuid)) { const gb = pcbGraphicBox(g); if (gb) boxMerge(box, gb); }
  for (const t of b.texts) if (touched(texts, t.uuid)) boxMerge(box, textBox(t));
  for (const z of b.zones) if (touched(zones, z.uuid)) { const zb = zoneBox(z); if (zb) boxMerge(box, zb); }
  out.focus = box[0] <= box[2] ? box : null;
  out.summary = parts.join("; ") || (b.unrouted !== a.unrouted ? `unrouted ${a.unrouted} → ${b.unrouted}` : "edited the board");
  return out;
}

function netsOf(doc: PcbDocument, uuids: string[]): string {
  const nets = [...new Set(doc.tracks.filter((t) => uuids.includes(t.uuid)).map((t) => t.net).filter(Boolean))];
  return nets.length ? ` on ${nets.slice(0, 3).join(", ")}` : "";
}
