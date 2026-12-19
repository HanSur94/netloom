// Schematic document v1 — mirror of netloomcore/schematic/document.py.
// All coordinates are sheet millimetres, Y down, already transformed.

export type Pt = [number, number];
export type Box = [number, number, number, number]; // x0, y0, x1, y1
export type HJust = "left" | "center" | "right";
export type VJust = "top" | "center" | "bottom";

export interface TextPrim {
  t: "text";
  text: string;
  at: Pt;
  angle: number; // 0 or 90 (reads bottom-to-top)
  size: number; // glyph height, mm
  jh: HJust;
  jv: VJust;
  role?: "pin-name" | "pin-number";
}

interface Stroke {
  w: number;
  fill: "none" | "outline" | "background" | "color";
}

export type Prim =
  | (Stroke & { t: "rect"; a: Pt; b: Pt })
  | (Stroke & { t: "poly" | "bezier"; pts: Pt[] })
  | (Stroke & { t: "circle"; c: Pt; r: number })
  | (Stroke & { t: "arc"; s: Pt; m: Pt; e: Pt })
  | TextPrim;

export interface Pin {
  number: string;
  name: string;
  type: string;
  shape: string;
  at: Pt; // connection point
  end: Pt; // body end
  hidden: boolean;
  net: number | null;
}

export interface Field {
  name: string;
  text: string;
  at: Pt;
  angle: number;
  size: number;
  jh: HJust;
  jv: VJust;
  hidden: boolean;
  bold: boolean;
  italic: boolean;
}

export interface SymbolItem {
  uuid: string;
  lib_id: string;
  ref: string;
  value: string;
  unit: number;
  at: Pt;
  rot: number;
  mirror: "x" | "y" | null;
  matrix: [number, number, number, number];
  power: boolean;
  dnp: boolean;
  in_bom: boolean;
  on_board: boolean;
  missing: boolean;
  units?: number; // library unit count on placement previews
  detached?: boolean; // reference / value left far from the library placement
  exclude_from_sim?: boolean;
  fp_filters?: string[]; // the library symbol's ki_fp_filters (footprint browser)
  pin_count?: number;
  graphics: Prim[];
  pins: Pin[];
  pin_texts: TextPrim[];
  fields: Field[];
  bbox: Box;
}

export interface WireItem {
  uuid: string;
  kind: "wire" | "bus" | "bus_entry";
  pts: Pt[];
  w: number;
  net: number | null;
}

export interface JunctionItem {
  uuid: string;
  at: Pt;
  d: number;
  net: number | null;
}

export interface NoConnectItem {
  uuid: string;
  at: Pt;
}

export interface LabelItem {
  uuid: string;
  kind: "local" | "global" | "hier" | "directive";
  text: string;
  at: Pt;
  spin: number; // 0 right, 90 up, 180 left, 270 down
  angle: number;
  jh: HJust;
  shape: string;
  size: number;
  net: number | null;
}

export interface NoteText {
  uuid: string;
  text: string;
  at: Pt;
  angle: number;
  box: Pt | null;
  size: number;
  jh: HJust;
  jv: VJust;
  hidden: boolean;
  bold: boolean;
  italic: boolean;
}

export type SheetGraphic = Prim & { uuid: string };
export interface ImageItem {
  uuid: string;
  at: Pt;
  scale: number;
  data: string;
  px: Pt | null;
}

export interface SheetPinItem {
  uuid: string;
  name: string;
  type: string;
  at: Pt;
  spin: number;
  size: number;
}

export interface SheetItem {
  uuid: string;
  at: Pt;
  size: Pt;
  name: string;
  file: string;
  pins: SheetPinItem[];
  fields: (Omit<NoteText, "uuid" | "box"> & { name: string })[];
}

export interface Net {
  id: number;
  name: string;
  pins: [string, string][];
  items: string[];
}

export interface SchDocument {
  version: number;
  file: string;
  rev: string;
  uuid: string;
  paper: { size: string; w: number; h: number; portrait: boolean };
  title_block: Record<string, string>;
  bbox: Box;
  symbols: SymbolItem[];
  wires: WireItem[];
  junctions: JunctionItem[];
  no_connects: NoConnectItem[];
  labels: LabelItem[];
  texts: NoteText[];
  graphics: SheetGraphic[];
  images: ImageItem[];
  sheets: SheetItem[];
  nets: Net[];
  /** Review threads anchored to items (stored as hidden text in the file). */
  comments?: { id: string; anchors: string[]; bbox: Box; thread: { text: string; ts?: string; author?: string }[]; resolved: boolean }[];
  /** Named boxes that group parts. */
  sections?: { id: string; title_id: string; name: string; rect: Box; members: string[] }[];
}

export interface ProjectFile {
  path: string;
  kind: "sch" | "pcb";
  rev: string;
}

/** GET /api/v1/build: does web/dist match the checkout? */
export interface BuildStatus {
  stale: boolean;
  missing: boolean;
  message: string;
}

/** boardrepo.json of a cloned project: the text to show and the BoardRepo page it links. */
export interface ClonedFrom { text: string; url: string }

export interface ProjectInfo extends PreviewFields {
  project: string;
  path: string;
  files: ProjectFile[];
  cloned_from?: ClonedFrom;
  /** Project-relative KiCad 5 .sch when the project has no .kicad_sch. */
  legacy_schematic?: string | null;
}

