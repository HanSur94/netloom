import type {
  AutoplaceResult, BoardRepoClone, BoardRepoCloneCached, BoardRepoSearchResult, BoardRepoCacheCleared, BoardRepoPreviewOpened, BoardRepoPreviewClosed, ProjectsListing, BoardRepoEnvelope, BoardSetup, FabJob, FabLayers, PriceEntry, MpnLine, MpnPriceAnswer, RouteEvent, RouteJob, RoutePreset, ChatAttachment, ChatMention, OutlinePlan, ChatRewind, ChatState, ChatThreadSettings, DatasheetInfo, ReviewResult, CheckResult, ReturnPathResponse, DesignPlan, ExportFormat, ExportJob, DxfOptions, RenderFormat, RenderJob, HandoffJob, Footprint, PartDetail, SearchHit, DeckInfo, PartRow, PartDraft, PartGenJob, PartGenPreview, LibFinding, SymDesc, FpDesc, FpPad, PcbDocument, Presence, ProjectInfo, SchDocument, SimResult, SimResultRecord, SymbolItem, ProjectDraft, FilesTree, FirmwareAvailability, FirmwareSetup, FirmwareSetupResponse, FirmwareRunResult, ThermalRequest, ThermalResponse, CalcBody, CalcResponse,
} from "./types";
import type { Skill } from "../app/skills";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

/** Stable id of this browser tab: the server echoes it on doc-changed so a
 *  tab can tell its own edits from an agent's. */
export const CLIENT_ID = Math.random().toString(36).slice(2, 10);

/** Fired on window when the server refuses a write because the project is a read-only BoardRepo preview. */
export const PREVIEW_REFUSED = "netloom:preview-refused";

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { cache: "no-store", ...init });
  } catch {
    throw new ApiError(0, "server unreachable");
  }
  let body: { ok?: boolean; reason?: string; error?: string; message?: string; code?: string } & Record<string, unknown>;
  try {
    body = await res.json();
  } catch {
    throw new ApiError(res.status, `bad response (http ${res.status})`);
  }
  if (!res.ok || body.ok === false) {
    if (res.status === 409 && body.code === "preview_readonly" && typeof window !== "undefined") {
      // an edit reached the server while a BoardRepo preview is open: the app tells the user
      window.dispatchEvent(new CustomEvent(PREVIEW_REFUSED, { detail: String(body.message || body.reason || "This board is a read-only preview. Clone it to edit.") }));
    }
    // an envelope error ({error: {code, message}}) keeps the server's own message and code
    const env = body.error && typeof body.error === "object" ? (body.error as { code?: string; message?: string }) : null;
    throw new ApiError(res.status, body.reason || (typeof body.error === "string" ? body.error : "") || env?.message || (typeof body.message === "string" ? body.message : "") || `http ${res.status}`, env?.code ?? (typeof body.code === "string" ? body.code : undefined));
  }
  return body as T;
}

const post = <T>(url: string, body: unknown) =>
  call<T>(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const q = (file?: string) => (file ? `?file=${encodeURIComponent(file)}` : "");

export type NetlistFormat = "kicadsexpr" | "spice" | "kicadxml";

/** The zip of a saved part for other tools (Altium, Fusion Electronics). */
export const partGenBundle = (symbol: string) =>
  fetchFile("/api/v1/parts/gen/bundle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol }) },
    "bundle download", `${symbol}-bundle.zip`);

/** The schematic's netlist as a file. Without `file` the server takes the root schematic. */
export const fetchNetlist = (format: NetlistFormat, file?: string) =>
  fetchFile(`/api/v1/sch/netlist?format=${format}${file ? `&file=${encodeURIComponent(file)}` : ""}`, {}, "netlist export",
    `netlist.${format === "spice" ? "cir" : format === "kicadxml" ? "xml" : "net"}`);

/** A binary download: the blob and the server's file name (Content-Disposition), else `fallback`. */
async function fetchFile(url: string, init: RequestInit, what: string, fallback: string): Promise<{ blob: Blob; filename: string }> {
  let res: Response;
  try {
    res = await fetch(url, { cache: "no-store", ...init });
  } catch {
    throw new ApiError(0, "server unreachable");
  }
  if (!res.ok) {
    let msg = "";
    try {
      const body = await res.json();
      msg = String(body.reason || body.message || body.error || "");
    } catch { /* not JSON: fall back to the status */ }
    throw new ApiError(res.status, msg || `${what} failed (http ${res.status})`);
  }
  const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(res.headers.get("Content-Disposition") || "")?.[1];
  return { blob: await res.blob(), filename: name ? decodeURIComponent(name) : fallback };
}

export const fetchBuildStatus = () => call<import("./types").BuildStatus>("/api/v1/build");
export const fetchFiles = () => call<FilesTree>("/api/v1/files");

/** URL of a project file's bytes (PDF and image viewers). */
export const fileRawUrl = (file: string) => `/api/v1/files/raw?file=${encodeURIComponent(file)}`;

/** Show a project file in the system file manager. Resolves to the server's
 *  reason when the platform cannot ("unsupported"), null on success; HTTP errors throw. */
export async function revealFile(file: string): Promise<string | null> {
  let res: Response;
  try {
    res = await fetch("/api/v1/files/reveal", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file }),
    });
  } catch {
    throw new ApiError(0, "server unreachable");
  }
  let body: { ok?: boolean; reason?: string; error?: string } = {};
  try {
    body = await res.json();
  } catch { /* not JSON: report the status below */ }
  if (!res.ok) throw new ApiError(res.status, body.reason || body.error || `http ${res.status}`);
  return body.ok === false ? body.reason || "reveal is unsupported" : null;
}

export const fetchProject = () => call<ProjectInfo>("/api/v1/project");

/** The server's SVG of a legacy KiCad 5 .sch (kicad-cli); a failure carries the server's message. */
export const fetchLegacySvg = (path: string) =>
  fetchFile(`/api/v1/legacy/sch/svg?path=${encodeURIComponent(path)}`, {}, "schematic preview", "legacy.svg").then((r) => r.blob);

