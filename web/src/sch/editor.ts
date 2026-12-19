// Schematic editor: camera + scene + tools (select/move, wire, label, place).
// Gestures preview locally; commits go out as one command batch through the
// host, which swaps in the document the server returns.

import type { Box, Prim, Pt, SchDocument, SymbolItem } from "../api/types";
import type { Command, RoutedMove } from "../api/client";
import { dist } from "../core/geom";
import type { Measurer } from "../core/text";
import { CanvasView, PointerInfo, snapTo, Tool } from "../editor/canvasView";
import { centerOf, clipboard, isCrossing, moveCutHere, normBox } from "../editor/selection";
import { placeGhost } from "./ghost";
import { SchRenderer, ViewState } from "./render";
import { Hit, SchScene } from "./scene";

const GRID = 1.27;
const HIT_PX = 6;
export type DrawKind = "polyline" | "rectangle" | "circle" | "arc" | "text_box" | "bus" | "bus_entry";
export type SchToolName = "select" | "wire" | "label" | "global" | "hier" | "no-connect" | "text" | DrawKind;

export interface SchEditorHost {
  /** Results per command (e.g. new uuids of a paste), or null on failure. */
  commit(cmds: Command[], label: string): Promise<Record<string, unknown>[] | null>;
  /** Delete items of another file of this kind (the second half of a cut pasted here);
   *  resolves to why it failed, or null when they are gone. */
  removeFrom?(file: string, uuids: string[]): Promise<string | null>;
  selection(hit: Hit | null): void;
  status(text: string): void;
  toolChanged(name: string): void;
  openSheet(file: string): void;
  askText(at: Pt, placeholder: string): Promise<string | null>;
  preview(libId: string, unit: number): Promise<SymbolItem>;
  /** The whole selection changed (inspector shows a multi-item panel). */
  selectionChanged?(uuids: string[]): void;
  /** A plain click with the select tool landed on a wire (after it was selected). */
  wireClicked?(hit: Hit): void;
  /** Server routing of a move (drag preview); without it the preview stretches wires straight. */
  previewMove?(uuids: string[], dx: number, dy: number): Promise<RoutedMove>;
  /** File of the open sheet (clipboard source for paste elsewhere). */
  file?(): string;
}

export class SchEditor extends CanvasView {
  scene: SchScene | null = null;
  readonly state: ViewState = {
    hover: null, selected: null, net: null, drag: null, ghost: null, wire: null, graphic: null, flash: new Map(), markers: [],
    sel: new Set(), box: null, lasso: null,
  };
  private renderer: SchRenderer;
  readonly tools: { select: SelectTool; wire: WireTool; label: LabelTool; noConnect: NoConnectTool; draw: DrawTool; text: TextTool; image: ImageTool; place: PlaceTool };

  constructor(canvas: HTMLCanvasElement, private measurer: Measurer, readonly host: SchEditorHost) {
    super(canvas);
    this.renderer = new SchRenderer(canvas, () => this.redraw());
    this.tools = { select: new SelectTool(this), wire: new WireTool(this), label: new LabelTool(this), noConnect: new NoConnectTool(this), draw: new DrawTool(this), text: new TextTool(this), image: new ImageTool(this), place: new PlaceTool(this) };
    this.setTool(this.tools.select);
  }

  use(name: SchToolName): void {
    if (name === "global" || name === "hier") {
      this.tools.label.kind = name;
      this.setTool(this.tools.label);
    } else if (name === "no-connect") this.setTool(this.tools.noConnect);
    else if (name === "text") this.setTool(this.tools.text);
    else if (name === "select" || name === "wire" || name === "label") this.setTool(this.tools[name]);
    else {
      this.setTool(this.tools.draw);
      this.tools.draw.start(name);
    }
    this.setCursor(name === "select" ? "default" : "crosshair");
    this.host.toolChanged(name);
  }

  placeImage(data: string): void {
    this.setTool(this.tools.image);
    this.tools.image.start(data);
    this.setCursor("crosshair");
    this.host.toolChanged("image");
  }