// ---- board document v1 (netloomcore/board/document.py) ------------------------ //

export interface PcbGraphic {
  uuid: string;
  t: "poly" | "polygon" | "circle" | "bezier";
  layer: string;
  w: number;
  filled: boolean;
  pts?: Pt[];
  c?: Pt;
  r?: number;
}

export interface PcbText {
  uuid: string;
  text: string;
  at: Pt;
  angle: number;
  layer: string;
  size: number;
  thick: number;
  jh: HJust;
  jv: VJust;
  mirror: boolean;
  field?: string;
}

export interface PcbPad {
  uuid: string;
  number: string;
  type: "smd" | "thru_hole" | "np_thru_hole" | "connect";
  shape: string;
  at: Pt;
  angle: number;
  size: Pt;
  layers: string[];
  drill: Pt | null;
  net: string;
  polys: Pt[][];
  circle: [Pt, number] | null;
}

export interface Footprint {
  uuid: string;
  ref: string;
  value: string;
  lib: string;
  props: Record<string, string>;
  at: Pt;
  rot: number;
  side: "F" | "B";
  locked: boolean;
  attrs: string[];
  bbox: Box;
  courtyard: Box | null;
  graphics: PcbGraphic[];
  texts: PcbText[];
  pads: PcbPad[];
  /** First 3D model of the footprint and its transform (mm, degrees, factors). */
  model?: { path: string; offset: [number, number, number]; rotate: [number, number, number]; scale: [number, number, number] } | null;
}

export interface Track {
  uuid: string;
  t: "seg" | "arc";
  a: Pt;
  b: Pt;
  m?: Pt;
  pts?: Pt[];
  w: number;
  layer: string;
  net: string;
  locked: boolean;
}

export interface Via {
  uuid: string;
  at: Pt;
  d: number;
  drill: number;
  layers: string[];
  net: string;
}

export interface Zone {
  uuid: string;
  net: string;
  layers: string[];
  name: string;
  keepout: boolean;
  /** Keep-out permissions; true = forbidden (KiCad's not_allowed). */
  flags?: Record<string, boolean>;
  outline: Pt[];
  fills: { layer: string; pts: Pt[] }[];
}

export interface LayerInfo {
  name: string;
  type: string;
  user: string;
  color: string;
}

export interface NetRule {
  class: string;
  clearance: number;
  track_width: number;
  via_diameter: number;
  via_drill: number;
}

export interface PcbRules {
  classes: { name: string; clearance: number; track_width: number; via_diameter: number; via_drill: number }[];
  custom: { name: string; condition: string; constraints: Partial<NetRule> }[];
  defaults: NetRule;
  /** One server-resolved table: net -> copper layer ("F.Cu", "In1.Cu".., "B.Cu") -> values. */
  by_net_layer: Record<string, Record<string, NetRule>>;
  sources: { pro: boolean; dru: boolean };
  /** Set when the server dropped/ignored custom rules (client shows it; the
      server refuses non-force edits while set). */
  approx: boolean;
  dropped: { name: string; reason: string }[];
}

export interface PcbDocument {
  version: number;
  kind: "pcb";
  file: string;
  rev: string;
  layers: LayerInfo[];
  copper: string[];
  bbox: Box;
  outline_bbox: Box | null;
  nets: string[];
  footprints: Footprint[];
  tracks: Track[];
  vias: Via[];
  zones: Zone[];
  graphics: PcbGraphic[];
  texts: PcbText[];
  ratsnest: { net: string; a: Pt; b: Pt }[];
  unrouted: number;
  rules: PcbRules;
  /** Aux / drill origin of the board setup (fab outputs measure from it); [0, 0] when unset. */
  aux_origin?: Pt;
  /** Names of the schematic sections the board reports; empty or missing when it has none. */
  sections?: string[];
}

// ---- checks, presence, parts, sim ---------------------------------------- //

export interface Violation {
  group: string;
  type: string;
  severity: string;
  description: string;
  items: { description: string; pos: [number | null, number | null]; uuid?: string }[];
}

export interface CheckResult {
  violations: Violation[];
  errors: number;
  warnings: number;
  message?: string;
}

/** POST /api/v1/pcb/return-path */
export interface ReturnPathResponse {
  violations: { type: string; severity: string; description: string; items: { description: string; pos: { x: number; y: number } | null }[] }[];
  counts: { error: number; warning: number };
  message?: string;
}

/** Body of POST /api/v1/sim/thermal: entered values only, empty ones are left out. */
export interface ThermalRequest {
  file: string;
  ambient_c: number;
  parts: Record<string, { power_w?: number; theta_ja?: number }>;
}

/** One part of the thermal response: a checks-panel finding with the screening numbers. */
export interface ThermalFinding {
  type: string;
  severity: string;
  description: string;
  group: string;
  position: { x: number; y: number } | null;
  items: { description: string; pos: { x: number; y: number } | null }[];
  ref: string;
  ta_c: number | null;
  ta_source: string | null;
  power_w: number | null;
  power_source: string | null;
  theta_ja: number | null;
  theta_ja_source: string | null;
  tj_c: number | null;
  note: string;
}

export interface ThermalResponse {
  findings: ThermalFinding[];
  errors: number;
  warnings: number;
  operating_point: { available: boolean; message?: string };
}

