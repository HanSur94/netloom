// PCB editor: camera + scene + tools. Gestures preview locally; commits go
// out as one command batch through `commit` (the workspace sends it to the
// server and swaps in the returned document).

import type { Box, Footprint, PcbDocument, PcbPad, Pt, Track } from "../api/types";
import type { Command } from "../api/client";
import { dist } from "../core/geom";
import { CanvasView, PointerInfo, snapTo, Tool } from "../editor/canvasView";
import { centerOf, clipboard, isCrossing, moveCutHere, normBox } from "../editor/selection";
import { HOLE_SIZES, refusalText } from "../app/holesPanel";
import { holeClashes } from "./holeClash";
import { flashBox, GerberOverlay, PcbRenderer, PcbViewState } from "./render";
import { padCopper, PcbHit, PcbScene, segSeg } from "./scene";
import { rulerLabel, snapRuler, snapSet, snapToOrigin } from "./measure";
import type { SnapSet } from "./measure";
import { isPolyLike, SHAPE_POINTS, shapeOp } from "./shapes";
import type { ShapeKind } from "./shapes";
import { endStub, midpoint, padStub, pairCentre, pairOf, pairTracks, travel } from "./pair";
import type { DiffPairSpec } from "./pair";
import { shovePlan, smoothCorners, walkaround, blockedText } from "./walk";

export const CLEARANCE = 0.2; // mm fallback, preview check (DRC through kicad-cli is the authority)
const GRID = 0.25;
// Fallback when the board has no rules payload yet; mirrors board_rules.DEFAULTS.
const DEFAULT_RULE = { class: "Default", clearance: CLEARANCE, track_width: 0.2, via_diameter: 0.6, via_drill: 0.3 };
const HIT_PX = 6;

export interface PcbEditorHost {
  /** Results per command (e.g. new uuids of a paste), or null on failure. */
  commit(cmds: Command[], label: string, refused?: (why: string) => void): Promise<Record<string, unknown>[] | null>;
  /** A short message over the canvas (`bad` = an error). */
  toast?(text: string, bad?: boolean): void;
  /** Delete items of another board (the second half of a cut pasted here);
   *  resolves to why it failed, or null when they are gone. */
  removeFrom?(file: string, uuids: string[]): Promise<string | null>;
  selection(hit: PcbHit | null): void;
  status(text: string): void;
  toolChanged(name: string): void;
  /** The whole selection changed (inspector shows a multi-item panel). */
  selectionChanged?(uuids: string[]): void;
  file?(): string;
  /** The pair switch of the route tool changed (key P). */
  pairChanged?(on: boolean): void;
}

export class PcbEditor extends CanvasView {
  scene: PcbScene | null = null;
  /** D toggles connected track dragging (45-degree, neighbours follow). */
  trackDrag = false;
  readonly state: PcbViewState = {
    hover: null, selected: null, net: null, layer: "F.Cu", hidden: new Set(["F.CrtYd", "B.CrtYd", "F.Fab", "B.Fab", "Margin"]),
    ratsnest: true, drag: null, route: null, shape: null, markers: [], flash: new Map(), sel: new Set(), box: null, lasso: null,
    ruler: null, gridOrigin: null, auxOrigin: null, hole: null,
  };
  /** What the ruler snaps to; rebuilt with every document. */
  snaps: SnapSet = { points: [], edges: [] };
  private renderer: PcbRenderer;
  readonly tools: Record<string, Tool>;
  /** Active board-shape kind while the shape tool runs. */
  shapeKind: ShapeKind = "line";
  /** Manual preset overrides; null = follow the net class / custom rules. */
  widthOverride: number | null = null;
  viaSizeOverride: number | null = null;
  viaDrillOverride: number | null = null;
  /** The screw size the hole tool places (a HOLE_SIZES entry). */
  holeSize = "M3";
  /** Confirmed differential pairs the route tool can lay down together. */
  pairs: DiffPairSpec[] = [];
  /** Pair switch of the route tool; off by default. */
  pairOn = false;

  constructor(canvas: HTMLCanvasElement, readonly host: PcbEditorHost) {
    super(canvas);
    this.renderer = new PcbRenderer(canvas);
    this.tools = { select: new SelectTool(this), route: new RouteTool(this), via: new ViaTool(this),
      hole: new HoleTool(this),
      shape: new ShapeTool(this), measure: new MeasureTool(this), origin: new OriginTool(this) };
    this.setTool(this.tools.select);
  }

  setPairs(pairs: DiffPairSpec[]): void {
    this.pairs = pairs;
  }

  setPair(on: boolean): void {
    this.pairOn = on;
    this.host.pairChanged?.(on);
    this.host.status(`pair routing ${on ? "on" : "off"}`);
  }

  /** Pick a new origin with the next click: the grid origin (view only) or the aux / drill origin (saved). */
  pickOrigin(kind: "grid" | "aux"): void {
    (this.tools.origin as OriginTool).kind = kind;
    this.use("origin");
    this.host.status(kind === "grid" ? "click the new grid origin, snaps to pads and edges, esc cancels" : "click the new drill / place origin, snaps to pads and edges, esc cancels");
  }

  /** Move the grid origin (null = the board's own 0, 0). View only: nothing is written. */
  setGridOrigin(at: Pt | null): void {
    this.state.gridOrigin = at;
    this.redraw();
  }

  /** Pad, via, track end or outline point near `p`, else null. */
  snapFeature(p: Pt): Pt | null {
    return snapRuler(p, this.snaps, 8 / this.vp.scale);
  }

  use(name: "select" | "route" | "via" | "hole" | "shape" | "measure" | "origin"): void {
    this.setTool(this.tools[name]);
    this.setCursor(name === "select" ? "default" : "crosshair");
    this.host.toolChanged(name);
  }

  /** Panel entry: place one mounting hole of `size` with the next click. */
  startHole(size: string): void {
    this.holeSize = size;
    this.use("hole");
    this.host.status(`Hole ${size}: click on the board to place one, Esc leaves`);
  }

  /** Toolbar / shortcut entry: start drawing one board shape of `kind`. */
  startShape(kind: ShapeKind): void {
    this.shapeKind = kind;
    this.use("shape");
  }

  /** No board to show (its file is gone): an empty canvas, nothing selected. */
  clear(): void {
    this.scene = null;
    this.snaps = { points: [], edges: [] };
    this.state.shape = null;
    this.state.selected = null;
    this.state.sel = new Set();
    this.state.net = null;
    this.state.hover = null;
    this.state.auxOrigin = null;
    this.vp.fitted = false;
    this.redraw();
  }

  setDocument(doc: PcbDocument, keepView: boolean): void {
    this.state.shape = null;
    this.scene = new PcbScene(doc);
    this.snaps = snapSet(doc);
    this.state.auxOrigin = doc.aux_origin && (doc.aux_origin[0] || doc.aux_origin[1]) ? doc.aux_origin : null;
    if (!doc.copper.includes(this.state.layer)) this.state.layer = doc.copper[0] || "F.Cu";
    const sel = this.state.selected;
    if (keepView) {
      const alive = new Set(this.scene.allItems(() => true));
      this.state.sel = new Set([...this.state.sel].filter((u) => alive.has(u)));
      if (sel) {
        const again = this.findHit(sel.uuid, sel.kind, sel.pad?.number);
        this.state.selected = again;
        this.host.selection(again);
      }
      if (this.state.sel.size > 1) this.host.selectionChanged?.([...this.state.sel]);
    } else {
      this.state.selected = null;
      this.state.sel = new Set();
      this.state.net = null;
      this.vp.fitted = false;
      this.host.selection(null);
    }
    this.state.hover = null;
    this.ensureFit();
    this.redraw();
  }

