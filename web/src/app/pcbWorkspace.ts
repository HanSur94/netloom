// PCB workspace: editor + layer panel + inspector + DRC panel.

import { LatestLoad } from "./latestLoad";
import { LiveDoc } from "./liveDoc";
import { ApiError, CLIENT_ID, Command, DocChanged, fetchBoard, getBoardSetup, refillBoard, runCheck, runReturnPath, sendCommands, SyncChange, SyncOptions } from "../api/client";
import type { Box, FabLayer, PcbDocument, Pt, SearchHit } from "../api/types";
import { gerberPanel } from "./gerberPanel";
import { toStage } from "../editor/canvasView";
import { PcbEditor, ShapeKind } from "../pcb/editor";
import { PcbHit, trackPoints, zoneBox } from "../pcb/scene";
import { canonLayer, pcbTheme } from "../pcb/theme";
import { layerInfo, RATSNEST_LAYER, type LayerGroup } from "../pcb/layerNames";
import { ChecksPanel, findingPrompt, returnPathResult } from "./checks";
import { boardNetGroup, classForNet } from "./netGroups";
import { StitchDialog } from "./stitchDialog";
import { ThermalDialog, runThermal, type ThermalInputs } from "./thermalDialog";
import { editRefusal, session } from "./share";
import { selectedRefs, viewBox, type AppContext, type Outline, type Probe, type Workspace } from "./context";
import type { DiffMarks } from "./gitDiff";
import { diffBoard } from "./diff";
import { HolesPopover } from "./holesPanel";
import { AutoplacePopover } from "./autoplace";
import { AutoroutePanel } from "./autoroute";
import { BoardSetupDialog, editorPairs } from "./boardSetup";
import { OutlineDialog } from "./outlineDialog";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** Friendly layer name with the KiCad name beside it, as inspector HTML. */
function layerText(name: string): string {
  const info = layerInfo(name);
  return info.label === name ? esc(name) : `${esc(info.label)} <span class="ly-kicad">${esc(name)}</span>`;
}

/** Shows the pair switch on its toolbar button. */
export function showPair(btn: { setAttribute(k: string, v: string): void; classList: { toggle(c: string, on: boolean): unknown } } | null, on: boolean): void {
  btn?.setAttribute("aria-pressed", String(on));
  btn?.classList.toggle("sel", on);
}

export class PcbWorkspace implements Workspace {
  readonly id = "pcb" as const;
  readonly fileKind = "pcb" as const;
  file = "";
  doc: PcbDocument | null = null;
  readonly editor: PcbEditor;
  private inspectorEl: HTMLElement;
  private layersEl: HTMLElement;
  private checks: ChecksPanel;
  /** Net classes of one board file (empty when its setup could not be read). */
  private classes: { file: string; list: { pattern: string; netclass: string }[] } | null = null;
  private classesAsked: string | null = null;
  private checkKind = "DRC"; // what the panel shows now: the agent prompt names it
  private thermalDialog: ThermalDialog;
  private thermalBusy = false;
  private stitchDialog: StitchDialog;
  private readonly loads = new LatestLoad();
  private pendingFocus: Box | null = null;
  readonly outlineDialog: OutlineDialog;
  readonly autoplace: AutoplacePopover;
  readonly setupDialog: BoardSetupDialog;
  readonly router: AutoroutePanel;
  private gerberPanel: HTMLElement | null = null;