/** Start KiCad's Schematic Editor on the legacy .sch; rejects with the server's reason. */
export const openLegacySchematic = (path: string) => post<{ ok: true }>("/api/v1/legacy/sch/open", { path });

export function normalizeSchematic(doc: SchDocument): SchDocument {
  return {
    ...doc,
    paper: { ...doc.paper, portrait: doc.paper.portrait ?? false },
    title_block: doc.title_block ?? {},
    images: doc.images ?? [],
  };
}

export async function fetchSchematic(file?: string): Promise<SchDocument> {
  return normalizeSchematic((await call<{ document: SchDocument }>(`/api/v1/sch${q(file)}`)).document);
}

const DEFAULT_RULE = { class: "Default", clearance: 0.2, track_width: 0.2, via_diameter: 0.6, via_drill: 0.3 };

export function normalizeBoard(doc: PcbDocument): PcbDocument {
  return {
    ...doc,
    rules: {
      classes: doc.rules?.classes ?? [],
      custom: doc.rules?.custom ?? [],
      defaults: { ...DEFAULT_RULE, ...(doc.rules?.defaults ?? {}) },
      by_net_layer: doc.rules?.by_net_layer ?? {},
      sources: doc.rules?.sources ?? { pro: false, dru: false },
      approx: doc.rules?.approx ?? false,
      dropped: doc.rules?.dropped ?? [],
    },
  };
}

export async function fetchBoard(file?: string): Promise<PcbDocument> {
  return normalizeBoard((await call<{ document: PcbDocument }>(`/api/v1/pcb${q(file)}`)).document);
}

export type Command = { op: string } & Record<string, unknown>;

export async function sendCommands<D>(kind: "sch" | "pcb", file: string, commands: Command[]): Promise<{ document: D; results: Record<string, unknown>[] }> {
  return post(`/api/v1/${kind}/commands`, { file, client: CLIENT_ID, actor: "you", commands });
}

/** Wires / junctions a schematic move would leave (server dry run of the
 *  same routing the move command uses): the drag preview. */
export const previewMove = (file: string, uuids: string[], dx: number, dy: number) =>
  post<RoutedMove>("/api/v1/sch/preview-move", { file, uuids, dx, dy });

export interface RoutedMove {
  wires: { uuid: string; pts: [number, number][] }[];
  junctions: [number, number][];
}

/** Update PCB from Schematic: what it would change (nothing is written). */
export const previewAutoConnect = (file: string, uuids: string[]) =>
  post<{ proposals: import("../app/schAssist").ConnectProposal[]; reason: string | null }>("/api/v1/sch/preview-auto-connect", { file, uuids });
export const previewCleanup = (file: string) => post<import("../app/schAssist").CleanupList>("/api/v1/sch/preview-cleanup", { file });
export const syncPreview = (file: string, opts: SyncOptions) =>
  post<SyncPreview>("/api/v1/pcb/sync-preview", { file, ...opts });

/** What creating the board of a schematic that has none would write (or wrote). */
export interface BoardCreate {
  target: string;
  schematic: string;
  changes: SyncChange[];
  warnings: string[];
  nets: string[];
  skipped: { ref: string; reason: string }[];
  seq?: number;
  history_warning?: string;
}

export const createPreview = () => post<BoardCreate>("/api/v1/pcb/create-preview", {});
export const createBoard = () => post<BoardCreate>("/api/v1/pcb/create", { actor: "you", client: CLIENT_ID });

export interface SyncOptions {
  delete_extra: boolean;
  replace: boolean;
}

export interface SyncChange {
  kind: "add" | "remove" | "replace" | "update" | "net" | "unroute";
  ref: string;
  uuid?: string;
  text: string;
}

/** One schematic symbol as the board update sees it (CvPcb's row). */
export interface SyncSymbol {
  ref: string;
  value: string;
  footprint: string;
  file: string;
  uuids: string[];
  filters: string[];
  pins: number;
}

export interface SyncPreview {
  changes: SyncChange[];
  warnings: string[];
  symbols: SyncSymbol[];
  schematic: string;
}

export interface FootprintRow {
  lib: string;
  lib_id: string;
  name: string;
  desc: string;
  tags: string;
  pads: number;
}

export function searchFootprints(query: string, o: { lib?: string; filters?: string[]; pins?: number; limit?: number } = {}) {
  const p = new URLSearchParams({ q: query });
  if (o.lib) p.set("lib", o.lib);
  if (o.filters?.length) p.set("filters", o.filters.join(" "));
  if (o.pins) p.set("pins", String(o.pins));
  if (o.limit) p.set("limit", String(o.limit));
  return call<{ results: FootprintRow[] }>(`/api/v1/fp/search?${p}`);
}

export const footprintLibs = () => call<{ libs: string[] }>("/api/v1/fp/libs");

export const libraryFootprint = (id: string) =>
  call<{ footprint: Footprint & { descr: string; tags: string; lib_id: string } }>(`/api/v1/fp/footprint?id=${encodeURIComponent(id)}`);

export const runCheck = (kind: "sch" | "pcb", file: string) =>
  post<CheckResult>(`/api/v1/${kind}/${kind === "sch" ? "erc" : "drc"}`, { file });

/** Run a backend PCB calculator; a 400 {ok:false, error} becomes an ApiError carrying the route's error text. */
export const calc = (body: CalcBody) => post<CalcResponse>("/api/v1/calc", body);

export const runReturnPath = (file: string) => post<ReturnPathResponse>("/api/v1/pcb/return-path", { file });
export const thermalEstimate = (body: ThermalRequest) => post<ThermalResponse>("/api/v1/sim/thermal", body);

/** Where the in-app agent works: a canvas spot, a pane, or "stay, only the tag changes". */
export type AgentPlace =
  | { tag: string; view: "sch" | "pcb"; at?: [number, number]; ids?: string[]; file?: string }
  | { tag: string; pane: string; part?: string }
  | { tag: string; keep: true };

export interface AgentActivity {
  place?: AgentPlace;
  tool?: string | null; label?: string; at?: [number, number] | null;
  ids?: string[]; idle?: boolean; ts?: number;
  datasheet?: { part: string; page: number }; // the agent shows a datasheet page
  /** parts.generate: the part, its datasheet source and first page; after the run `draft_ref` names the finished draft. */
  partgen?: { part?: string; source?: string; page?: number; draft_ref?: string; lib_id?: string; errors?: string[] };
}