  private findHit(uuid: string, kind: string, padNumber?: string): PcbHit | null {
    const doc = this.scene!.doc;
    if (kind === "track") {
      const t = doc.tracks.find((x) => x.uuid === uuid);
      return t ? { kind, uuid, net: t.net, track: t } : null;
    }
    if (kind === "via") {
      const v = doc.vias.find((x) => x.uuid === uuid);
      return v ? { kind, uuid, net: v.net, via: v } : null;
    }
    const doc0 = this.scene!.doc;
    if (kind === "zone") {
      const z = doc0.zones.find((x) => x.uuid === uuid);
      return z ? { kind, uuid, net: z.net, zone: z } : null;
    }
    if (kind === "graphic") {
      const g = doc0.graphics.find((x) => x.uuid === uuid);
      return g ? { kind, uuid, net: "", graphic: g } : null;
    }
    if (kind === "text") {
      const t = doc0.texts.find((x) => x.uuid === uuid);
      return t ? { kind, uuid, net: "", text: t } : null;
    }
    const fp = this.scene!.fpByUuid.get(uuid);
    if (!fp) return null;
    if (kind === "pad") {
      const pad = fp.pads.find((p) => p.number === padNumber);
      return pad ? { kind, uuid, net: pad.net, fp, pad } : null;
    }
    return { kind: "footprint", uuid, net: "", fp };
  }

  /** Draws these Gerber layers over the board, replacing any shown before; [] removes them. */
  setGerberLayers(layers: { name: string; url: string; bounds: [number, number, number, number] }[]): GerberOverlay[] {
    this.renderer.gerber = layers.map((l) => {
      const img = new Image();
      img.onload = () => this.redraw();
      img.src = l.url;
      return { name: l.name, bounds: l.bounds, img, visible: true };
    });
    this.redraw();
    return this.renderer.gerber;
  }

  protected paint(): boolean {
    return this.renderer.draw(this.scene, this.vp, this.state);
  }

  protected contentBounds(): Box | null {
    return this.scene ? this.scene.bounds : null;
  }

  visible = (layer: string): boolean => !this.state.hidden.has(layer);

  hitAt(p: Pt): PcbHit | null {
    if (!this.scene) return null;
    return this.scene.hit(p, HIT_PX / this.vp.scale, this.state.layer, this.visible);
  }

  select(hit: PcbHit | null): void {
    this.state.selected = hit;
    this.state.sel = new Set(hit ? [hit.uuid] : []);
    this.state.net = hit && hit.net ? hit.net : null;
    this.host.selection(hit);
    this.host.selectionChanged?.([...this.state.sel]);
    this.redraw();
  }

  selectMany(uuids: string[]): void {
    const set = new Set(uuids);
    if (set.size === 1) {
      const u = [...set][0];
      const doc = this.scene?.doc;
      const kind = this.scene?.fpByUuid.has(u) ? "footprint"
        : doc?.tracks.some((t) => t.uuid === u) ? "track"
        : doc?.vias.some((v) => v.uuid === u) ? "via"
        : doc?.zones.some((z) => z.uuid === u) ? "zone"
        : doc?.graphics.some((g) => g.uuid === u) ? "graphic" : "text";
      this.select(this.findHit(u, kind));
      return;
    }
    this.state.sel = set;
    this.state.selected = null;
    this.state.net = null;
    this.host.selection(null);
    this.host.selectionChanged?.([...set]);
    this.redraw();
  }

  toggle(hit: PcbHit): void {
    const next = new Set(this.state.sel);
    if (next.has(hit.uuid)) next.delete(hit.uuid);
    else next.add(hit.uuid);
    this.selectMany([...next]);
  }

  selection(): string[] {
    return [...this.state.sel];
  }

  selectionCenter(): Pt | null {
    const boxes = this.selection().map((u) => (this.scene ? flashBox(this.scene, u) : null)).filter((b): b is Box => !!b);
    return boxes.length ? centerOf(boxes, GRID) : null;
  }

  /** Locked footprints in the selection (they refuse to move). */
  lockedIn(uuids: string[]): string[] {
    return uuids.map((u) => this.scene?.fpByUuid.get(u)).filter((f) => f?.locked).map((f) => f!.ref);
  }

  setHover(hit: PcbHit | null): void {
    const cur = this.state.hover;
    if (cur?.uuid === hit?.uuid && cur?.pad?.number === hit?.pad?.number) return;
    this.state.hover = hit;
    this.redraw();
  }

  grid(p: Pt): Pt {
    const o = this.state.gridOrigin;
    return o ? snapToOrigin(p, GRID, o) : snapTo(p, GRID);
  }

  setLayer(layer: string): void {
    this.state.layer = layer;
    this.state.hidden.delete(layer);
    if (this.state.route) this.state.route.layer = layer;
    this.host.status(`active layer ${layer}`);
    this.redraw();
  }

  /** The board's copper layers, front to back (2, 4, 6 or 8 of them). */
  copper(): string[] {
    return this.scene?.doc.copper?.length ? this.scene.doc.copper : ["F.Cu", "B.Cu"];
  }

  flipLayer(): string {
    const cu = this.copper();
    const next = this.state.layer === cu[0] ? cu[cu.length - 1] : cu[0];
    this.setLayer(next);
    return next;
  }

  /** The next (+1) or previous (-1) copper layer, front to back, wrapping round. */
  stepLayer(dir: 1 | -1): string {
    const cu = this.copper();
    const at = cu.indexOf(this.state.layer);
    const next = cu[((at < 0 ? 0 : at + dir) + cu.length) % cu.length];
    this.setLayer(next);
    return next;
  }

  /** Keep-out that forbids a through via at p on any copper layer, or null. */
  viaKeepout(p: Pt) {
    for (const lay of this.copper()) {
      const ko = this.scene?.keepoutAt(p, lay, "vias");
      if (ko) return ko;
    }
    return null;
  }

  flash(uuids: string[], ms = 3500): void {
    const until = performance.now() + ms;
    uuids.forEach((u) => this.state.flash.set(u, until));
    this.redraw();
  }

  /** Resolved rule values of a net on a layer, from the server table. */
  ruleFor(net: string, layer = "F.Cu") {
    const rules = this.scene?.doc.rules;
    return rules?.by_net_layer[net]?.[layer]
        ?? rules?.by_net_layer[net]?.["F.Cu"]
        ?? rules?.defaults ?? DEFAULT_RULE;
  }

  /** Track width for a net: preset override, else its net-class rule. */
  trackWidth(net: string): number {
    return this.widthOverride ?? (this.ruleFor(net).track_width || DEFAULT_RULE.track_width);
  }

