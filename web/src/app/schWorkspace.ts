// Schematic workspace: editor + inspector + ERC panel, wired to the API.

import { LatestLoad } from "./latestLoad";
import { LiveDoc } from "./liveDoc";
import { ApiError, CLIENT_ID, Command, DocChanged, fetchSchematic, getSettings, previewAutoConnect, previewCleanup, previewMove, runCheck, sendCommands, symbolPreview } from "../api/client";
import { CommentsPanel, pinAt } from "./comments";
import { CONNECT_GROUPS, SECTION_TITLES, cleanupPreview, cleanupText, connectPreview, proposalText } from "./schAssist";
import { TickPanel } from "./tickPanel";
import { keyLabel, quickKeyFor, setQuickKeys } from "./quickPlace";
import type { Box, Pt, SchDocument, SearchHit, SymbolItem } from "../api/types";
import { CanvasMeasurer } from "../core/text";
import { toStage } from "../editor/canvasView";
import { SchEditor } from "../sch/editor";
import type { SchToolName } from "../sch/editor";
import { Inspector } from "../ui/inspector";
import { ChecksPanel, findingPrompt } from "./checks";
import { ReviewPanel } from "./review";
import { schematicNetGroup } from "./netGroups";
import { editRefusal, session } from "./share";
import { selectedRefs, viewBox, type AppContext, type Outline, type Probe, type Workspace } from "./context";
import { diffSchematic } from "./diff";
import { LegacyView } from "./legacyView";
import type { DiffMarks } from "./gitDiff";

export class SchWorkspace implements Workspace {
  readonly id = "sch" as const;
  readonly fileKind = "sch" as const;
  file = "";
  doc: SchDocument | null = null;
  readonly editor: SchEditor;
  private inspector: Inspector;
  private checks: ChecksPanel;
  private review: ReviewPanel;
  private readonly loads = new LatestLoad();
  private pendingFocus: Box | null = null;
  private ticks: TickPanel;
  private comments: CommentsPanel;
  /** A KiCad 5 project: the server's SVG, read-only, instead of the editor. */
  private readonly legacy: LegacyView;
  /** A history version or commit is on screen: edits are refused until the user goes back. */
  private viewing = false;
  private readonly live = new LiveDoc<SchDocument>(); // the document open before a preview: put back without a request unless it changed meanwhile
  private liveFile = "";   // the file open before a preview; a preview may show a file that is gone