export interface Presence {
  actor: string;
  file?: string;
  at?: Pt;
  note?: string;
  ts: number;
}

export interface PartRow {
  source: "jlcpcb" | "lcsc" | "digikey" | "kicad";
  lcsc?: string;
  digikey?: string;
  mpn?: string;
  manufacturer?: string;
  desc?: string;
  package?: string;
  category?: string;
  library_type?: string;
  preferred?: boolean;
  stock?: number;
  price?: number | null;
  datasheet?: string;
  url?: string;
  image?: string;
  attributes?: { name: string; value: string }[];
  prices?: { qty: number; usd: number }[];
  importable: boolean;
  // kicad library rows
  lib_id?: string;
  name?: string;
  value?: string;
  footprint?: string;
  keywords?: string;
}

export interface SimTrace {
  name: string;
  unit: string;
  values: (number | null)[];
  phase?: (number | null)[];
  db?: boolean;
  // schematic runs: what the vector measures
  net?: number | null;
  net_name?: string | null;
  ref?: string | null;
  label?: string;
}

export interface SimResult {
  ok: boolean;
  analysis: string;
  directive: string | null;
  measures: Record<string, number | null>;
  errors: string[];
  log: string;
  x: { name: string; values: number[]; unit: string; log: boolean } | null;
  traces: SimTrace[];
  op?: Record<string, number | null>; // operating point: vector -> value
  op_nets?: Record<string, number | null>; // schematic runs: net id -> volts
  op_refs?: Record<string, number | null>; // schematic runs: part -> amps
  netlist?: string; // schematic runs: the deck ngspice ran
  summary?: string; // plain text: rails and what each source delivers
  auto_sources?: { net: string; volts: number; source: string }[]; // supplies the backend added
  unreadable_power_nets?: string[]; // power nets without a readable voltage: no supply added
  models?: SimModels; // schematic runs: how each part that needed a model was handled
  needs_choice?: boolean; // nothing ran: `parts` have no model and wait for a choice
  parts?: ModelPart[];
  ran?: boolean; // false: the run was refused (see `note` and `generate`); no result data
  note?: string; // why the run was refused
  generate?: Record<string, { ok: boolean; error?: string }>; // per part asked to be generated from its datasheet
}

/** A stored simulation result (GET /api/v1/sim/results/<id>[/downsampled]). */
export interface SimResultRecord {
  ok: boolean;
  id?: string;
  state: "running" | "done" | "failed";
  error?: string | null;
  result?: SimResult | null;
}

/** GET /api/v1/sim/firmware/availability */
export type FirmwareAvailability =
  | { ok: true; available: true; version: string | null; chips: string[] }
  | { ok: true; available: false; hint: string };

/** One pin-map entry: the pad drives a net, or an ADC channel reads a net. */
export type FirmwarePin = { pad: string; drives: string; high: number } | { reads: string; adc: number };

/** The saved firmware-run setup; times in seconds. */
export interface FirmwareSetup {
  elf: string;
  chip: string;
  reference: string;
  coupling_step: number;
  run_length: number;
  pins: FirmwarePin[];
}

/** GET /api/v1/sim/firmware/setup (setup is null when none was saved) */
export interface FirmwareSetupResponse {
  ok: boolean;
  setup: FirmwareSetup | null;
  choices: Record<string, unknown>;
}

/** POST /api/v1/sim/firmware/run */
export type FirmwareRunResult =
  | {
      ok: true;
      serial_text: string;
      net_series: Record<string, { t: number[]; v: number[] }>;
      fidelity_notes: string[];
      sim_time_reached: number;
      coupling_step: number;
      labwired_version: string | null;
    }
  | { ok: false; message: string };

export type ModelChoice = "standin" | "exclude" | "generate";
export interface ModelOption {
  id: "standin" | "exclude" | "generate";
  label: string;
  available: boolean;
  reason?: string;
}
export interface ModelPart {
  ref: string;
  value: string;
  lib_id: string;
  kind: string | null;
  kind_label: string;
  options: ModelOption[];
}
export type SimModels = Record<string, { how: "builtin" | "standin" | "excluded"; model?: string; kind?: string | null; note?: string }>;

export interface PartDetail {
  lcsc: string;
  mpn: string;
  manufacturer: string;
  title: string;
  desc: string;
  category: string;
  package: string;
  images: string[];
  symbol_svg: string;
  footprint_svg: string;
  datasheet: string;
  url: string;
  stock: number;
  prices: { qty: number; usd: number }[];
  attributes: { name: string; value: string }[];
  rohs: boolean;
  min_order: number | null;
  library_type?: string; // base | expand (JLCPCB assembly)
  preferred?: boolean;
  jlc_stock?: number;
  jlc_prices?: { qty: number; usd: number }[];
}

export interface SearchHit {
  kind: "symbol" | "footprint" | "net" | "label" | "sheet" | "text" | "zone";
  file: string;
  label: string;
  detail: string;
  uuid?: string;
  at?: Pt;
  net?: number; // schematic net id
  net_name?: string;
  score: number;
}

export interface ProjectRow {
  name: string;
  path: string;
  root: string;
  sch: number;
  pcb: number;
  updated: number | null;
  /** The open project when it is not under NETLOOM_ROOTS: listed, but it cannot be deleted from the pane. */
  outside?: boolean;
}

export interface ProjectDraft {
  name: string;
  folder: string;
  description: string;
  base: string;
}

