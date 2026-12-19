// Schematic helpers that review before they write: auto-connect (pins with
// matching names), cleanup (junk and collinear wire pieces) and named
// sections. Each shows a tick list next to a ghost preview on the canvas and
// writes the ticked rows as one undo step.

import type { Pt } from "../api/types";

export interface ConnectPin { uuid: string; part: string; number: string; name: string; at: Pt }
/** Where the backend writes one pin's label or power symbol. */
export type Dir = "left" | "right" | "up" | "down";
export interface Placement { at: Pt; rot: number; dir: Dir; stub: Pt[] }

export interface ConnectProposal {
  id: string;
  kind: "wire" | "label" | "power";
  a: ConnectPin;
  b: ConnectPin;
  wire?: Pt[];
  label?: string;
  power?: string;
  placement?: { a: Placement; b: Placement }; // absent in older responses: the item sits on the pin end
}

export interface CleanupItem { uuid: string; at: Pt | Pt[] | null; text: string }
export interface CleanupGroup { category: string; label: string; items: CleanupItem[] }
export interface WireMerge { uuid: string; removed: string[]; start: Pt; end: Pt }
export interface CleanupList { groups: CleanupGroup[]; merges: WireMerge[]; count: number }

/** What the canvas draws on top of the sheet while a review list is open. */
export interface Preview {
  lines: Pt[][]; // would be drawn (wires) or joined
  cuts: Pt[][]; // wires that would go
  marks: Pt[]; // points that would go or get something
  notes: { at: Pt; text: string; dir?: Dir }[]; // label / power names; dir = way the text extends
  focus?: string | null; // row under the pointer
}

const pinName = (p: ConnectPin): string => `${p.part}.${p.number}${p.name && p.name !== "~" ? ` ${p.name}` : ""}`;

/** One line per proposal: what gets connected and how. */
export function proposalText(p: ConnectProposal): { text: string; sub: string } {
  const how = p.kind === "wire" ? "wire" : p.kind === "power" ? `power ${p.power ?? ""}` : `label ${p.label ?? ""}`;
  return { text: `${pinName(p.a)} — ${pinName(p.b)}`, sub: how.trim() };
}

export const CONNECT_GROUPS: Record<ConnectProposal["kind"], string> = { wire: "Wires", label: "Net labels", power: "Power symbols" };

/** Ghost of the ticked proposals. */
export function connectPreview(proposals: ConnectProposal[], ticked: Set<string>, focus: string | null = null): Preview {
  const out: Preview = { lines: [], cuts: [], marks: [], notes: [], focus };
  const seen: Pt[] = []; // pin ends that already have a note
  for (const p of proposals) {
    if (!ticked.has(p.id)) continue;
    if (p.kind === "wire" && p.wire) out.lines.push(p.wire);
    else {
      const text = p.kind === "power" ? p.power ?? "" : p.label ?? "";
      for (const end of ["a", "b"] as const) {
        const pin = p[end];
        const place = p.placement?.[end];
        out.marks.push(pin.at);
        if (place && place.stub.length > 1) out.lines.push(place.stub);
        if (seen.some((q) => q[0] === pin.at[0] && q[1] === pin.at[1])) continue;
        seen.push(pin.at);
        out.notes.push(place ? { at: place.at, text, dir: place.dir } : { at: pin.at, text });
      }
    }
  }
  return out;
}

const isLine = (at: CleanupItem["at"]): at is Pt[] => Array.isArray(at) && Array.isArray(at[0]);

/** Where one cleanup row sits (the middle of a wire). */
export function cleanupAt(item: CleanupItem): Pt | null {
  if (!item.at) return null;
  if (!isLine(item.at)) return item.at;
  const a = item.at[0];
  const b = item.at[item.at.length - 1];
  return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
}

/** Ghost of the ticked removals and, when asked, the wire joins. */
export function cleanupPreview(list: CleanupList, ticked: Set<string>, merge: boolean, focus: string | null = null): Preview {
  const out: Preview = { lines: [], cuts: [], marks: [], notes: [], focus };
  for (const g of list.groups)
    for (const it of g.items) {
      if (!ticked.has(it.uuid) || !it.at) continue;
      if (isLine(it.at)) out.cuts.push(it.at);
      else out.marks.push(it.at);
    }
  if (merge) for (const m of list.merges) if (!ticked.has(m.uuid) && !m.removed.some((u) => ticked.has(u))) out.lines.push([m.start, m.end]);
  return out;
}

const mm = (p: Pt): string => `${p[0].toFixed(2)}, ${p[1].toFixed(2)}`;

/** One line per cleanup row. */
export function cleanupText(item: CleanupItem): { text: string; sub: string } {
  const at = cleanupAt(item);
  return { text: item.text || (isLine(item.at) ? "wire" : "marker"), sub: at ? mm(at) : "" };
}

export const SECTION_TITLES: [string, string][] = [
  ["top-left", "Top left"], ["top-center", "Top centre"], ["top-right", "Top right"],
  ["bottom-left", "Bottom left"], ["bottom-center", "Bottom centre"], ["bottom-right", "Bottom right"],
];