  constructor(private el: HTMLElement, private ctx: AppContext) {
    this.editor = new PcbEditor(el.querySelector("canvas") as HTMLCanvasElement, {
      commit: (cmds, label, refused) => this.commit(cmds, label, refused),
      toast: (t, bad) => ctx.toast(t, bad),
      removeFrom: (file, uuids) =>
        sendCommands("pcb", file, [{ op: "delete", uuids }]).then(() => null, (err) => (err instanceof Error ? err.message : String(err))),
      selection: (hit) => this.inspect(hit),
      status: (t) => ctx.status(t),
      pairChanged: (on) => showPair(el.querySelector("[data-act=pair]"), on),
      toolChanged: (name) => {
        el.querySelector("[data-act=mounting-holes]")?.classList.toggle("sel", name === "hole");
        el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) => b.classList.toggle("sel", b.dataset.tool === name));
        el.querySelectorAll<HTMLButtonElement>("[data-shape]").forEach((b) =>
          b.classList.toggle("sel", name === "shape" && b.dataset.shape === this.editor.shapeKind));
      },
      selectionChanged: (uuids) => {
        if (uuids.length > 1) this.inspectMulti(uuids);
        ctx.probe("pcb", this.probeOf(uuids));
      },
      file: () => this.file,
    });
    this.editor.onCursor = (p) => ctx.cursor(p);
    this.editor.onZoom = (s) => ctx.zoom(s);
    this.editor.active = false;
    this.inspectorEl = el.querySelector(".inspector") as HTMLElement;
    this.layersEl = el.querySelector(".layers") as HTMLElement;
    this.checks = new ChecksPanel(document.querySelector('#bottom .checks[data-for="pcb"]') as HTMLElement, (at, markers) => {
      this.editor.state.markers = markers;
      if (at) this.editor.focus([at[0] - 2, at[1] - 2, at[0] + 2, at[1] + 2], 10);
      this.editor.redraw();
    }, () => ctx.updatePcb(), (act, v, at) => {
      if (act === "route" && at) {
        this.editor.use("route");
        this.editor.focus([at[0] - 2, at[1] - 2, at[0] + 2, at[1] + 2], 10);
        ctx.status("Route: click the pad to start, click to bend, double-click to end");
      } else if (!ctx.askAgent(findingPrompt(this.checkKind, this.file, v))) ctx.toast("The agent is not available: set it up in Settings", true);
    });
    this.checks.onChange = () => ctx.outlineChanged?.();
    el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) =>
      b.addEventListener("click", () => this.editor.use(b.dataset.tool as "select" | "route" | "via" | "measure")),
    );
    el.querySelector<HTMLSelectElement>("[data-origin]")?.addEventListener("change", (e) => {
      const select = e.target as HTMLSelectElement;
      const v = select.value;
      select.selectedIndex = 0;
      if (v === "grid" || v === "aux") this.editor.pickOrigin(v);
      else if (v === "grid-reset") {
        this.editor.setGridOrigin(null);
        ctx.status("grid origin back at the board's 0, 0");
      } else if (v === "aux-reset") void this.commit([{ op: "set-aux-origin", at: null }], "drill / place origin reset");
    });
    el.querySelectorAll<HTMLButtonElement>("[data-shape]").forEach((b) =>
      b.addEventListener("click", () => this.editor.startShape(b.dataset.shape as ShapeKind)),
    );
    el.querySelector("[data-act=undo]")?.addEventListener("click", () => this.undo());
    el.querySelector("[data-act=redo]")?.addEventListener("click", () => this.redo());
    el.querySelector("[data-act=drc]")?.addEventListener("click", () => void this.check());
    el.querySelector("[data-act=return-path]")?.addEventListener("click", () => void this.checkReturnPath());
    el.querySelector("[data-act=refill]")?.addEventListener("click", () => void this.refill());
    this.holes = new HolesPopover(el.querySelector(".holes-pop") as HTMLElement, {
      place: (size, inset) => this.mountingHoles(size, inset),
      placeOne: (size) => this.editor.startHole(size),
    });
    el.querySelector("[data-act=mounting-holes]")?.addEventListener("click", () => {
      this.autoplace.close();
      this.holes.toggle();
    });
    const preset = (id: string, set: (n: number | null) => void, what: string) =>
      el.querySelector<HTMLInputElement>(`#${id}`)?.addEventListener("change", (e) => {
        const v = (e.target as HTMLInputElement).value;
        const num = Number(v);
        set(v === "" || !isFinite(num) ? null : num);
        this.ctx.status(`${what}: ${v === "" ? "net class" : `${num} mm`}`);
      });
    preset("pcb-width", (n) => (this.editor.widthOverride = n), "track width");
    preset("pcb-via", (n) => (this.editor.viaSizeOverride = n), "via size");
    preset("pcb-via-drill", (n) => (this.editor.viaDrillOverride = n), "via drill");
    this.thermalDialog = new ThermalDialog(document.body, {
      file: () => this.file,
      parts: () => (this.doc?.footprints || []).filter((f) => f.ref).map((f) => ({ ref: f.ref, value: f.value })),
      run: (ambient, inputs) => void this.thermal(ambient, inputs),
    });
    el.querySelector("[data-act=thermal]")?.addEventListener("click", () => {
      if (!this.thermalBusy && this.doc) this.thermalDialog.open();
    });
    this.stitchDialog = new StitchDialog(document.body, {
      file: () => this.file,
      adopt: (doc, label) => this.adopt(doc, label),
      status: (t) => ctx.status(t),
      toast: (t, bad) => ctx.toast(t, bad),
    });
    el.querySelector("[data-act=stitch]")?.addEventListener("click", () => {
      if (this.doc) this.stitchDialog.open();
    });
    el.querySelector("[data-act=update-pcb]")?.addEventListener("click", () => ctx.updatePcb());
    this.outlineDialog = new OutlineDialog(document.body, { file: () => this.file, adopt: (doc, label) => this.adopt(doc, label) });
    el.querySelector("[data-act=outline]")?.addEventListener("click", () => this.outlineDialog.open());
    this.autoplace = new AutoplacePopover(el.querySelector(".autoplace-pop") as HTMLElement, {
      file: () => this.file,
      selectedRefs: () => this.probeOf(this.editor.selection()).refs,
      adopt: (doc, label) => this.adopt(doc, label),
      sectionCount: () => this.doc?.sections?.length ?? 0,
    });
    this.router = new AutoroutePanel(el.querySelector(".route-panel") as HTMLElement, {
      file: () => this.file,
      reload: () => void this.load(true),
      toast: (t, bad) => ctx.toast(t, bad),
      opened: () => this.checks.clear(),
    });
    el.querySelector("[data-act=autoroute]")?.addEventListener("click", () => this.router.toggle());
    this.setupDialog = new BoardSetupDialog(document.body, {
      file: () => this.file,
      adopt: (doc, label) => {
        this.apply(doc, true);
        this.ctx.status(label);
      },
      toast: (t, bad) => ctx.toast(t, bad),
      setupSaved: (setup) => this.editor.setPairs(editorPairs(setup)),
    });
    el.querySelector("[data-act=pair]")?.addEventListener("click", () => this.editor.setPair(!this.editor.pairOn));
    el.querySelector("[data-act=board-setup]")?.addEventListener("click", () => void this.setupDialog.open());
    el.querySelector("[data-act=autoplace]")?.addEventListener("click", () => void this.autoplace.run());
    el.querySelector("[data-act=autoplace-opts]")?.addEventListener("click", () => this.autoplace.toggle());
    this.inspectorEl.addEventListener("change", (e) => this.edited(e.target as HTMLInputElement));
    this.inspectorEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT") (e.target as HTMLInputElement).blur();
    });
    this.inspectorEl.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-bulk],[data-netcopper]");
      if (b) {
        this.bulk(b);
        return;
      }
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-net],[data-close],[data-fp],[data-show-sch],[data-model3d]");
      if (!t) return;
      if (t.dataset.model3d !== undefined) return ctx.alignModel(t.dataset.model3d);
      if (t.dataset.showSch !== undefined) {
        ctx.showIn("sch", { refs: t.dataset.showSch ? t.dataset.showSch.split(",") : [], net: t.dataset.net || null });
      } else if (t.dataset.fp !== undefined) {
        const fp = this.doc?.footprints.find((f) => f.uuid === t.dataset.fp);
        if (fp) {
          this.editor.focus(fp.bbox);
          this.editor.select({ kind: "footprint", uuid: fp.uuid, net: "", fp });
        }
      } else if (t.dataset.net !== undefined) {
        this.editor.state.net = t.dataset.net;
        this.editor.redraw();
      } else this.editor.select(null);
    });
    this.layersEl.addEventListener("click", (e) => {
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-layer]");
      if (!row) return;
      const layer = row.dataset.layer!;
      const st = this.editor.state;
      if ((e.target as HTMLElement).matches("input")) {
        if (layer === "__ratsnest") st.ratsnest = !st.ratsnest;
        else if (st.hidden.has(layer)) st.hidden.delete(layer);
        else st.hidden.add(layer);
      } else if (layer.endsWith(".Cu")) this.editor.setLayer(layer);
      this.renderLayers();
      this.editor.redraw();
    });
  }

  show(): void {
    this.el.hidden = false;
    this.editor.active = true;
    this.editor.ensureFit();
    if (this.pendingFocus) this.editor.focus(this.pendingFocus);
    this.pendingFocus = null;
    this.editor.redraw();
  }

  /** The selection as the schematic sees it: footprint references, the net. */
  private probeOf(uuids: string[]): Probe {
    const refs = (this.doc?.footprints || []).filter((f) => uuids.includes(f.uuid) && f.ref).map((f) => f.ref);
    return { refs: [...new Set(refs)], net: refs.length ? null : this.editor.state.net || null };
  }

  crossProbe(p: Probe, focus: boolean): boolean {
    const doc = this.doc;
    if (!doc) return false;
    const fps = doc.footprints.filter((f) => p.refs.includes(f.ref));
    let box: Box | null = null;
    if (fps.length) {
      this.editor.selectMany(fps.map((f) => f.uuid));
      box = fps.map((f) => f.bbox).reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
    } else if (p.net) {
      // eeschema names a sheet-local net "/NAME"; a board not yet updated may say "NAME"
      const bare = p.net.replace(/^\//, "");
      const net = doc.nets.find((n) => n === p.net) || doc.nets.find((n) => n.replace(/^\//, "") === bare);
      if (!net) return false;
      this.editor.select(null);
      this.editor.state.net = net;
      const pads = doc.footprints.flatMap((f) => f.pads.filter((pd) => pd.net === net).map((pd) => pd.at));
      if (pads.length) box = [Math.min(...pads.map((q) => q[0])) - 2, Math.min(...pads.map((q) => q[1])) - 2, Math.max(...pads.map((q) => q[0])) + 2, Math.max(...pads.map((q) => q[1])) + 2];
      this.editor.redraw();
    } else return false;
    if (focus && box) {
      if (this.el.hidden) this.pendingFocus = box;
      else this.editor.focus(box);
    }
    return true;
  }

  /** Update PCB from Schematic through the queue (one undo step); the new
   *  footprints end up selected. */
  async updateFromSchematic(opts: SyncOptions): Promise<{ changes: SyncChange[]; warnings: string[] } | null> {
    const res = await this.commit([{ op: "update-from-schematic", ...opts }], "updated from schematic");
    const out = res?.[0] as { changes: SyncChange[]; warnings: string[] } | undefined;
    if (!out) return null;
    const count = (k: SyncChange["kind"]) => out.changes.filter((c) => c.kind === k).length;
    const parts = [["added", count("add")], ["replaced", count("replace")], ["updated", count("update")], ["removed", count("remove")]]
      .filter(([, n]) => n).map(([w, n]) => `${n} ${w}`);
    this.ctx.status(out.changes.length ? `PCB updated from schematic: ${parts.join(", ") || `${out.changes.length} changes`}` : "PCB already matches the schematic");
    const added = out.changes.filter((c) => c.kind === "add" && c.uuid).map((c) => c.uuid!);
    if (added.length) {
      this.editor.selectMany(added);
      const boxes = (this.doc?.footprints || []).filter((f) => added.includes(f.uuid)).map((f) => f.bbox);
      if (boxes.length) this.pendingFocus = boxes.reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
      if (!this.el.hidden && this.pendingFocus) {
        this.editor.focus(this.pendingFocus);
        this.pendingFocus = null;
      }
    }
    return out;
  }

  /** Draws a fab job's Gerber layers over the board with a panel to switch them; replaces any shown before. */
  showGerber(jobId: string, layers: FabLayer[]): void {
    this.hideGerber();
    const overlay = this.editor.setGerberLayers(layers);
    this.gerberPanel = gerberPanel(jobId, layers.map((l) => l.name), {
      toggle: (i, visible) => {
        overlay[i].visible = visible;
        this.editor.redraw();
      },
      hide: () => this.hideGerber(),
    });
    (this.el.querySelector(".canvas-box") as HTMLElement).appendChild(this.gerberPanel);
  }

  hideGerber(): void {
    this.gerberPanel?.remove();
    this.gerberPanel = null;
    this.editor.setGerberLayers([]);
  }

  hide(): void {
    this.el.hidden = true;
    this.editor.active = false;
  }

  async setFile(file: string): Promise<void> {
    this.file = file;
    this.loads.invalidate();
    this.checks.clear();
    await this.load(false);
  }

  async load(keepView: boolean): Promise<void> {
    await this.loads.run(
      () => fetchBoard(this.file || undefined),
      (doc) => {
        this.apply(doc, keepView);
        void this.loadPairs();
      },
      (err) => this.ctx.toast(`board: ${err instanceof ApiError ? err.message : err}`, true),
    );
  }

  /** The confirmed pairs of the board setup; without them the route tool lays single tracks. */
  private async loadPairs(): Promise<void> {
    const file = this.file;
    try {
      const { setup } = await getBoardSetup(file);
      if (file === this.file) this.editor.setPairs(editorPairs(setup));
    } catch {
      if (file === this.file) this.editor.setPairs([]);
    }
  }

  private apply(doc: PcbDocument, keepView: boolean): void {
    this.doc = doc;
    this.file = doc.file;
    this.removed = "";
    this.router.setFile(doc.file);
    this.editor.setDocument(doc, keepView);
    this.renderLayers();
    const sel = this.editor.selection();
    if (sel.length > 1) this.inspectMulti(sel);
    else this.inspect(this.editor.state.selected);
    this.ctx.meta("pcb", `${doc.footprints.length} footprints, ${doc.tracks.length} tracks, ${doc.vias.length} vias, ${doc.unrouted} unrouted`, doc.rev.slice(0, 8));
  }

  private renderLayers(): void {
    const doc = this.doc;
    if (!doc) return;
    const st = this.editor.state;
    const t = pcbTheme();
    const names = doc.layers.map((l) => canonLayer(l.name)).filter((n) => !/Adhes|Paste|Mask|^User\.\d|Eco/.test(n) || n.endsWith("Mask"));
    const row = (name: string, kicad: string, color: string, on: boolean, active: boolean) => {
      const info = layerInfo(kicad);
      const tip = info.explanation;
      return `<div class="ly-row${active ? " active" : ""}" data-layer="${esc(name)}" title="${esc(tip)}"${tip ? ` aria-describedby="lyd-${esc(name)}"` : ""}><input type="checkbox"${on ? " checked" : ""}>
       <span class="sw" style="background:${color}"></span><span class="ly-name">${esc(info.label)}</span>${info.label !== kicad ? `<span class="ly-kicad">${esc(kicad)}</span>` : ""}${active ? `<span class="ly-badge">active</span>` : ""}${tip ? `<span class="sr-only" id="lyd-${esc(name)}">${esc(tip)}</span>` : ""}</div>`;
    };
    const items = [
      ...names.map((n) => ({ name: n, kicad: n, color: t.layer(n), on: !st.hidden.has(n), active: n === st.layer })),
      { name: "__ratsnest", kicad: RATSNEST_LAYER, color: t.ratsnest, on: st.ratsnest, active: false },
    ];
    const groups: LayerGroup[] = ["Copper", "Front side", "Back side", "Board", "Notes and helpers"];
    this.layersEl.innerHTML =
      `<div class="ly-head" title="New traces go on the active copper layer. Click a copper layer to make it active.">Layers</div>` +
      groups.map((g) => {
        const rows = items.filter((i) => layerInfo(i.kicad).group === g);
        return rows.length ? `<div class="ly-group">${g}</div>` + rows.map((i) => row(i.name, i.kicad, i.color, i.on, i.active)).join("") : "";
      }).join("");
  }

  private inspectMulti(uuids: string[]): void {
    const doc = this.doc;
    if (!doc) return;
    const fps = doc.footprints.filter((f) => uuids.includes(f.uuid));
    const tracks = doc.tracks.filter((t) => uuids.includes(t.uuid)).length;
    const vias = doc.vias.filter((v) => uuids.includes(v.uuid)).length;
    const locked = fps.filter((f) => f.locked).map((f) => f.ref);
    this.inspectorEl.hidden = false;
    this.inspectorEl.innerHTML = `<button class="close" data-close title="Clear (Esc)">×</button><h2>${uuids.length} items</h2>
      <div class="sub">${[fps.length && `${fps.length} footprints`, tracks && `${tracks} tracks`, vias && `${vias} vias`].filter(Boolean).join(", ")}</div>
      ${locked.length ? `<div class="warn">locked: ${esc(locked.join(", "))}</div>` : ""}
      <div class="actions"><button class="btn" data-bulk="rotate" title="R">Rotate</button>
        ${fps.length ? '<button class="btn" data-bulk="flip" title="F">Flip side</button><button class="btn" data-bulk="lock" title="L">Lock / unlock</button>' : ""}
        <button class="btn" data-bulk="duplicate" title="⌘D">Duplicate</button><button class="btn" data-bulk="delete" title="⌫">Delete</button></div>
      <div class="sub hint">Drag any selected item to move them all, ⌘C / ⌘V copy and paste</div>
      ${fps.length ? `<h3>Footprints</h3><table class="pins">${fps.map((f) => `<tr><td><a class="link" data-fp="${esc(f.uuid)}">${esc(f.ref)}</a></td><td>${esc(f.value)}</td><td class="sub">${f.locked ? "locked" : ""}</td></tr>`).join("")}</table>` : ""}`;
  }

  private bulk(b: HTMLElement): void {
    const ed = this.editor;
    if (b.dataset.netcopper) {
      const items = ed.scene?.netCopper(b.dataset.netcopper) || [];
      ed.selectMany(items);
      ed.state.net = b.dataset.netcopper;
      ed.redraw();
      return;
    }
    const uuids = ed.selection();
    const fps = (this.doc?.footprints || []).filter((f) => uuids.includes(f.uuid));
    const n = `${uuids.length} items`;
    switch (b.dataset.bulk) {
      case "rotate":
        void this.commit([{ op: "rotate-items", uuids, center: ed.selectionCenter(), angle: 90 }], `rotated ${n}`);
        break;
      case "flip":
        void this.commit(fps.map((f) => ({ op: "flip-footprint", uuid: f.uuid })), `flipped ${fps.length} footprints`);
        break;
      case "lock": {
        const lock = !fps.every((f) => f.locked);
        void this.commit(fps.map((f) => ({ op: "set-footprint-props", uuid: f.uuid, locked: lock })), `${lock ? "locked" : "unlocked"} ${fps.length} footprints`);
        break;
      }
      case "duplicate":
        void this.commit([{ op: "duplicate", uuids, dx: 2, dy: 2 }], `duplicated ${n}`).then((r) => {
          const fresh = r?.[0]?.uuids as string[] | undefined;
          if (fresh?.length) ed.selectMany(fresh);
        });
        break;
      case "delete":
        void this.commit([{ op: "delete", uuids }], `deleted ${n}`);
        ed.select(null);
        break;
    }
  }

  /** Footprint properties edited in the inspector. */
  private edited(t: HTMLInputElement): void {
    const fp = this.editor.state.selected?.fp;
    if (!fp || !t.dataset.prop) return;
    const v = t.value.trim();
    const num = Number(v.replace(",", ".")); // 12,5 is a number on a German keyboard
    const prop = t.dataset.prop;
    if ((prop === "x" || prop === "y" || prop === "rot") && (v === "" || !isFinite(num))) {
      // nothing is saved: say so and show the value the part really has
      t.value = t.defaultValue;
      this.ctx.status(`${prop === "rot" ? "angle" : prop.toUpperCase()}: "${v}" is not a number, nothing changed`);
      return;
    }
    switch (t.dataset.prop) {
      case "reference":
        if (v && v !== fp.ref) void this.commit([{ op: "set-footprint-props", uuid: fp.uuid, reference: v }], `${fp.ref} → ${v}`);
        break;
      case "value":
        if (v !== fp.value) void this.commit([{ op: "set-footprint-props", uuid: fp.uuid, value: v }], `${fp.ref}: value ${v}`);
        break;
      case "x":
      case "y": {
        if (!isFinite(num) || v === "") return;
        const at: Pt = t.dataset.prop === "x" ? [num, fp.at[1]] : [fp.at[0], num];
        void this.commit([{ op: "set-footprint-props", uuid: fp.uuid, at, force: true }], `${fp.ref} at ${at[0]}, ${at[1]}`);
        break;
      }
      case "rot":
        if (isFinite(num) && v !== "") void this.commit([{ op: "set-footprint-props", uuid: fp.uuid, rot: num }], `${fp.ref} at ${num}°`);
        break;
      case "locked":
        void this.commit([{ op: "set-footprint-props", uuid: fp.uuid, locked: t.checked }], `${fp.ref} ${t.checked ? "locked" : "unlocked"}`);
        break;
    }
  }

  private inspect(hit: PcbHit | null): void {
    const el = this.inspectorEl;
    const doc = this.doc;
    el.hidden = false;
    if (!doc) {
      el.innerHTML = '<div class="sub">loading…</div>';
      return;
    }
    if (!hit) {
      const fps = [...doc.footprints].sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true }));
      el.innerHTML = `<h2>${esc(doc.file.split("/").pop())}</h2>
        <div class="sub">${doc.footprints.length} footprints, ${doc.tracks.length} tracks, ${doc.vias.length} vias, ${doc.unrouted} unrouted</div>
        <div class="sub hint">Click a footprint, pad, track or via to inspect it.</div>
        <h3>Footprints</h3><table class="pins">${fps.map((f) => `<tr><td><a class="link" data-fp="${esc(f.uuid)}">${esc(f.ref)}</a></td><td>${esc(f.value)}</td><td class="sub">${f.side === "F" ? "top" : "bottom"}</td></tr>`).join("")}</table>`;
      return;
    }
    const net = (n: string) => (n ? `<a class="link netname" data-net="${esc(n)}">${esc(n)}</a>` : '<span class="sub">no net</span>');
    let html = '<button class="close" data-close title="Close (Esc)">×</button>';
    if (hit.fp && (hit.kind === "footprint" || hit.kind === "pad")) {
      const fp = hit.fp;
      html += `<h2>${esc(fp.ref)}</h2><div class="sub">${esc(fp.value)}</div>`;
      if (hit.pad) {
        const p = hit.pad;
        html += `<h3>Pad</h3><dl class="kv"><dt>Pad</dt><dd>${esc(fp.ref)}.${esc(p.number)}</dd><dt>Type</dt><dd>${esc(p.type)}, ${esc(p.shape)}</dd>
          <dt>Size</dt><dd>${p.size[0]} × ${p.size[1]} mm${p.drill ? `, drill ${p.drill[0]}` : ""}</dd><dt>Net</dt><dd>${net(p.net)}</dd></dl>`;
      }
      const inp = (prop: string, value: unknown, extra = "") => `<input class="mono" data-prop="${prop}" value="${esc(value)}" ${extra} spellcheck="false">`;
      html += `<h3>Properties</h3><dl class="kv edit">
        <dt>Reference</dt><dd>${inp("reference", fp.ref)}</dd><dt>Value</dt><dd>${inp("value", fp.value)}</dd>
        <dt>X / Y mm</dt><dd class="field-row">${inp("x", fp.at[0], 'inputmode="decimal"')}${inp("y", fp.at[1], 'inputmode="decimal"')}</dd>
        <dt>Angle °</dt><dd>${inp("rot", fp.rot, 'inputmode="decimal"')}</dd></dl>
        <div class="flags"><label><input type="checkbox" data-prop="locked"${fp.locked ? " checked" : ""}> Locked</label>
        <span class="sub">${fp.side === "F" ? "top" : "bottom"} side, F flips</span></div>
        <h3>Footprint</h3><dl class="kv"><dt>Library</dt><dd class="mono">${esc(fp.lib)}</dd>
        ${Object.entries(fp.props).filter(([k]) => !k.startsWith("ki_")).slice(0, 6).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
        ${fp.model ? `<h3>3D model</h3><dl class="kv"><dt>File</dt><dd class="mono" title="${esc(fp.model.path)}">${esc(fp.model.path.split("/").pop())}</dd>
          <dt>Offset mm</dt><dd class="mono">${fp.model.offset.join(", ")}</dd><dt>Rotation °</dt><dd class="mono">${fp.model.rotate.join(", ")}</dd><dt>Scale</dt><dd class="mono">${fp.model.scale.join(", ")}</dd></dl>
          <div class="actions"><button class="btn" data-model3d="${esc(fp.ref)}" title="Adjust offset, rotation and scale in the 3D view, with auto-align">Align 3D model…</button></div>` : ""}
        <h3>Pads (${fp.pads.length})</h3><table class="pins">${fp.pads.map((p) => `<tr><td>${esc(p.number)}</td><td>${net(p.net)}</td></tr>`).join("")}</table>
        <div class="actions"><button class="btn" data-show-sch="${esc(fp.ref)}" title="Select ${esc(fp.ref)} in the schematic">Show in schematic</button></div>
        <div class="sub hint">R rotate, F flip, L lock, ⌘D duplicate, ⌫ delete, drag to move</div>`;
      if (hit.pad?.net) html += `<div class="actions"><button class="btn" data-netcopper="${esc(hit.pad.net)}" title="U">Select ${esc(hit.pad.net)} copper</button></div>`;
    } else if (hit.track) {
      const t = hit.track;
      const pts = trackPoints(t);
      let len = 0;
      for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      html += `<h2>Track</h2><dl class="kv"><dt>Net</dt><dd>${net(t.net)}</dd><dt>Layer</dt><dd>${layerText(t.layer)}</dd>
        <dt>Width</dt><dd>${t.w} mm</dd><dt>Length</dt><dd>${len.toFixed(3)} mm</dd></dl>
        ${t.net ? `<div class="actions"><button class="btn" data-netcopper="${esc(t.net)}" title="U">Select ${esc(t.net)} copper</button></div>` : ""}
        <div class="sub hint">⌫ delete, drag to move, U selects the net's copper</div>`;
    } else if (hit.via) {
      const v = hit.via;
      html += `<h2>Via</h2><dl class="kv"><dt>Net</dt><dd>${net(v.net)}</dd><dt>Size</dt><dd>${v.d} / ${v.drill} mm</dd><dt>Layers</dt><dd>${v.layers.map(layerText).join(" – ")}</dd></dl>
        ${v.net ? `<div class="actions"><button class="btn" data-netcopper="${esc(v.net)}" title="U">Select ${esc(v.net)} copper</button></div>` : ""}`;
    } else if (hit.zone) {
      const z = hit.zone;
      const forbids = Object.entries(z.flags || {}).filter(([, v]) => v).map(([k]) => esc(k)).join(", ") || "—";
      html += `<h2>${z.keepout ? "Keep-out" : "Zone"}</h2><dl class="kv"><dt>Net</dt><dd>${z.keepout ? "—" : net(z.net)}</dd><dt>Layers</dt><dd>${z.layers.map(layerText).join(" – ")}</dd>${z.keepout ? `<dt>Forbids</dt><dd>${forbids}</dd>` : ""}<dt>Fills</dt><dd>${z.fills.length}</dd></dl>`;
    } else if (hit.graphic) {
      const g = hit.graphic;
      html += `<h2>${esc(g.t)}</h2><dl class="kv"><dt>Layer</dt><dd>${layerText(g.layer)}</dd><dt>Width</dt><dd>${g.w} mm</dd></dl>`;
    } else if (hit.text) {
      const t = hit.text;
      html += `<h2>Text</h2><dl class="kv"><dt>Text</dt><dd>${esc(t.text)}</dd><dt>Layer</dt><dd>${layerText(t.layer)}</dd><dt>Size</dt><dd>${t.size} mm</dd></dl>`;
    } else {
      html += `<h2>Item</h2><dl class="kv"><dt>Net</dt><dd>${net(hit.net)}</dd></dl>`;
    }
    el.innerHTML = html;
    el.hidden = false;
  }

  private queue: Promise<unknown> = Promise.resolve();

  /** Edits go out one at a time, in order: quick successive edits (or undos)
   *  must reach the server, and repaint, in the order they were made. */
  private viewing = false;
  private readonly live = new LiveDoc<PcbDocument>(); // the document open before a preview: put back without a request unless it changed meanwhile
  private liveFile = "";   // the file open before a preview; a preview may show a file that is gone

  preview(doc: unknown | null, marks: string[] | DiffMarks = []): void {
    if (!doc) {
      if (!this.viewing) return;
      this.viewing = false;
      this.file = this.liveFile;
      this.editor.state.flash.clear();
      this.editor.state.diff = null;
      const live = this.live.restore();
      if (live) this.apply(live, true);
      else void this.load(true);
      return;
    }
    if (!this.viewing) { this.liveFile = this.file; this.live.save(this.doc, this.file); }
    this.loads.invalidate();
    this.viewing = true;
    this.apply(doc as PcbDocument, true);
    this.editor.state.flash.clear();
    if (Array.isArray(marks)) {
      this.editor.state.diff = null;
      this.editor.flash(marks, 30 * 60 * 1000);
    } else {
      this.editor.state.diff = marks.kind === "pcb" ? marks : null;
      if (marks.focus) this.editor.focus(marks.focus);
      this.editor.redraw();
    }
  }

  commit(cmds: Command[], label: string, refused?: (why: string) => void): Promise<Record<string, unknown>[] | null> {
    if (this.viewing) {
      this.ctx.toast("this is an older version, shown read-only: go back to the current file to edit", true);
      this.editor.redraw();
      return Promise.resolve(null);
    }
    const refusal = editRefusal(session().role, cmds);
    if (refusal) {
      this.ctx.toast(refusal, true);
      this.editor.redraw();
      return Promise.resolve(null);
    }
    const run = this.queue.then(() => this.send(cmds, label, refused));
    this.queue = run;
    return run;
  }

  /** The board this view showed until an undo took its creation back. The
   *  view has no file then; a redo from here restores this one. */
  private removed = "";
  private holes!: HolesPopover;

  private async send(cmds: Command[], label: string, refused?: (why: string) => void): Promise<Record<string, unknown>[] | null> {
    const restore = !this.file && !!this.removed && cmds.length === 1 && cmds[0].op === "redo";
    try {
      const out = await sendCommands<PcbDocument | null>("pcb", restore ? this.removed : this.file, cmds);
      if (!out.document) {
        await this.boardRemoved(label, out.results);
        return out.results;
      }
      this.apply(out.document, !restore);
      if (restore) await this.ctx.reloadProject().catch(() => undefined); // BOARDS lists the file again
      this.ctx.status(`${label}${restore ? `, ${out.document.file} is back` : ""}, ${out.document.unrouted} unrouted`);
      return out.results;
    } catch (err) {
      const why = err instanceof Error ? err.message : String(err);
      if (refused) refused(why);                 // the caller shows the reason itself
      else this.ctx.toast(`edit failed: ${why}`, true);
      this.ctx.status(why);
      this.editor.redraw();
      return null;
    }
  }

  /** An undo took the creation of this view's board back: the file is gone.
   *  The view empties, the project pane drops the board, and redo restores it. */
  private async boardRemoved(label: string, results: Record<string, unknown>[]): Promise<void> {
    const file = this.file;
    const op = (results[0]?.undone as { op?: string } | null | undefined)?.op;
    this.removed = file;
    this.file = "";
    this.doc = null;
    this.checks.clear();
    this.editor.clear();
    this.layersEl.innerHTML = "";
    this.inspectorEl.hidden = false;
    this.inspectorEl.innerHTML = `<div class="sub">${esc(file)} was removed. Redo brings it back.</div>`;
    this.ctx.meta("pcb", "no board", "");
    await this.ctx.reloadProject().catch(() => undefined);
    this.ctx.status(`${label}${op ? ` ${op}` : ""}, ${file} removed, redo brings it back`);
  }

  /** A board the server changed outside the command queue (outline, autoplace, setup). */
  adopt(doc: PcbDocument, label: string): void {
    this.apply(doc, true);
    this.classesAsked = null; // the setup dialog may have changed the classes
    this.editor.fit();
    this.ctx.status(label);
  }

  undo(): void {
    void this.commit([{ op: "undo" }], "undo");
  }

  redo(): void {
    void this.commit([{ op: "redo" }], "redo");
  }

  /** One library mounting hole in each corner, `inset` mm from the two edges
   *  next to it, as one undo step. A refusal (no outline, too small, corner
   *  occupied) leaves the board as it is: the reason comes back for the panel
   *  and is on the status line. */
  async mountingHoles(size: string, inset: number): Promise<string | null> {
    let why: string | null = null;
    const done = await this.commit([{ op: "add-mounting-holes", size, inset }],
      `4 mounting holes ${size} placed ${inset} mm from the edges`, (reason) => (why = reason));
    return done ? null : why ?? "the board cannot be edited right now";
  }

  /** Refill zones. Barrier: no undo across it, kicad-cli rewrites the file. */
  async refill(): Promise<void> {
    try {
      const out = await refillBoard(this.file, CLIENT_ID);
      this.ctx.status(`refilled: ${out.fills_after} fill(s), ${out.drc.violations} DRC, backup ${out.backup}`);
      this.apply(await fetchBoard(this.file), true);   // NOT ctx.updatePcb(): that is the F8 dialog
    } catch (err) {
      this.ctx.status(err instanceof ApiError ? err.message : String(err));
    }
  }

  /** Thermal estimate with the dialog's values; the result takes the checks panel's place. */
  private async thermal(ambient: string, inputs: ThermalInputs): Promise<void> {
    const btn = this.el.querySelector<HTMLButtonElement>("[data-act=thermal]");
    const title = btn?.title ?? "";
    this.thermalBusy = true;
    btn?.setAttribute("aria-disabled", "true");
    btn?.classList.add("busy");
    if (btn) btn.title = "Thermal estimate is running";
    this.router.close();
    this.checkKind = "Thermal";
    try {
      await runThermal(this.file, ambient, inputs, this.checks);
    } finally {
      this.thermalBusy = false;
      btn?.removeAttribute("aria-disabled");
      btn?.classList.remove("busy");
      if (btn) btn.title = title;
    }
  }

  async check(): Promise<void> {
    this.router.close();              // the DRC list takes the panel's place
    this.checkKind = "DRC";
    this.checks.running("DRC");
    try {
      this.checks.show(await runCheck("pcb", this.file), "DRC");
    } catch (err) {
      this.checks.fail(err instanceof Error ? err.message : String(err));
    }
  }

  async checkReturnPath(): Promise<void> {
    this.router.close();
    this.checkKind = "Return path";
    this.checks.running("Return path");
    try {
      this.checks.show(returnPathResult(await runReturnPath(this.file)), "Return path");
    } catch (err) {
      this.checks.fail(err instanceof Error ? err.message : String(err));
    }
  }

  onChanged(ev: DocChanged): void {
    if (this.viewing) { this.live.changed(ev.file); return; }
    if (ev.file !== this.file || ev.removed || ev.client === CLIENT_ID) return;
    const before = this.doc;
    void fetchBoard(this.file).then((doc) => {
      if (this.viewing) return; // a diff/version preview opened while this was in flight: it keeps the canvas
      this.apply(doc, true);
      if (!before) return;
      const d = diffBoard(before, doc);
      this.editor.flash([...d.added, ...d.changed]);
      this.ctx.agentChange(ev.actor || "external", this.file, d.summary, d.focus, () => {
        if (d.focus) this.editor.focus(d.focus);
      });
    }).catch(() => undefined);
  }

  key(e: KeyboardEvent): boolean {
    if (this.editor.key(e)) return true;
    if (e.metaKey || e.ctrlKey || e.altKey) return false;
    const k = e.key;
    const shapeKeys: Record<string, ShapeKind> = { g: "line", b: "rect", o: "circle", a: "arc", p: "poly", t: "text", z: "zone", k: "keepout" };
    if (k === "x" || k === "X") this.editor.use("route");
    else if (k === "v" || k === "V") this.editor.use("via");
    else if (k === "m" || k === "M") this.editor.use("measure");
    else if (shapeKeys[k.toLowerCase()]) this.editor.startShape(shapeKeys[k.toLowerCase()]);
    else if (k === "PageUp") this.editor.setLayer(this.doc?.copper[0] || "F.Cu");
    else if (k === "PageDown") this.editor.setLayer(this.doc?.copper[this.doc.copper.length - 1] || "B.Cu");
    else if (k === "+" || k === "=") this.editor.stepLayer(1);
    else if (k === "-") this.editor.stepLayer(-1);
    else if (k === "Escape") this.editor.use("select");
    else return false;
    this.renderLayers();
    return true;
  }

  find(q: string): boolean {
    const doc = this.doc;
    if (!doc) return false;
    const needle = q.trim().toLowerCase();
    const fp = doc.footprints.find((f) => f.ref.toLowerCase() === needle);
    if (fp) {
      this.editor.focus(fp.bbox);
      this.editor.select({ kind: "footprint", uuid: fp.uuid, net: "", fp });
      return true;
    }
    const net = doc.nets.find((n) => n.toLowerCase() === needle || n.toLowerCase() === "/" + needle);
    if (net) {
      this.editor.state.net = net;
      this.editor.redraw();
      return true;
    }
    return false;
  }

  outline(): Outline | null {
    const doc = this.doc;
    if (!doc) return null;
    this.loadClasses(doc.file);
    const classes = this.classes?.file === doc.file ? this.classes.list : [];
    const errors = this.checks.netErrors();
    return {
      parts: doc.footprints.map((f) => ({ ref: f.ref, value: f.value })).sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true })),
      nets: doc.nets.filter(Boolean).map((name) => ({ name, pins: null, group: boardNetGroup(name), cls: classForNet(classes, name), drc: errors.get(name) ?? 0 })).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })),
    };
  }

  /** Ask for the board's net classes once per file; the navigator redraws when they arrive. A failure leaves the rows without class names. */
  private loadClasses(file: string): void {
    if (this.classesAsked === file) return;
    this.classesAsked = file;
    getBoardSetup(file).then(
      (r) => {
        if (this.classesAsked !== file) return;
        this.classes = { file, list: r.setup.net_patterns ?? [] };
        this.ctx.outlineChanged?.();
      },
      () => {
        if (this.classesAsked === file) this.classes = { file, list: [] };
      },
    );
  }

  fit(): void {
    this.editor.fit();
  }

  zoomBy(factor: number): void {
    this.editor.zoomBy(factor);
  }

  toScreen(p: Pt): Pt | null {
    return toStage(this.el.querySelector("canvas") as HTMLElement, this.editor.vp.toScreen(p));
  }

  reopenChecks(): void {
    this.checks.reopen();
  }

  revealAt(p: Pt): void {
    this.editor.focus([p[0] - 2, p[1] - 2, p[0] + 2, p[1] + 2], 10);
  }

  reveal(hit: SearchHit): void {
    const doc = this.doc;
    if (!doc) return;
    if (hit.kind === "net" && hit.net_name) {
      this.editor.state.net = hit.net_name;
      this.editor.redraw();
      return;
    }
    if (hit.kind === "zone") {
      const zone = doc.zones.find((z) => z.uuid === hit.uuid);
      const box = zone && zoneBox(zone);
      if (zone && box) {
        this.editor.focus(box);
        this.editor.select({ kind: "zone", uuid: zone.uuid, net: zone.net, zone });
      }
      return;
    }
    const fp = doc.footprints.find((f) => f.uuid === hit.uuid) || doc.footprints.find((f) => f.ref === hit.label);
    if (fp) {
      this.editor.focus(fp.bbox);
      this.editor.select({ kind: "footprint", uuid: fp.uuid, net: "", fp });
    }
  }

  selectionIds(): string[] {
    const s = this.editor.state.selected;
    return s ? [s.uuid] : [];
  }

  viewState(): { area: [number, number, number, number]; zoom: number; selection: string[] } | null {
    const canvas = this.el.querySelector("canvas") as HTMLCanvasElement;
    if (!canvas.clientWidth) return null;
    const fps = this.doc?.footprints ?? [];
    const refs = selectedRefs(this.editor.state.selected?.fp?.ref, this.editor.selection(), (u) => fps.find((f) => f.uuid === u)?.ref);
    return { ...viewBox(this.editor.vp, canvas.clientWidth, canvas.clientHeight), selection: refs };
  }

  mentionIds(kind: "part" | "net", name: string): string[] | null {
    const doc = this.doc;
    if (!doc) return null;
    if (kind === "part") {
      const fp = doc.footprints.find((f) => f.ref === name);
      return fp ? [fp.uuid] : null;
    }
    if (!doc.nets.includes(name)) return null;
    return [...doc.tracks, ...doc.vias, ...doc.zones].filter((i) => i.net === name).map((i) => i.uuid);
  }

  themeChanged(): void {
    this.renderLayers();
    this.editor.redraw();
  }
}