export interface ChatUsage {
  input_tokens: number;
  output_tokens: number;
  cost?: number;
  currency?: string;
}

export interface ChatUsageTotal {
  tokens: number;
  turns: number;
  cost?: number;
  currency?: string;
}

export interface ChatMention {
  kind: "part" | "net";
  name: string;
}

/** Structured tool row: the call and its result are two rows with the same tool id. */
export interface ChatToolInfo {
  phase: "call" | "result";
  id: string;
  name: string;
  args?: unknown;
  arguments?: unknown; // the key agent_core.ToolLog writes; `args` is the older spelling
  started?: number; // start time (ms since epoch) of the call
  result?: unknown;
  status?: string; // "error" marks a failed call
  duration_ms?: number;
}

export type ToolCallStatus = "running" | "done" | "error";

/** One tool call, built from structured rows or from legacy "→ name {args}" text rows. */
export interface ToolCall {
  id: string;
  name: string; // raw tool name
  title: string; // friendly name (the raw name when unknown)
  family: string; // icon family
  args: unknown; // parsed JSON, or the plain text when it cannot be parsed (cut legacy rows)
  result: unknown; // same; undefined while there is none
  status: ToolCallStatus;
  durationMs: number | null; // null when unknown (legacy rows carry no duration)
  summary: string; // one line, no newline
  error?: string; // first line of the error message
  paths: string[];
  started?: number;
  rowIds: string[];
}

/** Consecutive tool calls with no other row between them. */
export interface ToolGroup {
  calls: ToolCall[];
  count: number;
  totalMs: number; // sum of the known durations (legacy calls count 0)
  running: boolean;
}

export interface ChatRow {
  id: string;
  tool?: ChatToolInfo;
  ts: string;
  role: string; // user | agent | system
  /** The skill a user message was sent with. */
  skill?: string;
  /** A request sent in Plan mode: the run's answer is the plan. */
  plan_mode?: boolean;
  text: string;
  scope?: string[];
  items?: string[];
  usage?: ChatUsage; // on the row that closes an agent turn
  mentions?: ChatMention[];
  // mermaid blocks and netloom-plot blocks (plot = the server's parsed spec, plot_error = why it is none)
  seg?: ({ text: string } | { id: string; src: string } | { text: string; plot: unknown } | { text: string; plot_error: string })[];
  attachments?: ChatAttachment[];
  status?: "superseded" | "queued"; // its turn was rewound: not part of the active conversation
  steer?: boolean; // sent with Send now: shown in the transcript, never a chip
  group?: string; // version group of a resent message
  version?: number; // 1-based
  versions?: number;
  active?: boolean;
  model?: string; // model that wrote an agent row
}

/** A png / jpg / pdf stored with a chat thread. */
export interface ChatAttachment {
  name: string; // stored name
  type: string; // mime type
  size: number;
}

/** Answer of chat/rewind and chat/switch-version. */
export interface ChatRewind {
  done: boolean;
  id?: string;
  text?: string;
  conflict?: { kind: string; message: string; edits: { file: string; op: string; seq: number }[]; choices: { id: "keep" | "include"; label: string }[] };
}

export interface DatasheetInfo {
  mpn: string;
  lcsc: string;
  file: string;
  pages: number;
  outline: { title: string; page: number; level?: number }[];
  facts: { mpn: string; manufacturer: string; lcsc: string; package: string; description: string; attributes: { name: string; value: string }[]; source: string };
}

export interface ReviewFinding {
  id: string;
  check: string;
  source: "check" | "llm";
  ref: string;
  severity: string;
  text: string;
  fix_prompt: string;
  datasheet_checked: boolean;
  /** Part and 1-based page of the datasheet the finding was checked against. */
  datasheet?: string | null;
  page?: number | null;
  items: string[];
  net: string | null;
  dismissed: boolean;
}

export interface ReviewResult {
  file: string;
  findings: ReviewFinding[];
  errors: { ref: string; reason: string }[];
  llm: "ok" | "off" | "skipped";
  dismissed: number;
}

export interface ChatGhost {
  id: string;
  ts: string;
  kind: string;
  file: string;
  op: string;
  class: "small" | "destructive";
  reason: string;
  out_of_scope?: boolean; // edit touches parts/nets the request did not name
  scope_reason?: string;
  ghost: { added?: unknown[]; changed?: unknown[]; removed?: unknown[] };
  status?: "pending" | "stale"; // stale: the file changed and the edit no longer fits
  stale_reason?: string;
  error_reason?: string; // Apply was refused (the reason): the edit stays staged, apply again or dismiss
  channel?: string; // thread of the turn that proposed it
}

/** Effective model / effort of one thread; `source` says whether the thread or the global default set it. */
export interface ChatThreadSettings {
  model: string | null;
  model_source: "thread" | "default";
  effort: string | null;
  effort_source: "thread" | "default";
  model_default?: string; // global default, also while the thread has its own value
  effort_default?: string;
  models: string[];
  efforts: string[];
  quota?: ChatQuotaReading[]; // subscription limits of the active harness; absent without a usable reading
}

/** One subscription-limit reading: `used` is 0-100, times are Unix epoch seconds. */
export interface ChatQuotaReading {
  window: "five_hour" | "seven_day";
  used: number;
  resets_at: number | null;
  read_at: number;
}