/** The agent's web access options as served; the search key only as a hint. */
export interface WebAccess {
  enabled: boolean; search_provider: "none" | "brave" | "tavily" | "searxng"; searxng_url: string;
  key_set: boolean; key_hint: string; key_source: "env" | "settings" | null;
}

/** The served Mouser key state (never the key itself). */
export interface MouserKey { key_set: boolean; key_hint: string; key_source: "env" | "settings" | null }

export interface SettingsState {
  web?: WebAccess;
  mouser?: MouserKey;
  ok: boolean; backend: "agent" | "hermes"; harness: "native" | "deepagents" | "claude" | "codex";
  harness_available?: boolean;
  harnesses?: { native: boolean; deepagents: boolean; claude: boolean; codex?: boolean };
  model: string; base_url: string; claude_model?: string;
  limit_threshold?: number; // Claude Code: pause at this % of the usage limit
  token_budget?: number; cost_budget?: number; // per run: tokens, US dollars (0 = none)
  long_thread_tokens?: number | "off" | null; // chat-thread token threshold; "off"/null = off
  provider?: string;
  providers?: { id: string; label: string; base_url: string; models: string[]; keyless?: boolean }[];
  claude_login?: { logged_in: boolean | null; method: string; plan: string };
  codex_login?: { logged_in: boolean | null; method: string };
  key_set: boolean; key_hint: string; source: string | null;
  agent_ready: boolean; models: string[];
  fab_quote_url?: string;
  fab_choice?: FabChoice;
  extra_skill_folders?: string[];
  quick_place?: { key: string; lib_id: string; value: string }[]; quick_place_reserved?: string;
}

export const getSettings = () => call<SettingsState>("/api/v1/settings");
export const saveSettings = (patch: Record<string, unknown>) =>
  post<SettingsState>("/api/v1/settings", patch);
export const testSettings = () =>
  post<{ ok: boolean; model?: string; ms?: number; reply?: string; error?: string }>("/api/v1/settings/test", {});

export type FabChoice = "oshpark" | "other";
/** OSH Park estimate from published prices; `price` is null, with a `reason`, when none can be given. */
export interface OshparkEstimate {
  width_mm: number | null; height_mm: number | null; area_in2: number | null; layers: number;
  price: number | null; per: number; reason: string | null;
}
export interface FabPackage {
  ok: boolean; board: string; zip: string | null; quote_url: string;
  fab_choice?: FabChoice; oshpark?: OshparkEstimate;
}
export interface FabUploadResult { ok: boolean; url: string }
export interface FabSendResult { ok: boolean; revealed: string; opened: string }

/** Where the board's fab ZIP is (read only). */
export const fabPackage = (file: string) => call<FabPackage>(`/api/v1/fab/package${q(file)}`);
/** Reveal the ZIP in Finder and open the quote page (server side). Confirmed dialog only. */
/** Upload the fab ZIP to OSH Park (server side, up to 60 s). Confirmed dialog only. */
export const fabSendToOshpark = (file: string) => post<FabUploadResult>("/api/v1/fab/send-to-oshpark", { file });
export const fabSendToQuote = (file: string) => post<FabSendResult>("/api/v1/fab/send-to-quote", { file });
export interface ModelsResult { ok: boolean; reachable?: boolean; models?: string[]; error?: string; reason?: string }

/** What a local server has installed. "Not running" is an answer, not a failure, so the body is returned as it is. */
export async function discoverModels(provider: string, baseUrl: string): Promise<ModelsResult> {
  const qs = `provider=${encodeURIComponent(provider)}&base_url=${encodeURIComponent(baseUrl)}`;
  try {
    return (await (await fetch(`/api/v1/settings/models?${qs}`, { cache: "no-store" })).json()) as ModelsResult;
  } catch {
    return { ok: false, reachable: false, error: "The Netloom server did not answer." };
  }
}

export interface RefillResult {
  ok: boolean; file: string; fills_before: number; fills_after: number;
  kicad_cli_version: string | null; backup: string;
  drc: { violations: number; types: string[] };
}

/** Refill zones: a barrier — no undo across it, the board is rewritten. */
export const refillBoard = (file: string, client?: string) =>
  post<RefillResult>("/api/v1/pcb/refill", client ? { file, client } : { file });

export interface StitchResult { vias_added: number; dropped: number; violations: number; note: string }
export interface StitchRequest { file: string; net: string; mode: string; pitch: number; inset: number; client: string }

/** Stitch vias between the net's pours (one undo step). A refusal arrives as an ApiError (409 / 400). */
export const stitchVias = (body: StitchRequest) =>
  post<{ result: StitchResult; document: PcbDocument }>("/api/v1/pcb/stitch-vias", body)
    .then((r) => ({ ...r, document: normalizeBoard(r.document) }));

export const board3dInfo = (file: string) =>
  call<{ with_model: string[]; missing: { ref: string; side: "F" | "B"; bbox: [number, number, number, number]; tht: boolean; reason: string }[]; thickness: number; mask_color?: string | null }>(
    `/api/v1/pcb/3d-info${q(file)}`,
  );
export const startExport3d = async (file: string, format: ExportFormat) =>
  (await post<{ job: ExportJob }>("/api/v1/pcb/export3d", { file, format })).job;
export const exportStatus = async (id: string) => (await call<{ job: ExportJob }>(`/api/v1/pcb/export3d/${encodeURIComponent(id)}`)).job;
export const startRenderExport = async (file: string, format: RenderFormat, dxf?: DxfOptions) =>
  (await post<{ job: RenderJob }>("/api/v1/pcb/export-render", format === "dxf" ? { file, format, ...dxf } : { file, format })).job;
export const renderExportStatus = async (id: string) =>
  (await call<{ job: RenderJob }>(`/api/v1/pcb/export-render/${encodeURIComponent(id)}`)).job;
export const startHandoff = async (file: string) =>
  (await post<{ job: HandoffJob }>("/api/v1/pcb/export-handoff", { file })).job;