  viaSize(net: string): number {
    return this.viaSizeOverride ?? (this.ruleFor(net).via_diameter || DEFAULT_RULE.via_diameter);
  }

  viaDrill(net: string): number {
    return this.viaDrillOverride ?? Math.min(this.ruleFor(net).via_drill || DEFAULT_RULE.via_drill, this.viaSize(net));
  }

  /** Live-DRC clearance for a net on a layer, from the server table. */
  clearanceFor(net: string, layer: string): number {
    return this.ruleFor(net, layer).clearance ?? CLEARANCE;
  }

  /** Dominant track width of a net (fallback when rules are absent). */
  netWidth(net: string): number {
    const counts = new Map<number, number>();
    for (const t of this.scene?.doc.tracks || []) if (t.net === net) counts.set(t.w, (counts.get(t.w) || 0) + 1);
    let best = 0.25;
    let n = 0;
    counts.forEach((c, w) => {
      if (c > n) {
        n = c;
        best = w;
      }
    });
    return best;
  }
}

// ---- select / move --------------------------------------------------------- //

/** Preview of a connected D-drag: the segment moves (perpendicular for
 *  axis-aligned tracks), neighbours keep their shared corner attached. */
function connectedDrag(doc: PcbDocument, seg: Track, dx: number, dy: number) {
  let ddx = 0;
  let ddy = 0;
  const ex = seg.b[0] - seg.a[0];
  const ey = seg.b[1] - seg.a[1];
  if (Math.abs(ey) < 1e-6) ddy = dy;
  else if (Math.abs(ex) < 1e-6) ddx = dx;
  else {
    ddx = dx;
    ddy = dy;
  }
  const same = (p: Pt, q: Pt) => Math.abs(p[0] - q[0]) < 1e-3 && Math.abs(p[1] - q[1]) < 1e-3;
  const ends = new Map<string, { a?: Pt; b?: Pt; at?: Pt }>();
  ends.set(seg.uuid, { a: [seg.a[0] + ddx, seg.a[1] + ddy], b: [seg.b[0] + ddx, seg.b[1] + ddy] });
  const moved = [seg.uuid];
  for (const t of doc.tracks) {
    if (t.uuid === seg.uuid) continue;
    const e: { a?: Pt; b?: Pt } = {};
    if (same(t.a, seg.a) || same(t.a, seg.b)) e.a = [t.a[0] + ddx, t.a[1] + ddy];
    if (same(t.b, seg.a) || same(t.b, seg.b)) e.b = [t.b[0] + ddx, t.b[1] + ddy];
    if (e.a || e.b) {
      ends.set(t.uuid, e);
      moved.push(t.uuid);
    }
  }
  for (const v of doc.vias) {
    if (same(v.at, seg.a) || same(v.at, seg.b)) {
      ends.set(v.uuid, { at: [v.at[0] + ddx, v.at[1] + ddy] });
      moved.push(v.uuid);
    }
  }
  return { ends, moved, ddx, ddy };
}

type SelState =
  | { s: "idle" }
  | { s: "pressed"; x: number; y: number; at: Pt; hit: PcbHit | null; shift: boolean }
  | { s: "dragging"; at: Pt; uuids: Set<string>; trackDrag?: Track }
  | { s: "boxing"; a: Pt; shift: boolean }
  | { s: "lassoing"; path: Pt[]; shift: boolean };

class SelectTool implements Tool {
  readonly name = "select";
  private st: SelState = { s: "idle" };