/** The agent's open new-project proposal of a thread (agent.propose-project). */
export interface ProjectProposal extends ProjectDraft {
  id: string;
  prompt: string;
  problem?: string;
}

export interface ChatGate {
  id: string;
  kind?: string | null;
  question: string | null;
  choices: string[];
  stage: string | null;
  answered: boolean;
  /** agent_question gates only: the question as asked, its options and the recommended option id */
  asked?: string | null;
  options?: { id: string; label?: string; why?: string }[];
  recommended?: string | null;
  /** the recorded answer, once answered (choice is empty for an own free-text answer) */
  answer?: { choice: string; comment: string };
}

/** One thread of the picker. The readable fields are absent on an older server. */
export interface ChatChannel {
  id: string;
  label: string;
  count: number;
  updated: string | null;
  last: string;
  name?: string; // readable name: stored, first words of the first message, "New chat", "Main chat"
  last_activity?: string | number | null; // timestamp of the newest row
  messages?: number; // all rows of the thread
  tokens?: number;
  archived?: boolean;
}

export interface ChatState {
  channel: string;
  proposal?: ProjectProposal | null; // open until accepted or declined
  thread?: ChatThreadSettings;
  rows: ChatRow[];
  queue?: ChatRow[]; // messages waiting for the running turn, in server order
  channels: ChatChannel[];
  dispatch: Record<string, string>; // message id -> new | dispatched
  gate: ChatGate | null;
  ghosts: ChatGhost[];
  modes: { hermes: boolean; agent: boolean; agent_model: string | null; backend?: "agent" | "hermes" };
  plan: DesignPlan;
  notes: string;
  plan_mtime?: number; // when plan.json was last written (epoch seconds); absent without a plan file
  plan_error?: string; // the stored plan could not be read; `plan` is empty then
  busy?: boolean;
  turns?: Record<string, "running" | "queued">; // threads with an agent turn
  run?: BoardRun | null; // the project's staged whole-board run
  usage_total?: ChatUsageTotal | null; // whole thread; absent/null when no turn has usage
  paused?: "limit" | "calls"; // the thread's last run stopped at the usage limit or the tool-call cap (absent otherwise)
}

export interface BoardRunStage {
  id: string;
  title: string;
  status: "pending" | "running" | "passed" | "approved" | "failed";
  attempts: number;
  detail: string;
}
export interface BoardRun {
  id: string;
  prompt: string;
  status: "running" | "waiting" | "done" | "aborted";
  channel: string;
  stage: number;
  stalled: boolean;
  stages: BoardRunStage[];
}

/** .netloom/plan.json: what the design has settled. Entries may carry extra fields. */
export interface PlanPart {
  role: string;
  candidates?: unknown[];
  chosen?: unknown;
  ruled_out?: { mpn: string; why: string }[];
}
export interface DesignPlan {
  blocks: unknown[];
  parts: PlanPart[];
  decisions: unknown[];
  next: string[];
  [extra: string]: unknown;
}

export interface DeckInfo {
  components: { ref: string; nodes: string[]; value: string | null }[];
  nets: string[];
  analyses: string[];
  sources: string[];
  has_meas: boolean;
}

export type ExportFormat = "step" | "vrml";
/** A server-side 3D export job (kicad-cli step / vrml). */
export interface ExportJob {
  id: string;
  state: "running" | "done" | "failed";
  format: ExportFormat;
  file: string;
  phase: string;
  elapsed_s: number;
  download?: string;
  filename?: string;
  message?: string;
}

export type RenderFormat = "pdf" | "svg" | "dxf";
/** The options of a board DXF export (the other formats take none). */
export interface DxfOptions {
  layers: string[];
  per_layer: boolean;
  drill_holes: boolean;
}
/** A server-side schematic / board render job (kicad-cli pdf / svg). */
export interface RenderJob extends Omit<ExportJob, "format"> {
  format: RenderFormat;
}

/** A server-side hand-off job: one ZIP for another EDA tool. `warnings` lists the exports that failed. */
export interface HandoffJob extends Omit<ExportJob, "format"> {
  format: "zip";
  warnings?: string[];
}

export interface OutlinePlan {
  layer: string;
  unit: string;
  width_mm: number;
  height_mm: number;
  loops: number;
  graphics: { kind: "line" | "arc" | "circle"; points: Pt[] }[];
  holes: { at: Pt; diameter: number }[];
  skipped: Record<string, number>;
}

export interface AutoplaceResult {
  ok: boolean;
  applied: boolean;
  placed: { ref: string; at: Pt; rot: number; layer?: string }[];
  note?: string;
  connectors?: { ref: string; edge: string }[];
  decoupled?: { cap: string; ic: string; pin: string; gap_mm: number }[];
  decoupling_far?: string[];
  skipped_locked?: string[];
  not_placed?: string[];
  suggested_size?: [number, number];
  sections?: string[];
  /** Sections that did not fit their strip and were placed on the whole board. */
  sections_failed?: string[];
}