  /** Switch to a tool that lives outside the editor (e.g. the sim probe). */
  useTool(tool: Tool, name: string, cursor = "crosshair"): void {
    this.setTool(tool);
    this.setCursor(cursor);
    this.host.toolChanged(name);
  }

  /** Enter placement mode for a library symbol (preview at the origin). */
  place(preview: SymbolItem, libId: string, extra: Record<string, unknown> = {}): void {
    // setTool cancels the running tool first: when that is the place tool itself,
    // starting before it would wipe the new preview
    this.setTool(this.tools.place);
    this.tools.place.start(preview, libId, extra);
    this.setCursor("crosshair");
    this.host.toolChanged("place");
  }

  setDocument(doc: SchDocument, keepView: boolean): void {
    this.scene = new SchScene(doc, this.measurer);
    if (keepView) {
      this.state.selected = this.revalidate(this.state.selected);
      if (this.state.net !== null && !doc.nets.some((n) => n.id === this.state.net)) this.state.net = null;
      const alive = new Set(this.scene.allItems());
      this.state.sel = new Set([...this.state.sel].filter((u) => alive.has(u)));
      this.host.selection(this.state.selected);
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

  private revalidate(hit: Hit | null): Hit | null {
    if (!hit || !this.scene) return null;
    const doc = this.scene.doc;
    if (hit.sym) {
      const sym = doc.symbols.find((s) => s.uuid === hit.uuid);
      if (!sym) return null;
      const net = hit.pin !== undefined ? sym.pins[hit.pin]?.net ?? null : null;
      return { ...hit, sym, net };
    }
    const net = this.scene.netByUuid.get(hit.uuid);
    return net === undefined && !["sheet", "text", "no-connect", "graphic", "image"].includes(hit.kind) ? null : { ...hit, net: net ?? null };
  }

  protected paint(): boolean {
    return this.renderer.draw(this.scene, this.vp, this.state);
  }

  protected contentBounds(): Box | null {
    return this.scene ? this.scene.bounds : null;
  }

  hitAt(p: Pt): Hit | null {
    return this.scene ? this.scene.hit(p, HIT_PX / this.vp.scale) : null;
  }

  grid(p: Pt): Pt {
    return snapTo(p, GRID);
  }

  /** Pin / wire end within a few px, else the grid point. */
  snap(p: Pt): Pt {
    return this.scene?.snapPoint(p, 8 / this.vp.scale) || this.grid(p);
  }

  select(hit: Hit | null): void {
    this.state.selected = hit;
    this.state.sel = new Set(hit ? [itemOf(hit)] : []);
    this.state.net = hit && hit.net !== null ? hit.net : null;
    this.host.selection(hit);
    this.host.selectionChanged?.([...this.state.sel]);
    this.redraw();
  }

  /** Select several items (box, select all, after a paste). */
  selectMany(uuids: string[]): void {
    const set = new Set(uuids);
    if (set.size === 1) {
      const u = [...set][0];
      const sym = this.scene?.doc.symbols.find((x) => x.uuid === u);
      this.select(sym ? { kind: "symbol", uuid: u, sym, net: null } : { kind: this.kindOf(u), uuid: u, net: this.scene?.netByUuid.get(u) ?? null });
      return;
    }
    this.state.sel = set;
    this.state.selected = null;
    this.state.net = null;
    this.host.selection(null);
    this.host.selectionChanged?.([...set]);
    this.redraw();
  }

  toggle(hit: Hit): void {
    const u = itemOf(hit);
    const next = new Set(this.state.sel);
    if (next.has(u)) next.delete(u);
    else next.add(u);
    this.selectMany([...next]);
  }

  private kindOf(u: string): Hit["kind"] {
    const d = this.scene?.doc;
    if (!d) return "symbol";
    if (d.wires.some((x) => x.uuid === u)) return "wire";
    if (d.labels.some((x) => x.uuid === u)) return "label";
    if (d.junctions.some((x) => x.uuid === u)) return "junction";
    if (d.no_connects.some((x) => x.uuid === u)) return "no-connect";
    if (d.graphics.some((x) => x.uuid === u)) return "graphic";
    if (d.images.some((x) => x.uuid === u)) return "image";
    if (d.sheets.some((x) => x.uuid === u)) return "sheet";
    return "text";
  }

  selection(): string[] {
    return [...this.state.sel];
  }

  /** Pin positions whose wires should rubber-band during a symbol drag. */
  dragConnections(uuids: Set<string>): Pt[] {
    if (!this.scene) return [];
    return this.scene.doc.symbols.filter((s) => uuids.has(s.uuid)).flatMap((s) => s.pins.map((p) => p.at));
  }

  /** Grid point at the middle of the selection (rotate / mirror pivot). */
  selectionCenter(): Pt | null {
    const boxes = this.selection().map((u) => this.scene?.boxOf(u)).filter((b): b is Box => !!b);
    return boxes.length ? centerOf(boxes, GRID) : null;
  }

  setHover(hit: Hit | null): void {
    const cur = this.state.hover;
    if (cur?.uuid === hit?.uuid && cur?.pin === hit?.pin) return;
    this.state.hover = hit;
    this.redraw();
  }

  highlightNet(id: number | null): void {
    this.state.net = id;
    this.redraw();
  }

  focusRef(ref: string): void {
    const sym = this.scene?.doc.symbols.find((s) => s.ref === ref);
    if (!sym || !this.scene) return;
    this.focus(this.scene.symbolBoxes.get(sym.uuid)!);
    this.select({ kind: "symbol", uuid: sym.uuid, sym, net: null });
  }

  flash(uuids: string[], ms = 3500): void {
    const until = performance.now() + ms;
    uuids.forEach((u) => this.state.flash.set(u, until));
    this.redraw();
  }
}

// ---- select / move ---------------------------------------------------------- //

/** The item a hit stands for in a selection (a pin selects its symbol). */
export const itemOf = (hit: Hit): string => hit.uuid;

type SelState =
  | { s: "idle" }
  | { s: "pressed"; x: number; y: number; at: Pt; hit: Hit | null; shift: boolean }
  | { s: "dragging"; at: Pt; uuids: Set<string>; connections: Pt[] }
  | { s: "boxing"; a: Pt; shift: boolean }
  | { s: "lassoing"; path: Pt[]; shift: boolean };

class SelectTool implements Tool {
  readonly name = "select";
  private st: SelState = { s: "idle" };
  private routing = false; // a preview-move request is out
  private routeNext: Pt | null = null; // the offset to ask for when it returns

  constructor(private ed: SchEditor) {}

  /** Ask the server how wires follow this offset (one request at a time,
   *  always for the latest offset), so the preview is what the drop writes. */
  private route(uuids: Set<string>, d: Pt): void {
    const ed = this.ed;
    if (!ed.host.previewMove || !ed.scene) return;
    if (this.routing) {
      this.routeNext = d;
      return;
    }
    this.routing = true;
    const known = new Set(ed.scene.doc.wires.map((w) => w.uuid));
    const done = () => {
      this.routing = false;
      const next = this.routeNext;
      this.routeNext = null;
      const drag = ed.state.drag;
      if (next && drag && drag.dx === next[0] && drag.dy === next[1]) this.route(uuids, next);
    };
    ed.host
      .previewMove([...uuids], d[0], d[1])
      .then((r) => {
        const drag = ed.state.drag;
        if (!drag || drag.dx !== d[0] || drag.dy !== d[1]) return;
        drag.routed = {
          dx: d[0],
          dy: d[1],
          wires: new Map(r.wires.filter((w) => known.has(w.uuid)).map((w) => [w.uuid, w.pts])),
          extra: r.wires.filter((w) => !known.has(w.uuid)).map((w) => w.pts),
          junctions: r.junctions,
        };
        ed.redraw();
      })
      .catch(() => undefined)
      .finally(done);
  }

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
    const ed = this.ed;
    const st = this.st;
    if (st.s === "pressed" && Math.abs(e.sx - st.x) + Math.abs(e.sy - st.y) > 4) {
      if (st.hit && !st.shift) {
        // dragging an unselected item selects it; a selected one moves the whole selection
        if (!ed.state.sel.has(itemOf(st.hit))) ed.select(st.hit);
        const uuids = new Set(ed.state.sel);
        this.st = { s: "dragging", at: st.at, uuids, connections: ed.dragConnections(uuids) };
        ed.setCursor("move");
      } else {
        this.st = { s: "boxing", a: st.at, shift: st.shift };
      }
    }
    const cur = this.st;
    if (cur.s === "dragging") {
      const d = ed.grid([e.world[0] - cur.at[0], e.world[1] - cur.at[1]]);
      const prev = ed.state.drag;
      ed.state.drag = { uuids: cur.uuids, dx: d[0], dy: d[1], connections: cur.connections, routed: prev?.routed ?? null };
      if ((d[0] || d[1]) && (!prev || prev.dx !== d[0] || prev.dy !== d[1])) this.route(cur.uuids, d);
      ed.host.status(`move ${cur.uuids.size} item${cur.uuids.size > 1 ? "s" : ""}, ${d[0].toFixed(2)}, ${d[1].toFixed(2)} mm`);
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
    const ed = this.ed;
    const st = this.st;
    this.st = { s: "idle" };
    ed.setCursor("default");
    if (st.s === "pressed") {
      if (st.shift && st.hit) ed.toggle(st.hit);
      else {
        ed.select(st.hit);
        if (st.hit?.kind === "wire") ed.host.wireClicked?.(st.hit);
      }
    } else if (st.s === "dragging") {
      const d = ed.state.drag;
      ed.state.drag = null;
      if (d && (d.dx || d.dy)) {
        const n = st.uuids.size;
        void ed.host.commit([{ op: "move-items", uuids: [...st.uuids], dx: d.dx, dy: d.dy }], `moved ${n === 1 ? this.label([...st.uuids][0]) : `${n} items`}`);
      } else ed.redraw();
    } else if (st.s === "boxing") {
      const box = ed.state.box;
      ed.state.box = null;
      if (!box || !ed.scene) return ed.redraw();
      this.pick(ed.scene.itemsInBox(normBox(box), isCrossing(box)), st.shift);
    } else if (st.s === "lassoing") {
      ed.state.lasso = null;
      if (!ed.scene) return ed.redraw();
      this.pick(ed.scene.itemsInPolygon(st.path), st.shift);
    }
  }

  private pick(picked: string[], shift: boolean): void {
    const ed = this.ed;
    ed.selectMany(shift ? [...new Set([...ed.state.sel, ...picked])] : picked);
    ed.host.status(picked.length ? `${picked.length} selected, drag to move, R rotate, X / Y mirror, ⌘C / ⌘D, ⌫` : "");
  }

  private label(u: string): string {
    return this.ed.scene?.doc.symbols.find((s) => s.uuid === u)?.ref || "item";
  }

  dblclick(e: PointerInfo): void {
    const hit = this.ed.hitAt(e.world);
    if (hit?.kind === "sheet") {
      const sheet = this.ed.scene?.doc.sheets.find((s) => s.uuid === hit.uuid);
      if (sheet?.file) this.ed.host.openSheet(sheet.file);
    }
  }

  key(e: KeyboardEvent): boolean {
    const ed = this.ed;
    const uuids = ed.selection();
    const mod = e.metaKey || e.ctrlKey;
    const k = e.key.toLowerCase();
    const one = uuids.length === 1 ? ed.scene?.doc.symbols.find((s) => s.uuid === uuids[0]) : undefined;
    if (mod && k === "a") {
      if (ed.scene) ed.selectMany(ed.scene.allItems());
      return true;
    }
    if (mod && (k === "c" || k === "x") && uuids.length) {
      const center = ed.selectionCenter();
      if (center) clipboard.set({ kind: "sch", file: ed.host.file?.() || "", uuids, center, cut: k === "x" });
      // a cut deletes nothing by itself: the paste needs the items, and it moves them in one undo step
      if (k === "x") ed.host.status(`cut ${uuids.length} item${uuids.length > 1 ? "s" : ""}, ⌘V moves ${uuids.length > 1 ? "them" : "it"} to the cursor`);
      else ed.host.status(`copied ${uuids.length} item${uuids.length > 1 ? "s" : ""}, ⌘V pastes at the cursor`);
      return true;
    }
    if (mod && k === "v") {
      const clip = clipboard.get("sch");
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
      void this.addCopies({ op: "duplicate", uuids, dx: 2 * GRID * 2, dy: 2 * GRID * 2 }, "duplicated");
      return true;
    }
    if (mod) return false;
    if (k === "r" && uuids.length) {
      const angle = e.shiftKey ? -90 : 90;
      if (one) void ed.host.commit([{ op: "rotate-symbol", uuid: one.uuid, angle }], `rotated ${one.ref}`);
      else void ed.host.commit([{ op: "rotate-items", uuids, center: ed.selectionCenter(), angle }], `rotated ${uuids.length} items`);
      return true;
    }
    if ((k === "x" || k === "y") && uuids.length) {
      const center = one ? one.at : ed.selectionCenter();
      void ed.host.commit([{ op: "mirror-items", uuids, center, axis: k }], `mirrored ${one ? one.ref : `${uuids.length} items`} ${k === "x" ? "top-bottom" : "left-right"}`);
      return true;
    }
    if ((e.key === "Delete" || e.key === "Backspace") && uuids.length) {
      void ed.host.commit([{ op: "delete", uuids }], `deleted ${one ? one.ref : `${uuids.length} items`}`);
      ed.select(null);
      return true;
    }
    if (e.key === "Escape" && (uuids.length || ed.state.selected)) {
      ed.select(null);
      return true;
    }
    return false;
  }

  /** Paste / duplicate, then select what was added. */
  private async addCopies(cmd: Command, verb: string): Promise<void> {
    const res = await this.ed.host.commit([cmd], `${verb} ${(cmd.uuids as string[]).length} item${(cmd.uuids as string[]).length > 1 ? "s" : ""}`);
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

// ---- wire ------------------------------------------------------------------- //

/** Orthogonal L from a to b (horizontal first unless verticalFirst). */
export function ortho(a: Pt, b: Pt, verticalFirst = false): Pt[] {
  if (a[0] === b[0] || a[1] === b[1]) return [a, b];
  const mid: Pt = verticalFirst ? [a[0], b[1]] : [b[0], a[1]];
  return [a, mid, b];
}

class WireTool implements Tool {
  readonly name = "wire";
  private pts: Pt[] = [];
  private live: Pt[] = [];
  private vertical = false;

  constructor(private ed: SchEditor) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const p = this.ed.snap(e.world);
    if (!this.pts.length) {
      this.pts = [p];
      this.ed.host.status("wire: click corners, ⏎ / double-click finish, / flips the bend, esc cancel");
      this.move(e);
      return;
    }
    this.pts.push(...ortho(this.pts[this.pts.length - 1], p, this.vertical).slice(1));
    // ending on a pin or wire end finishes the wire
    if (this.ed.scene?.snapPoint(e.world, 8 / this.ed.vp.scale) && this.pts.length > 1) this.finish();
    else this.move(e);
  }

  move(e: PointerInfo): void {
    if (!this.pts.length) {
      this.ed.setHover(this.ed.hitAt(e.world));
      return;
    }
    this.live = ortho(this.pts[this.pts.length - 1], this.ed.snap(e.world), this.vertical);
    this.ed.state.wire = [...this.pts, ...this.live.slice(1)];
    this.ed.redraw();
  }

  up(): void {}

  dblclick(): void {
    this.finish();
  }

  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") {
      if (this.pts.length) this.cancel();
      else this.ed.use("select");
      return true;
    }
    if (e.key === "Enter") {
      this.pts.push(...this.live.slice(1));
      this.finish();
      return true;
    }
    if (e.key === "/") {
      this.vertical = !this.vertical;
      if (this.ed.pointer) this.move(this.ed.pointer);
      return true;
    }
    if (e.key === "Backspace" && this.pts.length) {
      this.pts.pop();
      if (!this.pts.length) this.cancel();
      else if (this.ed.pointer) this.move(this.ed.pointer);
      return true;
    }
    return false;
  }

  private finish(): void {
    const pts = this.pts.filter((p, i, arr) => i === 0 || dist(p, arr[i - 1]) > 1e-6);
    this.cancel();
    if (pts.length >= 2) void this.ed.host.commit([{ op: "add-wire", points: pts }], "wire drawn");
  }

  cancel(): void {
    this.pts = [];
    this.live = [];
    this.ed.state.wire = null;
    this.ed.host.status("");
    this.ed.redraw();
  }
}

// ---- label ------------------------------------------------------------------ //

class LabelTool implements Tool {
  readonly name = "label";
  kind: "local" | "global" | "hier" = "local";