  constructor(private ed: PcbEditor) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    if (e.alt) {
      // Alt-drag is a lasso, whatever is under the pointer
      this.st = { s: "lassoing", path: [e.world], shift: e.shift };
      return;
    }
    this.st = { s: "pressed", x: e.sx, y: e.sy, at: e.world, hit: this.ed.hitAt(e.world), shift: e.shift };
  }

  move(e: PointerInfo): void {
    const st = this.st;
    const ed = this.ed;
    if (st.s === "pressed" && Math.abs(e.sx - st.x) + Math.abs(e.sy - st.y) >= 4) {
      const h = st.hit;
      if (h && h.kind !== "zone" && !st.shift) {
        if (!ed.state.sel.has(h.uuid)) ed.select(h.kind === "pad" ? { kind: "footprint", uuid: h.uuid, net: "", fp: h.fp } : h);
        const uuids = new Set(ed.state.sel);
        const locked = ed.lockedIn([...uuids]);
        if (locked.length) {
          ed.host.status(`locked: ${locked.join(", ")} — L unlocks`);
          this.st = { s: "idle" };
          return;
        }
        this.st = { s: "dragging", at: st.at, uuids, trackDrag: h.kind === "track" && ed.trackDrag && uuids.size === 1 ? h.track : undefined };
        ed.setCursor("move");
      } else {
        this.st = { s: "boxing", a: st.at, shift: st.shift };
      }
    }
    const cur = this.st;
    if (cur.s === "dragging") {
      const d = ed.grid([e.world[0] - cur.at[0], e.world[1] - cur.at[1]]);
      if (cur.trackDrag && ed.scene) {
        const c = connectedDrag(ed.scene.doc, cur.trackDrag, d[0], d[1]);
        ed.state.drag = { items: cur.uuids, dx: d[0], dy: d[1], ends: c.ends };
        ed.host.status(`drag track: ${d[0].toFixed(2)}, ${d[1].toFixed(2)} mm, ${c.moved.length} connected`);
      } else {
        ed.state.drag = { items: cur.uuids, dx: d[0], dy: d[1] };
        ed.host.status(`move ${cur.uuids.size} item${cur.uuids.size > 1 ? "s" : ""}, ${d[0].toFixed(2)}, ${d[1].toFixed(2)} mm`);
      }
      ed.redraw();
    } else if (cur.s === "boxing") {
      ed.state.box = { a: cur.a, b: e.world };
      ed.redraw();
    } else if (cur.s === "lassoing") {
      cur.path.push(e.world);
      ed.state.lasso = cur.path;
      ed.redraw();
    } else if (cur.s === "idle") {
      ed.setHover(ed.hitAt(e.world));
    }
  }

  up(): void {
    const st = this.st;
    const ed = this.ed;
    this.st = { s: "idle" };
    ed.setCursor("default");
    if (st.s === "pressed") {
      if (st.shift && st.hit) ed.toggle(st.hit.kind === "pad" ? { kind: "footprint", uuid: st.hit.uuid, net: "", fp: st.hit.fp } : st.hit);
      else ed.select(st.hit);
    } else if (st.s === "dragging") {
      const d = ed.state.drag;
      ed.state.drag = null;
      if (!d || (!d.dx && !d.dy)) return ed.redraw();
      const uuids = [...st.uuids];
      const one = uuids.length === 1 ? ed.scene?.fpByUuid.get(uuids[0]) : undefined;
      if (st.trackDrag) {
        // gestures win over the rule check (KiCad's D behaves the same);
        // kicad-cli DRC is the authority afterwards. force: true.
        void ed.host.commit([{ op: "drag-track", uuid: st.trackDrag.uuid, dx: d.dx, dy: d.dy, force: true }], `dragged track`);
        ed.trackDrag = false;
      } else if (one) void ed.host.commit([{ op: "move-footprint", uuid: one.uuid, at: [one.at[0] + d.dx, one.at[1] + d.dy] }], `moved ${one.ref}`);
      else void ed.host.commit([{ op: "move-items", uuids, dx: d.dx, dy: d.dy }], `moved ${uuids.length} item${uuids.length > 1 ? "s" : ""}`);
    } else if (st.s === "boxing") {
      const box = ed.state.box;
      ed.state.box = null;
      if (!box || !ed.scene) return ed.redraw();
      this.pick(ed.scene.itemsInBox(normBox(box), isCrossing(box), ed.visible), st.shift);
    } else if (st.s === "lassoing") {
      ed.state.lasso = null;
      if (!ed.scene) return ed.redraw();
      this.pick(ed.scene.itemsInPolygon(st.path, ed.visible), st.shift);
    }
  }

  private pick(picked: string[], shift: boolean): void {
    const ed = this.ed;
    ed.selectMany(shift ? [...new Set([...ed.state.sel, ...picked])] : picked);
    ed.host.status(picked.length ? `${picked.length} selected, drag to move, R rotate, ⌘C / ⌘D, ⌫` : "");
  }

  key(e: KeyboardEvent): boolean {
    const ed = this.ed;
    const uuids = ed.selection();
    const mod = e.metaKey || e.ctrlKey;
    const k = e.key.toLowerCase();
    const fps = uuids.map((u) => ed.scene?.fpByUuid.get(u)).filter((f): f is NonNullable<typeof f> => !!f);
    const one = uuids.length === 1 ? fps[0] : undefined;
    if (mod && k === "a") {
      if (ed.scene) ed.selectMany(ed.scene.allItems(ed.visible));
      return true;
    }
    if (mod && (k === "c" || k === "x") && uuids.length) {
      const center = ed.selectionCenter();
      if (center) clipboard.set({ kind: "pcb", file: ed.host.file?.() || "", uuids, center, cut: k === "x" });
      // a cut deletes nothing by itself: the paste needs the items, and it moves them in one undo step
      if (k === "x") ed.host.status(`cut ${uuids.length} item${uuids.length > 1 ? "s" : ""}, ⌘V moves ${uuids.length > 1 ? "them" : "it"} to the cursor`);
      else ed.host.status(`copied ${uuids.length} item${uuids.length > 1 ? "s" : ""}, ⌘V pastes at the cursor`);
      return true;
    }
    if (mod && k === "v") {
      const clip = clipboard.get("pcb");
      if (!clip) return false;
      const at = ed.pointer?.world || clip.center;
      const d = ed.grid([at[0] - clip.center[0], at[1] - clip.center[1]]);
      if (clip.cut && clip.file === (ed.host.file?.() || "")) {
        const n = clip.uuids.length;
        const moved = [...clip.uuids];
        void ed.host.commit([{ op: "move-items", uuids: moved, dx: d[0], dy: d[1] }], `moved ${n} item${n > 1 ? "s" : ""}`)
          .then((done) => {
            if (!done) return; // refused: nothing moved, the cut still stands
            // moved once; a further paste copies from where the items are now
            if (clipboard.get(clip.kind) === clip) clipboard.set({ ...clip, cut: false, center: [clip.center[0] + d[0], clip.center[1] + d[1]] });
            ed.selectMany(moved);
          });
        return true;
      }
      if (clip.cut) void moveCutHere(ed.host, (u) => ed.selectMany(u), clip, d);
      else void this.addCopies({ op: "paste", from_file: clip.file, uuids: clip.uuids, dx: d[0], dy: d[1] }, "pasted");
      return true;
    }
    if (mod && k === "d" && uuids.length) {
      void this.addCopies({ op: "duplicate", uuids, dx: 2, dy: 2 }, "duplicated");
      return true;
    }
    if (mod) return false;
    if (k === "d" && uuids.length === 1) {
      const t = ed.scene?.doc.tracks.find((x) => x.uuid === uuids[0]);
      if (t) {
        ed.trackDrag = !ed.trackDrag;
        ed.host.status(ed.trackDrag ? "connected track drag on — D again for plain move" : "plain move");
        return true;
      }
    }
    if (k === "r" && uuids.length) {
      const angle = e.shiftKey ? -90 : 90;
      if (one) void ed.host.commit([{ op: "rotate-footprint", uuid: one.uuid, angle }], `rotated ${one.ref}`);
      else void ed.host.commit([{ op: "rotate-items", uuids, center: ed.selectionCenter(), angle }], `rotated ${uuids.length} items`);
      return true;
    }
    if (k === "f" && fps.length) {
      void ed.host.commit(fps.map((f) => ({ op: "flip-footprint", uuid: f.uuid })), fps.length === 1 ? `flipped ${fps[0].ref} to ${fps[0].side === "F" ? "bottom" : "top"}` : `flipped ${fps.length} footprints`);
      return true;
    }
    if (k === "l" && fps.length) {
      const lock = !fps.every((f) => f.locked);
      void ed.host.commit(fps.map((f) => ({ op: "set-footprint-props", uuid: f.uuid, locked: lock })), `${lock ? "locked" : "unlocked"} ${fps.map((f) => f.ref).join(", ")}`);
      return true;
    }
    if (k === "u") {
      const net = ed.state.selected?.net || ed.state.hover?.net;
      if (net && ed.scene) {
        const items = ed.scene.netCopper(net);
        ed.selectMany(items);
        ed.state.net = net;
        ed.host.status(`${items.length} tracks / vias of ${net}`);
        return true;
      }
      return false;
    }
    if ((e.key === "Delete" || e.key === "Backspace") && uuids.length) {
      void ed.host.commit([{ op: "delete", uuids }], `deleted ${one ? one.ref : `${uuids.length} items`}`);
      ed.select(null);
      return true;
    }
    if (e.key === "Escape" && (uuids.length || ed.state.selected || ed.trackDrag)) {
      ed.trackDrag = false;
      ed.select(null);
      return true;
    }
    return false;
  }

  private async addCopies(cmd: Command, verb: string): Promise<void> {
    const n = (cmd.uuids as string[]).length;
    const res = await this.ed.host.commit([cmd], `${verb} ${n} item${n > 1 ? "s" : ""}`);
    const fresh = res?.[0]?.uuids as string[] | undefined;
    if (fresh?.length) this.ed.selectMany(fresh);
  }

  cancel(): void {
    this.st = { s: "idle" };
    this.ed.state.drag = null;
    this.ed.state.box = null;
    this.ed.state.lasso = null;
  }
}

// ---- interactive router ---------------------------------------------------- //

interface Run {
  layer: string;
  points: Pt[];
}

/** Two-leg 45° path from a to b: straight first, then diagonal. */
export function posture(a: Pt, b: Pt, diagonalFirst = false): Pt[] {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  if (ax < 1e-9 || ay < 1e-9 || Math.abs(ax - ay) < 1e-9) return [a, b];
  const d = Math.min(ax, ay);
  const diag: Pt = [Math.sign(dx) * d, Math.sign(dy) * d];
  const mid: Pt = diagonalFirst ? [a[0] + diag[0], a[1] + diag[1]] : [b[0] - diag[0], b[1] - diag[1]];
  return [a, mid, b];
}