export interface SetupClass {
  name: string;
  nets: string[];
  clearance: number;
  track_width: number;
  via_diameter: number;
  via_drill: number;
  diff_pair_width: number;
  diff_pair_gap: number;
  fast?: boolean;
}
export interface StackRow {
  name: string;
  type: string;
  thickness?: number;
  material?: string;
  epsilon_r?: number;
}
export interface BoardSetup {
  rules: Record<string, number>;
  classes: SetupClass[];
  /** Net-to-class patterns in the order the board applies them (first match wins). */
  net_patterns?: { pattern: string; netclass: string }[];
  layers: { count: number; copper: string[] };
  stackup: StackRow[];
  thickness: number;
  mask: Record<string, number>;
  presets: { id: string; label: string; layers: number; rules: Record<string, number>; source: string; checked: string }[];
  project_file: string;
  has_project_file: boolean;
  /** differential pairs found from net names and the confirmed ones; absent on an older backend */
  diff_pairs?: {
    candidates: { base: string; positive: string; negative: string }[];
    confirmed: { base: string; positive: string | null; negative: string | null; gap: number | null; uncoupled_max: number | null; skew_max: number | null }[];
  };
}

export type RouteJobState = "running" | "stopping" | "stopped" | "finished" | "kept" | "discarded" | "error";
export interface RouteJob {
  id: string;
  file: string;
  state: RouteJobState;
  preset: string;
  layers: string[];
  lines: string[];
  routed: number | null;
  unrouted: number | null;
  /** names of the nets that still have open connections */
  open_nets: string[];
  tracks: number | null;
  vias: number | null;
  ghost: string | null;
  note: string;
  error: string;
  partial: boolean;
  elapsed_s: number;
}
export interface RoutePreset {
  name: string;
  label: string;
  layers: string[];
  max_layers: number | null;
  options: { passes: number; via_costs: number; plane_via_costs: number; start_ripup_costs: number };
}
/** One "autoroute" push event: a progress line and / or a state change of a board's job. */
export interface RouteEvent {
  file: string;
  job: string;
  state: RouteJobState;
  line?: string;
  note?: string;
  error?: string;
  ghost?: string | null;
  routed?: number;
  unrouted?: number;
  open_nets?: string[];
  partial?: boolean;
}

export type FabProblem =
  | { kind: "missing_lcsc" }
  | { kind: "rotation_offset"; from: string; to: string }
  | { kind: "rotation_manual" }
  | { kind: "dnp" };
/** The design rule check of a fabrication job; `reason` says why it did not run. */
export interface FabDrc { ran: boolean; unrouted: number; errors: number; warnings: number; reason: string }
/** A copper zone layer with no fill after the refill; `ran` false = the check did not run. */
export interface FabEmptyZone { uuid: string; name: string; net: string; layer: string }
export interface FabZones { ran: boolean; reason: string; empty: FabEmptyZone[] }
export interface FabJob {
  id: string;
  state: "running" | "done" | "failed" | "needs_confirmation";
  house: string;
  file: string;
  current: string | null;
  steps: { name: string; state: "pending" | "running" | "done" | "failed" }[];
  elapsed_s: number;
  drc?: FabDrc;
  zones?: FabZones | null;
  ready?: boolean;
  files?: { name: string; kind: string; size: number; url: string }[];
  zip?: string;
  zip_name?: string;
  audit?: { designators: string[]; value: string; footprint: string; problems: FabProblem[] }[];
  totals?: {
    bom_rows?: number; cpl_rows?: number; filtered_orphans?: number; filtered_orphan_samples?: string[];
    basic_count?: number; extended_count?: number; extended_fee_usd?: number; enrich_errors?: { lcsc: string; error: string }[];
  };
  failed_step?: string;
  message?: string;
}

/** One Gerber layer of a fab job as an image; `bounds` is [x0, y0, x1, y1] in board mm. */
export interface FabLayer { name: string; url: string; bounds: [number, number, number, number] }
export interface FabLayers { ok: boolean; layers: FabLayer[] }

export interface PriceRung {
  qty: number;
  usd: number;
}
/** One LCSC code's catalog price: its ladder and when it was fetched, or why there is none. */
export interface PriceEntry {
  ladder?: PriceRung[];
  fetched?: number; // unix seconds
  none?: boolean;
  reason?: string;
}

export type PriceSource = "lcsc" | "digikey" | "mouser";
/** One rung of a per-source ladder: the price per piece from `qty` on, in the entry's currency. */
export interface SourcePriceRung {
  qty: number;
  price: number;
}
/** A source that has a price for the MPN. */
export interface SourcePriced {
  ladder: SourcePriceRung[];
  stock: number;
  currency: string;
  fetched: string; // ISO-8601
  note?: string;
}
/** A source that has none, and why. */
export interface SourceNoPrice {
  none: true;
  reason: string;
}
export type SourcePrice = SourcePriced | SourceNoPrice;
/** One MPN line as sent: the MPN and its LCSC code where there is one. */
export interface MpnLine {
  mpn: string;
  lcsc?: string;
}
/** One MPN line as the server resolved it. */
export interface ResolvedMpnLine {
  mpn: string;
  lcsc: string | null;
  reason?: string;
}
/** What /api/v1/prices returns for MPN lines: per MPN and per source, plus the resolved lines. */
export interface MpnPriceAnswer {
  mpns: Record<string, Record<PriceSource, SourcePrice>>;
  lines: ResolvedMpnLine[];
}

// ---- part generator, symbol editor, footprint editor (Library workspace) ---- //

export interface PartPin {
  number: number;
  name: string;
  type: string;
  /** The datasheet does not state the type: it was guessed and wants a look. */
  guess?: boolean;
  /** 1-based datasheet page the pin was read from. */
  page?: number;
}

