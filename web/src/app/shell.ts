// App shell: workspace switching, file picker, push channel, presence,
// theme, toasts, status bar and global keys. Workspaces own their canvases.

import { hasBoard } from "./filesModel";
import { AgentActivity, ApiError, DocChanged, createDiagram, PREVIEW_REFUSED, boardRepoCloneCached, boardRepoPreviewClose, fetchNetlist, handoffStatus, listProjects, fetchProject, NetlistFormat, partGenStatus, renderExportStatus, sendCommands, startHandoff, startRenderExport, subscribe } from "../api/client";
import { showBuildBanner } from "./buildBanner";
import { diagramName } from "./mermaid";
import type { BoardRepoShown, Box, ExportFormat, ProjectFile, ProjectInfo, Pt, RenderFormat, SearchHit } from "../api/types";
import { isActivating, isTyping } from "../editor/canvasView";
import { onCustomThemeChange } from "../ui/customTheme";
import { cycleThemeMode, onThemeChange, themeMode } from "../ui/themeMode";
import { decorateToolbars } from "../ui/toolIcons";
import { BoardSyncDialog } from "./boardSync";
import { BomDialog } from "./bom";
import { CalculatorsDialog } from "./calculators";
import { FabQuote } from "./fabQuote";
import { HandoffTracker, HANDOFF_LABEL } from "./handoffExport";
import { RenderExportTracker } from "./renderExport";
import { DxfExportDialog } from "./dxfExport";
import { FabDialog } from "./fab";
import { SettingsDialog } from "./settings";
import type { AppContext, Probe, Workspace, WsId } from "./context";
import type { DiffMarks } from "./gitDiff";
import { ChatPanel, isMacPlatform, isNewChatKey } from "./chat";
import { FootprintBrowser } from "./fpBrowser";
import { DiagramWorkspace } from "./diagramWorkspace";
import { AssemblyWorkspace } from "./assemblyWorkspace";
import { FindBox, findLabel, findTitle, isFindKey } from "./find";
import { BottomPanel } from "./bottomPanel";
import { HistoryDrawer } from "./historyPane";
import type { HistoryHost } from "./historyPane";
import { LogPanel } from "./log";
import { CommandMenu, MenuGroup, MenuItem } from "./menu";
import { ProjectNav } from "./nav";
import { PartsDrawer } from "./parts";
import { DatasheetView, datasheetFromActivity } from "./datasheet";
import { openPartGenFromActivity } from "./partGenActivity";
import { FileViewer } from "./fileViewer";
import { LibWorkspace } from "./libWorkspace";
import { RecoveryDialog, setDraftsPaused } from "./autosave";
import { bannerText, blocksClick, previewOf, setEditingDisabled } from "./boardRepoPreview";
import { ForeignImportDialog } from "./foreignImport";
import { ShareUi, session } from "./share";
import type { Person } from "./share";
import { PcbWorkspace } from "./pcbWorkspace";
import { PresenceLayer, type AgentSpot } from "./presence";
import { PANES, paneSel, resolvePlace, type Nav, type PlaceTarget, type UiState } from "./agentPlace";
import { SchWorkspace } from "./schWorkspace";
import { SimWorkspace } from "./simWorkspace";
import { View3DWorkspace } from "./view3dWorkspace";
import { needsCard } from "./projectCard";
import { schematicView } from "./legacySchematic";
import { adoptAgentWidth, attachWidthHandle, CANVAS_MIN, dockDefault } from "./paneResize";
import { BoardRepoView } from "./boardRepo";
import { originView } from "./boardRepoModel";
import { CloneDialog } from "./boardRepoClone";
import { Welcome, reloadIntoProject, takeOpenChat, welcomeSeen } from "./welcome";

const $ = <T extends HTMLElement>(sel: string) => document.querySelector(sel) as T;
const THEME_LABEL = { auto: "Auto", light: "Light", dark: "Dark" } as const;
const NARROW = 900; // px: below this the dock lies over the canvas, so it starts folded

export class App implements AppContext {
  private ws: Record<WsId, Workspace>;
  private readonly schWs: SchWorkspace;
  private view3d: View3DWorkspace;
  private foreign!: ForeignImportDialog;
  private share!: ShareUi;
  private recovery!: RecoveryDialog;
  private current: Workspace;
  private projectFiles: ProjectFile[] = [];
  private presence: PresenceLayer;
  private parts: PartsDrawer;
  private chat: ChatPanel;
  private nav: ProjectNav;
  private welcome: Welcome;
  private boardRepo: BoardRepoView;
  /** Set while a BoardRepo preview file is shown read-only in the canvas: runs when that preview ends. */
  private boardRepoBack: (() => void) | null = null;
  private fpBrowser: FootprintBrowser;
  private boardSync: BoardSyncDialog;
  private settings: SettingsDialog;
  private bom: BomDialog;
  private fabQuote: FabQuote;
  private renderExports = new RenderExportTracker({
    start: startRenderExport,
    status: renderExportStatus,
    download: (url, name) => {
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
    },
    log: (t, bad) => this.toast(t, bad),
    hint: (t) => this.status(t),
    wait: (ms) => new Promise((r) => setTimeout(r, ms)),
  });
  private handoffs = new HandoffTracker({
    start: startHandoff,
    status: handoffStatus,
    download: (url, name) => {
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
    },
    log: (t, bad) => this.logPanel.add(t, bad),
    toast: (t, bad) => this.toast(t, bad),
    hint: (t) => this.status(t),
    wait: (ms) => new Promise((r) => setTimeout(r, ms)),
  });
  private menu: CommandMenu;
  private fab: FabDialog;
  private bottom = new BottomPanel($("#bottom"), $("#stage"), $(".status .st-panel"));
  private logPanel = new LogPanel($("#log"), this.bottom);
  private history: HistoryDrawer;
  private activityUnseen = 0;
  private datasheet = new DatasheetView($("#datasheet"), { toast: (t, bad) => this.toast(t, bad), project: () => this.info?.path || this.info?.project || "" });
  private probing = false;
  private info: ProjectInfo | null = null;
  private fileViewer = new FileViewer($("#fileviewer"), { toast: (t, bad) => this.toast(t, bad) });
  private toastTimer = 0;
  private metas = new Map<WsId, [string, string]>();

