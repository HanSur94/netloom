// Turns chat rows into tool calls and groups. Structured rows (`row.tool`) pair
// by tool id in any order; legacy text rows ("→ name {args}" then "  {...}")
// become the same objects, so the chat rendering needs neither format.
import type { ChatRow, ToolCall, ToolGroup } from "../api/types";
import { toolFamily } from "../ui/toolIcons";

export const SUMMARY_LIMIT = 100;
const VALUE_LIMIT = 40;
const EXT = "kicad_sch|kicad_pcb|kicad_pro|kicad_mod|kicad_sym|cir|sp|net|json|csv|pdf|svg|png|jpg|step|stp|gbr|drl|zip|txt|md|py|ts|html|mmd|mermaid|yml|yaml|toml|xml|log|lib|mod|kicad_wks|kicad_prl|kicad_dru|raw|asc|gerber|gtl|gbl|gto|gbo|gts|gbs|gko|dxf|wrl|stl|jpeg|webp|gif|ini|cfg|tsv|xlsx|odt|docx|sh|js|tsx|css";
const PATH_RE = new RegExp(`^[\\w./@+-]*[\\w-]\\.(?:${EXT})$`, "i");
// Anything with a directory part and a file extension counts too.
const PATH_RE_DIR = /^[\w.@+-]*(?:\/[\w.@+-]+)+\.[A-Za-z]\w{0,9}$/;
const isPath = (t: string) => PATH_RE.test(t) || PATH_RE_DIR.test(t);