/** Where a package dimension comes from: a datasheet page, or the standard package table. */
export interface DimSource {
  page?: number;
  standard_table?: boolean;
}

export interface PartDims {
  layout?: "single" | "dual" | "quad";
  pad_count?: number;
  pitch_mm?: number | null;
  pad_size_mm?: [number, number];
  body_size_mm?: [number, number];
  row_span_mm?: number | null;
  exposed_pad_mm?: [number, number] | null;
  smd?: boolean;
  override?: boolean;
  sources?: Partial<Record<"layout" | "pad_count" | "pitch_mm" | "pad_size_mm" | "body_size_mm" | "row_span_mm" | "exposed_pad_mm" | "smd", DimSource>>;
}

export interface PartDraft {
  part: string;
  package?: string;
  description?: string;
  manufacturer?: string;
  datasheet?: string;
  pins: PartPin[];
  dims?: PartDims;
}

export interface PartGenLog {
  step: string;
  text: string;
}

export interface PartGenJob {
  job: string;
  status: "running" | "done" | "failed";
  part: string;
  log: PartGenLog[];
  errors: string[];
  warnings: string[];
  draft?: PartDraft;
  reason?: string;
}

export interface PartGenPreview {
  errors: string[];
  warnings: string[];
  symbol: SymbolItem | null;
  footprint: Footprint | null;
  package: string;
  dims?: PartDims;
  dims_source: string;
  pin_pages?: Record<string, number>;
  dim_sources?: Record<string, number | "standard table">;
}

export interface LibFinding {
  level: "error" | "warning";
  code: string;
  text: string;
  pins?: number[];
  pads?: number[];
}

export interface SymPin {
  unit: number;
  number: string;
  name: string;
  type: string;
  shape: string;
  at: Pt;
  angle: number;
  length: number;
  hidden: boolean;
}

export interface SymGraphic {
  unit: number;
  kind: string;
  a?: Pt;
  b?: Pt;
  pts?: Pt[];
  fill?: string;
  width?: number;
  locked?: boolean;
  data?: Record<string, unknown>;
  raw?: string;
}

export interface SymDesc {
  name: string;
  power: boolean;
  extends?: string | null;
  units: number;
  fields: Record<string, string>;
  pin_names?: { offset: number; hide: boolean };
  pin_numbers?: { hide: boolean };
  pins: SymPin[];
  graphics: SymGraphic[];
  kept?: number;
}

export interface FpPad {
  number: string;
  type: string;
  shape: string;
  at: Pt;
  angle: number;
  size: Pt;
  drill: number | null;
  layers: string[];
  rratio: number;
  zone_connect: number | null;
  property: string;
}

export interface FpGraphic {
  kind: "line" | "rect" | "circle" | "poly";
  layer: string;
  width: number;
  a?: Pt;
  b?: Pt;
  c?: Pt;
  r?: number;
  pts?: Pt[];
  fill?: boolean;
}

export interface FpDesc {
  name: string;
  descr: string;
  tags: string;
  attr: string;
  pads: FpPad[];
  graphics: FpGraphic[];
  kept?: number;
}

/** One entry of GET /api/v1/files. Folders carry `children`; `omitted` counts
 *  entries the server cut off at its per-folder cap. */
export interface FileNode {
  name: string;
  path: string;
  kind: string;
  hidden: boolean;
  size?: number;
  modified?: string;
  children?: FileNode[];
  omitted?: number;
}
export interface FilesTree extends FileNode { ok: boolean; truncated?: boolean }

// ---- assemblies (#426; scripts/netloom/assembly.py) ------------------------- //

/** Six degrees of freedom: the outline centre at (x, y), y down as in KiCad, the bottom face
 *  at z; turned by `rot` about z, then tilted by `ry` about y and `rx` about x (degrees). */
