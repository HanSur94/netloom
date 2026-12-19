// Turns two revisions of one KiCad file into the marks the canvas draws:
// which items were added / changed / removed, the removed items resolved
// against the older document (they are not in the shown one), and the box to
// fit the view to. Pure and DOM-free.

import type {
  Box, Footprint, ImageItem, JunctionItem, LabelItem, NoConnectItem, NoteText, PcbDocument, PcbGraphic, PcbText, SchDocument, SheetGraphic,
  SymbolItem, Track, Via, WireItem, Zone,
} from "../api/types";
import { normalizeBoard } from "../api/client";
import { diffBoard, diffSchematic } from "./diff";

export type DiffKind = "sch" | "pcb";

interface MarksBase {
  added: string[];
  changed: string[];
  removed: string[];
  focus: Box | null;
}

export type SchDrawing = NoteText | SheetGraphic | ImageItem | JunctionItem | NoConnectItem;

export interface SchDiffMarks extends MarksBase {
  kind: "sch";
  ghosts: { symbols: SymbolItem[]; wires: WireItem[]; labels: LabelItem[]; drawings: SchDrawing[] };
}

export interface PcbDiffMarks extends MarksBase {
  kind: "pcb";
  ghosts: { footprints: Footprint[]; tracks: Track[]; vias: Via[]; graphics: PcbGraphic[]; texts: PcbText[]; zones: Zone[] };
}

export type DiffMarks = SchDiffMarks | PcbDiffMarks;

const EMPTY_SCH = { symbols: [], wires: [], junctions: [], no_connects: [], labels: [], texts: [], graphics: [], images: [], sheets: [], nets: [] };
const EMPTY_PCB = { footprints: [], tracks: [], vias: [], zones: [], graphics: [], texts: [], unrouted: 0 };

// A missing side (null) counts as the empty document.
const schOrEmpty = (d: SchDocument | null) => d ?? (EMPTY_SCH as unknown as SchDocument);
const pcbOrEmpty = (d: PcbDocument | null) => d ?? (EMPTY_PCB as unknown as PcbDocument);

/** The empty document of a kind: the working copy of a deleted file. Complete
 *  (the keys a live document has), so a workspace can preview it. */
export function emptyDocument(kind: DiffKind, file: string): SchDocument | PcbDocument {
  const box: Box = [0, 0, 0, 0];
  if (kind === "sch") {
    return {
      ...EMPTY_SCH, version: 0, file, rev: "", uuid: "", title_block: {}, bbox: box,
      paper: { size: "A4", w: 297, h: 210, portrait: false },
    } as unknown as SchDocument;
  }
  return normalizeBoard({
    ...EMPTY_PCB, version: 0, kind: "pcb", file, rev: "", copper: ["F.Cu", "B.Cu"], bbox: box, outline_bbox: null, nets: [], ratsnest: [],
    layers: [{ name: "F.Cu", type: "signal", user: "", color: "#c83434" }, { name: "B.Cu", type: "signal", user: "", color: "#4d7fc4" }],
  } as unknown as PcbDocument);
}

export function diffMarks(kind: "sch", older: SchDocument | null, newer: SchDocument | null): SchDiffMarks;
export function diffMarks(kind: "pcb", older: PcbDocument | null, newer: PcbDocument | null): PcbDiffMarks;
export function diffMarks(kind: DiffKind, older: SchDocument | PcbDocument | null, newer: SchDocument | PcbDocument | null): DiffMarks;
export function diffMarks(kind: DiffKind, older: SchDocument | PcbDocument | null, newer: SchDocument | PcbDocument | null): DiffMarks {
  if (kind === "sch") {
    const a = schOrEmpty(older as SchDocument | null);
    const d = diffSchematic(a, schOrEmpty(newer as SchDocument | null));
    const gone = new Set(d.removed);
    const pick = <T extends { uuid: string }>(items: T[]) => items.filter((i) => gone.has(i.uuid));
    return {
      kind, added: d.added, changed: d.changed, removed: d.removed, focus: d.focus,
      ghosts: {
        symbols: pick(a.symbols), wires: pick(a.wires), labels: pick(a.labels),
        drawings: pick<SchDrawing>([...a.texts, ...a.graphics, ...a.images, ...a.junctions, ...a.no_connects]),
      },
    };
  }
  const a = pcbOrEmpty(older as PcbDocument | null);
  const d = diffBoard(a, pcbOrEmpty(newer as PcbDocument | null));
  const gone = new Set(d.removed);
  const pick = <T extends { uuid: string }>(items: T[]) => items.filter((i) => gone.has(i.uuid));
  return {
    kind, added: d.added, changed: d.changed, removed: d.removed, focus: d.focus,
    ghosts: {
      footprints: pick(a.footprints), tracks: pick(a.tracks), vias: pick(a.vias),
      graphics: pick(a.graphics), texts: pick(a.texts), zones: pick(a.zones),
    },
  };
}

export function isDiffablePath(path: string): boolean {
  return path.endsWith(".kicad_sch") || path.endsWith(".kicad_pcb");
}

export interface CommitFile { path: string; state: string }

export type CommitOutcome =
  | { kind: "none"; message: string }
  | { kind: "one"; file: CommitFile }
  | { kind: "choose"; files: CommitFile[] };

// What clicking a commit leads to, given the files it changed.
export function commitOutcome(files: CommitFile[]): CommitOutcome {
  const diffable = files.filter((f) => isDiffablePath(f.path));
  if (!diffable.length) return { kind: "none", message: "no KiCad document changed" };
  if (diffable.length === 1) return { kind: "one", file: diffable[0] };
  return { kind: "choose", files: diffable };
}