const isLegacyCall = (r: ChatRow) => r.role !== "user" && r.text.startsWith("→");
const isLegacyResult = (r: ChatRow) => r.role !== "user" && /^ {2}\{/.test(r.text);
/** A row that belongs to a tool call (the call or its result), not a message. */
export const isToolRow = (r: ChatRow) => !!r.tool || isLegacyCall(r) || isLegacyResult(r);

/** JSON when it parses; the text itself when it does not (a cut legacy row). */
function parseLoose(text: string): unknown {
  const t = text.trim();
  if (!t) return undefined;
  try {
    return JSON.parse(t);
  } catch {
    return t;
  }
}

export function truncate(s: string, n: number): string {
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

const oneLine = (s: string) => s.replace(/\s+/g, " ").trim();

function show(v: unknown): string {
  return oneLine(typeof v === "string" ? v : (JSON.stringify(v) ?? ""));
}

function summarize(args: unknown, result: unknown): string {
  const parts: string[] = [];
  if (args && typeof args === "object" && !Array.isArray(args)) {
    for (const [k, v] of Object.entries(args)) parts.push(`${k}: ${truncate(show(v), VALUE_LIMIT)}`);
  } else if (args !== undefined) parts.push(show(args));
  const res = result === undefined ? "" : show(result);
  const line = [parts.join(", "), res && `→ ${res}`].filter(Boolean).join(" ");
  return truncate(oneLine(line), SUMMARY_LIMIT);
}

function friendlyName(name: string, args: unknown): string {
  const fmt = args && typeof args === "object" ? (args as Record<string, unknown>).format : undefined;
  if (name === "run.netlist" && typeof fmt === "string" && fmt.toLowerCase() === "spice") return "Export SPICE netlist";
  const KNOWN: Record<string, string> = { "files.read": "Read file", "files.list": "List files", "files.write": "Write file", "doc.read": "Read document", "doc.search": "Search documents", "doc.view-image": "View document image" };
  if (KNOWN[name]) return KNOWN[name];
  // Any other tool: "parts.find-part" -> "Parts: find part".
  const dot = name.indexOf(".");
  const words = (x: string) => x.replace(/[-_]+/g, " ").trim();
  const cap = (x: string) => x.charAt(0).toUpperCase() + x.slice(1);
  return dot > 0 ? `${cap(words(name.slice(0, dot)))}: ${words(name.slice(dot + 1))}` : cap(words(name));
}

function errorLine(result: unknown): string {
  let msg: unknown = result;
  if (result && typeof result === "object") {
    const o = result as Record<string, unknown>;
    msg = o.error ?? o.message ?? JSON.stringify(result);
  }
  const text = typeof msg === "string" ? msg : String(msg ?? "");
  // an error that wraps a tool's JSON report ("autoroute failed: {…"message": "…"}"): show its message
  const brace = text.indexOf("{");
  if (brace >= 0) {
    try {
      const inner = JSON.parse(text.slice(brace)) as { error?: unknown; message?: unknown };
      const e = inner.error && typeof inner.error === "object" ? (inner.error as { message?: unknown }).message : inner.error ?? inner.message;
      if (typeof e === "string" && e.trim()) return `${text.slice(0, brace).trim()} ${e.trim()}`.trim();
    } catch {
      // not JSON after all: the first line it is
    }
  }
  return text.split(/\r?\n/).find((l) => l.trim())?.trim() ?? "";
}

function findPaths(v: unknown, out: Set<string>): void {
  if (typeof v === "string") {
    for (const tok of v.split(/[\s"'(),;:]+/)) if (isPath(tok)) out.add(tok);
  } else if (Array.isArray(v)) v.forEach((x) => findPaths(x, out));
  else if (v && typeof v === "object") Object.values(v).forEach((x) => findPaths(x, out));
}

interface Raw {
  id: string;
  name: string;
  args: unknown;
  result: unknown;
  hasResult: boolean;
  failed: boolean;
  closed: boolean; // legacy: a later row exists, so the call is over
  duration: number | null;
  started?: number;
  rowIds: string[];
}

function build(c: Raw): ToolCall {
  const resultError = !!c.result && typeof c.result === "object" && typeof (c.result as Record<string, unknown>).error === "string";
  const failed = c.failed || resultError;
  const paths = new Set<string>();
  findPaths(c.args, paths);
  findPaths(c.result, paths);
  return {
    id: c.id,
    name: c.name,
    title: friendlyName(c.name, c.args),
    family: toolFamily(c.name),
    args: c.args,
    result: c.result,
    status: failed ? "error" : c.hasResult || c.closed ? "done" : "running",
    durationMs: c.duration,
    summary: summarize(c.args, failed ? undefined : c.result),
    ...(failed && { error: errorLine(c.result) }),
    paths: [...paths],
    ...(c.started !== undefined && { started: c.started }),
    rowIds: c.rowIds,
  };
}

/** Groups of consecutive tool calls; any other row between two calls starts a new group. */
export function toolGroups(rows: ChatRow[]): ToolGroup[] {
  const groups: ToolGroup[] = [];
  let run: Raw[] = [];
  let byId = new Map<string, Raw>();
  let legacy: Raw | null = null;
  const flush = () => {
    if (run.length) {
      const calls = run.map(build);
      groups.push({
        calls,
        count: calls.length,
        totalMs: calls.reduce((a, c) => a + (c.durationMs ?? 0), 0),
        running: calls.some((c) => c.status === "running"),
      });
    }
    run = [];
    byId = new Map();
    legacy = null;
  };
  rows.forEach((r, i) => {
    if (!isToolRow(r)) return flush();
    const t = r.tool;
    if (t) {
      let c = byId.get(t.id);
      if (!c) {
        c = { id: t.id, name: t.name, args: undefined, result: undefined, hasResult: false, failed: false, closed: false, duration: null, rowIds: [] };
        byId.set(t.id, c);
        run.push(c);
      }
      c.rowIds.push(r.id);
      if (t.name) c.name = t.name;
      if (t.phase === "call") {
        c.args = t.arguments !== undefined ? t.arguments : t.args;
        c.started = t.started;
      } else {
        c.result = t.result;
        c.hasResult = true;
        c.failed = t.status === "error";
      }
      if (t.duration_ms !== undefined) c.duration = t.duration_ms;
    } else if (isLegacyCall(r)) {
      const m = /^→\s*(\S+)\s*([\s\S]*)$/.exec(r.text);
      legacy = { id: r.id, name: m?.[1] ?? "", args: parseLoose(m?.[2] ?? "") ?? {}, result: undefined, hasResult: false, failed: false, closed: i < rows.length - 1, duration: null, rowIds: [r.id] };
      run.push(legacy);
    } else if (legacy && !legacy.hasResult) {
      legacy.result = parseLoose(r.text);
      legacy.hasResult = true;
      legacy.rowIds.push(r.id);
    }
  });
  flush();
  return groups;
}