/** Where a pair route ends: the clicked pad, the partner pad and the centreline end between them. */
interface PairEnd { net: string; own: Pt; other: Pt; mid: Pt; len: number }

class RouteTool implements Tool {
  readonly name = "route";
  private runs: Run[] = [];
  private vias: { at: Pt; size: number; drill: number }[] = [];
  private net = "";
  private width = 0.25;
  private viaSize = 0.6;
  private viaDrill = 0.3;
  private live: Pt[] = [];
  private diagonalFirst = false;
  private shove: { uuid: string; dx: number; dy: number } | null = null;
  private shoveTrack: { a: Pt; b: Pt; na: Pt; nb: Pt; w: number } | null = null;
  /** Set while a pair is routed: the centreline runs between the two nets' pads. */
  private pair: { spec: DiffPairSpec; own: Pt; other: Pt; end: PairEnd | null; aLeft: boolean | null; len: number } | null = null;

  constructor(private ed: PcbEditor) {}

  private get routing() {
    return this.runs.length > 0;
  }

  /** First keep-out (label) a polyline crosses on `layer`, or null. */
  private keepoutOf(pts: Pt[], layer: string): string | null {
    const sc = this.ed.scene;
    if (!sc) return null;
    for (let i = 1; i < pts.length; i++) {
      const z = sc.keepoutSeg(pts[i - 1], pts[i], layer, "tracks");
      if (z) return z.name || z.uuid.slice(0, 8);
    }
    return null;
  }

  private last(): Pt {
    const run = this.runs[this.runs.length - 1];
    return run.points[run.points.length - 1];
  }

  /** Pad of the partner net: on the same footprint if it has one, else the nearest. */
  private partnerPad(pad: PcbPad, fp: Footprint | undefined, net: string): PcbPad | null {
    const sc = this.ed.scene;
    if (!sc || !net) return null;
    const own = fp?.pads.find((p) => p.net === net);
    if (own) return own;
    let best: PcbPad | null = null;
    let bd = Infinity;
    for (const f of sc.doc.footprints) {
      for (const p of f.pads) {
        const d = p.net === net ? dist(p.at, pad.at) : Infinity;
        if (d < bd) { bd = d; best = p; }
      }
    }
    return best;
  }

  /** A click on a pad of either pair net ends the centreline between that pad
      and the nearest pad of the other net. */
  private pairEndAt(world: Pt): PairEnd | null {
    const spec = this.pair?.spec;
    const hit = this.ed.hitAt(world);
    if (!spec || !hit?.pad || (hit.pad.net !== spec.positive && hit.pad.net !== spec.negative)) return null;
    const otherNet = hit.pad.net === spec.positive ? spec.negative : spec.positive;
    const other = this.partnerPad(hit.pad, undefined, otherNet);
    if (!other) return null;
    const mid = midpoint(hit.pad.at, other.at);
    return { net: hit.pad.net, own: hit.pad.at, other: other.at, mid, len: this.stubLen(hit.fp, mid, hit.pad.at, other.at, hit.pad.net) };
  }

  /** Length of a pair's stub away from the pad pair a–b: past the copper of the footprint's pads
      around it, the clearance and half the width the pair sweeps, so the pair has turned
      away before it reaches the neighbouring pads. */
  private stubLen(fp: Footprint | undefined, mid: Pt, a: Pt, b: Pt, net: string): number {
    const spec = this.pair?.spec;
    const d = dist(a, b) || 1;
    const n: Pt = [-(b[1] - a[1]) / d, (b[0] - a[0]) / d];
    let ext = 0.3;
    for (const pd of fp?.pads ?? [])
      if (dist(pd.at, mid) < 3)
        for (const poly of pd.polys) for (const v of poly) ext = Math.max(ext, Math.abs((v[0] - mid[0]) * n[0] + (v[1] - mid[1]) * n[1]));
    const sweep = spec ? (2 * spec.width + spec.gap) / 2 : 0;
    // 1.5×: the pair turns away at 45°, which needs more room than a right angle
    return Math.max(1, ext + 1.5 * (this.ed.clearanceFor(net, this.ed.state.layer) + sweep) + 0.3);
  }

  private target(world: Pt): Pt {
    const ed = this.ed;
    if (this.pair) {
      // the pair arrives on the stub that leaves the end pad pair at right angles
      const end = this.pairEndAt(world);
      if (end && this.pair.aLeft !== null) {
        const mine = end.net === this.net;
        return endStub(end.mid, mine ? end.own : end.other, mine ? end.other : end.own, this.pair.aLeft, end.len);
      }
      if (end) return end.mid;
    }
    const tol = 8 / ed.vp.scale;
    return ed.scene?.anchor(world, this.net, tol, ed.state.layer) || ed.grid(world);
  }

  down(e: PointerInfo): void {
    const ed = this.ed;
    if (e.button !== 0 || !ed.scene) return;
    if (!this.routing) {
      const hit = ed.hitAt(e.world);
      this.net = hit?.net || "";
      let layer = ed.state.layer;
      if (hit?.pad) {
        const cu = padCopper(hit.pad, ed.scene.doc.copper);
        if (!cu.includes(layer)) ed.setLayer((layer = cu[0]));
      } else if (hit?.track && hit.track.layer !== layer) ed.setLayer((layer = hit.track.layer));
      let start = (hit && ed.scene.anchor(e.world, this.net, 8 / ed.vp.scale, layer)) || ed.grid(e.world);
      this.width = this.net ? ed.trackWidth(this.net) : (ed.widthOverride ?? DEFAULT_RULE.track_width);
      this.pair = null;
      const spec = ed.pairOn && hit?.pad ? pairOf(ed.pairs, this.net) : undefined;
      if (spec && hit?.pad) {
        const partner = this.partnerPad(hit.pad, hit.fp, this.net === spec.positive ? spec.negative : spec.positive);
        if (partner) {
          this.pair = { spec, own: hit.pad.at, other: partner.at, end: null, aLeft: null, len: 1 };
          this.pair.len = this.stubLen(hit.fp, midpoint(hit.pad.at, partner.at), hit.pad.at, partner.at, this.net);
          start = midpoint(hit.pad.at, partner.at);
          this.width = spec.width;
        }
      }
      this.viaSize = ed.viaSize(this.net);
      this.viaDrill = ed.viaDrill(this.net);
      const rule = this.net ? ed.ruleFor(this.net) : null;
      this.runs = [{ layer, points: [start] }];
      this.vias = [];
      ed.state.net = this.net || null;
      ed.host.status(`routing ${this.net || "(no net)"}, ${this.width} mm${rule ? `, ${rule.class}, clearance ${ed.clearanceFor(this.net, layer)} mm` : ""}, click corners, V via, ⏎ finish, esc cancel`);
      this.move(e);
      return;
    }
    // commit the displayed route (walkaround + smoothing included), not raw
    // posture legs; a click on a same-net anchor finishes the route
    const end = this.target(e.world);
    const legs = this.live.length >= 2 ? this.live : posture(this.last(), end, this.diagonalFirst);
    const run = this.runs[this.runs.length - 1];
    const ko = this.keepoutOf([this.last(), ...legs.slice(1)], run.layer);
    if (ko) {
      ed.host.status(`refused: keep-out ${ko} forbids track`);
      return;
    }
    run.points.push(...legs.slice(1));
    if (this.pair) {
      const pe = this.pairEndAt(e.world);
      if (pe && dist(pe.mid, run.points[0]) > 1e-6) {
        run.points.push(pe.mid);
        this.pair.end = pe;
        this.finish();
        return;
      }
      this.move(e);
      return;
    }
    const anchor = this.net ? ed.scene.anchor(e.world, this.net, 8 / ed.vp.scale, run.layer) : null;
    if (anchor && dist(anchor, run.points[0]) > 1e-6) {
      this.finish();
      return;
    }
    this.move(e);
  }