  constructor(private ed: SchEditor) {}

  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const at = this.ed.snap(e.world);
    void this.ed.host.askText(at, "net label").then((text) => {
      if (text) void this.ed.host.commit([{ op: "add-label", text, at, kind: this.kind, ...(this.kind === "local" ? {} : { shape: "passive" }) }], `${this.kind} label ${text}`);
    });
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

// ---- no connect ------------------------------------------------------------- //

class NoConnectTool implements Tool {
  readonly name = "no-connect";
  constructor(private ed: SchEditor) {}
  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const at = this.ed.snap(e.world);
    void this.ed.host.commit([{ op: "add-no-connect", at }], "no-connect placed");
  }
  move(e: PointerInfo): void { this.ed.setHover(this.ed.hitAt(e.world)); }
  up(): void {}
  key(e: KeyboardEvent): boolean {
    if (e.key === "Escape") { this.ed.use("select"); return true; }
    return false;
  }
  cancel(): void {}
}

// ---- drawings / buses ------------------------------------------------------- //

class DrawTool implements Tool {
  readonly name = "draw";
  kind: DrawKind = "polyline";
  private pts: Pt[] = [];
  private live: Pt | null = null;
  private entrySize: Pt = [2.54, 2.54];
  constructor(private ed: SchEditor) {}
  start(kind: DrawKind): void {
    this.kind = kind;
    this.cancel();
    this.ed.host.status(`${kind}: click points${kind === "polyline" || kind === "bus" ? ", Enter finishes" : ""}, esc cancels`);
  }
  private point(p: Pt): Pt { return this.kind === "bus" || this.kind === "bus_entry" ? this.ed.snap(p) : this.ed.grid(p); }
  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const p = this.point(e.world);
    if (this.kind === "bus_entry") {
      void this.ed.host.commit([{ op: "add-drawing", kind: "bus_entry", at: p, size: this.entrySize }], "bus entry placed");
      return;
    }
    this.pts.push(p);
    const needed = this.kind === "arc" ? 3 : this.kind === "polyline" || this.kind === "bus" ? Infinity : 2;
    if (this.pts.length === needed) this.finish();
    else this.preview();
  }
  move(e: PointerInfo): void {
    this.live = this.point(e.world);
    this.preview();
    if (!this.pts.length && this.kind !== "bus_entry") this.ed.setHover(this.ed.hitAt(e.world));
  }
  up(): void {}
  dblclick(): void { if (this.kind === "polyline" || this.kind === "bus") this.finish(); }
  key(e: KeyboardEvent): boolean {
    if (e.key === "Enter" && (this.kind === "polyline" || this.kind === "bus")) { this.finish(); return true; }
    if (e.key === "Backspace" && this.pts.length) { this.pts.pop(); this.preview(); return true; }
    if ((e.key === "r" || e.key === "R") && this.kind === "bus_entry") {
      this.entrySize = [-this.entrySize[1], this.entrySize[0]];
      this.preview();
      return true;
    }
    if (e.key === "Escape") {
      if (this.pts.length) this.cancel();
      else this.ed.use("select");
      return true;
    }
    return false;
  }
  private preview(): void {
    const pts = this.live && this.pts.length ? [...this.pts, this.live] : this.pts.length ? [...this.pts] : this.live ? [this.live] : [];
    let g: Prim | null = null;
    const stroke = { w: this.kind === "bus" ? 0.3048 : 0.1524, fill: "none" as const };
    if (this.kind === "bus_entry" && this.live) {
      g = { t: "poly", pts: [this.live, [this.live[0] + this.entrySize[0], this.live[1] + this.entrySize[1]]], ...stroke };
    } else if ((this.kind === "polyline" || this.kind === "bus") && pts.length > 1) g = { t: "poly", pts, ...stroke };
    else if ((this.kind === "rectangle" || this.kind === "text_box") && pts.length > 1) g = { t: "rect", a: pts[0], b: pts[1], ...stroke };
    else if (this.kind === "circle" && pts.length > 1) g = { t: "circle", c: pts[0], r: dist(pts[0], pts[1]), ...stroke };
    else if (this.kind === "arc" && pts.length > 2) g = { t: "arc", s: pts[0], m: pts[1], e: pts[2], ...stroke };
    else if (pts.length > 1) g = { t: "poly", pts, ...stroke };
    this.ed.state.graphic = g;
    this.ed.redraw();
  }
  private finish(): void {
    const p = [...this.pts];
    if (p.length < 2) return;
    let cmd: Command | null = null;
    if (this.kind === "polyline" || this.kind === "bus") cmd = { op: "add-drawing", kind: this.kind, points: p };
    else if (this.kind === "rectangle") cmd = { op: "add-drawing", kind: "rectangle", start: p[0], end: p[1] };
    else if (this.kind === "circle") cmd = { op: "add-drawing", kind: "circle", center: p[0], radius: dist(p[0], p[1]) };
    else if (this.kind === "arc") cmd = { op: "add-drawing", kind: "arc", start: p[0], mid: p[1], end: p[2] };
    // a text box is anchored at its top-left corner, whichever way it was dragged
    const at: Pt = [Math.min(p[0][0], p[1][0]), Math.min(p[0][1], p[1][1])];
    const size: Pt = [Math.abs(p[1][0] - p[0][0]), Math.abs(p[1][1] - p[0][1])];
    this.cancel();
    if (this.kind === "text_box") {
      void this.ed.host.askText(at, "text box").then((text) => {
        if (text) void this.ed.host.commit([{ op: "add-drawing", kind: "text_box", text, at, size }], "text box added");
      });
    } else if (cmd) void this.ed.host.commit([cmd], `${this.kind} added`);
  }
  cancel(): void {
    this.pts = [];
    this.live = null;
    this.ed.state.graphic = null;
    this.ed.redraw();
  }
}