export const handoffStatus = async (id: string) =>
  (await call<{ job: HandoffJob }>(`/api/v1/pcb/export-handoff/${encodeURIComponent(id)}`)).job;
export const outlineDxfPreview =(dxf: string, layer?: string) =>
  post<{ layers: string[]; plan: OutlinePlan | null }>("/api/v1/pcb/outline/dxf-preview", layer === undefined ? { dxf } : { dxf, layer });
export const outlineDxfImport = (file: string, dxf: string, layer: string, holes: boolean) =>
  post<{ result: Record<string, unknown>; document: PcbDocument }>("/api/v1/pcb/outline/dxf-import", { file, dxf, layer, client: CLIENT_ID, ...(holes ? { holes: true } : {}) })
    .then((r) => ({ ...r, document: normalizeBoard(r.document) }));
export const outlinePreset = (file: string, body: Record<string, unknown>) =>
  post<{ result: Record<string, unknown>; document: PcbDocument }>("/api/v1/pcb/outline/preset", { ...body, file, client: CLIENT_ID })
    .then((r) => ({ ...r, document: normalizeBoard(r.document) }));
const boardWrite = <R>(url: string, body: Record<string, unknown>) =>
  post<{ result: R; document: PcbDocument }>(url, { ...body, client: CLIENT_ID }).then((r) => ({ ...r, document: normalizeBoard(r.document) }));
export const outlineGrow = (file: string, width: number, height: number) =>
  boardWrite<Record<string, unknown>>("/api/v1/pcb/outline/grow", { file, width, height });
export const pcbAutoplace = (file: string, body: Record<string, unknown>) =>
  boardWrite<AutoplaceResult>("/api/v1/pcb/autoplace", { ...body, file });
export const getBoardSetup = (file: string) => call<{ setup: BoardSetup }>(`/api/v1/pcb/setup${q(file)}`);
export const saveBoardSetup = (file: string, patch: Record<string, unknown>) =>
  post<{ result: { changed: string[] }; setup: BoardSetup; document: PcbDocument }>("/api/v1/pcb/setup", { file, patch, client: CLIENT_ID })
    .then((r) => ({ ...r, document: normalizeBoard(r.document) }));
export const autoroutePresets = (file: string) => call<{ presets: RoutePreset[]; copper: string[] }>(`/api/v1/pcb/autoroute/presets${q(file)}`);
export const autorouteStatus = (file: string) => call<{ job: RouteJob | null }>(`/api/v1/pcb/autoroute${q(file)}`);
export const autorouteStart = (file: string, preset: string, layers: string[]) =>
  post<{ job: RouteJob }>("/api/v1/pcb/autoroute/start", { file, preset, layers });
export const autorouteAction = (file: string, action: "stop" | "keep" | "discard") =>
  post<{ job: RouteJob }>(`/api/v1/pcb/autoroute/${action}`, { file });
export const fabStart = async (file: string, house: string, confirm = false) =>
  (await post<{ job: FabJob }>("/api/v1/fab/start", confirm ? { file, house, confirm: true } : { file, house })).job;
export const fabStatus = async (id: string) => (await call<{ job: FabJob }>(`/api/v1/fab/${encodeURIComponent(id)}`)).job;
export const fabLayers = async (id: string) => (await call<FabLayers>(`/api/v1/fab/${encodeURIComponent(id)}/layers`)).layers;
export const fetchPrices = (codes: string[], refresh: string[] = [], lines: MpnLine[] = []) =>
  post<{ prices: Record<string, PriceEntry>; manual: Record<string, number> } & Partial<MpnPriceAnswer>>(
    "/api/v1/prices",
    { codes, ...(refresh.length ? { refresh } : {}), ...(lines.length ? { lines } : {}) },
  );
export const setManualPrice = (key: string, price: number | null) =>
  post<{ manual: Record<string, number> }>("/api/v1/prices/manual", { key, price });
export const boardRepoPreview = (url: string) => post<BoardRepoEnvelope>("/api/v1/boardrepo/preview", { url });
export const boardRepoDiscard = (previewId: string) => post<{ ok: boolean }>("/api/v1/boardrepo/discard", { preview_id: previewId });
export const boardRepoGlbUrl = (previewId: string, file: string) =>
  `/api/v1/boardrepo/3d?id=${encodeURIComponent(previewId)}&file=${encodeURIComponent(file)}`;
/** Search BoardRepo boards by name. */
export const boardRepoSearch = (query: string) => post<BoardRepoSearchResult>("/api/v1/boardrepo/search", { query });
/** Open a BoardRepo link (owner/board, owner/board@v1, a boardrepo.com address) as the read-only preview project. */
export const boardRepoPreviewOpen = (link: string) => post<BoardRepoPreviewOpened>("/api/v1/boardrepo/preview-open", { link });
/** Leave the preview; the answer names the project the server returned to. */
export const boardRepoPreviewClose = () => post<BoardRepoPreviewClosed>("/api/v1/boardrepo/preview-close", {});
/** Copy a cached board into an editable project; without a link the open preview's board. */
export const boardRepoCloneCached = (body: { link?: string; name?: string; root?: string; git?: boolean } = {}) =>
  post<BoardRepoCloneCached>("/api/v1/boardrepo/clone-cached", body);
export const boardRepoCacheClear = () => post<BoardRepoCacheCleared>("/api/v1/boardrepo/cache-clear", {});
export const boardRepoClone = (url: string, previewId?: string) =>
  post<BoardRepoClone>("/api/v1/boardrepo/clone", previewId ? { url, preview_id: previewId } : { url });
export const boardGlbUrl = (file: string, rev: string) => `/api/v1/pcb/3d?file=${encodeURIComponent(file)}&rev=${rev}`;

export async function symbolPreview(libId: string, unit = 1): Promise<SymbolItem & { units: number }> {
  return (await call<{ symbol: SymbolItem & { units: number } }>(`/api/v1/lib/symbol?lib_id=${encodeURIComponent(libId)}&unit=${unit}`)).symbol;
}

export interface PartFilters {
  min_stock?: number;
  package?: string;
  manufacturer?: string;
  basic_only?: boolean;
  category?: string;
}