  move(e: PointerInfo): void {
    const ed = this.ed;
    if (!this.routing || !ed.scene) {
      ed.setHover(ed.hitAt(e.world));
      return;
    }
    // a pair leaves its pad pair on a stub at right angles to the pad axis, towards
    // the pointer; it is part of the routed centreline so detours start from its tip
    if (this.pair && this.runs[this.runs.length - 1].points.length === 1) {
      const p = this.pair;
      const tip = padStub(this.last(), p.own, p.other, e.world, p.len);
      if (tip) {
        this.runs[this.runs.length - 1].points.push(tip);
        // the side the pair leaves on fixes which net is on which side all the way
        const t = travel(p.own, p.other);
        p.aLeft = t[0] * (tip[0] - p.own[0]) + t[1] * (tip[1] - p.own[1]) > 0;
      }
    }
    const end = this.target(e.world);
    const layer = this.runs[this.runs.length - 1].layer;
    // the shove candidate is recomputed per pointer move and cleared when
    // the route is clean — a stale shove never commits
    this.shove = null;
    const selfReq = ed.clearanceFor(this.net, layer);
    let live = posture(this.last(), end, this.diagonalFirst);
    let ok = true;
    let gap = Infinity;
    // a pair is checked as the corridor both tracks sweep, ignoring the copper of
    // either pair net (an obstacle of the one net is not an obstacle to the pair)
    const sc = ed.scene;
    const pairSpec = this.pair?.spec;
    const corridor = pairSpec ? 2 * pairSpec.width + pairSpec.gap : this.width;
    const partnerNet = pairSpec ? (this.net === pairSpec.positive ? pairSpec.negative : pairSpec.positive) : "";
    const clr = (p: Pt, q: Pt) => pairSpec
      ? Math.max(sc.clearance(p, q, corridor, layer, this.net), sc.clearance(p, q, corridor, layer, partnerNet))
      : sc.clearance(p, q, this.width, layer, this.net);
    const legGaps = () => {
      let g = Infinity;
      for (let i = 1; i < live.length; i++) g = Math.min(g, clr(live[i - 1], live[i]));
      return g;
    };
    gap = legGaps();
    // KiCad pair semantics: the blocker decides the requirement, not the
    // target net alone. ponytail: first blocking obstacle only — multiple
    // mixed-class blockers can still under-preview; the server decides.
    let req = selfReq;
    if (gap < selfReq && !pairSpec) {
      for (let i = 1; i < live.length; i++) {
        const hit = ed.scene!.clearanceHit(live[i - 1], live[i], this.width, layer, this.net, selfReq);
        const hitNet = hit?.track?.net ?? hit?.via?.net;
        if (hitNet !== undefined) { req = Math.max(selfReq, ed.clearanceFor(hitNet, layer)); break; }
      }
    }
    ok = gap >= req;
    if (!ok) {
      // walkaround first: a clear detour beats touching other nets' copper
      const from = this.last();
      const detour = walkaround(from, end, (p, q) => clr(p, q) < req);
      if (detour && detour.length >= 2) {
        // corner smoothing: drop stair-step waypoints whose shorter chord
        // stays on a posture and clear of copper (spec item 2)
        const smoothed = smoothCorners(detour, (p, q) => clr(p, q) < req);
        const before = live;
        live = smoothed;
        gap = legGaps();
        ok = gap >= req;
        if (!ok) live = before;
      }
      // single-level shove: push one axis-aligned other-net track aside.
      // ponytail: no cascade / no recursive resolution; multiple blockers
      // mean walkaround or a manual route.
      if (!ok && !pairSpec) {
        for (let i = 1; i < live.length && !this.shove; i++) {
          const hit = ed.scene!.clearanceHit(live[i - 1], live[i], this.width, layer, this.net, req);
          if (!hit?.track) continue;
          const t = hit.track;
          // mirror the server guards: never offer a shove the server
          // would refuse (locked or pad/via-attached targets)
          if (t.locked) continue;
          const attached = (pt: Pt) =>
            ed.scene!.doc.footprints.some((f) => f.pads.some((pd) =>
              Math.abs(pd.at[0] - pt[0]) < 0.01 && Math.abs(pd.at[1] - pt[1]) < 0.01))
            || ed.scene!.doc.vias.some((v) =>
              Math.abs(v.at[0] - pt[0]) < 0.01 && Math.abs(v.at[1] - pt[1]) < 0.01);
          if (attached(t.a) || attached(t.b)) continue;
          const amount = req - hit.gap + 0.001;
          const plan = shovePlan(t.a, t.b, live[i - 1], amount);
          if (!plan.dx && !plan.dy) continue;
          const na: Pt = [t.a[0] + plan.dx, t.a[1] + plan.dy];
          const nb: Pt = [t.b[0] + plan.dx, t.b[1] + plan.dy];
          const tReq = ed.clearanceFor(t.net, t.layer);
          const clearOfLeg = segSeg(live[i - 1], live[i], na, nb) - this.width / 2 - t.w / 2 >= req;
          const clearOfRest = !ed.scene!.clearanceHit(na, nb, t.w, t.layer, t.net, tReq, t.uuid);
          if (clearOfLeg && clearOfRest) {
            this.shove = { uuid: t.uuid, dx: plan.dx, dy: plan.dy };
            this.shoveTrack = { a: t.a, b: t.b, na, nb, w: t.w };
            ok = true;
            ed.host.status(`shoved a ${t.net} track aside — click again to commit the route with the shove`);
          }
        }
      }
    }
    // keep-outs are absolute: no walkaround and no shove can clear them
    const ko = this.keepoutOf([this.last(), ...this.live.slice(1)], layer);
    if (ko) ok = false;
    if (ko) ed.host.status(`refused: keep-out ${ko} forbids track`);
    else if (!ok) {
      let other: string | undefined;
      for (let i = 1; i < live.length && other === undefined && !pairSpec; i++) {
        const hit = ed.scene!.clearanceHit(live[i - 1], live[i], this.width, layer, this.net, req);
        other = hit?.track?.net ?? hit?.via?.net;
      }
      ed.host.status(blockedText(gap, req, other));
    }
    this.live = live;
    const committed = this.runs[this.runs.length - 1].points;
    ed.state.route = { points: [...committed, ...this.live.slice(1)], layer, width: this.width, ok, vias: this.vias.map((v) => v.at), shoveTrack: this.shoveTrack };
    ed.redraw();
  }

  up(): void {}

  dblclick(): void {
    if (!this.routing) return;
    const run = this.runs[this.runs.length - 1];
    run.points.push(...this.live.slice(1));
    this.finish();
  }

