// Assembly workspace (#426): several boards of the project in one 3D view, placed
// and joined by cables, with checks across the boards. The assembly lives in
// <name>.assembly.json (scripts/netloom/assembly.py); every board stays its own
// KiCad project and opens in the schematic and PCB editors as before.

import { keepInput } from "../ui/keepInput";
import {
  addAssemblyBoard, assemblyExportStatus, boardGlbUrl, fetchAssembly, listAssemblies, newAssembly,
  saveAssembly, startAssemblyExport, suggestCable, startEnclosureExport, enclosureExportStatus, enclosureExportDownloadUrl,
  type DocChanged,
} from "../api/client";
import type { EnclosureFormat, AsmBoard, AsmCable, AsmExit, AsmFinding, AsmPlace, AsmResolved, Assembly, ExportJob, Pt } from "../api/types";
import type { Assembly3D, GizmoMode, SceneCable } from "../board3d/assembly3d";
import type { AppContext, Workspace } from "./context";
import { Export3DTracker, renderJobs } from "./export3d";
import { EnclosureRunner, enclosureHtml, fieldMessage } from "./enclosurePanel";
import { enclosureFields, setEnclosureField, type EnclosureKey } from "./enclosureModel";
import {
  cablePath, cableEnd, cloneAssembly, findingsFor, formatMa, nextCableId, parseMa, schematicOf,
  straightWires, swapWires, tally, WIRE_COLORS, type Vec3, cableType, typeName, wireLook, toAssemblyDir,
} from "./assemblyModel";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

const EYE = '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"></path><circle cx="12" cy="12" r="3"></circle></svg>';
const ICON: Record<string, string> = {
  error: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 7v6M12 16.5v.5"></path></svg>',
  warning: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l10 18H2z"></path><path d="M12 10v5M12 18v.5"></path></svg>',
  info: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 11v6M12 7.5v.5"></path></svg>',
  ok: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5 9-10"></path></svg>',
};

const TEMPLATE = `
<div class="toolbar">
  <select class="asm-file mono" aria-label="Assembly file" title="Assembly file (<name>.assembly.json)"></select>
  <button type="button" data-act="new" title="A new assembly of this project's boards">New assembly</button>
  <span class="sep"></span>
  <button type="button" data-act="iso" title="Iso view (I)">Iso</button>
  <button type="button" data-act="top" title="Top view (T)">Top</button>
  <button type="button" data-act="fit" title="Fit (F)">Fit</button>
  <button type="button" data-act="move" aria-pressed="false" title="Move the selected board with arrows along x, y and z, or the squares to slide it in a plane (G); snaps to 0.5 mm">Move</button>
  <button type="button" data-act="rotate" aria-pressed="false" title="Rotate the selected board with rings about its x, y and z, or freely with the sphere (R); snaps to 5°">Rotate</button>
  <span class="sep"></span>
  <button type="button" data-act="export-step" title="All boards in place as one STEP file (kicad-cli per board, joined by FreeCAD)">Export STEP</button>
  <button type="button" data-act="export-glb" title="All boards in place as one binary glTF">Export GLB</button>
</div>
<div class="asm-body">
  <aside class="asm-list" aria-label="Assembly contents"></aside>
  <div class="asm-stage">
    <div class="view3d asm-view"></div>
    <div class="asm-empty" hidden></div>
    <aside class="export3d" aria-live="polite" hidden></aside>
    <div class="asm-hint sub">Click a board to select it, then drag it to move it, or press G to move or R to rotate it with handles. Drag empty space to orbit.</div>
  </div>
  <aside class="asm-insp" aria-label="Inspector"></aside>
</div>
<dialog class="asm-dialog"></dialog>`;

type Sel = { kind: "board" | "cable"; id: string } | null;

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function problems(t: { errors: number; warnings: number }): string {
  return `${plural(t.errors, "error")}, ${plural(t.warnings, "warning")}`;
}

export class AssemblyWorkspace implements Workspace {
  readonly id = "asm" as const;
  readonly fileKind = null;
  file = "";
  private res: AsmResolved | null = null;
  private files: string[] = [];
  private pcbs: string[] = [];
  private sel: Sel = null;
  private hidden = new Set<string>();
  private otherType = new Set<string>();   // cables whose type is being typed as free text
  private view: Assembly3D | null = null;
  private exports: Export3DTracker;
  private queue: Promise<unknown> = Promise.resolve();
  private stale = true;
  private encErrors: Partial<Record<EnclosureKey, string>> = {};
  private enclosure: EnclosureRunner;
  private $ = <T extends HTMLElement = HTMLElement>(s: string) => this.el.querySelector(s) as T;

  constructor(private el: HTMLElement, private ctx: AppContext) {
    el.innerHTML = TEMPLATE;
    el.addEventListener("click", (e) => this.click(e));
    el.addEventListener("change", (e) => this.change(e));
    this.$<HTMLSelectElement>(".asm-file").addEventListener("change", (e) => void this.open((e.target as HTMLSelectElement).value));
    const panel = this.$(".export3d");
    this.exports = new Export3DTracker({
      start: (file) => startAssemblyExport(file),
      status: assemblyExportStatus,
      log: (t, bad) => ctx.toast(t, bad),
      wait: (ms) => new Promise((r) => setTimeout(r, ms)),
      changed: () => {
        panel.hidden = !this.exports.jobs.length;
        panel.innerHTML = renderJobs(this.exports.jobs);
      },
    });
    this.enclosure = new EnclosureRunner({
      start: startEnclosureExport,
      status: enclosureExportStatus,
      wait: (ms) => new Promise((r) => setTimeout(r, ms)),
      url: enclosureExportDownloadUrl,
      show: async (url) => {
        if (url === null && !this.view) return;
        await (await this.ensureView()).setEnclosure(url);
      },
      download: (url, name) => {
        const a = document.createElement("a");
        a.href = url;
        a.download = name;
        a.click();
      },
      changed: () => this.renderEnclosure(),
    });
  }

  // ---- workspace -------------------------------------------------------------- //