/** The filters as query-string text ("" when none is set). */
export function partFilterQuery(f: PartFilters = {}): string {
  const parts: string[] = [];
  if (f.min_stock && f.min_stock > 0) parts.push(`min_stock=${Math.floor(f.min_stock)}`);
  if (f.package?.trim()) parts.push(`package=${encodeURIComponent(f.package.trim())}`);
  if (f.manufacturer?.trim()) parts.push(`manufacturer=${encodeURIComponent(f.manufacturer.trim())}`);
  if (f.basic_only) parts.push("basic_only=1");
  if (f.category?.trim()) parts.push(`category=${encodeURIComponent(f.category.trim())}`);
  return parts.map((p) => `&${p}`).join("");
}

export const searchParts = (query: string, source: string, filters: PartFilters = {}) =>
  call<{ results: PartRow[]; total: number }>(
    `/api/v1/parts/search?q=${encodeURIComponent(query)}&source=${source}${partFilterQuery(filters)}`,
  );

/** The VRML (.wrl) body of a part: by LCSC code or by KiCad footprint id. null when the server has no model (404). */
export async function partModel(by: { lcsc: string } | { fp: string }): Promise<string | null> {
  const qs = "lcsc" in by ? `lcsc=${encodeURIComponent(by.lcsc)}` : `fp=${encodeURIComponent(by.fp)}`;
  let res: Response;
  try {
    res = await fetch(`/api/v1/parts/model?${qs}`, { cache: "no-store" });
  } catch {
    throw new ApiError(0, "server unreachable");
  }
  if (res.status === 404) return null;
  if (!res.ok) throw new ApiError(res.status, `http ${res.status}`);
  return res.text();
}

export const partDetail = (lcsc: string) => call<PartDetail>(`/api/v1/parts/detail?lcsc=${encodeURIComponent(lcsc)}`);

export const partSources = () =>
  call<{ sources: { id: string; label: string; ready: boolean; note: string }[] }>("/api/v1/parts/sources");

export const importPart = (lcsc: string) =>
  post<{ lib_id: string; footprint: string; lcsc: string; model: string }>("/api/v1/parts/import", { lcsc });

export const partArchiveStage = (name: string, data: string) =>
  post<import("../app/partImport").StagedImport>("/api/v1/parts/archive/stage", { name, data });
export const partArchiveCommit = (id: string, choice: import("../app/partImport").ImportChoice) =>
  post<{ symbols: string[]; footprints: string[]; models: string[]; lib_ids: string[] }>("/api/v1/parts/archive/commit", { id, choice });
export const partArchiveDiscard = (id: string) => post<{ ok: boolean }>("/api/v1/parts/archive/discard", { id });
export const simDecks = () => call<{ decks: string[]; ngspice: boolean }>("/api/v1/sim/decks");
export const simDeck = (file: string) => call<{ file: string; text: string; info: DeckInfo }>(`/api/v1/sim/deck${q(file)}`);
export const simSave = (file: string, text: string) => post<{ info: DeckInfo }>("/api/v1/sim/save", { file, text });
export const simFromSchematic = (file?: string) => post<{ file: string; text: string; info: DeckInfo }>("/api/v1/sim/from-schematic", { file });
export const simSchematicRun = (body: { file: string; analysis: Record<string, unknown>; currents: string[]; choices?: Record<string, string> }) =>
  post<SimResult>("/api/v1/sim/schematic-run", body);
export const simNew = (name: string, template = "empty") =>
  post<{ file: string }>("/api/v1/sim/new", { name, template, client: CLIENT_ID, actor: "you" });
export const searchProject = (q: string, file: string) =>
  call<{ results: SearchHit[]; total: number }>(`/api/v1/search?q=${encodeURIComponent(q)}&file=${encodeURIComponent(file)}`);
export const listProjects = (fresh = false) => call<ProjectsListing>(`/api/v1/projects${fresh ? "?fresh=1" : ""}`);
export const openProject = (path: string) => post<{ path: string; name: string }>("/api/v1/project/open", { path });
export const deleteProject = (path: string, name: string) =>
  post<{ name: string; trash: string; opened: string | null }>("/api/v1/project/delete", { path, name });
export const renameFile = (file: string, name: string) =>
  post<{ file: string; moved: Record<string, string>; updated: string[] }>("/api/v1/files/rename", { file, name });
export const deleteFile = (file: string) => post<{ file: string; kind: string; trash: string }>("/api/v1/files/delete", { file });
export const draftProject = (prompt: string) => post<ProjectDraft>("/api/v1/project/draft", { prompt });
export const createProject = (body: { name: string; folder: string; description?: string; prompt: string; mode?: "hermes" | "agent"; proposal?: string; channel?: string }) =>
  post<{ path: string; name: string }>("/api/v1/project/new", body);
export const chatState = (channel: string) => call<ChatState>(`/api/v1/chat?channel=${encodeURIComponent(channel)}`);
/** What the user is looking at: the open file, the visible area (mm), the zoom (view-tool units) and the selected references. */
export interface ChatView { file: string; kind: "schematic" | "pcb" | "3d"; area: [number, number, number, number]; zoom: number; selection: string[] }
export const chatSend = (body: { text: string; channel: string; mode: "hermes" | "agent" | "ask" | "plan" | "run"; scope: string[]; items: string[]; mentions?: ChatMention[]; skill?: string; view?: ChatView; apply_mode: "review" | "small" | "all"; attachments?: string[]; resend_of?: string; steer?: boolean; from_plan?: boolean }) =>
  post<{ id: string }>("/api/v1/chat/send", body);