class TextTool implements Tool {
  readonly name = "text";
  constructor(private ed: SchEditor) {}
  down(e: PointerInfo): void {
    if (e.button !== 0) return;
    const at = this.ed.grid(e.world);
    void this.ed.host.askText(at, "text").then((text) => {
      if (text) void this.ed.host.commit([{ op: "add-drawing", kind: "text", text, at }], "text added");
    });
  }
  move(e: PointerInfo): void { this.ed.setHover(this.ed.hitAt(e.world)); }
  up(): void {}
  key(e: KeyboardEvent): boolean { if (e.key === "Escape") { this.ed.use("select"); return true; } return false; }
  cancel(): void {}
}

class ImageTool implements Tool {
  readonly name = "image";
  private data = "";
  constructor(private ed: SchEditor) {}
  start(data: string): void {
    this.data = data;
    this.ed.host.status("place image: click to place, esc cancels");
    if (this.ed.pointer) this.move(this.ed.pointer);
  }
  down(e: PointerInfo): void {
    if (e.button !== 0 || !this.data) return;
    const at = this.ed.grid(e.world);
    void this.ed.host.commit([{ op: "add-drawing", kind: "image", at, data: this.data }], "image added").then((res) => {
      if (res) this.ed.use("select");
    });
  }
  move(e: PointerInfo): void {
    const at = this.ed.grid(e.world);
    this.ed.state.graphic = { t: "rect", a: at, b: [at[0] + 10, at[1] + 10], w: 0.1524, fill: "none" };
    this.ed.redraw();
  }
  up(): void {}
  key(e: KeyboardEvent): boolean { if (e.key === "Escape") { this.ed.use("select"); return true; } return false; }
  cancel(): void { this.data = ""; this.ed.state.graphic = null; this.ed.redraw(); }
}