  key(e: KeyboardEvent): boolean {
    const ed = this.ed;
    if (e.key === "Escape") {
      if (this.routing) this.cancel();
      else ed.use("select");
      return true;
    }
    if ((e.key === "p" || e.key === "P") && !e.metaKey && !e.ctrlKey && !e.altKey) {
      ed.setPair(!ed.pairOn);
      return true;
    }
    if (!this.routing) return false;
    if (e.key === "Enter") {
      const run = this.runs[this.runs.length - 1];
      run.points.push(...this.live.slice(1));
      this.finish();
      return true;
    }
    if ((e.key === "v" || e.key === "V") && this.pair) {
      ed.host.status("pair routing has no vias — switch pair off with P");
      return true;
    }
    if (e.key === "v" || e.key === "V") {
      // via at the live end, then continue on the other copper side
      const run = this.runs[this.runs.length - 1];
      run.points.push(...this.live.slice(1));
      const at = this.last();
      const ko = ed.viaKeepout(at);
      if (ko) {
        ed.host.status(`refused: keep-out ${ko.name || ko.uuid.slice(0, 8)} forbids via`);
        return true;
      }
      this.vias.push({ at, size: this.viaSize, drill: this.viaDrill });
      const next = ed.flipLayer();
      this.runs.push({ layer: next, points: [at] });
      if (ed.pointer) this.move(ed.pointer);
      return true;
    }
    if (e.key === "/") {
      this.diagonalFirst = !this.diagonalFirst;
      if (ed.pointer) this.move(ed.pointer);
      return true;
    }
    if (e.key === "Backspace") {
      const run = this.runs[this.runs.length - 1];
      if (run.points.length > 1) {
        run.points.pop();
        if (this.pair && run.points.length === 1) this.pair.aLeft = null; // the stub goes with it
      } else if (this.runs.length > 1) {
        this.runs.pop();
        this.vias.pop();
        ed.setLayer(this.runs[this.runs.length - 1].layer);
      } else this.cancel();
      if (ed.pointer && this.routing) this.move(ed.pointer);
      return true;
    }
    return false;
  }

  private finish(): void {
    // Re-anchor the last waypoint to a same-net pad/via within tolerance,
    // then re-validate the end chord; if the chord is blocked, keep the
    // lattice endpoint — a detour never lands arbitrary-angle copper that
    // the server would refuse.
    const ed = this.ed;
    if (this.pair) {
      this.finishPair();
      return;
    }
    const lastRun = this.runs[this.runs.length - 1];
    if (lastRun && lastRun.points.length >= 2 && ed.scene) {
      const lastPt = lastRun.points[lastRun.points.length - 1];
      const prev = lastRun.points[lastRun.points.length - 2];
      const anchor = this.net ? ed.scene.anchor(lastPt, this.net, 8 / ed.vp.scale, lastRun.layer) : null;
      if (anchor && dist(anchor, lastPt) > 1e-6 && prev) {
        const hit = ed.scene.clearanceHit(prev, anchor, this.width, lastRun.layer, this.net, ed.clearanceFor(this.net, lastRun.layer));
        if (!hit) lastRun.points[lastRun.points.length - 1] = anchor;
      }
    }
    for (const run of this.runs) {
      const ko = this.keepoutOf(run.points, run.layer);
      if (ko) {
        ed.host.status(`refused: keep-out ${ko} forbids track`);
        this.cancel();
        return;
      }
    }
    const cmds: Command[] = [];
    for (const run of this.runs) {
      const pts = run.points.filter((p, i, arr) => i === 0 || dist(p, arr[i - 1]) > 1e-6);
      if (pts.length >= 2) cmds.push({ op: "add-track", points: pts, width: this.width, layer: run.layer, net: this.net });
    }
    for (const v of this.vias) cmds.push({ op: "add-via", at: v.at, size: v.size, drill: v.drill, net: this.net });
    if (this.shove && cmds.length) cmds[0] = { ...cmds[0], shove: [this.shove] };
    const net = this.net;
    this.cancel();
    if (cmds.length) void this.ed.host.commit(cmds, `routed ${net || "track"}`);
  }

  /** Two parallel tracks around the routed centreline, each from its own
      start pad to its own end pad (when the route ended on one). */
  private finishPair(): void {
    const ed = this.ed;
    const { spec, own, other, end, len } = this.pair!;
    const run = this.runs[0];
    const ko = this.keepoutOf(run.points, run.layer);
    if (ko) {
      ed.host.status(`refused: keep-out ${ko} forbids track`);
      this.cancel();
      return;
    }
    const center = run.points.filter((p, i, arr) => i === 0 || dist(p, arr[i - 1]) > 1e-6);
    const clicked = this.net;
    const partner = clicked === spec.positive ? spec.negative : spec.positive;
    const cmds: Command[] = [];
    if (center.length >= 2) {
      // end pads by net: the clicked net's pad and the partner's
      const endA = end ? (end.net === clicked ? end.own : end.other) : null;
      const endB = end ? (end.net === clicked ? end.other : end.own) : null;
      const laid = pairCentre(center, own, other, endA && endB ? { a: endA, b: endB } : null, len);
      const [left, right] = pairTracks(laid.center, spec.width, spec.gap);
      const sides: [string, Pt[], Pt, Pt | null][] = [
        [clicked, laid.aLeft ? left : right, own, endA],
        [partner, laid.aLeft ? right : left, other, endB],
      ];
      for (const [net, line, startPad, endPad] of sides) {
        const pts = [startPad, ...line, ...(endPad ? [endPad] : [])]
          .filter((p, i, arr) => i === 0 || dist(p, arr[i - 1]) > 1e-6);
        // the tracks as laid (stubs and bends included) must clear other copper
        const req = ed.clearanceFor(net, run.layer);
        for (let i = 1; i < pts.length; i++) {
          const g = ed.scene ? ed.scene.clearance(pts[i - 1], pts[i], spec.width, run.layer, net) : Infinity;
          if (g < req) {
            this.cancel();
            ed.host.status(blockedText(g, req));
            return;
          }
        }
        if (pts.length >= 2) cmds.push({ op: "add-track", points: pts, width: spec.width, layer: run.layer, net });
      }
    }
    this.cancel();
    if (cmds.length) void ed.host.commit(cmds, `routed pair ${spec.base}`);
  }

  cancel(): void {
    this.pair = null;
    this.runs = [];
    this.vias = [];
    this.live = [];
    this.shove = null;
    this.shoveTrack = null;
    this.ed.state.route = null;
    this.ed.state.net = null;
    this.ed.host.status("");
    this.ed.redraw();
  }
}

class ViaTool implements Tool {
  readonly name = "via";

  constructor(private ed: PcbEditor) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const hit = this.ed.hitAt(e.world);
    const at = this.ed.grid(e.world);
    const net = hit?.net || "";
    const ko = this.ed.viaKeepout(at);
    if (ko) {
      this.ed.host.status(`refused: keep-out ${ko.name || ko.uuid.slice(0, 8)} forbids via`);
      return;
    }
    void this.ed.host.commit(
      [{ op: "add-via", at, size: this.ed.viaSize(net), drill: this.ed.viaDrill(net), net }],
      `via ${net} ${this.ed.viaSize(net)}/${this.ed.viaDrill(net)} mm`,
    );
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