export const chatStop = (channel: string) => post("/api/v1/chat/stop", { channel });
export const chatArchive = (channel: string, archived: boolean) => post("/api/v1/chat/archive", { channel, archived });
export const chatSummarize = (channel: string) => post<{ ok: boolean; summary: string }>("/api/v1/chat/summarize", { channel });
export const chatDelete = (channel: string) => post("/api/v1/chat/delete", { channel });
export const chatDequeue = (channel: string, id: string) => post("/api/v1/chat/dequeue", { channel, id });
/** The agent skills the composer's `/` list offers; a failed fetch is an empty list. */
export const chatSkills = async (): Promise<Skill[]> => {
  try {
    const r = await call<{ skills?: Skill[] } | Skill[]>("/api/v1/chat/skills");
    const list = Array.isArray(r) ? r : r.skills;
    // the API says where a skill comes from ("source"); the composer wants a flag
    return Array.isArray(list) ? list.map((s) => ({ ...s, project: s.project ?? (s as { source?: string }).source === "project" })) : [];
  } catch {
    return [];
  }
};
export const chatDeclineProject = (channel: string, id: string) => post("/api/v1/chat/decline-project", { channel, id });
export const chatAnswer = (id: string, choice: string, comment = "") => post("/api/v1/chat/answer", { id, choice, comment });
export const chatThread = (body: { channel: string; model: string } | { channel: string; effort: string }) =>
  post<{ thread: ChatThreadSettings }>("/api/v1/chat/thread", body);
export const chatRename = (channel: string, name: string) => post<{ ok: boolean; name?: string }>("/api/v1/chat/rename", { channel, name });
// a resumed run keeps the edit permission the panel shows, as a sent message does
export const chatResume = (channel: string, apply_mode: "review" | "small" | "all") =>
  post("/api/v1/chat/resume", { channel, apply_mode });
export const chatRun = (action: "resume" | "abort") => post("/api/v1/chat/run", { action });
export const chatPlan = (body: { plan?: DesignPlan; notes?: string }) =>
  post<{ plan: DesignPlan; notes: string }>("/api/v1/chat/plan", body);
export const chatGhost = (id: string, action: "apply" | "dismiss" | "rerun") =>
  post<{ id: string; status: string; reason?: string }>("/api/v1/chat/ghost", { id, action });

export interface ChatGhostBatch {
  ok: boolean;
  action: "apply" | "dismiss";
  applied?: string[];
  dismissed?: string[];
  failed: { id: string; reason?: string } | null;
  left: string[];
  held?: string[]; // of `left`: still fit, wait behind a failed edit of their turn
}
/** Apply or dismiss all staged edits (or `ids`) in staged order; `only_small` keeps destructive ones staged. */
export const chatGhostBatch = (
  action: "apply-all" | "dismiss-all",
  opts: { ids?: string[]; only_small?: boolean } = {},
) => post<ChatGhostBatch>("/api/v1/chat/ghost-batch", { action, ...opts });
export const chatAttach = (channel: string, name: string, data: string) =>
  post<{ attachment: ChatAttachment }>("/api/v1/chat/attach", { channel, name, data });
export const attachmentUrl = (channel: string, name: string) =>
  `/api/v1/chat/attachment?channel=${encodeURIComponent(channel)}&name=${encodeURIComponent(name)}`;
export const chatRewind = (channel: string, id: string, interleaved?: "keep" | "include") =>
  post<ChatRewind>("/api/v1/chat/rewind", { channel, id, ...(interleaved && { interleaved }) });
export const chatSwitchVersion = (channel: string, message: string, version: number, interleaved?: "keep" | "include") =>
  post<ChatRewind>("/api/v1/chat/switch-version", { channel, message, version, ...(interleaved && { interleaved }) });
export const datasheetInfo = (part: string) =>
  call<DatasheetInfo>(`/api/v1/parts/datasheet?${/^C\d{1,10}$/.test(part) ? "lcsc" : "mpn"}=${encodeURIComponent(part)}`);
export const datasheetFileUrl = (part: string) => `/api/v1/parts/datasheet/file?part=${encodeURIComponent(part)}`;
export const datasheetSearch = (part: string, query: string) =>
  call<{ pages: number; hits: { page: number; count: number; snippet: string }[]; total: number }>(
    `/api/v1/parts/datasheet/search?part=${encodeURIComponent(part)}&q=${encodeURIComponent(query)}`);
export const schReview = (file: string, llm: boolean) => post<ReviewResult>("/api/v1/sch/review", { file, llm });
export const schReviewDismiss = (finding: { ref: string; severity: string; text: string }, restore = false) =>
  post<{ id: string; dismissed: boolean }>("/api/v1/sch/review/dismiss", { finding, restore });
export const simResultUrl = (id: string, kind: "" | "/downsampled" | ".csv" = "") => `/api/v1/sim/results/${encodeURIComponent(id)}${kind}`;
/** A stored result with every point. */
export const simResult = (id: string) => call<SimResultRecord>(simResultUrl(id));
/** A stored result with at most ~1000 points per trace (never the full data). */
export const simResultDownsampled = (id: string) => call<SimResultRecord>(simResultUrl(id, "/downsampled"));
export const simRun = (body: { file?: string; text?: string; analysis: Record<string, unknown> }) => post<SimResult>("/api/v1/sim/run", body);

export interface DocChanged {
  file: string;
  kind: "sch" | "pcb";
  removed: boolean;
  actor?: string;
  client?: string | null;
  note?: string;
}

/** Push channel; EventSource reconnects by itself after drops. */
export function subscribe(handlers: {
  onChange: (ev: DocChanged) => void;
  onPresence: (list: Presence[]) => void;
  /** Live in-app agent activity: {tool, label, at?, ids?, idle?}. */
  onActivity?: (row: AgentActivity) => void;
  onState: (live: boolean) => void;
  onChat?: () => void;
  onProject?: () => void;
  /** The project's file tree changed on disk: the changed paths. */
  onFilesChanged?: (files: string[]) => void;
  /** Autorouter progress lines and state changes of a board's job. */
  onAutoroute?: (ev: RouteEvent) => void;
}): () => void {
  const es = new EventSource("/api/v1/events");
  es.addEventListener("hello", (e) => {
    handlers.onState(true);
    handlers.onPresence(JSON.parse((e as MessageEvent).data).presence || []);
  });
  es.addEventListener("doc-changed", (e) => handlers.onChange(JSON.parse((e as MessageEvent).data) as DocChanged));
  es.addEventListener("presence", (e) => handlers.onPresence(JSON.parse((e as MessageEvent).data).presence || []));
  es.addEventListener("activity", (e) => handlers.onActivity?.(JSON.parse((e as MessageEvent).data) as AgentActivity));
  es.addEventListener("files-changed", (e) => handlers.onFilesChanged?.(JSON.parse((e as MessageEvent).data).files || []));
  es.addEventListener("chat", () => handlers.onChat?.());
  es.addEventListener("autoroute", (e) => handlers.onAutoroute?.(JSON.parse((e as MessageEvent).data) as RouteEvent));
  es.addEventListener("project", () => {
    es.close();
    handlers.onProject?.();
  });
  es.onerror = () => handlers.onState(false);
  return () => es.close();
}