export interface AsmPlace { x: number; y: number; z: number; rot: number; rx?: number; ry?: number }
export interface AsmPower { supplies_ma: Record<string, number>; draws_ma: Record<string, number> }
export interface AsmBoard { id: string; name: string; pcb: string; place: AsmPlace; power?: AsmPower; source?: string }
/** Where the cable leaves the connector, in the board's frame as the PCB editor shows it. */
export type AsmExit = "auto" | "up" | "down" | "right" | "left" | "top" | "bottom";
export interface AsmEnd { board: string; ref: string; exit?: AsmExit; plug?: "female" | "male" }
export interface AsmWire { n: number; from: string; to: string }
export interface AsmCable { id: string; from: AsmEnd; to: AsmEnd; length_mm: number | null; type: string; wires: AsmWire[] }
export type EnclosureScrew = "M2" | "M2.5" | "M3" | "M4";
/** The enclosure settings of an assembly (mm); the backend fills what is missing. */
export interface AsmEnclosure {
  wall: number; clearance: number; floor: number; lid: number; standoff: number;
  opening_margin: number; connector_height: number; screw: EnclosureScrew;
}
export type EnclosureFormat = "step" | "stl" | "glb";
export interface Assembly { schema: string; name: string; boards: AsmBoard[]; cables: AsmCable[]; enclosure?: AsmEnclosure }
export interface AsmPad { number: string; net: string; at: [number, number] }
export interface AsmConnector {
  ref: string; value: string; lib: string; side: "F" | "B"; at: [number, number]; pads: AsmPad[];
  rot?: number;
  gender?: "male" | "female" | null;   // read from the footprint: a pin header is male
}
export interface AsmBoardInfo {
  outline: [number, number, number, number];
  center: [number, number];
  size: [number, number];
  thickness: number;
  outline_missing?: boolean;     // no Edge.Cuts yet: size is a stand-in square
  connectors: AsmConnector[];
  holes: { ref: string; at: [number, number]; d: number }[];
  refs: string[];
  rev: string;
}
export type AsmSeverity = "error" | "warning" | "info" | "ok";
export interface AsmFinding {
  kind: string;
  severity: AsmSeverity;
  message: string;
  cable?: string;
  wire?: number;
  wires?: number[];
  boards?: string[];
  fix?:
    | { action: "swap"; cable: string; wires: [number, number]; label: string }
    | { action: "set-type"; cable: string; type: string; label: string }
    | { action: "set-plug"; cable: string; end: "from" | "to"; plug: "female" | "male"; label: string };
}
/** A cable type of the catalog; a cable's `type` is one of these ids or free text. */
export interface AsmCableType {
  id: string;
  label: string;
  pitch_mm: number | null;
  max_a: number;
  awg: number;
  dia_mm: number;
}
export interface AsmResolved {
  file: string;
  assembly: Assembly;
  boards: Record<string, AsmBoardInfo | null>;
  problems: Record<string, string>;
  checks: AsmFinding[];
  cable_types: AsmCableType[];
}
export interface AsmSuggestion {
  type: string | null;            // the cable type that fits both connectors
  wires: AsmWire[];
  unmatched_from: string[];
  unmatched_to: string[];
  from_pads: AsmPad[];
  to_pads: AsmPad[];
}

/** One KiCad file of a BoardRepo preview (boardrepo._entry): sch/pcb carry the parsed
 *  document or the parse error, the other kinds are listed only. */
export interface BoardRepoFile {
  path: string;
  kind: "sch" | "pcb" | "pro" | "dru" | "sym" | "mod";
  status: "ok" | "error" | "not_parsed";
  document?: SchDocument | PcbDocument;
  error?: string;
}

export interface BoardRepoBomRow { refs: string[]; value: string; footprint: string; quantity: number }

export interface BoardRepoPreview {
  preview_id: string; name: string; author: string; license: string; version: string; source_url: string;
  readme: string; files: BoardRepoFile[]; bom: BoardRepoBomRow[];
}

/** The successful preview envelope of POST /api/v1/boardrepo/preview. */
export interface BoardRepoEnvelope {
  schema: string; ok: true; source: string; untrusted: boolean; untrusted_note?: string;
  data: BoardRepoPreview;
}

/** The board shown by a preview project (the `boardrepo` field of GET /project and /projects). */
export interface BoardRepoShown { owner: string; board: string; version: string; license: string; author: string }
/** The preview fields of GET /api/v1/project and /api/v1/projects. */
export interface PreviewFields { preview?: boolean; boardrepo?: BoardRepoShown }
/** GET /api/v1/projects. `roots` are the NETLOOM_ROOTS folders that exist, as realpaths in order. */
export interface ProjectsListing extends PreviewFields {
  current: string; projects: ProjectRow[]; busy?: string | null; roots?: string[];
}
/** POST /api/v1/boardrepo/preview-open */
export interface BoardRepoPreviewOpened extends BoardRepoShown { ok: boolean; path: string; name?: string }
/** POST /api/v1/boardrepo/preview-close: `path` is the project returned to ("" when there was none). */
export interface BoardRepoPreviewClosed { ok: boolean; closed: boolean; path: string }
/** POST /api/v1/boardrepo/clone-cached */
export interface BoardRepoCloneCached extends BoardRepoShown { ok: boolean; path: string; name?: string }
/** POST /api/v1/boardrepo/cache-clear */
export interface BoardRepoCacheCleared { ok: boolean; files: number; bytes: number; closed_preview: boolean }

/** POST /api/v1/boardrepo/clone: the project switch result plus the board's metadata. */
export interface BoardRepoClone {
  path: string; name: string; version: string; author: string; license: string; source_url: string;
}

/** One hit of POST /api/v1/boardrepo/search. The display fields are marked by the server
 * ("[UNTRUSTED BOARDREPO DATA: ...]"); `link` is plain and opens the board. */
export interface BoardRepoHit { owner: string; board: string; title: string; description: string; version: string; link: string }
export interface BoardRepoSearchResult { ok: boolean; hits: BoardRepoHit[] }

/** POST /api/v1/calc request: kind plus that calculator's inputs (null = empty field; the backend answers with its error). */
export type CalcBody =
  | { kind: "trace-width"; current_a: number | null; rise_k: number | null; copper_um: number | null; internal: boolean }
  | { kind: "impedance"; type: "microstrip"; width_mm: number | null; height_mm: number | null; er: number | null; t_um: number | null }
  | { kind: "impedance"; type: "stripline"; width_mm: number | null; spacing_mm: number | null; er: number | null; t_um: number | null }
  | { kind: "via-current"; drill_mm: number | null; plating_um: number | null; rise_k: number | null };

/** The calculator answer; `ipc2221_external_mm` comes with trace width only. */
export type CalcResponse =
  | { ok: true; value: number; unit: string; method: string; note: string; ipc2221_external_mm?: number }
  | { ok: false; error: string };