  cancel(): void {}
}

/** One library mounting hole where the user clicks: a preview of the drill and
    its courtyard follows the grid-snapped cursor, red where the client sees a
    clash. The click goes out even then (the server decides); Esc leaves. */
class HoleTool implements Tool {
  readonly name = "hole";

  constructor(private ed: PcbEditor) {}

  private spec() {
    return HOLE_SIZES.find((h) => h.size === this.ed.holeSize) ?? HOLE_SIZES[HOLE_SIZES.length - 1];
  }

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const ed = this.ed;
    const { size } = this.spec();
    const at = ed.grid(e.world);
    this.move(e);
    void ed.host.commit(
      [{ op: "add-mounting-hole", size, at }],
      `mounting hole ${size} placed at ${at[0].toFixed(2)}, ${at[1].toFixed(2)} mm`,
      (why) => {
        const text = refusalText(why);
        ed.host.toast?.(text, true);
        ed.host.status(text);
      },
    ).then((done) => {
      if (done && ed.state.hole) ed.use("select");
    });
  }

  move(e: PointerInfo): void {
    const ed = this.ed;
    const { size, mm, courtyard } = this.spec();
    const at = ed.grid(e.world);
    const clash = ed.scene ? holeClashes(ed.scene.doc, at, courtyard) : true;
    ed.state.hole = { at, size, mm, r: courtyard, clash };
    ed.redraw();
  }

  up(): void {}

  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") {
      this.ed.use("select");
      this.ed.host.status("");
      return true;
    }
    return false;
  }

  cancel(): void {
    this.ed.state.hole = null;
    this.ed.redraw();
  }
}

/** Ruler: press, drag, release. Ends snap to pads, vias, track ends and the
    board outline; the last ruler stays until the next one or Esc. */
class MeasureTool implements Tool {
  readonly name = "measure";
  private from: Pt | null = null;

  constructor(private ed: PcbEditor) {}

  private point(e: PointerInfo): Pt {
    return this.ed.snapFeature(e.world) || (e.shift ? e.world : this.ed.grid(e.world));
  }

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    this.from = this.point(e);
    this.ed.state.ruler = { a: this.from, b: this.from };
    this.ed.redraw();
  }

  move(e: PointerInfo): void {
    const ed = this.ed;
    if (!this.from) {
      ed.setHover(ed.hitAt(e.world));
      return;
    }
    ed.state.ruler = { a: this.from, b: this.point(e) };
    ed.host.status(`measure: ${rulerLabel(ed.state.ruler)}`);
    ed.redraw();
  }

  up(): void {
    const r = this.ed.state.ruler;
    this.from = null;
    if (r && r.a[0] === r.b[0] && r.a[1] === r.b[1]) this.ed.state.ruler = null; // a click clears the ruler
    else if (r) this.ed.host.status(`measured ${rulerLabel(r)}, drag for a new ruler, esc leaves the tool`);
    this.ed.redraw();
  }

  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") {
      this.ed.state.ruler = null;
      this.ed.use("select");
      this.ed.redraw();
      return true;
    }
    return false;
  }

  cancel(): void {
    this.from = null;
    this.ed.state.ruler = null; // the ruler belongs to this tool: it does not stay over the board
  }
}

/** One click sets an origin: the grid origin (view only) or the aux / drill origin (a saved board edit). */
class OriginTool implements Tool {
  readonly name = "origin";
  kind: "grid" | "aux" = "grid";

  constructor(private ed: PcbEditor) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const ed = this.ed;
    const raw = ed.snapFeature(e.world) || snapTo(e.world, GRID);
    const at: Pt = [Math.round(raw[0] * 1e4) / 1e4, Math.round(raw[1] * 1e4) / 1e4];
    if (this.kind === "grid") {
      ed.setGridOrigin(at);
      ed.host.status(`grid origin at ${at[0]}, ${at[1]} mm (view only)`);
    } else void ed.host.commit([{ op: "set-aux-origin", at }], `drill / place origin at ${at[0]}, ${at[1]} mm`);
    ed.use("select");
  }

  move(): void {}

  up(): void {}

  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") {
      this.ed.use("select");
      return true;
    }
    return false;
  }

  cancel(): void {}
}

export { shapeOp } from "./shapes";
export type { ShapeKind } from "./shapes";

/** One tool for every board graphic: line / rect / circle / arc / poly / text.
    Clicks place points; Enter (or a double click) closes a poly; Esc cancels. */
class ShapeTool implements Tool {
  readonly name = "shape";
  private pts: Pt[] = [];

  constructor(private ed: PcbEditor) {}

  private need(): number | null {
    return SHAPE_POINTS[this.ed.shapeKind];
  }

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const ed = this.ed;
    if (ed.shapeKind === "text") {
      const text = window.prompt("Board text:") || "";
      if (!text.trim()) return;
      const op = shapeOp("text", [ed.grid(e.world)], ed.state.layer, text);
      void ed.host.commit([op], `text on ${ed.state.layer}`);
      return;
    }
    this.pts.push(ed.grid(e.world));
    ed.state.shape = { kind: ed.shapeKind, pts: this.pts, at: this.pts[this.pts.length - 1] };
    const need = this.need();
    if (need !== null && this.pts.length >= need) this.commit();
    ed.redraw();
  }

  move(e: PointerInfo): void {
    const ed = this.ed;
    ed.setHover(ed.hitAt(e.world));
    if (this.pts.length) {
      ed.state.shape = { kind: ed.shapeKind, pts: this.pts, at: ed.grid(e.world) };
      ed.redraw();
    }
  }

  up(): void {}

  dblclick(): void {
    if (isPolyLike(this.ed.shapeKind) && this.pts.length >= 3) this.commit();
  }

  key(e: KeyboardEvent): boolean {
    const ed = this.ed;
    if (e.key === "Escape") {
      this.pts = [];
      ed.state.shape = null;
      ed.use("select");
      return true;
    }
    if (e.key === "Enter" && isPolyLike(ed.shapeKind) && this.pts.length >= 3) {
      this.commit();
      return true;
    }
    if (e.key === "Backspace" && this.pts.length) {
      this.pts.pop();
      ed.state.shape = this.pts.length ? { kind: ed.shapeKind, pts: this.pts, at: null } : null;
      ed.redraw();
      return true;
    }
    return false;
  }

  cancel(): void {
    this.pts = [];
    this.ed.state.shape = null;
  }

  private commit(): void {
    const ed = this.ed;
    const pts = this.pts;
    let op;
    try {
      op = shapeOp(ed.shapeKind, pts, ed.state.layer, "", ed.state.net || "", ed.copper());
    } catch (err) {
      // the outline stays: after picking a net, Enter closes it without drawing it again
      ed.host.status(String(err instanceof Error ? err.message : err));
      return;
    }
    this.pts = [];
    ed.state.shape = null;
    const where = ed.shapeKind === "keepout" ? "F.Cu+B.Cu" : ed.state.layer;
    void ed.host.commit([op], `${ed.shapeKind} on ${where}`);
  }
}