  constructor() {
    const sch = new SchWorkspace($("[data-ws=sch]"), this);
    this.schWs = sch;
    this.view3d = new View3DWorkspace($("[data-ws='3d']"), this);
    this.ws = {
      sch,
      pcb: new PcbWorkspace($("[data-ws=pcb]"), this),
      "3d": this.view3d,
      sim: new SimWorkspace($("[data-ws=sim]"), this),
      lib: new LibWorkspace($("[data-ws=lib]"), this),
      diagram: new DiagramWorkspace($("[data-ws=diagram]"), this),
      asm: new AssemblyWorkspace($("[data-ws=asm]"), this),
    };
    this.current = this.ws.sch;
    this.presence = new PresenceLayer($("#presence"), $("#activity"), () => $("#stage").getBoundingClientRect(), () => {
      const w = this.current;
      return w.file && w.id !== "3d" && w.id !== "diagram" && w.id !== "asm" ? { file: w.file, toScreen: (p: Pt) => w.toScreen(p) } : null;
    }, () => {
      // a new row in the Agent activity tab: counted until the tab is looked at
      $("#bottom [data-pane=activity] .bt-empty").hidden = true;
      if (!(this.bottom.isOpen && this.bottom.tab === "activity")) this.bottom.setCount("activity", ++this.activityUnseen, "new");
    }, () => document.querySelector("#agent-strip")?.getBoundingClientRect() ?? null);
    this.logPanel.onUndo = (file) => {
      const target: WsId = file.endsWith(".kicad_pcb") ? "pcb" : this.ws.sim.file === file ? "sim" : "sch";
      const w = this.ws[target];
      if (w.file !== file) return this.toast(`Open ${file} to undo its last edit`);
      w.undo?.();
    };
    this.bottom.onShow((tab) => {
      if (tab !== "activity") return;
      this.activityUnseen = 0;
      this.bottom.setCount("activity", 0);
    });
    this.parts = new PartsDrawer($("#parts"), {
      place: async (libId, extra) => {
        this.activate("sch");
        await sch.place(libId, extra);
      },
      toast: (t, bad) => this.toast(t, bad),
      datasheet: (part, opts) => this.openDatasheet(part, 1, opts),
    });
    attachWidthHandle({
      handle: $("#nav-resize"), target: document.querySelector<HTMLElement>(".app-body")!,
      cssVar: "--nav-w", storageKey: "netloom.nav.w", label: "Resize left pane",
    });
    // Properties, Parts, the Agent and History share the right column and one width
    adoptAgentWidth();
    const stage = $("#stage");
    const rightPane = { target: stage, leftEdge: true, defaultWidth: dockDefault, max: () => window.innerWidth - ($("#nav").getBoundingClientRect().width || 0) - CANVAS_MIN };
    this.dockHandle = attachWidthHandle({ ...rightPane, handle: $("#dock-resize"), cssVar: "--dock-user-w", storageKey: "netloom.dock.w", label: "Resize side panel", min: 240 });
    const historyHost: Pick<HistoryHost, "document" | "preview" | "showDiff" | "reload"> = {
      document: () => {
        const w = this.current as { id: string; doc?: unknown };
        return (w.id === "sch" || w.id === "pcb") && w.doc ? { kind: w.id, doc: w.doc as never } : null;
      },
      preview: (doc, marks, label, restore) => this.previewState(doc, marks, label, restore),
      showDiff: (file, doc, marks, label) => this.showDiff(file, doc, marks, label),
      reload: async () => {
        await this.loadProject();
        await this.current.load(true);
      },
    };
    this.nav = new ProjectNav($("#nav"), {
      files: () => this.projectFiles,
      project: () => (this.info ? { name: this.info.project, path: this.info.path } : null),
      active: () => ({ ws: this.current.id, file: this.current.file }),
      unsaved: () => Object.values(this.ws).map((w) => w.unsaved?.() || null).find((u) => u) || null,
      openFile: (file) => this.openFile(file),
      openViewer: (node, kind) => this.fileViewer.open(node, kind),
      outline: () => this.current.outline?.() ?? null,
      show: (name) => {
        if (!this.current.find(name)) this.toast(`${name} is not in the open document`, true);
      },
      toast: (t, bad) => this.toast(t, bad),
      newProject: () => this.welcome.show(true),
      openSettings: () => void this.settings.open(),
      tabChanged: () => this.history?.changed(),
    });
    this.history = new HistoryDrawer(this.nav, {
      active: () => ({ ws: this.current.id, file: this.current.file }),
      toast: (t, bad) => this.toast(t, bad),
      ...historyHost,
    });
    this.chat = new ChatPanel($("#chat"), $("#chat-badge"), {
      agentBusy: (busy) => this.setAgentBusy(busy),
      context: () => {
        const w = this.current;
        return w.file ? { file: w.file, items: w.selectionIds?.() || [] } : null;
      },
      view: () => {
        const w = this.current;
        const kind = ({ sch: "schematic", pcb: "pcb", "3d": "3d" } as const)[w.id as "sch" | "pcb" | "3d"];
        const v = kind && w.file ? w.viewState?.() : null;
        return v ? { file: w.file, kind, ...v } : null;
      },
      outline: () => this.current.outline?.() ?? null,
      mentionIds: (kind, name) => this.current.mentionIds?.(kind, name) ?? null,
      open: (file) => this.openFile(file),
      toast: (t, bad) => this.toast(t, bad),
      edited: () => void this.current.load(true),
      datasheet: (part, page) => this.openDatasheet(part, page),
      openPartGen: (draft, origin) => {
        this.activate("lib");
        (this.ws.lib as LibWorkspace).openDraft(draft, origin);
      },
      openDiagram: (source) => void this.saveChatDiagram(source),
      findings: () => {
        const f = this.bottom.findings();
        return f.errors + f.warnings ? f : null;
      },
      openSimResult: (id) => {
        this.activate("sim");
        void (this.ws.sim as SimWorkspace).showResult(id);
      },
    });
    $("#bt-checks").addEventListener("findings", () => this.chat.contextChanged());
    this.welcome = new Welcome($("#welcome"), {
      current: () => this.info ? { name: this.info.project, path: this.info.path } : null,
      hasProject: () => !needsCard(this.info?.files ?? [], this.info?.legacy_schematic),
      chat: (text) => this.chat.start(text),
      toast: (t, bad) => this.toast(t, bad),
      boardRepo: () => this.boardRepo.open(),
    });
    this.boardRepo = new BoardRepoView($("#boardrepo"), {
      showDocument: (kind, doc, label, back) => this.showBoardRepoDocument(kind, doc, label, back),
      endDocument: () => this.previewState(null, [], ""),
      openClone: reloadIntoProject,
      toast: (t, bad) => this.toast(t, bad),
    });
    this.fpBrowser = new FootprintBrowser(document.body);
    this.foreign = new ForeignImportDialog(document.body, { toast: (t, bad) => this.toast(t, bad) });
    this.share = new ShareUi(document.body, $("#share-strip"), $("#share-btn"), {
      toast: (t, bad) => this.toast(t, bad),
      viewport: () => {
        const w = this.current as { id: string; file: string; editor?: { vp: { toWorld(x: number, y: number): Pt }; pointer?: { world: Pt } | null; canvas?: HTMLCanvasElement } };
        const ed = w.editor;
        if ((w.id !== "sch" && w.id !== "pcb") || !w.file || !ed) return null;
        const canvas = document.querySelector<HTMLCanvasElement>(`[data-ws="${w.id}"] canvas`);
        if (!canvas || !canvas.clientWidth) return null;
        const a = ed.vp.toWorld(0, 0);
        const b = ed.vp.toWorld(canvas.clientWidth, canvas.clientHeight);
        return { ws: w.id, file: w.file, at: ed.pointer?.world ?? null, box: [a[0], a[1], b[0], b[1]] };
      },
      show: (ws, file, box) => {
        const w = this.ws[ws] as unknown as { file: string; editor: { vp: { scale: number; ox: number; oy: number }; redraw(): void } };
        if (this.current.id !== ws) this.activate(ws);
        if (w.file !== file) {
          void this.ws[ws].setFile(file);
          return;                                   // the next presence tick sets the view
        }
        const canvas = document.querySelector<HTMLCanvasElement>(`[data-ws="${ws}"] canvas`);
        if (!canvas || !canvas.clientWidth) return;
        // show the same world box: fit it, keep its centre in the middle
        const scale = Math.min(canvas.clientWidth / Math.max(box[2] - box[0], 0.1), canvas.clientHeight / Math.max(box[3] - box[1], 0.1));
        w.editor.vp.scale = scale;
        w.editor.vp.ox = canvas.clientWidth / 2 - ((box[0] + box[2]) / 2) * scale;
        w.editor.vp.oy = canvas.clientHeight / 2 - ((box[1] + box[3]) / 2) * scale;
        this.zoom(scale);
        w.editor.redraw();
      },
    });
    this.recovery = new RecoveryDialog(document.body, {
      toast: (t, bad) => this.toast(t, bad),
      restore: async (d) => {
        if (d.kind === "sim") {
          this.activate("sim");
          return (this.ws.sim as SimWorkspace).restoreDraft(d.name, String((d.data as { text?: string } | null)?.text ?? ""));
        }
        if (d.kind === "symbol" || d.kind === "footprint") {
          this.activate("lib");
          return (this.ws.lib as LibWorkspace).restoreDraft(d.kind, d.data);
        }
        return false;
      },
    });
    this.settings = new SettingsDialog(document.body, {
      toast: (t, bad) => this.toast(t, bad),
      saved: () => void this.chat.refresh(),
      previewClosed: () => { location.href = `${location.pathname}?view=${encodeURIComponent(this.current.id)}`; },
    });
    this.bom = new BomDialog(document.body, {
      doc: () => sch.doc,
      show: (ref) => {
        this.activate("sch");
        sch.find(ref);
      },
      toast: (t, bad) => this.toast(t, bad),
      edit: async (cmds, label) => (await sch.commit(cmds, label)) !== null,
    });
    this.fab = new FabDialog(document.body, {
      board: () => this.ws.pcb.file || this.files("pcb")[0]?.path || "",
      toast: (t, bad) => this.toast(t, bad),
      revealZone: (uuid) => void this.reveal({ kind: "zone", file: this.ws.pcb.file || this.files("pcb")[0]?.path || "", label: "zone", detail: "", uuid, score: 0 }),
      showLayersOverBoard: (jobId, layers) => {
        this.activate("pcb");
        (this.ws.pcb as PcbWorkspace).showGerber(jobId, layers);
      },
    });
    const pcb = this.ws.pcb as PcbWorkspace;
    this.fabQuote = new FabQuote(document.body, {
      board: () => pcb.file || this.files("pcb")[0]?.path || "",
      toast: (t, bad) => this.toast(t, bad),
    });
    this.boardSync = new BoardSyncDialog(document.body, {
      board: () => pcb.file || this.files("pcb")[0]?.path || "",
      schematic: () => sch.file || this.files("sch")[0]?.path || "",
      created: async (file) => {
        await this.loadProject();
        await pcb.setFile(file);
        this.activate("pcb");
      },
      update: async (opts) => {
        if (!pcb.file) await pcb.setFile(this.files("pcb")[0]?.path || "");
        this.activate("pcb"); // first: the update's status line and focus land on the board
        return pcb.updateFromSchematic(opts);
      },
      editSchematic: async (file, cmds, label) => {
        if (sch.file === file) return (await sch.commit(cmds, label)) !== null;
        try {
          await sendCommands("sch", file, cmds);
          return true;
        } catch (err) {
          this.toast(`edit failed: ${err instanceof Error ? err.message : err}`, true);
          return false;
        }
      },
      toast: (t, bad) => this.toast(t, bad),
    }, this.fpBrowser);
    decorateToolbars(document);
    this.menu = new CommandMenu($("#menu-btn"), $("#menu"), () => this.commands(), () => this.refreshQuoteEntry());
    this.bind();
    this.bindDock();
  }