  constructor(private el: HTMLElement, private ctx: AppContext) {
    const canvas = el.querySelector("canvas") as HTMLCanvasElement;
    this.editor = new SchEditor(canvas, new CanvasMeasurer(), {
      commit: (cmds, label) => this.commit(cmds, label),
      removeFrom: (file, uuids) =>
        sendCommands("sch", file, [{ op: "delete", uuids }]).then(() => null, (err) => (err instanceof Error ? err.message : String(err))),
      selection: (hit) => this.inspector.show(this.doc, hit),
      status: (t) => ctx.status(t),
      toolChanged: (name) => this.markTool(name),
      openSheet: (f) => void this.setFile(f),
      askText: (at, ph) => ctx.askText(toStage(canvas, this.editor.vp.toScreen(at)), ph),
      preview: (libId, unit) => symbolPreview(libId, unit),
      previewMove: (uuids, dx, dy) => previewMove(this.file, uuids, dx, dy),
      selectionChanged: (uuids) => {
        if (uuids.length > 1 && this.doc) this.inspector.showMulti(this.doc, uuids);
        ctx.probe("sch", this.probeOf(uuids));
        if (this.comments?.isOpen) this.comments.refresh();
      },
      file: () => this.file,
    });
    this.ticks = new TickPanel(el.querySelector(".tick-panel") as HTMLElement);
    this.comments = new CommentsPanel(el.querySelector(".comments") as HTMLElement, {
      comments: () => this.doc?.comments ?? [],
      commit: (cmds, label) => this.commit(cmds, label),
      reveal: (c) => {
        const alive = new Set(this.editor.scene?.allItems() ?? []);
        this.editor.selectMany(c.anchors.filter((u) => alive.has(u)));
        this.editor.focus(c.bbox, 6);
      },
      repaint: () => this.paintPins(),
      selection: () => this.editor.selection(),
      toast: (t, bad) => ctx.toast(t, bad),
    });
    // a click on a comment pin opens its thread (before the select tool sees it)
    canvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !this.doc?.comments?.length) return;
      const r = canvas.getBoundingClientRect();
      const pin = pinAt(this.comments.pins(), this.editor.vp.toWorld(e.clientX - r.left, e.clientY - r.top), this.editor.vp.scale);
      if (!pin) return;
      e.stopImmediatePropagation();
      e.preventDefault();
      this.comments.open(pin.id, true);
    }, true);
    el.querySelector("[data-act=connect]")?.addEventListener("click", () => void this.autoConnect());
    el.querySelector("[data-act=cleanup]")?.addEventListener("click", () => void this.cleanup());
    el.querySelector("[data-act=section]")?.addEventListener("click", () => this.section());
    el.querySelector("[data-act=comments]")?.addEventListener("click", () => this.comments.toggle());
    this.legacy = new LegacyView(el, { toast: (t, bad) => ctx.toast(t, bad), status: (t) => ctx.status(t), zoom: (s) => ctx.zoom(s) });
    this.editor.onCursor = (p) => ctx.cursor(p);
    this.editor.onZoom = (s) => ctx.zoom(s);
    this.editor.active = false;
    this.inspector = new Inspector(el.querySelector(".inspector") as HTMLElement, {
      highlightNet: (id) => this.editor.highlightNet(id),
      focusRef: (ref) => this.editor.focusRef(ref),
      openSheet: (f) => void this.setFile(f),
      resetFields: (uuids) => void this.commit(uuids.map((uuid) => ({ op: "reset-fields", uuid })), "texts re-placed"),
      close: () => this.editor.select(null),
      commit: (cmds, label) => void this.commit(cmds, label),
      center: () => this.editor.selectionCenter(),
      browseFootprint: (sym) => void this.browseFootprint(sym),
      showInBoard: (refs) => ctx.showIn("pcb", { refs, net: null }),
      datasheet: (key, label, url) => ctx.openDatasheet(key, 1, { label, url }),
    });
    this.checks = new ChecksPanel(document.querySelector('#bottom .checks[data-for="sch"]') as HTMLElement, (at, markers) => {
      this.editor.state.markers = markers;
      if (at) this.editor.focus([at[0] - 3, at[1] - 3, at[0] + 3, at[1] + 3], 8);
      this.editor.redraw();
    }, undefined, (act, v, at) => {
      if (act === "flag" && at) void this.commit([{ op: "place-symbol", lib_id: "power:PWR_FLAG", at, angle: 0 }], "power flag added").then((out) => { if (out) void this.check(); });
      else if (!ctx.askAgent(findingPrompt("ERC", this.file, v))) ctx.toast("The agent is not available: set it up in Settings", true);
    });
    this.review = new ReviewPanel(document.querySelector("#bottom .review") as HTMLElement, {
      file: () => this.file,
      focus: (f) => {
        const sym = this.doc?.symbols.find((s) => f.items.includes(s.uuid));
        if (sym) this.editor.focusRef(sym.ref);
        else if (f.net) this.editor.highlightNet(this.doc?.nets.find((n) => n.name === f.net)?.id ?? null);
      },
      ask: (text, opts) => ctx.askAgent(text, opts),
      toast: (t, bad) => ctx.toast(t, bad),
      datasheet: (part, page) => ctx.openDatasheet(part, page),
    });
    void getSettings().then((st) => setQuickKeys(st.quick_place)).catch(() => undefined);
    el.querySelector("[data-act=review]")?.addEventListener("click", () => void this.review.run());
    el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) =>
      b.addEventListener("click", () => {
        const t = b.dataset.tool!;
        if (t === "parts") ctx.openParts();
        else this.editor.use(t as SchToolName);
      }),
    );
    el.querySelector("[data-act=undo]")?.addEventListener("click", () => this.undo());
    el.querySelector("[data-act=redo]")?.addEventListener("click", () => this.redo());
    el.querySelector("[data-act=erc]")?.addEventListener("click", () => void this.check());
    el.querySelector("[data-act=update-pcb]")?.addEventListener("click", () => ctx.updatePcb());
    el.querySelector("[data-act=annotate]")?.addEventListener("click", (e) =>
      void this.commit([{ op: "annotate", all: (e as MouseEvent).shiftKey }], "annotated"));
    el.querySelector<HTMLSelectElement>("[data-draw]")?.addEventListener("change", (e) => {
      const select = e.target as HTMLSelectElement;
      if (select.value) this.editor.use(select.value as SchToolName);
      select.selectedIndex = 0;
    });
    el.querySelector("[data-act=image]")?.addEventListener("click", () => this.pickImage());
    el.querySelector<HTMLInputElement>("[data-image-file]")?.addEventListener("change", (e) => {
      const input = e.target as HTMLInputElement;
      const file = input.files?.[0];
      input.value = "";
      if (!file) return;
      if (file.type !== "image/png" || file.size > 5 * 1024 * 1024) {
        ctx.toast("choose a PNG of at most 5 MiB", true);
        return;
      }
      const reader = new FileReader();
      reader.onload = () => this.editor.placeImage(String(reader.result).split(",")[1]);
      reader.onerror = () => ctx.toast("could not read image", true);
      reader.readAsDataURL(file);
    });
    el.querySelector<HTMLSelectElement>("[data-power]")?.addEventListener("change", (e) => {
      const select = e.target as HTMLSelectElement;
      if (select.value) this.power(select.value);
      select.selectedIndex = 0;
    });
  }

  /** The selection as the board sees it: part references, the net's name. */
  private probeOf(uuids: string[]): Probe {
    const doc = this.doc;
    if (!doc) return { refs: [], net: null };
    const refs = doc.symbols.filter((s) => uuids.includes(s.uuid) && !s.power && !s.ref.startsWith("#")).map((s) => s.ref);
    const id = this.editor.state.net;
    return { refs: [...new Set(refs)], net: !refs.length && id !== null ? doc.nets[id]?.name || null : null };
  }

  crossProbe(p: Probe, focus: boolean): boolean {
    const doc = this.doc;
    if (!doc) return false;
    const syms = doc.symbols.filter((s) => p.refs.includes(s.ref) && !s.power);
    if (syms.length) {
      this.editor.selectMany(syms.map((s) => s.uuid));
      if (focus) {
        const box: Box = syms.map((s) => s.bbox).reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
        if (this.el.hidden) this.pendingFocus = box;
        else this.editor.focus(box);
      }
      return true;
    }
    if (!p.net) return false;
    const bare = p.net.replace(/^\//, "");
    const net = doc.nets.find((n) => n.name === p.net) || doc.nets.find((n) => n.name.replace(/^\//, "") === bare);
    if (!net) return false;
    this.editor.select(null);
    this.editor.highlightNet(net.id);
    return true;
  }

  /** Footprint browser for one symbol; every unit of it gets the choice. */
  private async browseFootprint(sym: SymbolItem): Promise<void> {
    const current = sym.fields.find((f) => f.name === "Footprint")?.text || "";
    // with several parts selected the footprint goes to all of them, each can be unticked
    const picked = this.probeOf([...this.editor.state.sel]).refs;
    const targets = picked.length > 1 && picked.includes(sym.ref) ? [...new Set(picked)] : undefined;
    const id = await this.ctx.pickFootprint({ title: targets ? `${targets.length} parts` : `${sym.ref}, ${sym.value}`, current, filters: sym.fp_filters, pins: sym.pin_count, targets });
    if (!id || !this.doc) return;
    const refs = targets ?? [sym.ref];
    // one part: its own units (same reference and library symbol); several: only the selected symbols the user left ticked
    const sel = new Set(this.editor.state.sel);
    const units = this.doc.symbols.filter((s) => !s.power && (targets ? sel.has(s.uuid) && refs.includes(s.ref) : s.ref === sym.ref && s.lib_id === sym.lib_id) && (s.fields.find((f) => f.name === "Footprint")?.text || "") !== id);
    if (!units.length) return;
    await this.commit(units.map((s) => ({ op: "set-fields", uuid: s.uuid, fields: { Footprint: id } })), `${refs.join(", ")}: footprint ${id}`);
  }

  private markTool(name: string): void {
    this.el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) => b.classList.toggle("sel", b.dataset.tool === name));
  }

  show(): void {
    this.el.hidden = false;
    this.editor.active = true;
    this.editor.ensureFit();
    if (this.pendingFocus) this.editor.focus(this.pendingFocus);
    this.pendingFocus = null;
    this.editor.redraw();
  }

  hide(): void {
    this.el.hidden = true;
    this.editor.active = false;
  }

  async setFile(file: string): Promise<void> {
    if (!this.ctx.files("sch").some((f) => f.path === file)) {
      this.ctx.toast(`sheet file not in project: ${file}`, true);
      return;
    }
    this.file = file;
    this.loads.invalidate();
    this.checks.clear();
    await this.load(false);
  }

  /** The open project's legacy .sch (read-only view), or null for the editor. */
  setLegacy(path: string | null): void {
    const was = this.legacy.active;
    this.legacy.set(path);
    if (was && !path) void this.load(false); // converted in KiCad: the editor takes over
  }

  async load(keepView: boolean): Promise<void> {
    if (this.legacy.active) return;
    await this.loads.run(
      () => fetchSchematic(this.file || undefined),
      (doc) => this.apply(doc, keepView),
      (err) => this.ctx.toast(`schematic: ${err instanceof ApiError ? err.message : err}`, true),
    );
  }

  private apply(doc: SchDocument, keepView: boolean): void {
    this.doc = doc;
    this.file = doc.file;
    this.editor.setDocument(doc, keepView);
    const sel = this.editor.selection();
    if (sel.length > 1) this.inspector.showMulti(doc, sel);
    else this.inspector.show(doc, this.editor.state.selected);
    this.comments.refresh();
    this.paintPins();
    const nets = doc.nets.filter((n) => n.pins.some(([r]) => !r.startsWith("#"))).length;
    this.ctx.meta("sch", `${doc.symbols.length} symbols, ${nets} nets`, doc.rev.slice(0, 8));
  }

  private queue: Promise<unknown> = Promise.resolve();

  /** Edits go out one at a time, in order: quick successive edits (or undos)
   *  must reach the server, and repaint, in the order they were made. */
  commit(cmds: Command[], label: string): Promise<Record<string, unknown>[] | null> {
    if (this.legacy.active) return Promise.resolve(null);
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
    const run = this.queue.then(() => this.send(cmds, label));
    this.queue = run;
    return run;
  }

  private async send(cmds: Command[], label: string): Promise<Record<string, unknown>[] | null> {
    try {
      const out = await sendCommands<SchDocument>("sch", this.file, cmds);
      this.apply(out.document, true);
      this.ctx.status(label);
      return out.results;
    } catch (err) {
      this.ctx.toast(`edit failed: ${err instanceof Error ? err.message : err}`, true);
      this.editor.redraw();
      return null;
    }
  }

  undo(): void {
    void this.commit([{ op: "undo" }], "undo");
  }

  private paintPins(): void {
    this.editor.state.pins = this.comments.pins();
    this.editor.redraw();
  }

  private setPreview(p: SchEditor["state"]["preview"]): void {
    this.editor.state.preview = p;
    this.editor.redraw();
  }

  /** Auto-connect: propose pin pairs of the selected parts, review, write the ticked ones. */
  async autoConnect(): Promise<void> {
    const doc = this.doc;
    if (!doc) return;
    const uuids = this.editor.selection().filter((u) => doc.symbols.some((s) => s.uuid === u));
    if (uuids.length < 2) return this.ctx.toast("select at least two parts to auto-connect", true);
    try {
      const { proposals, reason } = await previewAutoConnect(this.file, uuids);
      let ticked = new Set<string>();
      this.ticks.open({
        title: "Auto-connect",
        rows: proposals.map((p) => ({ id: p.id, group: CONNECT_GROUPS[p.kind], ...proposalText(p) })),
        empty: reason || "No pin names match between the selected parts.",
        apply: (n) => (n ? `Connect ${n}` : "Connect"),
        changed: (t) => this.setPreview(connectPreview(proposals, (ticked = t))),
        hover: (id) => this.setPreview(connectPreview(proposals, id && ticked.has(id) ? new Set([id]) : ticked)),
        run: async (ids) => {
          const out = await this.commit([{ op: "auto-connect", uuids, ids }], `connected ${ids.length} pin pair${ids.length === 1 ? "" : "s"}`);
          return !!out;
        },
        closed: () => this.setPreview(null),
      });
    } catch (err) {
      this.ctx.toast(`auto-connect: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** Cleanup: list removable junk and joinable wires, review, remove as one undo step. */
  async cleanup(): Promise<void> {
    if (!this.doc) return;
    try {
      const list = await previewCleanup(this.file);
      const rows = list.groups.flatMap((g) => g.items.map((it) => ({ id: it.uuid, group: g.label, ...cleanupText(it) })));
      let ticked = new Set<string>();
      this.ticks.open({
        title: "Cleanup",
        rows,
        empty: list.merges.length ? "Nothing to remove. Wires can still be joined." : "Nothing to clean up: no junk and no wire pieces to join.",
        extra: { label: "Join collinear wire pieces", checked: list.merges.length > 0, count: list.merges.length },
        apply: (n, merge) => (n ? `Remove ${n}${merge ? " and join wires" : ""}` : merge ? "Join wires" : "Remove"),
        changed: (t, merge) => this.setPreview(cleanupPreview(list, (ticked = t), merge)),
        hover: (id) => {
          const at = id ? list.groups.flatMap((g) => g.items).find((it) => it.uuid === id) : undefined;
          if (at) this.editor.flash([at.uuid], 900);
        },
        run: async (uuids, merge) => {
          const out = await this.commit([{ op: "cleanup", uuids, merge }], "cleaned up");
          if (out) this.ctx.status(`cleanup: ${out[0].removed} removed, ${out[0].merged} wire run${out[0].merged === 1 ? "" : "s"} joined, ⌘Z undoes it`);
          return !!out;
        },
        closed: () => this.setPreview(null),
      });
      void ticked;
    } catch (err) {
      this.ctx.toast(`cleanup: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** Named section around the selected parts: ask for the name and where the title sits. */
  section(): void {
    const doc = this.doc;
    if (!doc) return;
    const uuids = this.editor.selection().filter((u) => doc.symbols.some((s) => s.uuid === u));
    if (!uuids.length) return this.ctx.toast("select the parts that belong to the section first", true);
    const el = this.el.querySelector(".tick-panel") as HTMLElement;
    this.ticks.close();
    el.hidden = false;
    el.innerHTML = `<div class="tp-head"><b>New section</b><button class="close" data-sec-close title="Close (Esc)" aria-label="Close">×</button></div>
      <form class="tp-form"><label class="row"><span>Name</span><input name="name" maxlength="80" placeholder="Power, MCU, Connectors…" autocomplete="off"></label>
        <label class="row"><span>Title</span><select name="title">${SECTION_TITLES.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}</select></label>
        <p class="sub">${uuids.length} part${uuids.length === 1 ? "" : "s"}, moving the box moves its parts</p>
        <div class="tp-foot"><span class="spacer"></span><button type="button" class="btn" data-sec-close>Cancel</button><button class="btn primary">Add section</button></div></form>`;
    const form = el.querySelector("form") as HTMLFormElement;
    const close = () => { el.hidden = true; el.innerHTML = ""; };
    el.querySelectorAll("[data-sec-close]").forEach((b) => b.addEventListener("click", close));
    form.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") close(); });
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const name = (form.elements.namedItem("name") as HTMLInputElement).value.trim();
      const title = (form.elements.namedItem("title") as HTMLSelectElement).value;
      if (!name) return (form.elements.namedItem("name") as HTMLInputElement).focus();
      void this.commit([{ op: "add-section", name, uuids, title }], `section ${name} added`).then((out) => { if (out) close(); });
    });
    (form.elements.namedItem("name") as HTMLInputElement).focus();
  }

  redo(): void {
    void this.commit([{ op: "redo" }], "redo");
  }

  reopenChecks(): void {
    this.checks.reopen();
  }

  async check(): Promise<void> {
    this.checks.running("ERC");
    try {
      this.checks.show(await runCheck("sch", this.file), "ERC");
    } catch (err) {
      this.checks.fail(err instanceof Error ? err.message : String(err));
    }
  }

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
    this.ticks.close();
    this.apply(doc as SchDocument, true);
    this.editor.state.flash.clear();
    if (Array.isArray(marks)) {
      this.editor.state.diff = null;
      this.editor.flash(marks, 30 * 60 * 1000);
    } else {
      this.editor.state.diff = marks.kind === "sch" ? marks : null;
      if (marks.focus) this.editor.focus(marks.focus);
      this.editor.redraw();
    }
  }

  onChanged(ev: DocChanged): void {
    if (this.viewing) { this.live.changed(ev.file); return; }
    if (ev.file !== this.file || ev.removed || ev.client === CLIENT_ID) return;
    const before = this.doc;
    void fetchSchematic(this.file).then((doc) => {
      if (this.viewing) return; // a diff/version preview opened while this was in flight: it keeps the canvas
      this.apply(doc, true);
      if (!before) return;
      const d = diffSchematic(before, doc);
      this.editor.flash([...d.added, ...d.changed]);
      this.ctx.agentChange(ev.actor || "external", this.file, d.summary, d.focus, () => {
        if (d.focus) this.editor.focus(d.focus);
      });
    }).catch(() => undefined);
  }

  /** Start placing a library symbol (parts drawer). */
  async place(libId: string, extra: Record<string, unknown> = {}): Promise<void> {
    const preview = await symbolPreview(libId, typeof extra.unit === "number" ? extra.unit : 1);
    this.editor.place(preview, libId, extra);
  }

  key(e: KeyboardEvent): boolean {
    // the editing shortcuts do nothing on a legacy schematic; view keys and fit stay with the shell
    if (this.legacy.active) return e.metaKey || e.ctrlKey || e.altKey ? false : /^[wlaghqptbei]$/i.test(e.key) || e.key === "Escape" || e.key === "Delete";
    if (this.editor.key(e)) return true;
    if (e.metaKey || e.ctrlKey || e.altKey) return false;
    const quick = quickKeyFor(e);
    if (quick) {
      const extra = quick.value ? { value: quick.value } : {};
      void this.place(quick.lib_id, extra)
        .then(() => this.ctx.status(`${keyLabel(quick.key)}: place ${quick.lib_id}, click to place, R rotates, esc cancels`))
        .catch((err) => this.ctx.toast(`${quick.lib_id}: ${err instanceof Error ? err.message : err}`, true));
      return true;
    }
    const k = e.key.toLowerCase();
    if (k === "w") this.editor.use("wire");
    else if (k === "l") this.editor.use("label");
    else if (k === "a") this.ctx.openParts();
    else if (k === "g") this.editor.use("global");
    else if (k === "h") this.editor.use("hier");
    else if (k === "q") this.editor.use("no-connect");
    else if (k === "p") this.power("GND");
    else if (k === "t") this.editor.use(e.shiftKey ? "text_box" : "text");
    else if (k === "b") this.editor.use("bus");
    else if (k === "e") this.editor.use("bus_entry");
    else if (k === "i") this.pickImage();
    else if (k === "escape") this.editor.use("select");
    else return false;
    return true;
  }

  private pickImage(): void {
    this.el.querySelector<HTMLInputElement>("[data-image-file]")?.click();
  }

  private power(name: string): void {
    void this.place(`power:${name}`).catch((err) => this.ctx.toast(`power:${name}: ${err instanceof Error ? err.message : err}`, true));
  }

  find(q: string): boolean {
    const doc = this.doc;
    if (!doc) return false;
    const needle = q.trim().toLowerCase();
    const sym = doc.symbols.find((s) => s.ref.toLowerCase() === needle);
    if (sym) {
      this.editor.focusRef(sym.ref);
      return true;
    }
    const net = doc.nets.find((n) => n.name.toLowerCase() === needle || n.name.toLowerCase() === "/" + needle);
    if (net) {
      this.editor.highlightNet(net.id);
      this.ctx.toast(`net ${net.name}: ${net.pins.filter(([r]) => !r.startsWith("#")).length} pins`);
      return true;
    }
    return false;
  }

  outline(): Outline | null {
    const doc = this.doc;
    if (!doc) return null;
    const parts = new Map<string, string>(); // one row per part, whatever its unit count
    for (const s of doc.symbols) if (!s.power && !parts.has(s.ref)) parts.set(s.ref, s.value);
    const powerRefs = new Set(doc.symbols.filter((s) => s.power).map((s) => s.ref));
    return {
      parts: [...parts].map(([ref, value]) => ({ ref, value })).sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true })),
      nets: doc.nets
        // the group is read from all pins, the '#' power symbols included, before they are dropped from the count
        .map((n) => ({
          name: n.name,
          pins: n.pins.filter(([r]) => !r.startsWith("#")).length,
          group: schematicNetGroup(n.name, n.pins.map(([ref]) => ({ ref, power: powerRefs.has(ref) }))),
          cls: null,
          drc: 0,
        }))
        .filter((n) => n.name && n.pins > 0)
        .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })),
    };
  }

  fit(): void {
    if (this.legacy.active) return this.legacy.fit();
    this.editor.fit();
  }

  zoomBy(factor: number): void {
    if (this.legacy.active) return this.legacy.zoomBy(factor);
    this.editor.zoomBy(factor);
  }

  toScreen(p: Pt): Pt | null {
    return toStage(this.el.querySelector("canvas") as HTMLElement, this.editor.vp.toScreen(p));
  }

  itemsAt(ids: string[]): Pt | null {
    const boxes = ids.map((u) => this.editor.scene?.boxOf(u)).filter((b): b is NonNullable<typeof b> => !!b);
    if (!boxes.length) return null;
    return [(Math.min(...boxes.map((b) => b[0])) + Math.max(...boxes.map((b) => b[2]))) / 2, (Math.min(...boxes.map((b) => b[1])) + Math.max(...boxes.map((b) => b[3]))) / 2];
  }

  revealAt(p: Pt): void {
    this.editor.focus([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5]);
  }

  reveal(hit: SearchHit): void {
    const doc = this.doc;
    const scene = this.editor.scene;
    if (!doc || !scene) return;
    if (hit.kind === "net") {
      const net = doc.nets.find((n) => n.name === hit.net_name) || doc.nets.find((n) => n.id === hit.net);
      if (!net) return;
      this.editor.highlightNet(net.id);
      const box = net.items.map((u) => scene.boxOf(u)).filter((b): b is NonNullable<typeof b> => !!b);
      if (box.length) this.editor.focus([Math.min(...box.map((b) => b[0])), Math.min(...box.map((b) => b[1])), Math.max(...box.map((b) => b[2])), Math.max(...box.map((b) => b[3]))], 2);
      return;
    }
    const sym = hit.uuid ? doc.symbols.find((s) => s.uuid === hit.uuid) : undefined;
    if (sym) {
      this.editor.focusRef(sym.ref);
      return;
    }
    const box = hit.uuid ? scene.boxOf(hit.uuid) : null;
    if (box) this.editor.focus(box);
    else if (hit.at) this.editor.focus([hit.at[0] - 5, hit.at[1] - 5, hit.at[0] + 5, hit.at[1] + 5]);
    if (hit.kind === "label" && hit.uuid) {
      const l = doc.labels.find((x) => x.uuid === hit.uuid);
      if (l) this.editor.select({ kind: "label", uuid: l.uuid, net: l.net });
    }
  }

  selectionIds(): string[] {
    const s = this.editor.state.selected;
    return s ? [s.uuid] : [];
  }

  viewState(): { area: [number, number, number, number]; zoom: number; selection: string[] } | null {
    const canvas = this.el.querySelector("canvas") as HTMLCanvasElement;
    if (!canvas.clientWidth) return null;
    const syms = this.doc?.symbols ?? [];
    const refs = selectedRefs(this.editor.state.selected?.sym?.ref, this.editor.selection(), (u) => syms.find((s) => !s.power && s.uuid === u)?.ref);
    return { ...viewBox(this.editor.vp, canvas.clientWidth, canvas.clientHeight), selection: refs };
  }

  mentionIds(kind: "part" | "net", name: string): string[] | null {
    const doc = this.doc;
    if (!doc) return null;
    if (kind === "net") return doc.nets.find((n) => n.name === name)?.items ?? null;
    const syms = doc.symbols.filter((s) => !s.power && s.ref === name);
    return syms.length ? syms.map((s) => s.uuid) : null;
  }

  themeChanged(): void {
    this.editor.redraw();
  }
}