// ---- place ------------------------------------------------------------------ //

class PlaceTool implements Tool {
  readonly name = "place";
  private preview: SymbolItem | null = null;
  private libId = "";
  private extra: Record<string, unknown> = {};
  private rot = 0;
  private unit = 1;
  private busy = false;
  private generation = 0;

  constructor(private ed: SchEditor) {}

  start(preview: SymbolItem, libId: string, extra: Record<string, unknown>): void {
    this.generation++;
    this.preview = preview;
    this.libId = libId;
    this.extra = extra;
    this.rot = 0;
    this.unit = typeof extra.unit === "number" ? extra.unit : 1;
    this.status();
    if (this.ed.pointer) this.move(this.ed.pointer);
  }

  private status(): void {
    const units = this.preview?.units || 1;
    this.ed.host.status(`place ${this.libId}${units > 1 ? ` unit ${this.unit}/${units}` : ""}: click to place, R rotates${units > 1 ? ", U next unit" : ""}, esc cancels`);
  }

  down(e: PointerInfo): void {
    if (e.button !== 0 || !this.preview || this.busy) return;
    const at = this.ed.grid(e.world);
    const cmd: Command = { op: "place-symbol", lib_id: this.libId, at, angle: this.rot, ...this.extra, unit: this.unit };
    const keep = e.shift && (this.preview.units || 1) === 1;
    const generation = this.generation;
    this.busy = true;
    void this.ed.host.commit([cmd], `placed ${this.libId.split(":")[1]}`).then((res) => {
      if (!res || generation !== this.generation) return;
      const out = res[0];
      const next = out.next_unit as number | null;
      if (next) {
        this.unit = next;
        this.extra = { ...this.extra, reference: out.reference, unit: next };
        this.preview = out.preview as SymbolItem;
        this.status();
        if (this.ed.pointer) this.move(this.ed.pointer);
      } else if (!keep) this.finish();
    }).finally(() => { this.busy = false; });
  }