  // ---- cross-probing (KiCad: select in one editor, the other follows) ---- //

  probe(from: WsId, p: Probe): void {
    if (this.probing || (from !== "sch" && from !== "pcb")) return;
    if (!p.refs.length && !p.net) return;
    this.probing = true;
    try {
      this.ws[from === "sch" ? "pcb" : "sch"].crossProbe?.(p, true);
    } finally {
      this.probing = false;
    }
  }

  alignModel(ref: string): void {
    this.activate("3d");
    this.view3d.alignModel(ref);
  }

  showIn(target: "sch" | "pcb", p: Probe): void {
    this.probing = true;
    let found = false;
    try {
      found = this.ws[target].crossProbe?.(p, true) ?? false;
    } finally {
      this.probing = false;
    }
    if (!found) {
      this.toast(`${p.refs.join(", ") || p.net} is not in the ${target === "pcb" ? "board — run Update PCB (F8)" : "open sheet"}`, true);
      return;
    }
    this.activate(target);
  }

  /** Open the datasheet of a part (mpn or LCSC code) at a page in a tab inside the app, or focus the tab it has. */
  openDatasheet(part: string, page: unknown = 1, opts: { label?: string; url?: string } = {}): void {
    void this.datasheet.open(part, page, opts);
  }

  askAgent(text: string, opts?: { newThread?: boolean }): boolean {
    return this.chat.ask(text, opts);
  }