  private async ensureView(): Promise<Assembly3D> {
    if (!this.view) {
      const { Assembly3D } = await import("../board3d/assembly3d");
      this.view = new Assembly3D(this.$(".asm-view"), {
        status: (t) => this.ctx.status(t),
        pick: (kind, id) => this.select(kind ? { kind, id } : null),
        moving: (id, place) => this.showPlace(id, place),
        moved: (id, place) => void this.edit((a) => {
          const b = a.boards.find((x) => x.id === id);
          if (b) b.place = place;
        }),
      });
    }
    return this.view;
  }

  show(): void {
    this.el.hidden = false;
    void this.ensureView().then((v) => {
      if (this.el.hidden) return;
      v.show();
      if (this.stale) void this.load(true);
    });
  }

  hide(): void {
    this.el.hidden = true;
    this.view?.hide();
  }

  async setFile(file: string): Promise<void> {
    await this.open(file);
  }

  private loadError = "";

  async load(_keepView: boolean): Promise<void> {
    this.stale = false;
    this.loadError = "";
    this.encErrors = {};   // a reloaded assembly shows its stored values
    try {
      const list = await listAssemblies();
      this.files = list.files;
      this.pcbs = list.boards;
      if (!this.files.includes(this.file)) this.file = this.files[0] ?? "";
      this.res = this.file ? await fetchAssembly(this.file) : null;
    } catch (err) {
      // a file that does not load is not "no assembly yet": say so, and keep the file picker
      this.loadError = err instanceof Error ? err.message : String(err);
      this.res = null;
      this.ctx.toast(`Assembly: ${this.loadError}`, true);
    }
    this.render();
  }

  private async open(file: string): Promise<void> {
    this.file = file;
    this.sel = null;
    this.newAssemblyShown();
    await this.load(false);
  }

  /** Another assembly: its enclosure, job line and refused values do not carry over. */
  private newAssemblyShown(): void {
    this.encErrors = {};
    this.enclosure.reset();
  }

  onChanged(ev: DocChanged): void {
    if (ev.kind !== "pcb" || !this.res?.assembly.boards.some((b) => b.pcb === ev.file)) return;
    if (this.el.hidden) this.stale = true;
    else void this.load(true);
  }

  /** The file tree changed: an assembly file may have been written (by the agent, another tab). */
  filesChanged(files: string[]): void {
    if (!files.some((f) => f.endsWith(".assembly.json") || f.endsWith(".kicad_pcb"))) return;
    if (this.el.hidden) this.stale = true;
    else void this.load(true);
  }

  key(e: KeyboardEvent): boolean {
    if (e.metaKey || e.ctrlKey || e.altKey) return false;   // leave Cmd/Ctrl+R, +G, +F to the browser
    const k = e.key.toLowerCase();
    if (k === "t") this.view?.view("top");
    else if (k === "i") this.view?.view("iso");
    else if (k === "f") this.view?.fit();
    else if (k === "g") this.toggleGizmo("move");
    else if (k === "r") this.toggleGizmo("rotate");
    else if (k === "escape" && this.gizmo) this.toggleGizmo(this.gizmo);
    else if ((k === "delete" || k === "backspace") && this.sel?.kind === "cable") void this.deleteCable(this.sel.id);
    else return false;
    return true;
  }

  find(): boolean {
    return false;
  }

  fit(): void {
    this.view?.fit();
  }

  toScreen(_p: Pt): Pt | null {
    return null;
  }

  themeChanged(): void {
    this.view?.applyTheme();
  }

  // ---- edits ------------------------------------------------------------------ //

  /** Change a copy of the assembly and save it; edits run one after another. */
  private edit(change: (a: Assembly) => void): Promise<void> {
    const run = async () => {
      if (!this.res) return;
      const a = cloneAssembly(this.res.assembly);
      change(a);
      try {
        this.res = await saveAssembly(this.file, a);
      } catch (err) {
        this.ctx.toast(`Assembly not saved: ${err instanceof Error ? err.message : err}`, true);
      }
      this.render();
    };
    const next = this.queue.then(run, run);
    this.queue = next;
    return next;
  }

  private select(sel: Sel): void {
    this.sel = sel;
    this.view?.select(sel);
    this.renderList();
    this.renderInspector(); // another item: nothing typed carries over
    this.renderCables();
  }

  private board(id: string): AsmBoard | undefined {
    return this.res?.assembly.boards.find((b) => b.id === id);
  }

  private cable(id: string): AsmCable | undefined {
    return this.res?.assembly.cables.find((c) => c.id === id);
  }

  private async addCable(): Promise<void> {
    const res = this.res;
    if (!res || res.assembly.boards.length < 2) return;
    const [b1, b2] = res.assembly.boards;
    const c1 = res.boards[b1.id]?.connectors[0];
    const c2 = res.boards[b2.id]?.connectors[0];
    if (!c1 || !c2) return this.ctx.toast("Add cable: both boards need a connector (J1, P1 …)", true);
    const id = nextCableId(res.assembly);
    const from = { board: b1.id, ref: c1.ref };
    const to = { board: b2.id, ref: c2.ref };
    let wires = straightWires(c1.pads, c2.pads);
    let type = "";
    try {
      const s = await suggestCable(this.file, from, to);
      if (s.wires.length) wires = s.wires;
      type = s.type ?? "";
    } catch { /* the straight map stays */ }
    this.sel = { kind: "cable", id };
    await this.edit((a) => a.cables.push({ id, from, to, length_mm: 150, type, wires }));
  }

  private async deleteCable(id: string): Promise<void> {
    this.sel = null;
    await this.edit((a) => {
      a.cables = a.cables.filter((c) => c.id !== id);
    });
  }