  move(e: PointerInfo): void {
    if (!this.preview) return;
    this.ed.state.ghost = placeGhost(this.preview, this.ed.grid(e.world), this.rot);
    this.ed.redraw();
  }

  up(): void {}

  key(e: KeyboardEvent): boolean {
    if (e.key === "r" || e.key === "R") {
      this.rot = (this.rot + (e.shiftKey ? 270 : 90)) % 360;
      if (this.ed.pointer) this.move(this.ed.pointer);
      return true;
    }
    if ((e.key === "u" || e.key === "U") && (this.preview?.units || 1) > 1 && !this.busy) {
      const unit = (this.unit % (this.preview!.units || 1)) + 1;
      const generation = this.generation;
      this.busy = true;
      void this.ed.host.preview(this.libId, unit).then((preview) => {
        if (generation !== this.generation) return;
        this.preview = preview;
        this.unit = unit;
        this.extra = { ...this.extra, unit };
        this.status();
        if (this.ed.pointer) this.move(this.ed.pointer);
      }).catch((err) => this.ed.host.status(`preview failed: ${err instanceof Error ? err.message : err}`)).finally(() => { this.busy = false; });
      return true;
    }
    if (e.key === "Escape") {
      this.finish();
      return true;
    }
    return false;
  }

  private finish(): void {
    this.cancel();
    this.ed.use("select");
  }

  cancel(): void {
    this.generation++;
    this.preview = null;
    this.ed.state.ghost = null;
    this.ed.host.status("");
    this.ed.redraw();
  }
}