// ---- Library workspace: part generator, symbol editor, footprint editor ---- //

export const startPartGen = (body: { part: string; url?: string; name?: string; data?: string }) =>
  post<{ job: string }>("/api/v1/parts/gen/start", body);
export const partGenStatus = (job: string) => call<PartGenJob>(`/api/v1/parts/gen/status?job=${encodeURIComponent(job)}`);
export const partGenPreview = (draft: PartDraft) => post<PartGenPreview>("/api/v1/parts/gen/preview", { draft });
export const partGenSave = (draft: PartDraft) => post<{ lib_id: string; footprint: string }>("/api/v1/parts/gen/save", { draft });

export interface SymbolEditInfo { symbol: SymDesc; checks: LibFinding[]; local: boolean; types: string[]; shapes: string[]; grid: number }
export const libSymbols = () => call<{ symbols: { name: string; pins: number; units: number; extends: string }[] }>("/api/v1/libedit/symbols");
export const libSymbol = (id: string) => call<SymbolEditInfo>(`/api/v1/libedit/symbol?id=${encodeURIComponent(id)}`);
export const libSymbolCheck = (symbol: SymDesc, unit = 1) => post<{ checks: LibFinding[]; preview: SymbolItem | null }>("/api/v1/libedit/symbol/check", { symbol, unit });
export const libSymbolSave = (symbol: SymDesc, original?: string) =>
  post<{ lib_id: string; checks: LibFinding[] }>("/api/v1/libedit/symbol/save", original ? { symbol, original } : { symbol });

export interface FootprintEditInfo { footprint: FpDesc; checks: LibFinding[]; local?: boolean; pad_types: string[]; pad_shapes: string[]; pad_props: string[]; chip_sizes: string[] }
export const libFootprints = () => call<{ footprints: { name: string; pads: number }[] }>("/api/v1/libedit/footprints");
export const libFootprint = (id: string) => call<FootprintEditInfo>(`/api/v1/libedit/footprint?id=${encodeURIComponent(id)}`);
export const libFootprintCheck = (footprint: FpDesc, original?: string) =>
  post<{ checks: LibFinding[]; preview: Footprint | null }>("/api/v1/libedit/footprint/check", { footprint, original });
export const libFootprintSave = (footprint: FpDesc, original?: string, overwrite = false) =>
  post<{ lib_id: string; checks: LibFinding[] }>("/api/v1/libedit/footprint/save", { footprint, original, overwrite });
export const libFootprintGenerate = (body: Record<string, unknown>) => post<FootprintEditInfo>("/api/v1/libedit/footprint/generate", body);
/** The package names the generator accepts for kind "package", in the server's order. */
export const libFootprintPackages = () => call<{ packages: string[] }>("/api/v1/libedit/footprint/packages");
/** The stock KiCad footprint ("Lib:Name") that matches a package, or null. */
export const libFootprintPackageStock = (name: string) =>
  call<{ name: string; lib_id: string | null }>(`/api/v1/libedit/footprint/packages/${encodeURIComponent(name)}/stock`);
export const libFootprintArray = (body: Record<string, unknown>) => post<{ pads: FpPad[] }>("/api/v1/libedit/footprint/array", body);

// ---- file history, autosave, git, foreign import --------------------------- //

export interface FileVersion { timestamp: string; author: "user" | "agent"; thread: string | null; summary: string; current: boolean }
export const fileHistory = (file: string) => call<{ versions: FileVersion[]; max: number }>(`/api/v1/history${q(file)}`);
export const fileVersion = (file: string, ts: string) =>
  call<{ kind: "sch" | "pcb"; document: SchDocument | PcbDocument }>(`/api/v1/history/version${q(file)}&ts=${encodeURIComponent(ts)}`);
export const restoreVersion = (file: string, ts: string) =>
  post<{ restored: string; history_warning?: string }>("/api/v1/history/restore", { file, ts, client: CLIENT_ID });

export interface Draft { kind: string; name: string; ts: number; file: string; summary: string; saved: number | null; data?: unknown }
export const listDrafts = () => call<{ drafts: Draft[] }>("/api/v1/autosave");
export const getDraft = (kind: string, name: string) => call<Draft>(`/api/v1/autosave/draft?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(name)}`);
export const putDraft = (d: { kind: string; name: string; data: unknown; file?: string; summary?: string }) => post<{ ts: number }>("/api/v1/autosave", d);
export const clearDraft = (kind: string, name: string) => post<{ cleared: boolean }>("/api/v1/autosave/clear", { kind, name });

export interface GitFile { path: string; staged: boolean; unstaged: boolean; state: string; design: boolean }
export interface GitStatus {
  git: boolean; repo: boolean; reason?: string; branch?: string; upstream?: string; ahead?: number; behind?: number;
  files?: GitFile[]; merging?: boolean; head?: string; nested?: boolean; auto?: boolean;
  /** Stored answer to "keep a version history?" ("" = not answered) and whether the question is still open. */
  versions?: "yes" | "no" | ""; ask?: boolean;
  merged?: boolean; conflicts?: string[]; note?: string; committed?: string;
}
export interface GitCommit {
  hash: string; short: string; author: string; date: string; subject: string; parents: string[]; files: string[]; design: string[];
  /** Who made it: "ai" for a snapshot of the agent's work. */
  who?: "ai" | "you";
  /** Branches and tags that point at it, and whether HEAD does. */
  refs?: { name: string; kind: "branch" | "tag" }[];
  head?: boolean;
}
export interface GitCommitFile { path: string; state: string }
export const gitStatus = () => call<GitStatus>("/api/v1/git/status");
export const gitLog = () => call<{ commits: GitCommit[] }>("/api/v1/git/log");
export const gitBranches = () => call<{ branches: string[]; current: string }>("/api/v1/git/branches");
export const gitDo = (action: "init" | "stage" | "unstage" | "commit" | "branch" | "checkout" | "merge" | "auto" | "restore", body: Record<string, unknown> = {}) =>
  post<GitStatus>(`/api/v1/git/${action}`, body);