  private async matchByNets(id: string): Promise<void> {
    const c = this.cable(id);
    if (!c) return;
    try {
      const s = await suggestCable(this.file, c.from, c.to);
      if (!s.wires.length) return this.ctx.toast(`${id}: no pins with matching net names`, true);
      await this.edit((a) => {
        a.cables.find((x) => x.id === id)!.wires = s.wires;
      });
      if (s.unmatched_from.length || s.unmatched_to.length) {
        this.ctx.status(`${id}: left without a wire: ${[...s.unmatched_from.map((n) => `from ${n}`), ...s.unmatched_to.map((n) => `to ${n}`)].join(", ")}`);
      }
    } catch (err) {
      this.ctx.toast(`${id}: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private applyFix(f: AsmFinding): void {
    const fix = f.fix;
    if (!fix) return;
    void this.edit((a) => {
      const i = a.cables.findIndex((c) => c.id === fix.cable);
      if (i < 0) return;
      if (fix.action === "swap") a.cables[i] = swapWires(a.cables[i], fix.wires[0], fix.wires[1]);
      else if (fix.action === "set-type") a.cables[i].type = fix.type;
      else if (fix.action === "set-plug") a.cables[i][fix.end].plug = fix.plug;
    });
  }

  private async exportGlb(): Promise<void> {
    if (!this.view || !this.res) return;
    try {
      const data = await this.view.exportGlb();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([data], { type: "model/gltf-binary" }));
      a.download = this.file.replace(/\.assembly\.json$/, ".glb");
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
    } catch (err) {
      this.ctx.toast(`GLB export failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  // ---- events ----------------------------------------------------------------- //

  private click(e: Event): void {
    const t = (e.target as HTMLElement).closest<HTMLElement>("[data-act]");
    if (!t || !this.el.contains(t)) return;
    const id = t.dataset.id ?? "";
    switch (t.dataset.act) {
      case "new": return this.newDialog();
      case "create": return void this.create();
      case "retry": return void this.load(false);
      case "iso": return this.view?.view("iso");
      case "top": return this.view?.view("top");
      case "fit": return this.view?.fit();
      case "move": return this.toggleGizmo("move");
      case "rotate": return this.toggleGizmo("rotate");
      case "export-step": return void (this.file && this.exports.start(this.file, "step"));
      case "export-glb": return void this.exportGlb();
      case "enc-build": return void this.buildEnclosure("glb");
      case "enc-step": return void this.buildEnclosure("step");
      case "enc-stl": return void this.buildEnclosure("stl");
      case "sel-board": return this.select({ kind: "board", id });
      case "sel-cable": return this.select({ kind: "cable", id });
      case "eye":
        if (this.hidden.has(id)) this.hidden.delete(id);
        else this.hidden.add(id);
        return this.render();
      case "add-board": return this.addDialog();
      case "add-cable": return void this.addCable();
      case "delete-cable": return void this.deleteCable(id);
      case "match": return void this.matchByNets(id);
      case "straight": {
        const c = this.cable(id);
        const pads = (end: AsmCable["from"]) => this.res?.boards[end.board]?.connectors.find((x) => x.ref === end.ref)?.pads ?? [];
        if (c) void this.edit((a) => { a.cables.find((x) => x.id === id)!.wires = straightWires(pads(c.from), pads(c.to)); });
        return;
      }
      case "add-wire":
        return void this.edit((a) => {
          const c = a.cables.find((x) => x.id === id)!;
          const n = Math.max(0, ...c.wires.map((w) => w.n)) + 1;
          c.wires.push({ n, from: "1", to: "1" });
        });
      case "del-wire":
        return void this.edit((a) => {
          const c = a.cables.find((x) => x.id === id)!;
          c.wires = c.wires.filter((w) => w.n !== Number(t.dataset.n));
        });
      case "finding": {
        const f = this.res?.checks[Number(t.dataset.i)];
        if (f?.cable) this.select({ kind: "cable", id: f.cable });
        else if (f?.boards?.length) this.select({ kind: "board", id: f.boards[0] });
        return;
      }
      case "fix": {
        const f = this.res?.checks[Number(t.dataset.i)];
        if (f) this.applyFix(f);
        return;
      }
      case "turn":
        return void this.edit((a) => {
          const b = a.boards.find((x) => x.id === id)!;
          b.place.rot = ((b.place.rot + 90 + 180) % 360) - 180;
        });
      case "remove-board":
        this.sel = null;
        return void this.edit((a) => {
          a.boards = a.boards.filter((b) => b.id !== id);
          a.cables = a.cables.filter((c) => c.from.board !== id && c.to.board !== id);
        });
      case "open": {
        const file = t.dataset.file;
        if (file && this.ctx.openFile) this.ctx.openFile(file);
        return;
      }
    }
  }

  private change(e: Event): void {
    const t = e.target as HTMLInputElement | HTMLSelectElement;
    if (t.dataset.enc) return this.changeEnclosure(t.dataset.enc as EnclosureKey, t.value);
    const field = t.dataset.field;
    if (!field || !this.sel) return;
    const id = this.sel.id;
    const v = t.value;
    if (field.startsWith("b.")) {
      const key = field.slice(2);
      void this.edit((a) => {
        const b = a.boards.find((x) => x.id === id);
        if (!b) return;
        if (key === "name") b.name = v.trim() || b.name;
        else if (key === "x" || key === "y" || key === "z" || key === "rot" || key === "rx" || key === "ry") {
          const n = Number(v);
          if (Number.isFinite(n)) b.place[key] = key === "x" || key === "y" || key === "z" ? n : Math.max(-360, Math.min(360, n));
        } else if (key === "supplies" || key === "draws") {
          const power = b.power ?? { supplies_ma: {}, draws_ma: {} };
          power[key === "supplies" ? "supplies_ma" : "draws_ma"] = parseMa(v);
          b.power = power;
        } else if (key === "stack" && v) {
          const base = a.boards.find((x) => x.id === v);
          const info = this.res?.boards[v];
          if (base && info) {
            // along the base's own up, so a stacked board follows a tilted base
            const [dx, dy, dz] = toAssemblyDir(base.place, [0, 0, info.thickness + 11]);
            const r = (n: number) => Math.round(n * 1000) / 1000 + 0;
            b.place = { x: r(base.place.x + dx), y: r(base.place.y + dy), z: r(base.place.z + dz), rot: base.place.rot, rx: base.place.rx ?? 0, ry: base.place.ry ?? 0 };
          }
        }
      });
      return;
    }
    if (field.startsWith("c.")) {
      void this.edit((a) => {
        const c = a.cables.find((x) => x.id === id);
        if (!c) return;
        const [, side, key] = field.split(".");
        if (side === "length") c.length_mm = v === "" ? null : Math.max(0, Number(v) || 0);
        else if (side === "type") c.type = v.trim();
        else if (side === "typesel") {
          if (v === "other") {          // free text: the field opens, nothing to save yet
            this.otherType.add(id);
            c.type = cableType(this.res?.cable_types ?? [], c.type) ? "" : c.type;
          } else {
            this.otherType.delete(id);
            c.type = v;
          }
        }
        else if ((side === "from" || side === "to") && key === "board") {
          c[side] = { board: v, ref: this.res?.boards[v]?.connectors[0]?.ref ?? c[side].ref };
        } else if ((side === "from" || side === "to") && key === "ref") c[side].ref = v;
        else if ((side === "from" || side === "to") && key === "exit") {
          if (v === "auto") delete c[side].exit;
          else c[side].exit = v as AsmExit;
        } else if ((side === "from" || side === "to") && key === "plug") {
          if (v === "female" || v === "male") c[side].plug = v;
          else delete c[side].plug;
        }
        else if (side === "wire") {
          const w = c.wires.find((x) => x.n === Number(t.dataset.n));
          if (w && (key === "from" || key === "to")) w[key] = v;
        }
      });
    }
  }

  /** A confirmed enclosure value: saved with the assembly when valid, otherwise named and left out. */
  private changeEnclosure(key: EnclosureKey, value: string): void {
    if (!this.res) return;
    const checked = setEnclosureField(this.res.assembly, key, value);
    if (!checked.ok) {
      this.encErrors[key] = fieldMessage(key, value);
      return this.renderEnclosure();
    }
    delete this.encErrors[key];
    void this.edit((a) => {
      const r = setEnclosureField(a, key, value);
      if (r.ok) a.enclosure = r.assembly.enclosure;
    });
  }

  private async buildEnclosure(format: EnclosureFormat): Promise<void> {
    if (!this.file || this.enclosure.running) return;
    await this.queue;   // a value just confirmed is saved before the server reads the file
    await this.enclosure.run(this.file, format);
  }

  /** Live numbers in the inspector while a board is dragged. */
  private showPlace(id: string, place: AsmPlace): void {
    if (this.sel?.kind !== "board" || this.sel.id !== id) return;
    const set = (k: "x" | "y" | "z" | "rot" | "rx" | "ry", v: number | undefined) => {
      const input = this.el.querySelector<HTMLInputElement>(`[data-field="b.${k}"]`);
      if (input) input.value = String(Math.round((v ?? 0) * 10) / 10);
    };
    for (const k of ["x", "y", "z", "rot", "rx", "ry"] as const) set(k, place[k]);
  }

  private gizmo: GizmoMode = null;

  /** Move (G) and Rotate (R) put a gizmo on the selected board; pressing the same again,
   *  or Escape, takes it away. */
  private toggleGizmo(mode: "move" | "rotate"): void {
    this.gizmo = this.gizmo === mode ? null : mode;
    for (const m of ["move", "rotate"]) this.el.querySelector(`[data-act="${m}"]`)?.setAttribute("aria-pressed", String(this.gizmo === m));
    this.view?.setGizmo(this.gizmo);
    const board = this.sel?.kind === "board";
    this.ctx.status(this.gizmo === "move"
      ? (board ? "Move: drag an arrow along x, y or z, or a square to slide in that plane" : "Move: select a board to move it")
      : this.gizmo === "rotate"
        ? (board ? "Rotate: drag a ring to turn about that axis, or the sphere to turn freely" : "Rotate: select a board to turn it")
        : "Drag a selected board to slide it across its plane");
  }

  // ---- dialogs ---------------------------------------------------------------- //

  private newDialog(): void {
    const d = this.$<HTMLDialogElement>(".asm-dialog");
    const name = (this.files.length ? "assembly-" + (this.files.length + 1) : "assembly");
    d.innerHTML = `<form method="dialog" class="asm-form">
      <h2>New assembly</h2>
      <p class="sub">An assembly places several boards of this project in 3D and joins them with cables. Each board stays its own KiCad project with its own schematic and PCB.</p>
      <label>Name <input name="name" class="mono" value="${esc(name)}" required pattern="[A-Za-z0-9][A-Za-z0-9._\\-]{0,63}"></label>
      <fieldset><legend>Boards</legend>${this.pcbs.map((p) => `<label class="chk"><input type="checkbox" name="pcb" value="${esc(p)}" checked> <span class="mono">${esc(p)}</span></label>`).join("") || '<p class="sub">This project has no board yet: add one after creating the assembly.</p>'}</fieldset>
      <div class="asm-actions"><button class="btn" value="cancel" formnovalidate>Cancel</button><button class="btn primary" value="ok">Create</button></div>
    </form>`;
    d.onclose = () => {
      if (d.returnValue !== "ok") return;
      const form = d.querySelector("form") as HTMLFormElement;
      const data = new FormData(form);
      void this.create(String(data.get("name") || ""), data.getAll("pcb").map(String));
    };
    d.returnValue = ""; // Esc keeps the value of the last close: an earlier OK must not count
    d.showModal();
  }

  private async create(name?: string, boards?: string[]): Promise<void> {
    const input = this.el.querySelector<HTMLInputElement>(".asm-empty input[name=name]");
    try {
      this.res = await newAssembly(name ?? input?.value ?? "assembly", boards);
      this.file = this.res.file;
      this.sel = null;
      this.newAssemblyShown();
      await this.load(false);
    } catch (err) {
      this.ctx.toast(`New assembly: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private addDialog(): void {
    const res = this.res;
    if (!res) return;
    const d = this.$<HTMLDialogElement>(".asm-dialog");
    const used = new Set(res.assembly.boards.map((b) => b.pcb));
    const free = this.pcbs.filter((p) => !used.has(p));
    const boards = res.assembly.boards;
    d.innerHTML = `<form method="dialog" class="asm-form">
      <h2>Add a board to ${esc(res.assembly.name)}</h2>
      <p class="sub">Each board stays its own KiCad project with its own schematic and PCB. The assembly only places it and wires it to the others.</p>
      <fieldset class="asm-src"><legend>Where the board comes from</legend>
        <label class="chk"><input type="radio" name="src" value="project" ${free.length ? "checked" : "disabled"}> A board of this project
          <select name="pcb" class="mono" ${free.length ? "" : "disabled"}>${free.map((p) => `<option>${esc(p)}</option>`).join("")}</select></label>
        <label class="chk"><input type="radio" name="src" value="new" ${free.length ? "" : "checked"}> A new board, in its own folder
          <input name="new" class="mono" placeholder="button-board" pattern="[A-Za-z0-9._\\-]{1,64}"></label>
        <label class="chk muted"><input type="radio" name="src" value="boardrepo" disabled> From BoardRepo <span class="sub">(not available yet)</span></label>
      </fieldset>
      <fieldset><legend>Place it</legend>
        <label class="chk"><input type="radio" name="place" value="beside" checked> Beside the other boards</label>
        <label class="chk"><input type="radio" name="place" value="stacked" ${boards.length ? "" : "disabled"}> Stacked on standoffs above
          <select name="on">${boards.map((b) => `<option value="${esc(b.id)}">${esc(b.name)}</option>`).join("")}</select></label>
        <label class="chk"><input type="radio" name="place" value="later"> Out of the way, to place it later in 3D</label>
      </fieldset>
      <div class="asm-actions"><button class="btn" value="cancel" formnovalidate>Cancel</button><button class="btn primary" value="ok">Add board</button></div>
    </form>`;
    d.onclose = () => {
      if (d.returnValue !== "ok") return;
      const data = new FormData(d.querySelector("form") as HTMLFormElement);
      const src = String(data.get("src") || "project");
      const body = {
        file: this.file,
        place: String(data.get("place") || "beside") as "beside" | "stacked" | "later",
        on: String(data.get("on") || ""),
        ...(src === "new" ? { new: String(data.get("new") || "").trim() } : { pcb: String(data.get("pcb") || "") }),
      };
      void (async () => {
        try {
          this.res = await addAssemblyBoard(body);
          const added = this.res.assembly.boards[this.res.assembly.boards.length - 1];
          this.sel = added ? { kind: "board", id: added.id } : null;
          await this.load(true);
          await this.ctx.reloadProject();
        } catch (err) {
          this.ctx.toast(`Add board: ${err instanceof Error ? err.message : err}`, true);
        }
      })();
    };
    d.returnValue = ""; // Esc keeps the value of the last close: an earlier OK must not count
    d.showModal();
  }

  // ---- rendering --------------------------------------------------------------- //

  private render(): void {
    const sel = this.$<HTMLSelectElement>(".asm-file");
    sel.replaceChildren(...this.files.map((f) => new Option(f, f)));
    sel.value = this.file;
    sel.hidden = !this.files.length;
    const res = this.res;
    if (this.sel && !(this.sel.kind === "board" ? this.board(this.sel.id) : this.cable(this.sel.id))) this.sel = null;
    const empty = this.$(".asm-empty");
    empty.hidden = !!res;
    this.el.querySelectorAll<HTMLButtonElement>("[data-act=export-step], [data-act=export-glb], [data-act=iso], [data-act=top], [data-act=fit]")
      .forEach((b) => (b.disabled = !res));
    if (!res) {
      empty.innerHTML = this.loadError ? `<div class="asm-empty-card">
        <h2>${this.file ? "This assembly can't be opened" : "The assemblies can't be listed"}</h2>
        ${this.file ? `<p class="mono">${esc(this.file)}</p>` : ""}
        <p class="sub">${esc(this.loadError)}</p>
        <button type="button" class="btn" data-act="retry">Try again</button>
      </div>` : `<div class="asm-empty-card">
        <h2>No assembly yet</h2>
        <p>An assembly shows several boards of this project together in 3D: a main board and a sensor board joined by a cable, or a board stacked on another. Each board stays its own KiCad project.</p>
        <p class="sub">${this.pcbs.length} board${this.pcbs.length === 1 ? "" : "s"} in this project${this.pcbs.length ? ": " + this.pcbs.map(esc).join(", ") : ""}.</p>
        <label>Name <input name="name" class="mono" value="assembly"></label>
        <button type="button" class="btn primary" data-act="create">Create assembly</button>
      </div>`;
      this.$(".asm-list").innerHTML = "";
      this.$(".asm-insp").innerHTML = "";
      void this.view?.setBoards([]);
      this.view?.setCables([]);
      this.ctx.meta("asm", "no assembly", "");
      return;
    }
    const n = res.assembly.boards.length;
    const t = tally(res.checks);
    this.ctx.meta("asm", `${n} board${n === 1 ? "" : "s"}, ${res.assembly.cables.length} cable${res.assembly.cables.length === 1 ? "" : "s"}, ${problems(t)}`, "");
    this.view?.setBoards(res.assembly.boards.filter((b) => res.boards[b.id]).map((b) => ({
      id: b.id,
      url: res.boards[b.id]!.outline_missing ? null : boardGlbUrl(b.pcb, res.boards[b.id]!.rev),
      mask: null,
      info: res.boards[b.id]!,
      place: b.place,
      visible: !this.hidden.has(b.id),
    })));
    this.view?.select(this.sel);
    this.renderCables();
    this.renderList();
    keepInput(this.$(".asm-insp"), () => this.renderInspector());
  }

  private renderCables(): void {
    const res = this.res;
    if (!res || !this.view) return;
    const cables: SceneCable[] = [];
    for (const c of res.assembly.cables) {
      if (this.hidden.has(c.from.board) || this.hidden.has(c.to.board)) continue;
      const a = cableEnd(res, c.from);
      const b = cableEnd(res, c.to);
      if (!a || !b) continue;
      const path = cablePath(a.start, a.dir, b.start, b.dir, c.length_mm);
      // wires spread along each plug's pin row and keep their order over the span
      const flip = a.across[0] * b.across[0] + a.across[1] * b.across[1] + a.across[2] * b.across[2] < 0 ? -1 : 1;
      const count = Math.max(c.wires.length, 1);
      const look = wireLook(cableType(res.cable_types, c.type));
      const last = path.length - 1;
      cables.push({
        id: c.id,
        radius: look.radius,
        wires: Array.from({ length: count }, (_, i) => {
          const off = (i - (count - 1) / 2) * look.spacing;
          return {
            color: c.wires.length ? WIRE_COLORS[i % WIRE_COLORS.length] : "#6b7280",
            points: path.map((p, k) => {
              const t = k / last;
              return [0, 1, 2].map((d) => p[d] + off * ((1 - t) * a.across[d] + t * flip * b.across[d])) as Vec3;
            }),
          };
        }),
        plugs: [a, b].map((e) => ({ center: e.plug.center, along: e.dir, across: e.across, size: e.plug.size, gender: e.plug.gender })),
      });
    }
    this.view.setCables(cables);
  }

  private renderList(): void {
    const res = this.res;
    if (!res) return;
    const a = res.assembly;
    const boards = a.boards.map((b) => {
      const sel = this.sel?.kind === "board" && this.sel.id === b.id;
      const info = res.boards[b.id];
      const hiddenNow = this.hidden.has(b.id);
      return `<div class="asm-row${sel ? " sel" : ""}">
        <button type="button" class="asm-item" data-act="sel-board" data-id="${esc(b.id)}" aria-pressed="${sel}">
          <span class="asm-swatch" aria-hidden="true"></span>
          <span class="asm-text"><b>${esc(b.name)}</b><span class="sub mono">${esc(b.pcb)}</span>
          ${info ? `<span class="sub">${info.size[0].toFixed(0)} x ${info.size[1].toFixed(0)} mm, ${info.connectors.length} connector${info.connectors.length === 1 ? "" : "s"}</span>` : `<span class="bad">${esc(res.problems[b.id] || "cannot read the board")}</span>`}
          ${b.source ? `<span class="sub">${esc(b.source)}</span>` : ""}</span>
        </button>
        <button type="button" class="ibtn sm${hiddenNow ? " off" : ""}" data-act="eye" data-id="${esc(b.id)}" aria-pressed="${!hiddenNow}" aria-label="${hiddenNow ? "Show" : "Hide"} ${esc(b.name)}" title="${hiddenNow ? "Show" : "Hide"} in 3D">${EYE}</button>
      </div>`;
    }).join("");
    const name = (id: string) => a.boards.find((b) => b.id === id)?.name ?? id;
    const cables = a.cables.map((c) => {
      const sel = this.sel?.kind === "cable" && this.sel.id === c.id;
      const bad = findingsFor(res.checks, c.id).some((f) => f.severity === "error" || f.severity === "warning");
      return `<div class="asm-row${sel ? " sel" : ""}"><button type="button" class="asm-item" data-act="sel-cable" data-id="${esc(c.id)}" aria-pressed="${sel}">
        <span class="asm-cid mono">${esc(c.id)}</span>
        <span class="asm-text"><span>${esc(name(c.from.board))} ${esc(c.from.ref)} to ${esc(name(c.to.board))} ${esc(c.to.ref)}</span>
        <span class="sub">${c.wires.length} wire${c.wires.length === 1 ? "" : "s"}${c.type ? ", " + esc(typeName(res.cable_types, c.type)) : ""}${c.length_mm ? `, ${c.length_mm} mm` : ""}${bad ? ', <span class="warn">needs a look</span>' : ""}</span></span>
      </button></div>`;
    }).join("");
    const checks = res.checks.map((f, i) => `<div class="asm-check ${f.severity}">
        <button type="button" class="asm-item" data-act="finding" data-i="${i}">${ICON[f.severity]}<span>${esc(f.message)}</span></button>
        ${f.fix ? `<button type="button" class="btn sm" data-act="fix" data-i="${i}">${esc(f.fix.label)}</button>` : ""}
      </div>`).join("");
    const t = tally(res.checks);
    // typed text and focus survive the repaint; a refused value keeps what was typed
    keepInput(this.$(".asm-list"), () => this.paintList(a, boards, cables, checks, t), (el) => !!this.encErrors[(el as HTMLElement).dataset.enc as EnclosureKey]);
  }

  private paintList(a: Assembly, boards: string, cables: string, checks: string, t: { errors: number; warnings: number }): void {
    this.$(".asm-list").innerHTML = `
      <div class="asm-file-name sub mono">${esc(this.file)}</div>
      <section><div class="asm-h"><h3>Boards</h3><button type="button" class="btn sm ghost" data-act="add-board">+ Add board</button></div>${boards || '<p class="sub">No boards yet.</p>'}</section>
      <section><div class="asm-h"><h3>Cables</h3><button type="button" class="btn sm ghost" data-act="add-cable" ${a.boards.length < 2 ? "disabled title=\"Needs two boards\"" : ""}>+ Add cable</button></div>${cables || '<p class="sub">No cables yet.</p>'}</section>
      <section><div class="asm-h"><h3>Checks across boards</h3><span class="sub">${t.errors || t.warnings ? problems(t) : "no problems"}</span></div>${checks || `<p class="sub">${a.cables.length ? "Every wire joins matching nets and no boards overlap." : "Nothing to check yet: add a cable."}</p>`}</section>
      <section class="asm-enc">${this.enclosureView()}</section>`;
  }

  private enclosureView(): string {
    const a = this.res!.assembly;
    return enclosureHtml({
      fields: enclosureFields(a), saved: !!a.enclosure, errors: this.encErrors,
      line: this.enclosure.line, running: this.enclosure.running, inScene: this.enclosure.inScene,
    });
  }

  /** Repaint the Enclosure section only (job progress, refused values), keeping what is typed. */
  private renderEnclosure(): void {
    const box = this.el.querySelector<HTMLElement>(".asm-enc");
    if (!box || !this.res) return;
    keepInput(this.$(".asm-list"), () => { box.innerHTML = this.enclosureView(); }, (el) => !!this.encErrors[(el as HTMLElement).dataset.enc as EnclosureKey]);
  }

  private renderInspector(): void {
    const box = this.$(".asm-insp");
    const res = this.res;
    if (!res || !this.sel) {
      box.innerHTML = res ? `<p class="sub asm-pad">Select a board or a cable, in the list or in 3D.</p>` : "";
      return;
    }
    if (this.sel.kind === "board") {
      const b = this.board(this.sel.id);
      if (!b) return void (box.innerHTML = "");
      const info = res.boards[b.id];
      const sch = schematicOf(b.pcb, this.ctx.files("sch").map((f) => f.path));
      const others = res.assembly.boards.filter((x) => x.id !== b.id);
      const num = (k: "x" | "y" | "z" | "rot" | "rx" | "ry", label: string) =>
        `<label>${label}<input type="number" step="${k === "x" || k === "y" || k === "z" ? 0.5 : 15}" data-field="b.${k}" value="${b.place[k] ?? 0}" class="mono"></label>`;
      box.innerHTML = `<div class="asm-pad">
        <div class="sub asm-kicker">Board</div>
        <label class="asm-name">Name<input data-field="b.name" value="${esc(b.name)}"></label>
        <div class="asm-files">
          ${sch ? `<button type="button" class="asm-file-link" data-act="open" data-file="${esc(sch)}"><span class="mono">${esc(sch)}</span><span>Open</span></button>` : `<p class="sub">No schematic next to the board.</p>`}
          <button type="button" class="asm-file-link" data-act="open" data-file="${esc(b.pcb)}"><span class="mono">${esc(b.pcb)}</span><span>Open</span></button>
        </div>
        <h3>Placement</h3>
        <div class="asm-grid asm-grid3">${num("x", "X (mm)")}${num("y", "Y (mm)")}${num("z", "Z (mm)")}${num("rot", "Turn Z (°)")}${num("ry", "Tilt Y (°)")}${num("rx", "Tilt X (°)")}</div>
        <div class="asm-btns">
          <button type="button" class="btn sm" data-act="turn" data-id="${esc(b.id)}">Turn 90°</button>
          ${others.length ? `<label class="asm-inline">Stack on <select data-field="b.stack"><option value="">…</option>${others.map((o) => `<option value="${esc(o.id)}">${esc(o.name)}</option>`).join("")}</select></label>` : ""}
        </div>
        <p class="sub">X and Y place the centre of the board's outline; Z is the height of its bottom face. The board turns about Z first (counter-clockwise seen from above), then tilts about Y and X; it pivots on the centre of its bottom face. Drag the selected board in 3D to move it.</p>
        <h3>Power</h3>
        <label>Supplies (net=mA)<input data-field="b.supplies" class="mono" placeholder="+3V3=500" value="${esc(formatMa(b.power?.supplies_ma))}"></label>
        <label>Draws (net=mA)<input data-field="b.draws" class="mono" placeholder="VCC=12" value="${esc(formatMa(b.power?.draws_ma))}"></label>
        ${info ? `<h3>Connectors</h3><ul class="asm-cons">${info.connectors.map((c) => `<li><span class="mono">${esc(c.ref)}</span> <span class="sub">${esc(c.value || c.lib)}, ${c.pads.length} pins</span></li>`).join("") || '<li class="sub">None found (J, P, CN … or a connector footprint).</li>'}</ul>` : ""}
        <button type="button" class="btn sm ghost danger" data-act="remove-board" data-id="${esc(b.id)}">Remove from assembly</button>
        <p class="sub">Removing it here leaves its files alone.</p>
      </div>`;
      return;
    }
    const c = this.cable(this.sel.id);
    if (!c) return void (box.innerHTML = "");
    const boardOpts = (cur: string) => res.assembly.boards.map((b) => `<option value="${esc(b.id)}"${b.id === cur ? " selected" : ""}>${esc(b.name)}</option>`).join("");
    const known = cableType(res.cable_types, c.type);
    const other = !known && (c.type !== "" || this.otherType.has(c.id));
    const pick = known ? known.id : other ? "other" : "";
    const typeOpts = [
      `<option value=""${pick === "" ? " selected" : ""}>Not set</option>`,
      ...res.cable_types.map((t) => `<option value="${esc(t.id)}"${t.id === pick ? " selected" : ""}>${esc(t.label)}</option>`),
      `<option value="other"${pick === "other" ? " selected" : ""}>Other (type it)</option>`,
    ].join("");
    const typeNote = known
      ? `<p class="sub asm-note">${known.pitch_mm ? `${known.pitch_mm} mm pitch, ` : ""}${known.awg} AWG, about ${known.max_a} A per wire. Checked against both connectors and the power the boards draw.</p>`
      : other
        ? '<p class="sub asm-note">A type of your own is kept as text and not checked against the connectors.</p>'
        : '<p class="sub asm-note">Pick the type to check it against both connectors.</p>';
    const EXIT_LABEL: Record<string, string> = {
      up: "Up", down: "Down", right: "Sideways, right", left: "Sideways, left", top: "Sideways, top", bottom: "Sideways, bottom",
    };
    const endFields = (side: "from" | "to", label: string) => {
      const end = c[side];
      const ce = cableEnd(res, end);
      const con = res.boards[end.board]?.connectors.find((x) => x.ref === end.ref);
      const auto = ce && !end.exit ? `Auto: ${EXIT_LABEL[ce.exit].toLowerCase()}` : "Auto";
      const exits = [`<option value="auto"${!end.exit ? " selected" : ""}>${esc(auto)}</option>`,
        ...Object.entries(EXIT_LABEL).map(([k, l]) => `<option value="${k}"${end.exit === k ? " selected" : ""}>${esc(l)}</option>`)].join("");
      const autoPlug = con?.gender === "male" ? "Auto: female" : con?.gender === "female" ? "Auto: male" : "Auto";
      const plugs = [`<option value="auto"${!end.plug ? " selected" : ""}>${esc(autoPlug)}</option>`,
        `<option value="female"${end.plug === "female" ? " selected" : ""}>Female</option>`,
        `<option value="male"${end.plug === "male" ? " selected" : ""}>Male</option>`].join("");
      return `<div class="asm-end asm-span">
          <label>${label}<select data-field="c.${side}.board">${boardOpts(end.board)}</select></label>
          <label>Connector<select data-field="c.${side}.ref">${refs(end)}</select></label>
          <label>Cable leaves<select data-field="c.${side}.exit">${exits}</select></label>
          <label>Plug<select data-field="c.${side}.plug">${plugs}</select></label>
        </div>`;
    };
    const refs = (end: AsmCable["from"]) => {
      const info = res.boards[end.board];
      const list = info?.connectors.map((x) => x.ref) ?? [];
      if (!list.includes(end.ref)) list.unshift(end.ref);
      return list.map((r) => `<option${r === end.ref ? " selected" : ""}>${esc(r)}</option>`).join("");
    };
    const pads = (end: AsmCable["from"]) => res.boards[end.board]?.connectors.find((x) => x.ref === end.ref)?.pads ?? [];
    const fromPads = pads(c.from);
    const toPads = pads(c.to);
    const netOf = (list: typeof fromPads, n: string) => list.find((p) => p.number === n)?.net ?? "";
    const pinOpts = (list: typeof fromPads, cur: string) => {
      const nums = list.map((p) => p.number);
      if (!nums.includes(cur)) nums.unshift(cur);
      return nums.map((n) => `<option value="${esc(n)}"${n === cur ? " selected" : ""}>${esc(n)}</option>`).join("");
    };
    const rows = c.wires.map((w, i) => {
      const fs = findingsFor(res.checks, c.id, w.n).filter((f) => f.severity !== "ok");
      const state = fs.length ? fs[0].kind === "crossed" ? "Crossed" : fs[0].kind === "pin-unconnected" ? "Open" : fs[0].severity === "info" ? "Unnamed" : "Mismatch" : "OK";
      return `<tr>
        <td class="mono"><span class="asm-wire" style="background:${WIRE_COLORS[i % WIRE_COLORS.length]}"></span>${w.n}</td>
        <td><select data-field="c.wire.from" data-n="${w.n}" aria-label="Wire ${w.n} pin on ${esc(c.from.ref)}">${pinOpts(fromPads, w.from)}</select><div class="sub mono">${esc(netOf(fromPads, w.from)) || "?"}</div></td>
        <td><select data-field="c.wire.to" data-n="${w.n}" aria-label="Wire ${w.n} pin on ${esc(c.to.ref)}">${pinOpts(toPads, w.to)}</select><div class="sub mono">${esc(netOf(toPads, w.to)) || "?"}</div></td>
        <td class="${state === "OK" ? "ok" : "warn"}">${state}</td>
        <td><button type="button" class="ibtn sm" data-act="del-wire" data-id="${esc(c.id)}" data-n="${w.n}" aria-label="Remove wire ${w.n}">×</button></td>
      </tr>`;
    }).join("");
    const fixes = findingsFor(res.checks, c.id).filter((f) => f.severity !== "ok").map((f) => {
      const i = res.checks.indexOf(f);
      return `<div class="asm-check ${f.severity}">${ICON[f.severity]}<span>${esc(f.message)}</span>${f.fix ? `<button type="button" class="btn sm primary" data-act="fix" data-i="${i}">${esc(f.fix.label)}</button>` : ""}</div>`;
    }).join("");
    box.innerHTML = `<div class="asm-pad">
      <div class="sub asm-kicker">Cable</div>
      <h2 class="mono">${esc(c.id)}</h2>
      <div class="asm-grid">
        ${endFields("from", "From board")}
        ${endFields("to", "To board")}
        <label>Length (mm)<input type="number" min="0" step="5" data-field="c.length" value="${c.length_mm ?? ""}" class="mono"></label>
        <label class="asm-span">Type<select data-field="c.typesel">${typeOpts}</select></label>
        ${other ? `<label class="asm-span">Other type<input data-field="c.type" value="${esc(c.type)}" placeholder="like Grove 4-pin, or M8 sensor cable"></label>` : ""}
      </div>
      ${typeNote}
      <p class="sub asm-note">Up and down are out of each board's faces; sideways is along the board toward that edge, as its PCB editor shows it. A female plug goes on male pins, a male plug into a socket.</p>
      <h3>Pin map</h3>
      <table class="asm-pins"><thead><tr><th>Wire</th><th>${esc(c.from.ref)}</th><th>${esc(c.to.ref)}</th><th>State</th><th><span class="vh">Remove</span></th></tr></thead><tbody>${rows || '<tr><td colspan="5" class="sub">No wires yet.</td></tr>'}</tbody></table>
      ${fixes}
      <div class="asm-btns">
        <button type="button" class="btn sm" data-act="match" data-id="${esc(c.id)}" title="Join pins whose nets have matching names">Match by net names</button>
        <button type="button" class="btn sm" data-act="straight" data-id="${esc(c.id)}">Pin 1 to pin 1</button>
        <button type="button" class="btn sm" data-act="add-wire" data-id="${esc(c.id)}">+ Wire</button>
      </div>
      <p class="sub">Net names come from each board's own PCB. Netloom compares them through the pin map.</p>
      <button type="button" class="btn sm ghost danger" data-act="delete-cable" data-id="${esc(c.id)}">Delete cable</button>
    </div>`;
  }
}

/** Jobs of the tracker, for tests. */
export type { ExportJob };