  /** The hidden file picker behind "Import schematic PDF…". */
  private pdfInput = (() => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".pdf,application/pdf";
    input.hidden = true;
    input.addEventListener("change", () => {
      const file = input.files?.[0];
      input.value = ""; // the same file can be picked again
      if (file) void this.rebuildFromPdf(file);
    });
    document.body.appendChild(input);
    return input;
  })();

  /** Rebuild a schematic from a PDF: choose the page, then hand the file to the agent's rebuild-pdf skill. */
  private async rebuildFromPdf(file: File): Promise<void> {
    try {
      const { pickPdfPage } = await import("./pdfPagePicker");
      const choice = await pickPdfPage(file, $("#menu-btn"));
      if (!choice) return;
      const multi = choice.pages > 1;
      const text = `Rebuild the schematic from ${multi ? `page ${choice.page} of ` : ""}${file.name}.`;
      const lowConfidence = () =>
        this.toast(`${multi ? `Page ${choice.page}` : "This PDF"} has no text layer: the rebuild reads it as an image, so the result will be low confidence.`);
      // the toast waits for onSent: a rejected or failed upload keeps its own toast
      this.chat.ask(text, { newThread: true, files: [file], skill: "rebuild-pdf", onSent: choice.hasText ? undefined : lowConfidence });
    } catch (err) {
      this.toast(`${file.name}: ${err instanceof Error ? err.message : String(err)}`, true);
    }
  }

  /** Live agent activity: strip in the header, glow/ring in the workspace. */
  private agentTimer = 0;
  private agentActivity(row: AgentActivity): void {
    const shown = datasheetFromActivity(row); // the agent shows a datasheet page (only on request)
    if (shown) this.openDatasheet(shown.part, shown.page);
    void openPartGenFromActivity(row, {
      showGenerator: () => {
        this.activate("lib");
        (this.ws.lib as LibWorkspace).setMode("gen");
      },
      fetch: partGenStatus,
      load: (draft, origin) => (this.ws.lib as LibWorkspace).openDraft(draft, origin),
    });
    clearTimeout(this.agentTimer);
    if (row.idle) {
      this.agentLabel = "";
      this.agentBusy = false; // the turn ended; the chat state confirms it
      this.showAgentChip();
      this.presence.agentIdle();
      return;
    }
    this.agentLabel = row.label || row.tool || "working";
    this.showAgentChip(true);
    const target = resolvePlace(row.place, this.uiState(), row.label || row.tool || "working");
    this.presence.agentPointer(this.spotOf(target, row), target.tag, target.kind === "control" ? () => void this.followNav(target.nav) : undefined);
    this.agentTimer = window.setTimeout(() => {
      this.agentLabel = "";                   // no event for a while: the chip falls back to the turn state
      this.showAgentChip();
      this.presence.agentIdle();
    }, 12_000);
  }

  private agentBusy = false;
  private agentLabel = "";

  /** The chip next to "live": always there, and it says whether the agent works or is idle. */
  private showAgentChip(active = this.agentBusy): void {
    const el = $("#agent-strip");
    const span = el.querySelector("span") as HTMLElement | null;
    el.hidden = false;
    if (active) delete el.dataset.idle;
    else el.dataset.idle = "1";
    const text = active ? `agent: ${this.agentLabel || "working"}` : "agent idle";
    if (span && span.textContent !== text) span.textContent = text;
    el.title = active ? "The in-app agent is working" : "The in-app agent is idle";
  }

  /** From the chat state: a turn runs in some thread, or none does. */
  private setAgentBusy(busy: boolean): void {
    if (busy === this.agentBusy && !$("#agent-strip").hidden) return;
    this.agentBusy = busy;
    this.presence.setAgentRunning(busy);
    this.showAgentChip(busy || !!this.agentLabel);
  }

  /** What the placement rules need to know about the screen right now. */
  private uiState(): UiState {
    const shown = (sel: string) => (document.querySelector<HTMLElement>(sel)?.getClientRects().length ?? 0) > 0;
    const ui: UiState = { view: this.current.id, files: { sch: this.ws.sch.file, pcb: this.ws.pcb.file, sim: this.ws.sim.file }, panes: {}, dialogs: {} };
    for (const [name, spec] of Object.entries(PANES)) {
      const open = spec.el.startsWith("#views") ? ui.view === name : shown(paneSel(spec.el, ui.view));
      if (["bom", "fab", "board-setup"].includes(name)) ui.dialogs[name] = open;
      else ui.panes[name] = open ? "open" : "closed";
    }
    return ui;
  }

  /** Where the pointer goes for a resolved place; null keeps its position. */
  private spotOf(t: PlaceTarget, row: AgentActivity): AgentSpot | null {
    // a hidden element has no box: keep the position rather than glide to (0,0)
    const rect = (sel: string) => () => {
      const el = document.querySelector(sel);
      return el && el.getClientRects().length ? el.getBoundingClientRect() : null;
    };
    if (t.kind === "keep") return null;
    if (t.kind !== "canvas") return { el: rect(t.selector) };
    const ws = this.ws[t.view as WsId];
    return {
      at: () => {
        if (!ws || ws !== this.current) return null;
        const p = t.at ?? (t.ids ? ws.itemsAt?.(t.ids) : null) ?? row.at ?? null;
        const s = p && ws.toScreen(p);
        const box = $("#stage").getBoundingClientRect();
        // off the visible canvas: fall back to the view tab
        return s && s[0] >= 0 && s[1] >= 0 && s[0] <= box.width && s[1] <= box.height ? s : null;
      },
      el: rect(`#views [data-view=${t.view}]`),
    };
  }

  /** The tag was clicked: go where the agent is working. Only a click ever gets here. */
  private async followNav(nav: Nav | null): Promise<void> {
    if (!nav) return;
    if (nav.kind === "pane") {
      // Checks: the opener is Run ERC/DRC, which would start a run; only bring results back
      if (nav.pane === "checks") return this.current.reopenChecks?.();
      const opener = PANES[nav.pane]?.opener;
      if (opener) document.querySelector<HTMLElement>(paneSel(opener, this.current.id))?.click();
      return;
    }
    const ws = this.ws[nav.view as WsId];
    if (!ws) return;
    this.previewState(null, [], "");
    this.activate(ws.id);
    if (nav.file && nav.file !== ws.file) await ws.setFile(nav.file);
    const at = nav.at ?? (nav.ids ? ws.itemsAt?.(nav.ids) : null);
    if (at) ws.revealAt?.(at);
  }

  outlineChanged(): void {
    this.nav?.render();
  }

  updatePcb(): void {
    this.boardSync.open();
  }

  pickFootprint(o: { title: string; current?: string; filters?: string[]; pins?: number; targets?: string[] }): Promise<string | null> {
    return this.fpBrowser.pick(o);
  }

  // ---- dock: Properties / Parts / Agent / History share one column beside the canvas -- //

  /** The Properties tab folds the column away; remembered per workspace. */
  private propsFolded(ws: WsId): boolean {
    try {
      const v = localStorage.getItem(`netloom.panel.${ws}`);
      if (v !== null) return v === "1";
    } catch {
      // storage blocked: fall through to the default
    }
    return window.innerWidth <= NARROW;
  }

  private foldProps(ws: WsId, folded: boolean): void {
    try {
      localStorage.setItem(`netloom.panel.${ws}`, folded ? "1" : "");
    } catch {
      // not remembered
    }
  }

  private dockHandle!: { refresh(): void };

  private syncDock(): void {
    const id = this.current.id;
    const hasProps = !!document.querySelector(`[data-ws="${id}"] .dock-col`);
    const tab = this.chat.isOpen ? "chat" : this.parts.isOpen ? "parts" : "props";
    const open = tab !== "props" || (hasProps && !this.propsFolded(id));
    $("#stage").classList.toggle("dock-closed", !open);
    $("#dock-resize").hidden = !open;
    this.dockHandle.refresh();
    const mark = (sel: string, on: boolean) => {
      const b = $<HTMLButtonElement>(sel);
      b.classList.toggle("sel", on);
      b.setAttribute("aria-pressed", String(on));
    };
    mark("#dock-props", tab === "props" && open);
    mark("#parts-btn", tab === "parts");
    mark("#chat-btn", tab === "chat");
    $<HTMLButtonElement>("#dock-props").disabled = !hasProps;
  }

  /** Read-only check of the fab package, once per menu open; redraws only if the entry changed. */
  private refreshQuoteEntry(): void {
    const before = JSON.stringify(this.fabQuote.entry());
    void this.fabQuote.refresh().then(() => {
      if (JSON.stringify(this.fabQuote.entry()) !== before) this.menu.rerender();
    });
  }

  /** The command menu: each entry presses the control that already does it. */
  private commands(): MenuGroup[] {
    const press = (sel: string) => () => $<HTMLElement>(sel)?.click();
    const sch = (sel: string) => () => {
      this.activate("sch");
      $<HTMLElement>(`[data-ws="sch"] ${sel}`)?.click();
    };
    const pcb = (sel: string) => () => {
      this.activate("pcb");
      $<HTMLElement>(`[data-ws="pcb"] ${sel}`)?.click();
    };
    const quote = this.fabQuote.entry();
    const noSch = this.files("sch").length === 0;
    const mod = isMacPlatform() ? "⌘" : "Ctrl+";
    return [
      { title: "Home", items: [
        { label: "Home: projects and examples", run: () => this.welcome.show() },
        { label: "New project", run: () => this.welcome.show(true) },
      ] },
      { title: "View", items: [
        { label: "Schematic", key: "1", run: () => this.activate("sch") },
        { label: "PCB", key: "2", run: () => this.activate("pcb") },
        { label: "3D", key: "3", run: () => this.activate("3d") },
        { label: "Simulation", key: "4", run: () => this.activate("sim") },
        { label: "Library (part generator, symbol and footprint editor)", key: "5", run: () => this.activate("lib") },
        { label: "Diagrams (Mermaid)", run: () => this.activate("diagram") },
        { label: "Fit to window", key: "F", run: () => this.current.fit() },
        { label: "Project pane", run: () => this.nav.toggle() },
        { label: "Properties", run: press("#dock-props") },
        { label: "Agent", key: "C", run: () => this.chat.toggle() },
        { label: "New chat", key: isMacPlatform() ? "⌘⇧O" : "Ctrl+Shift+O", run: () => this.chat.newChat() },
        { label: "Version history and git", run: () => this.history.toggle() },
        { label: "Checks (ERC, DRC, review)", run: () => this.bottom.toggle("checks") },
        { label: "Log", run: () => this.bottom.toggle("log") },
        { label: "Agent activity", run: () => this.bottom.toggle("activity") },
      ] },
      { title: "Edit", items: [
        { label: "Undo", key: `${mod}Z`, run: () => this.current.undo?.() },
        { label: "Redo", key: `⇧${mod}Z`, run: () => this.current.redo?.() },
        { label: "Find part, value or net", key: ["/", findLabel(isMacPlatform())], run: () => this.focusFind() },
      ] },
      { title: "Place in schematic", items: [
        { label: "Part from the libraries", key: "A", run: () => { this.activate("sch"); this.parts.open(); } },
        { label: "Wire", key: "W", run: sch('[data-tool="wire"]') },
        { label: "Net label", key: "L", run: sch('[data-tool="label"]') },
        { label: "Global label", key: "G", run: sch('[data-tool="global"]') },
        { label: "Hierarchical label", key: "H", run: sch('[data-tool="hier"]') },
        { label: "No-connect flag", key: "Q", run: sch('[data-tool="no-connect"]') },
        { label: "Text", key: "T", run: sch('[data-tool="text"]') },
        { label: "Bus", key: "B", run: sch('[data-tool="bus"]') },
      ] },
      { title: "Route on the board", items: [
        { label: "Track", key: "X", run: pcb('[data-tool="route"]') },
        { label: "Via", key: "V", run: pcb('[data-tool="via"]') },
        { label: "Copper zone", key: "Z", run: pcb('[data-shape="zone"]') },
        { label: "Keep-out", key: "K", run: pcb('[data-shape="keepout"]') },
      ] },
      { title: "Export", items: [
        { label: "Export board as 3D (STEP)", run: () => this.export3d("step") },
        { label: "Export board as 3D (VRML)", run: () => this.export3d("vrml") },
        ...([["Export netlist (KiCad)", "kicadsexpr"], ["Export netlist (SPICE)", "spice"], ["Export netlist (KiCad XML)", "kicadxml"]] as const).map(([label, fmt]) =>
          ({ label, disabled: noSch, why: noSch ? "no schematic in the project" : undefined, run: () => void this.exportNetlist(fmt) })),
        ...this.renderEntries(),
        this.handoffEntry(),
      ] },
      { title: "Design", items: [
        { label: "Bill of materials", run: () => this.bom.open() },
        { label: "Fabrication output (Gerber, BOM, CPL)", run: () => this.fab.open() },
        { label: "Annotate parts", run: sch('[data-act="annotate"]') },
        { label: "Run ERC", run: sch('[data-act="erc"]') },
        { label: "Review the schematic", run: sch('[data-act="review"]') },
        { label: "Board setup (rules, net classes, stackup)", run: pcb('[data-act="board-setup"]') },
        { label: "Board outline (shape or DXF)", run: pcb('[data-act="outline"]') },
        { label: "Autoplace parts", run: pcb('[data-act="autoplace"]') },
        { label: "Autoplace options", run: pcb('[data-act="autoplace-opts"]') },
        { label: "Autorouter", run: pcb('[data-act="autoroute"]') },
        { label: "Run DRC", run: pcb('[data-act="drc"]') },
        { label: "Return-path check", run: pcb('[data-act="return-path"]') },
        { label: "Thermal estimate", run: pcb('[data-act="thermal"]') },
        { label: "Update PCB from schematic", key: "F8", run: () => this.updatePcb() },
        { label: "Refill zones", run: pcb('[data-act="refill"]') },
        { label: "Stitch vias...", run: pcb('[data-act="stitch"]') },
      ] },
      { title: "Tools", items: [
        { label: "Calculators", run: () => this.calculators.open() },
      ] },
      { title: "Outputs", items: [
        { label: "Send fab package to fab house quote…", disabled: quote.disabled, why: quote.reason, run: () => this.fabQuote.request() },
      ] },
      { title: "App", items: [
        { label: "Share this session on the local network", run: () => void this.share.open() },
        { label: "Import from EAGLE, Altium or EasyEDA", run: () => this.foreign.open() },
        { label: "Import schematic PDF…", ...(needsCard(this.info?.files ?? [], this.info?.legacy_schematic) ? { disabled: true, why: "Open a project first" } : {}), run: () => this.pdfInput.click() },
        { label: "Recover unsaved work", run: () => void this.recovery.check().then((n) => { if (!n) this.toast("nothing to recover: no autosaved draft is newer than its file"); }) },
        { label: "Settings", run: () => void this.settings.open() },
      ] },
    ];
  }

  /** The board open in the 3D or PCB view; elsewhere the PCB's (or the first board). */
  private export3d(format: ExportFormat): void {
    const w = this.current;
    const file = (w.id === "3d" || w.id === "pcb" ? w.file : "") || this.ws.pcb.file || this.ws["3d"].file || this.files("pcb")[0]?.path || "";
    this.activate("3d");
    void this.view3d.exportBoard(format, file);
  }

  /** Download the netlist of the schematic open in the Schematic view (none open: the server's root schematic). */
  private async exportNetlist(format: NetlistFormat): Promise<void> {
    try {
      const { blob, filename } = await fetchNetlist(format, this.ws.sch.file || undefined);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
      URL.revokeObjectURL(a.href);
      this.toast(`netlist saved as ${filename}`);
    } catch (err) {
      this.toast(err instanceof Error ? err.message : String(err), true);
    }
  }

  /** The four PDF / SVG entries: disabled with a reason when the project lacks the file. */
  /** A dialog or panel that covers the editor and owns its keys. */
  private dialogOpen(): boolean {
    return this.settings.isOpen || this.bom.isOpen || this.fabQuote.isOpen || this.boardSync.isOpen || this.fpBrowser.isOpen
      || this.dxfDialog.isOpen || this.calculators.isOpen || !!document.querySelector("#outline:not([hidden]), #stitch:not([hidden]), #board-setup:not([hidden]), #fab:not([hidden]), #pdf-page-picker");
  }

  /** Focus the find field with its text selected, ready to type over. */
  private focusFind(): void {
    const input = $<HTMLInputElement>("#find-input");
    input.focus();
    input.select();
  }

  /** The board open in the PCB or 3D view, else the first board, else the open or first schematic. */
  private handoffFile(): string {
    const w = this.current;
    return (w.id === "3d" || w.id === "pcb" ? w.file : "") || this.ws.pcb.file || this.ws["3d"].file || this.files("pcb")[0]?.path
      || (w.id === "sch" ? w.file : "") || this.ws.sch.file || this.files("sch")[0]?.path || "";
  }

  private handoffEntry(): MenuItem {
    const none = !this.files("pcb").length && !this.files("sch").length;
    const busy = this.handoffs.busy;
    return {
      label: `${HANDOFF_LABEL}…`,
      disabled: none || busy,
      why: none ? "the project has neither a board nor a schematic" : busy ? "a hand-off is already running" : "",
      run: () => {
        const file = this.handoffFile();
        if (file) void this.handoffs.start(file);
      },
    };
  }

  private renderEntries(): MenuItem[] {
    const kinds = [["schematic", "sch"], ["board", "pcb"]] as const;
    const entries = kinds.flatMap(([name, kind]) =>
      (["pdf", "svg"] as RenderFormat[]).map((format) => {
        const none = !this.files(kind).length;
        return {
          label: `Export ${name} as ${format.toUpperCase()}`,
          disabled: none,
          why: none ? `the project has no ${name}` : "",
          run: () => {
            const file = this.ws[kind].file || this.files(kind)[0]?.path || "";
            if (file) void this.renderExports.start(file, format);
          },
        };
      }),
    );
    const noBoard = !this.files("pcb").length;
    entries.push({
      label: "Export board as DXF",
      disabled: noBoard,
      why: noBoard ? "the project has no board" : "",
      run: () => {
        const file = this.ws.pcb.file || this.files("pcb")[0]?.path || "";
        if (file) this.dxfDialog.open(file);
      },
    });
    return entries;
  }

  private calculators = new CalculatorsDialog(document.body);
  private dxfDialog = new DxfExportDialog((file, format, dxf) => void this.renderExports.start(file, format, dxf));

  private bindDock(): void {
    $("#dock-props").addEventListener("click", () => {
      if (this.chat.isOpen || this.parts.isOpen) {
        // back from Parts or the Agent: show the properties, whatever was folded
        this.chat.close();
        this.parts.close();
        this.foldProps(this.current.id, false);
      } else this.foldProps(this.current.id, !this.propsFolded(this.current.id));
      this.syncDock();
    });
    // Parts and the Agent open from many places (keys, welcome, tools):
    // follow their visibility instead of every call site. One of them at a time.
    const drawers: [string, { isOpen: boolean; close(): void }][] = [["#chat", this.chat], ["#parts", this.parts]];
    for (const [sel] of drawers) {
      const el = $(sel);
      new MutationObserver(() => {
        if (!el.hidden) for (const [other, panel] of drawers) if (other !== sel && panel.isOpen) panel.close();
        this.syncDock();
      }).observe(el, { attributes: true, attributeFilter: ["hidden"] });
    }
    this.syncDock();
  }

  // ---- AppContext ------------------------------------------------------- //

  toast(text: string, bad = false): void {
    // the refusal of an edit in a preview is already shown; the workspace's own error line must not hide it
    if (bad && this.refused.text && text !== this.refused.text && Date.now() - this.refused.at < 800) return;
    this.logPanel.add(text, bad);
    const el = $("#toast");
    el.classList.remove("refused");
    el.textContent = text;
    el.classList.toggle("bad", bad);
    el.hidden = false;
    clearTimeout(this.toastTimer);
    this.toastTimer = window.setTimeout(() => (el.hidden = true), bad ? 6000 : 2400);
  }

  status(text: string): void {
    $("#st-hint").textContent = text || this.hint();
  }

  meta(ws: WsId, info: string, rev: string): void {
    this.metas.set(ws, [info, rev]);
    if (ws === this.current.id) {
      this.showMeta();
      // a workspace (re)loaded a file: picker, URL and the pane follow it
      if (this.current.fileKind) this.renderFilePicker();
      const url = new URL(location.href);
      if (this.current.file) url.searchParams.set("file", this.current.file);
      history.replaceState(null, "", url);
    }
    this.nav?.render();
    this.history?.changed();
    this.chat?.contextChanged();
  }

  /** Jump to a search hit: its file in its workspace, then the item. */
  async reveal(hit: SearchHit): Promise<void> {
    const target: WsId = hit.file.endsWith(".kicad_pcb") ? "pcb" : "sch";
    const ws = this.ws[target];
    this.activate(target);
    if (ws.file !== hit.file) await ws.setFile(hit.file);
    ws.reveal?.(hit);
    this.status(`${hit.kind} ${hit.label} in ${hit.file}`);
  }

  /** Open a project file in the workspace it belongs to (project pane, chat). */
  /** Read-only view of another state of the open file (history version, commit); null ends it. */
  private diffSeq = 0;

  private previewState(doc: unknown | null, marks: string[] | DiffMarks, label: string, restore?: () => void): void {
    const bar = $("#preview-bar");
    const w = this.current;
    // whatever replaces or ends a BoardRepo preview brings its view back
    const boardRepoBack = this.boardRepoBack;
    this.boardRepoBack = null;
    boardRepoBack?.();
    if (!doc || !w.preview) {
      for (const ws of Object.values(this.ws)) ws.preview?.(null);
      bar.hidden = true;
      return;
    }
    try {
      w.preview(doc, marks);
    } catch (err) {
      // a failed preview must not leave the workspace read-only
      for (const ws of Object.values(this.ws)) ws.preview?.(null);
      bar.hidden = true;
      this.toast(`could not show this version: ${err instanceof Error ? err.message : err}`, true);
      return;
    }
    bar.hidden = false;
    bar.innerHTML = `<span class="pv-tag">Read-only</span><span class="pv-text"></span>${Array.isArray(marks) ? "" : `<span class="pv-legend" aria-label="Legend"><span class="pv-key pv-added">added</span><span class="pv-key pv-changed">changed</span><span class="pv-key pv-removed">removed</span></span>`}${restore ? '<button class="btn small" data-pv="restore">Restore this version</button>' : ""}<button class="btn small primary" data-pv="back">Back to the current file</button>`;
    bar.querySelector(".pv-text")!.textContent = label;
    bar.querySelector("[data-pv=back]")!.addEventListener("click", () => this.previewState(null, [], ""));
    bar.querySelector("[data-pv=restore]")?.addEventListener("click", () => restore?.());
  }

  /** A file of a BoardRepo preview, read-only through the same path as a history preview. */
  private showBoardRepoDocument(kind: "sch" | "pcb", doc: unknown, label: string, back: () => void): void {
    this.previewState(null, [], "");
    this.activate(kind);
    this.previewState(doc, [], label);
    const bar = $("#preview-bar");
    if (bar.hidden) { back(); return; } // the document could not be shown: nothing stays read-only
    bar.querySelector("[data-pv=back]")!.textContent = "Back to the BoardRepo preview";
    this.boardRepoBack = back;
  }

  /** The diff view: open the workspace of `file` (a file gone from the project only switches workspace), then show `doc` read-only with the marks. */
  private async showDiff(file: string, doc: unknown, marks: DiffMarks, label: string): Promise<void> {
    const mine = ++this.diffSeq;
    this.previewState(null, [], "");
    try {
      this.activate(marks.kind);
      // the file list may be stale (the file was deleted a moment ago): a gone file must not be opened as the live file
      await this.loadProject().catch(() => undefined);
      if (this.projectFiles.some((f) => f.path === file)) await this.ws[marks.kind].setFile(file);
    } catch (err) {
      this.previewState(null, [], "");
      this.toast(`could not show this version: ${err instanceof Error ? err.message : err}`, true);
      return;
    }
    if (mine !== this.diffSeq) return; // a newer diff was opened while the file was loading: it wins
    this.previewState(doc, marks, label);
  }

  /** Open the diagram view on exactly this file (docs/diagrams/<name>.mmd). */
  openDiagram(file: string): void {
    this.previewState(null, [], "");
    this.activate("diagram");
    void this.ws.diagram.setFile(file);
  }

  /** "Open as a tab" on a chat diagram: create docs/diagrams/<title>.mmd with exactly this source and show it. */
  private async saveChatDiagram(source: string): Promise<void> {
    try {
      this.openDiagram(await createDiagram(diagramName(source), source));
    } catch (err) {
      this.toast(`The diagram could not be saved: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  openFile(file: string): void {
    this.fileViewer.close();
    if (file.endsWith(".mmd")) return this.openDiagram(file);
    if (file.endsWith(".assembly.json")) {
      this.activate("asm");
      void this.ws.asm.setFile(file);
      return;
    }
    this.previewState(null, [], "");
    const simFile = file.startsWith("sim/") || /\.(cir|sp|spice|net)$/i.test(file);
    const target: WsId = file.endsWith(".kicad_pcb") ? "pcb" : simFile ? "sim" : "sch";
    this.activate(target);
    void this.ws[target].setFile(file);
  }

  private showMeta(): void {
    const [info, rev] = this.metas.get(this.current.id) || ["—", ""];
    $("#st-info").textContent = info;
    $("#st-rev").textContent = rev ? `rev ${rev}` : "";
  }

  cursor(p: Pt | null): void {
    $("#st-cursor").textContent = p ? `x ${p[0].toFixed(2)}  y ${p[1].toFixed(2)} mm` : "x — y —";
    this.presence.tick();
  }

  zoom(s: number): void {
    $("#st-zoom").textContent = `${Math.round(s * 25)}%`;
    this.presence.tick();
  }

  files(kind: "sch" | "pcb"): ProjectFile[] {
    return this.projectFiles.filter((f) => f.kind === kind);
  }

  openParts(): void {
    this.parts.open();
  }

  agentChange(actor: string, file: string, summary: string, focus: Box | null, jump: () => void): void {
    const center: Pt | null = focus ? [(focus[0] + focus[2]) / 2, (focus[1] + focus[3]) / 2] : null;
    if (center) this.presence.flyTo(actor, file, center, summary.length > 48 ? summary.slice(0, 47) + "…" : summary);
    // Undo only on edits that are on the server's ledger; an outside save (KiCad, History restore) is not
    this.logPanel.add(`${actor}: ${summary} (${file})`, false, { file, undoable: actor !== "external" && !/^(undo|redo)\b/i.test(summary) });
    this.presence.log(actor, `${summary} (${file})`, () => {
      const target = file.endsWith(".kicad_pcb") ? "pcb" : this.ws.sim.file === file ? "sim" : "sch";
      this.activate(target);
      jump();
    });
  }

  askText(screen: Pt, placeholder: string): Promise<string | null> {
    return new Promise((resolve) => {
      const box = $("#ask");
      const input = box.querySelector("input") as HTMLInputElement;
      box.style.left = `${screen[0]}px`;
      box.style.top = `${screen[1]}px`;
      input.value = "";
      input.placeholder = placeholder;
      box.hidden = false;
      let finished = false;
      const done = (v: string | null) => {
        if (finished) return;
        finished = true;
        box.hidden = true;
        input.removeEventListener("keydown", onKey);
        input.removeEventListener("blur", onBlur);
        resolve(v && v.trim() ? v.trim() : null);
      };
      const onKey = (e: KeyboardEvent) => {
        if (e.key === "Enter") done(input.value);
        if (e.key === "Escape") done(null);
        e.stopPropagation();
      };
      const onBlur = () => done(null);
      input.addEventListener("keydown", onKey);
      // tools ask on pointerdown; the mousedown that follows would blur the
      // input again, so focus (and start listening for blur) after it
      setTimeout(() => {
        if (finished) return;
        input.focus();
        input.addEventListener("blur", onBlur);
      }, 0);
    });
  }

  activate(id: WsId): void {
    const next = this.ws[id];
    if (next !== this.current) {
      this.current.hide();
      this.current = next;
    }
    document.querySelectorAll<HTMLButtonElement>("#views [data-view]").forEach((b) => b.classList.toggle("sel", b.dataset.view === id));
    this.renderFilePicker();
    next.show();
    this.showMeta();
    this.status("");
    const url = new URL(location.href);
    url.searchParams.set("view", id);
    history.replaceState(null, "", url);
    this.presence.tick();
    this.nav?.render();
    this.history?.changed();
    this.chat?.contextChanged();
    this.syncDock();
    this.bottom.setView(id);
    this.placeZoom();
  }

  /** The zoom pill sits on the canvas of the workspace in front; views without a zoom have none. */
  private placeZoom(): void {
    const pill = $("#zoomctl");
    const id = this.current.id;
    const host = id === "sch" || id === "pcb" ? $(`[data-ws="${id}"]`) : id === "sim" ? $('[data-ws="sim"] .sim-stage') : null;
    pill.hidden = !host;
    if (!host) return;
    if (pill.parentElement !== host) host.appendChild(pill);
    const scale = (this.current as { editor?: { vp?: { scale?: number } } }).editor?.vp?.scale;
    if (scale) this.zoom(scale); // the pill shows this view's zoom, not the one left behind
  }

  // ---- shell -------------------------------------------------------------- //

  private hint(): string {
    switch (this.current.id) {
      case "sch":
        return "drag: move, R rotate, ⌫ delete, W wire, L label, A add part, ⌘Z undo, F fit";
      case "pcb":
        return "drag: move, R rotate, F flip, X route, V via, PgUp/PgDn outer layer, +/- next layer, ⌘Z undo";
      case "3d":
        return "drag: orbit, right-drag: pan, wheel: zoom, T/B top/bottom";
      case "diagram":
        return "Mermaid source left, live preview right — Save writes docs/diagrams/<name>.mmd";
      case "asm":
        return "click a board to select it, drag it to move it; G move, R rotate; drag empty space: orbit, T top, I iso, F fit";
      case "lib":
        return "part generator, symbol editor, footprint editor: parts are saved to local-parts/";
      default:
        return "palette: add part, W wire, P probe, G ground, R rotate, ⌘⏎ run, drag plot: zoom";
    }
  }

  private renderFilePicker(): void {
    const sel = $<HTMLSelectElement>("#file");
    const kind = this.current.fileKind;
    sel.hidden = !kind;
    if (!kind) return;
    const files = this.files(kind);
    sel.replaceChildren(...files.map((f) => new Option(f.path, f.path)));
    if (this.current.file) sel.value = this.current.file;
  }

  reloadProject(): Promise<void> {
    return this.loadProject();
  }

  /** The "Cloned from owner/board v1" link next to the project label; hidden when the project has no origin. */
  private showOrigin(info: ProjectInfo): void {
    const a = $<HTMLAnchorElement>("#project-origin");
    const view = originView(info.cloned_from);
    a.hidden = !view;
    if (!view) return;
    a.href = view.href;
    a.title = view.label;
    a.setAttribute("aria-label", view.label);
    (a.querySelector(".origin-board") as HTMLElement).textContent = view.board;
  }

  private async loadProject(): Promise<void> {
    const info = await fetchProject();
    this.info = info;
    this.projectFiles = info.files;
    $("#project").textContent = info.project;
    this.showOrigin(info);
    this.applyPreview(info);
    const view = schematicView(info);
    this.schWs.setLegacy(view.mode === "legacy" ? view.path : null);
    document.title = `${info.project} - Netloom`;
    this.renderFilePicker();
    this.nav.render();
    this.datasheet.restore(); // the datasheet tabs of this project
    this.history.changed();
  }

  private onChanged(ev: DocChanged): void {
    void this.loadProject().catch(() => undefined);
    // the server's Undo takes back the newest edit of the file, whoever made it:
    // once anything lands on the file, older Log lines can no longer promise their own edit
    this.logPanel.invalidate(ev.file);
    for (const w of Object.values(this.ws)) w.onChanged(ev);
  }

  private setLive(live: boolean): void {
    this.live = live;
    const chip = $("#live");
    const readonly = live && this.previewing;
    chip.className = `chip mono ${readonly ? "readonly" : live ? "live" : "down"}`;
    chip.lastElementChild!.textContent = readonly ? "read-only" : live ? "live" : "offline";
  }

  private previewing = false;
  private previewShown: BoardRepoShown | null = null;
  private cloneDialog = new CloneDialog({
    roots: async () => (await listProjects()).roots ?? [],
    clone: (body) => boardRepoCloneCached(body),
    // the server now has the new project open: load it the way every project switch does
    cloned: () => { location.href = `${location.pathname}?view=${encodeURIComponent(this.current.id)}`; },
  });
  private live = false;
  private refused = { text: "", at: 0 };

  /** The open project is a BoardRepo preview (or no longer is): banner, read-only tools, no drafts. */
  private applyPreview(info: ProjectInfo): void {
    const shown = previewOf(info);
    this.previewing = !!shown;
    this.previewShown = shown;
    setDraftsPaused(this.previewing);
    const banner = $("#boardrepo-preview");
    banner.hidden = !shown;
    document.body.classList.toggle("previewing", !!shown);
    if (shown) banner.querySelector(".pb-main")!.textContent = bannerText(shown);
    setEditingDisabled(document, !!shown);
    this.nav.setPreview(shown);
    if (this.live) this.setLive(true);
  }

  /** The server refused an edit because the project is a preview: say so in its words. */
  private onRefused(text: string): void {
    this.refused = { text, at: Date.now() };
    this.toast(text);
    $("#toast").classList.add("refused");
  }

  private async closePreview(): Promise<void> {
    try {
      await boardRepoPreviewClose();
      location.href = `${location.pathname}?view=${encodeURIComponent(this.current.id)}`;
    } catch (err) {
      this.toast(`close preview: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private bind(): void {
    document.addEventListener("click", (e) => {
      if (!blocksClick(e.target)) return;
      e.preventDefault();
      e.stopPropagation();
    }, true);
    window.addEventListener(PREVIEW_REFUSED, (e) => this.onRefused((e as CustomEvent<string>).detail));
    $("#boardrepo-preview").addEventListener("click", (e) => {
      const act = (e.target as HTMLElement).closest<HTMLElement>("[data-pb]")?.dataset.pb;
      if (act === "close") void this.closePreview();
      else if (act === "clone" && this.previewShown) void this.cloneDialog.open(this.previewShown);
    });
    document.querySelectorAll<HTMLButtonElement>("#views [data-view]").forEach((b) =>
      b.addEventListener("click", () => this.activate(b.dataset.view as WsId)),
    );
    $<HTMLSelectElement>("#file").addEventListener("change", (e) => void this.current.setFile((e.target as HTMLSelectElement).value));
    $("#fit").addEventListener("click", () => this.current.fit());
    $("#zoom-in").addEventListener("click", () => this.current.zoomBy?.(1.25));
    $("#zoom-out").addEventListener("click", () => this.current.zoomBy?.(0.8));
    $("#parts-btn").addEventListener("click", () => (this.parts.isOpen ? this.parts.close() : this.parts.open()));
    $("#chat-btn").addEventListener("click", () => this.chat.toggle());
    $("#nav-btn").addEventListener("click", () => this.nav.toggle());
    $("#brand").addEventListener("click", () => this.welcome.show());
    $("#settings-btn").addEventListener("click", () => void this.settings.open());
    // the button is an icon; its label names the mode for the tooltip and for screen readers
    const themeLabel = $("#theme span");
    const showTheme = (mode: keyof typeof THEME_LABEL) => {
      themeLabel.textContent = THEME_LABEL[mode];
      $("#theme").title = `Theme: ${THEME_LABEL[mode]} (click for auto, light or dark)`;
    };
    showTheme(themeMode());
    $("#theme").addEventListener("click", () => cycleThemeMode());
    // the dialog's theme choice reaches the button through the same listener
    onThemeChange(() => {
      showTheme(themeMode());
      Object.values(this.ws).forEach((w) => w.themeChanged());
    });
    // an import or reset of the canvas colours repaints the open canvases the same way
    onCustomThemeChange(() => Object.values(this.ws).forEach((w) => w.themeChanged()));
    new FindBox($<HTMLFormElement>("#find"), $<HTMLInputElement>("#find-input"), $("#find-results"), {
      currentFile: () => this.current.file,
      reveal: (hit) => this.reveal(hit),
      localFind: (q) => this.current.find(q),
      toast: (t, bad) => this.toast(t, bad),
      commands: () => this.commands().flatMap((g) => g.items.map((item) => ({ ...item, group: g.title }))),
    });
    $<HTMLInputElement>("#find-input").title = findTitle(isMacPlatform());
    // Find: from anywhere, text fields included; same dialog guard as New chat
    window.addEventListener("keydown", (e) => {
      if (!isFindKey(e, isMacPlatform())) return;
      if (this.dialogOpen()) return;
      e.preventDefault();
      this.focusFind();
    }, true);
    // New chat: captured before the composer (which stops its keys) sees it
    window.addEventListener("keydown", (e) => {
      if (!isNewChatKey(e, isMacPlatform())) return;
      if (this.dialogOpen()) return;
      e.preventDefault();
      this.chat.newChat();
    }, true);
    window.addEventListener("keydown", (e) => {
      if (isTyping(e)) {
        if (e.key === "Escape") {
          // Esc leaves a properties field as it was; the blur alone would save the half-typed value
          const field = e.target as HTMLInputElement;
          if (field.matches?.("input[value][data-prop], input[value][data-edit], input[value][data-field], input[value][data-title-field], input[value][data-page-width], input[value][data-page-height]")
            && field.type !== "checkbox") field.value = field.defaultValue;
          (e.target as HTMLElement).blur();
          // Esc in the parts search closes the drawer, not just the field
          if (this.parts.isOpen && (e.target as HTMLElement).closest("#parts")) this.parts.close();
        }
        // Cmd/Ctrl+Enter runs the simulation from a field; Cmd+X, Cmd+V and Cmd+A stay with the text
        if (this.current.id === "sim" && (e.metaKey || e.ctrlKey) && e.key === "Enter") this.current.key(e);
        return;
      }
      if (isActivating(e)) return; // Enter or Space on a focused button of the pane or top bar presses it
      // dialogs cover the editor: its keys stay out of it
      if (this.settings.isOpen || this.bom.isOpen || this.fabQuote.isOpen || this.dxfDialog.isOpen) return; // these dialogs own their keys
      if (this.calculators.isOpen) return;
      if (document.querySelector("#outline:not([hidden]), #stitch:not([hidden]), #board-setup:not([hidden]), #fab:not([hidden])")) return;
      if (this.boardSync.isOpen || this.fpBrowser.isOpen) {
        if (e.key === "Escape" && this.fpBrowser.isOpen) this.fpBrowser.cancel();
        else if (e.key === "Escape") this.boardSync.close();
        return;
      }
      if (e.key === "F8" && (this.current.id === "sch" || this.current.id === "pcb")) {
        e.preventDefault();
        this.updatePcb();
        return;
      }
      if (this.boardRepo.visible) {
        if (e.key === "Escape") this.boardRepo.close();
        return;
      }
      // the welcome covers the editor: its keys stay out of it
      if (this.welcome.isOpen) {
        if (e.key === "Escape") this.welcome.dismiss();
        return;
      }
      if ((e.metaKey || e.ctrlKey) && (e.key === "z" || e.key === "Z" || e.key === "y")) {
        e.preventDefault();
        if (e.shiftKey || e.key === "y") this.current.redo?.();
        else this.current.undo?.();
        return;
      }
      if (e.key === "Escape" && this.parts.isOpen) {
        this.parts.close();
        return;
      }
      if (e.key === "Escape" && this.chat.isOpen) {
        this.chat.close();
        return;
      }
      if (this.current.key(e)) {
        e.preventDefault();
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "f" || e.key === "F" || e.key === "Home") this.current.fit();
      else if (e.key === "/") {
        e.preventDefault();
        this.focusFind();
      } else if (e.key === "c" || e.key === "C") this.chat.toggle();
      else if (e.key === "1") this.activate("sch");
      else if (e.key === "2") this.activate("pcb");
      else if (e.key === "3") this.activate("3d");
      else if (e.key === "4") this.activate("sim");
      else if (e.key === "5") this.activate("lib");
    });
  }

  /** Read-only hook for end-to-end tests: where a world point (mm) of a
   * workspace is on screen, in client pixels (null: not visible). */
  private exposeTestHook(): void {
    (window as unknown as { __netloom: unknown }).__netloom = {
      client: (ws: WsId, p: Pt): Pt | null => {
        const s = this.ws[ws]?.toScreen(p);
        if (!s) return null;
        const r = $("#stage").getBoundingClientRect();
        return [s[0] + r.left, s[1] + r.top];
      },
      current: () => this.current.id,
      /** The document a workspace currently has on its canvas (null: none loaded). */
      canvasDoc: (ws: WsId): unknown => (this.ws[ws] as { doc?: unknown }).doc ?? null,
      openDatasheet: (part: string, page: number, opts?: { label?: string; url?: string }) => this.openDatasheet(part, page, opts),
    };
  }

  async start(): Promise<void> {
    this.exposeTestHook();
    void showBuildBanner($("#build-banner"));
    subscribe({
      onState: (live) => this.setLive(live),
      onChange: (ev) => this.onChanged(ev),
      onPresence: (list) => {
        this.presence.setPresence(list as { actor: string; role?: string; file?: string; at?: Pt; note?: string }[]);
        this.share.presence(list as Person[]);
      },
      onChat: () => {
        this.chat.changed();
        this.nav.refreshBusy();
      },
      onAutoroute: (ev) => (this.ws.pcb as PcbWorkspace).router.onEvent(ev),
      onActivity: (row) => this.agentActivity(row),
      onFilesChanged: (files) => {
        this.nav.filesChanged();
        (this.ws.asm as AssemblyWorkspace).filesChanged(files);
      },
      onProject: () => location.reload(), // another tab switched the viewer's project
    });
    const me = await this.share.init();
    if (!me.guest) {                      // a guest of a shared session has no projects, chat or drafts
      void this.nav.load();
      void this.chat.refresh(); // unread badge
    } else this.nav.setOpen(false);
    try {
      await this.loadProject();
    } catch (err) {
      const el = $("#empty");
      el.hidden = false;
      el.textContent = `No project:\n${err instanceof ApiError ? err.message : err}`;
      return;
    }
    if (!session().guest) void this.recovery.check();   // unsaved work from before a crash or restart
    const params = new URLSearchParams(location.search);
    if (needsCard(this.info?.files ?? [], this.info?.legacy_schematic)) { // no design files: nothing to load, the welcome is the way in
      this.welcome.show();
      return;
    }
    const view = (params.get("view") as WsId) || "sch";
    const file = params.get("file");
    const sch = this.ws.sch;
    const pcb = this.ws.pcb;
    if (file?.endsWith(".kicad_sch")) sch.file = file;
    if (file?.endsWith(".kicad_pcb")) pcb.file = this.ws["3d"].file = file;
    if (view === "diagram" && file?.endsWith(".mmd")) this.ws.diagram.file = file;
    this.activate(this.ws[view] ? view : "sch");
    // a project without a board has nothing to fetch: GET /api/v1/pcb would only 404 into a toast
    await Promise.all([sch.load(false), hasBoard(pcb.file, this.files("pcb")) ? pcb.load(false) : Promise.resolve()]);
    this.ws["3d"].file = pcb.file;
    this.renderFilePicker();
    if (takeOpenChat()) this.chat.openMain();
    // a guest joined a running session: no projects to pick, no agent to brief
    else if (!session().guest && (params.get("welcome") === "1" || !welcomeSeen())) this.welcome.show();
  }
}
