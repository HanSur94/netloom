// What a workspace may ask of the app shell.

import type { DocChanged } from "../api/client";
import type { DiffMarks } from "./gitDiff";
import type { OutlineNet } from "./netGroups";
import type { Box, ProjectFile, Pt, SearchHit } from "../api/types";

/** Pixels per mm at view-tool zoom 1 (PX_PER_MM in scripts/netloom/view_common.py). */
export const VIEW_PX_PER_MM = 5;

/** The mm area a w x h canvas shows and its zoom in view-tool units. */
export function viewBox(vp: { scale: number; toWorld(x: number, y: number): Pt }, w: number, h: number): { area: [number, number, number, number]; zoom: number } {
  const a = vp.toWorld(0, 0);
  const b = vp.toWorld(w, h);
  return { area: [a[0], a[1], b[0], b[1]], zoom: vp.scale / VIEW_PX_PER_MM };
}

/** References of the selected parts: the single selected item's part (a pad
 *  belongs to its footprint) plus every selected uuid that is a part. A
 *  multi-selection (shift-click, box select) leaves `selected` null and only
 *  fills `sel`, so both are read. Order is stable, duplicates dropped. */
export function selectedRefs(single: string | undefined, uuids: Iterable<string>, refOf: (uuid: string) => string | undefined): string[] {
  const out: string[] = [];
  const add = (r: string | undefined) => { if (r && !out.includes(r)) out.push(r); };
  add(single);
  for (const u of uuids) add(refOf(u));
  return out;
}

export type WsId ="sch" | "pcb" | "3d" | "sim" | "lib" | "diagram" | "asm";

/** What one editor tells the other when its selection changes (cross-probing):
 *  the selected parts' references and the highlighted net's name. */
export interface Probe {
  refs: string[];
  net: string | null;
}

export interface AppContext {
  toast(text: string, bad?: boolean): void;
  status(text: string): void; // contextual hint in the status bar
  /** Document stats + revision for the status bar (shown while ws is active). */
  meta(ws: WsId, info: string, rev: string): void;
  cursor(p: Pt | null): void;
  zoom(scale: number): void;
  files(kind: "sch" | "pcb"): ProjectFile[];
  activate(ws: WsId): void;
  /** Show the diagram view on this file (docs/diagrams/<name>.mmd). */
  openDiagram(file: string): void;
  /** Open a design file in its editor (schematic, PCB, simulation, diagram). */
  openFile?(file: string): void;
  agentChange(actor: string, file: string, summary: string, focus: Box | null, jump: () => void): void;
  askText(screen: Pt, placeholder: string): Promise<string | null>;
  openParts(): void;
  /** Re-read the project's file list (after a workspace created a file). */
  reloadProject(): Promise<void>;
  /** Selection changed in one editor: the other follows (KiCad's cross-probe). */
  probe(from: WsId, p: Probe): void;
  /** Show these parts / this net in the other editor and switch to it. */
  showIn(target: "sch" | "pcb", p: Probe): void;
  /** Send text to the in-app agent with the open file and selection (false: no agent). */
  askAgent(text: string, opts?: { newThread?: boolean }): boolean;
  /** Open the datasheet of a part (mpn or LCSC code) at a page in a tab inside the app. */
  openDatasheet(part: string, page?: unknown, opts?: { label?: string; url?: string }): void;
  /** Open the 3D view on this part's model alignment panel. */
  alignModel(ref: string): void;
  /** The outline of the front document changed without a reload (a check finished, board setup arrived). */
  outlineChanged?(): void;
  /** Open Update PCB from Schematic (F8). */
  updatePcb(): void;
  /** The footprint browser; resolves with a lib id or null. */
  pickFootprint(o: { title: string; current?: string; filters?: string[]; pins?: number; targets?: string[] }): Promise<string | null>;
}

/** Parts and nets of the open document (Design pane). */
export interface Outline {
  parts: { ref: string; value: string }[];
  nets: OutlineNet[];
}

export interface Workspace {
  readonly id: WsId;
  readonly fileKind: "sch" | "pcb" | null;
  file: string;
  show(): void;
  hide(): void;
  /** (Re)load the current file; keepView keeps camera + selection. */
  load(keepView: boolean): Promise<void>;
  setFile(file: string): Promise<void>;
  onChanged(ev: DocChanged): void;
  key(e: KeyboardEvent): boolean;
  find(q: string): boolean;
  fit(): void;
  outline?(): Outline | null;
  /** Zoom about the centre of the view (status bar buttons). */
  zoomBy?(factor: number): void;
  /** Where a world point is on screen, relative to the app stage. */
  toScreen(p: Pt): Pt | null;
  /** Centre of the items with these ids in the open document; null when none is there. */
  itemsAt?(ids: string[]): Pt | null;
  /** Bring a world point into view (the agent pointer's tag was clicked). */
  revealAt?(p: Pt): void;
  /** What would be lost by leaving now ("the deck sim/a.cir"), else null. */
  unsaved?(): string | null;
  undo?(): void;
  redo?(): void;
  check?(): Promise<void>;
  /** Show the Checks pane again with its last ERC/DRC results; never starts a run. */
  reopenChecks?(): void;
  /** Show a search hit in this workspace's open file. */
  reveal?(hit: SearchHit): void;
  /** Visible area (mm), zoom and selected references; null when nothing is shown. */
  viewState?(): { area: [number, number, number, number]; zoom: number; selection: string[] } | null;
  /** uuids of the current selection (sent to the agent as context). */
  selectionIds?(): string[];
  /** Item ids behind a part (ref) or net (name) of the open document; null when it is not there. */
  mentionIds?(kind: "part" | "net", name: string): string[] | null;
  /** Show another state of the open file read-only (a history version, a commit) with the
   *  items of `marks` highlighted; null goes back to the file as it is. */
  preview?(doc: unknown | null, marks?: string[] | DiffMarks): void;
  /** Select what another editor selected; focus centres it (now or on show). */
  crossProbe?(p: Probe, focus: boolean): boolean;
  themeChanged(): void;
}