export interface GitIncomingFile { path: string; state: string }
export interface GitIncoming { upstream: string; sha: string; ahead: number; behind: number; files: GitIncomingFile[] }
export const gitRemotes = () => call<{ remotes: string[]; current: string }>("/api/v1/git/remotes");
export const gitIncoming = () => call<GitIncoming>("/api/v1/git/incoming");
export const gitFetch = () => post<GitStatus>("/api/v1/git/fetch", {});
export const gitPull = (sha: string) => post<GitStatus>("/api/v1/git/pull", { sha });
export const gitPush = () => post<GitStatus>("/api/v1/git/push", {});
export const gitAnswerVersions = (answer: "yes" | "no") => post<GitStatus>("/api/v1/git/answer", { answer });
export const gitClone = (url: string, name: string) => post<{ path: string; name: string }>("/api/v1/git/clone", { url, name });
export const gitDiff = (rev: string, file: string) =>
  call<{ kind: "sch" | "pcb"; rev: string; after: SchDocument | PcbDocument; before: SchDocument | PcbDocument | null }>(
    `/api/v1/git/diff?rev=${encodeURIComponent(rev)}&file=${encodeURIComponent(file)}`);
// Files a commit changed against its first parent (parent is null for a root commit).
export interface GitCommitFiles { sha: string; parent: string | null; files: GitCommitFile[] }
export const gitCommitFiles = (rev: string) => call<GitCommitFiles>(`/api/v1/git/commit?rev=${encodeURIComponent(rev)}`);
// A design file at a revision (REV = sha, HEAD, or either with a trailing ^); empty document when absent.
export type GitDocumentAt =
  | { file: string; kind: "sch"; rev: string; document: SchDocument }
  | { file: string; kind: "pcb"; rev: string; document: PcbDocument };
export const gitDocumentAt = (rev: string, file: string) =>
  call<GitDocumentAt>(`/api/v1/git/document?rev=${encodeURIComponent(rev)}&file=${encodeURIComponent(file)}`);

export interface ForeignReport {
  name: string; format: string; project_dir: string; sources: string[]; missing: string[]; warnings: string[];
  documents: Record<string, { source: string; converter: string | null; output: string | null; warnings: string[]; skipped?: string }>;
}
export const importForeign = (body: { path?: string; files?: { name: string; data: string }[] }) =>
  post<{ project_dir: string; name: string; format: string; report: ForeignReport }>("/api/v1/import/foreign", body);

// Mermaid diagrams of the project: docs/diagrams/<name>.mmd
// ---- assemblies (view_assembly.py) ---------------------------------------- //

export const listAssemblies = () => call<{ files: string[]; boards: string[] }>("/api/v1/assembly");
export const fetchAssembly = (file: string) =>
  call<import("./types").AsmResolved>(`/api/v1/assembly/file${q(file)}`);
export const newAssembly = (name: string, boards?: string[]) =>
  post<import("./types").AsmResolved>("/api/v1/assembly/new", boards ? { name, boards } : { name });
export const saveAssembly = (file: string, assembly: import("./types").Assembly) =>
  post<import("./types").AsmResolved>("/api/v1/assembly/save", { file, assembly });
export const addAssemblyBoard = (body: { file: string; pcb?: string; new?: string; place: "beside" | "stacked" | "later"; on?: string; name?: string }) =>
  post<import("./types").AsmResolved>("/api/v1/assembly/add-board", body);
export const suggestCable = (file: string, from: import("./types").AsmEnd, to: import("./types").AsmEnd) =>
  post<import("./types").AsmSuggestion>("/api/v1/assembly/suggest", { file, from, to });
export const startAssemblyExport = async (file: string) =>
  (await post<{ job: ExportJob }>("/api/v1/assembly/export", { file, format: "step" })).job;
export const assemblyExportStatus = async (id: string) =>
  (await call<{ job: ExportJob }>(`/api/v1/assembly/export/${encodeURIComponent(id)}`)).job;
export const startEnclosureExport = async (file: string, format: import("./types").EnclosureFormat) =>
  (await post<{ job: Omit<ExportJob, "format"> & { format: import("./types").EnclosureFormat } }>("/api/v1/assembly/enclosure/export", { file, format })).job;
export const enclosureExportStatus = async (id: string) =>
  (await call<{ job: Omit<ExportJob, "format"> & { format: import("./types").EnclosureFormat } }>(`/api/v1/assembly/enclosure/export/${encodeURIComponent(id)}`)).job;
export const enclosureExportDownloadUrl = (id: string) => `/api/v1/assembly/enclosure/export/${encodeURIComponent(id)}/download`;

export const listDiagrams =async () => (await call<{ files: string[] }>("/api/v1/diagrams")).files;
export const readDiagram = async (file: string) =>
  (await call<{ file: string; source: string }>(`/api/v1/diagrams/file${q(file)}`)).source;
export const createDiagram = async (name: string, source: string) =>
  (await post<{ file: string }>("/api/v1/diagrams", { name, source })).file;
export const saveDiagram = async (file: string, source: string) => {
  await post<{ file: string }>("/api/v1/diagrams/save", { file, source });
};

export const fetchFirmwareAvailability = () => call<FirmwareAvailability>("/api/v1/sim/firmware/availability");
export const fetchFirmwareSetup = () => call<FirmwareSetupResponse>("/api/v1/sim/firmware/setup");
export const saveFirmwareSetup = (setup: FirmwareSetup, choices?: Record<string, unknown>) =>
  post<{ ok: boolean }>("/api/v1/sim/firmware/setup", choices ? { setup, choices } : { setup });
export const runFirmware = (file: string, timeLimit?: number) =>
  post<FirmwareRunResult>("/api/v1/sim/firmware/run", timeLimit === undefined ? { file } : { file, time_limit: timeLimit });
