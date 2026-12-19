// Bill of materials of the open schematic: one line per value + footprint,
// built in the browser from the document the editor already has. Parts with
// "In BOM" off are left out; "Do not populate" parts get their own DNP lines.
// Lines are costed from LCSC price ladders (cached by the server) and manual
// prices; a line can ask the agent for alternatives and take one over.

import { keepInput } from "../ui/keepInput";
import { ApiError, chatSend, chatState, fetchPrices, setManualPrice } from "../api/client";
import type { Command } from "../api/client";
import type { ChatRow, MpnLine, MpnPriceAnswer, PriceEntry, PriceRung, PriceSource, SchDocument, SourcePrice } from "../api/types";
import { renderText } from "./chat";

export interface BomLine {
  refs: string[];
  value: string;
  footprint: string;
  qty: number;
  dnp: boolean;
  /** LCSC code of the line's parts ("" when none carries one) */
  lcsc: string;
  /** manufacturer part number of the line's parts ("" when none carries one) */
  mpn: string;
  /** uuids of every schematic symbol of the line (all units) */
  symbols: string[];
}

const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });
const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const LCSC_FIELDS = ["lcsc part", "lcsc", "jlcpcb part", "jlc part"];
/** The thread the BOM asks the agent in (never the one open in the chat panel). */
export const BOM_CHANNEL = "b0e0b0e0";

const MPN_FIELDS = ["mpn", "manufacturer part number"];

function mpnOf(fields: { name: string; text: string }[]): string {
  const hit = fields.find((f) => MPN_FIELDS.includes(f.name.trim().toLowerCase()) && f.text.trim());
  return hit ? hit.text.trim() : "";
}

function lcscOf(fields: { name: string; text: string }[]): string {
  for (const want of LCSC_FIELDS) {
    const hit = fields.find((f) => f.name.trim().toLowerCase() === want && f.text.trim());
    if (hit) return hit.text.trim();
  }
  return "";
}

export function bomLines(doc: Pick<SchDocument, "symbols">): BomLine[] {
  const seen = new Set<string>(); // a multi-unit part counts once
  const lines = new Map<string, BomLine>();
  const codes = new Map<string, string>(); // ref -> its LCSC code
  const mpns = new Map<string, string>(); // ref -> its MPN
  const byRef = new Map<string, BomLine>();
  for (const s of doc.symbols) {
    if (s.power || !s.in_bom || !s.ref || s.ref.startsWith("#")) continue;
    if (seen.has(s.ref)) {
      if (s.uuid) byRef.get(s.ref)?.symbols.push(s.uuid); // a further unit of a counted part
      continue;
    }
    seen.add(s.ref);
    const footprint = s.fields.find((f) => f.name === "Footprint")?.text || "";
    const key = [s.value, footprint, s.dnp ? "dnp" : ""].join("\u001f");
    const line: BomLine = lines.get(key) || { refs: [], value: s.value, footprint, qty: 0, dnp: s.dnp, lcsc: "", mpn: "", symbols: [] };
    line.refs.push(s.ref);
    line.qty += 1;
    if (s.uuid) line.symbols.push(s.uuid);
    codes.set(s.ref, lcscOf(s.fields));
    mpns.set(s.ref, mpnOf(s.fields));
    byRef.set(s.ref, line);
    lines.set(key, line);
  }
  const out = [...lines.values()];
  out.forEach((l) => {
    l.refs.sort(natural);
    l.lcsc = l.refs.map((r) => codes.get(r) || "").find(Boolean) || ""; // first code in reference order
    l.mpn = l.refs.map((r) => mpns.get(r) || "").find(Boolean) || "";
  });
  return out.sort((a, b) => Number(a.dnp) - Number(b.dnp) || natural(a.refs[0], b.refs[0]));
}

// ---- costing ------------------------------------------------------------------ //

/** The rung a quantity buys at: the largest ladder quantity not above it; when
 *  every rung is above it, the lowest rung (flagged). An empty ladder has no price. */
export function rungFor(ladder: PriceRung[] | undefined, qty: number): { usd: number; lowest: boolean } | null {
  const rungs = (ladder || []).filter((r) => isFinite(r.qty) && isFinite(r.usd)).sort((a, b) => a.qty - b.qty);
  if (!rungs.length) return null;
  const fit = rungs.filter((r) => r.qty <= qty);
  return fit.length ? { usd: fit[fit.length - 1].usd, lowest: false } : { usd: rungs[0].usd, lowest: true };
}

/** Where a line's manual price is stored: its LCSC code, else value + footprint. */
export const lineKey = (l: Pick<BomLine, "lcsc" | "value" | "footprint">): string => l.lcsc || JSON.stringify([l.value, l.footprint]);

export interface LineCost {
  unit: number | null;
  total: number | null;
  source: "manual" | "catalog" | "none";
  /** the catalog price is the lowest rung although fewer parts are needed */
  lowestRung: boolean;
}

/** One line for `boards` boards: the unit price at the quantity that buys
 *  (boards x parts per board), and the line total for ONE board. */
export function costLine(line: BomLine, boards: number, ladder?: PriceRung[], manual?: number): LineCost {
  if (manual !== undefined && isFinite(manual)) return { unit: manual, total: manual * line.qty, source: "manual", lowestRung: false };
  const rung = rungFor(ladder, Math.max(1, boards) * line.qty);
  if (!rung) return { unit: null, total: null, source: "none", lowestRung: false };
  return { unit: rung.usd, total: rung.usd * line.qty, source: "catalog", lowestRung: rung.lowest };
}

export const SOURCES: PriceSource[] = ["lcsc", "digikey", "mouser"];
export const SOURCE_NAMES: Record<PriceSource, string> = { lcsc: "LCSC", digikey: "DigiKey", mouser: "Mouser" };

/** What one distributor asks for a line, in that distributor's own currency (never converted). */
export interface SourceCost {
  source: PriceSource;
  unit: number | null;
  total: number | null;
  currency: string;
  /** null when the source does not say */
  stock: number | null;
  lowestRung: boolean;
  /** ISO-8601 time the source's price was fetched */
  fetched?: string;
  /** why there is no price */
  reason?: string;
  /** the manual price stands in for the source's own */
  manual: boolean;
  /** the price is the USD per-code LCSC ladder, not this source's own answer */
  fallback?: boolean;
  /** the cheapest source that has the part in stock; at most one per line */
  cheapest: boolean;
}

/** The index of the source to mark: the lowest unit price among the in-stock, priced
 *  sources that share the currency of the first such source; a tie goes to the earlier one. -1: none. */
export function cheapestInStock(sources: SourceCost[]): number {
  const ok = (s: SourceCost) => !s.manual && s.unit !== null && !!s.currency && s.stock !== null && s.stock > 0;
  const first = sources.find(ok);
  let best = -1;
  sources.forEach((s, i) => {
    if (!first || !ok(s) || s.currency !== first.currency) return;
    if (best < 0 || s.unit! < sources[best].unit!) best = i;
  });
  return best;
}

/** One price per source (LCSC, DigiKey, Mouser) for a line, or null without a per-source answer.
 *  A manual price replaces every source's price and leaves no mark. `lcscEntry` is the per-code
 *  LCSC price, used for the LCSC row when the per-source answer has none for it (stock unknown). */
export function sourceCosts(
  line: BomLine, boards: number, answer?: Partial<Record<PriceSource, SourcePrice>>, lcscEntry?: PriceEntry, manual?: number,
): SourceCost[] | null {
  if (!answer) return null;
  const qty = Math.max(1, boards) * line.qty;
  const hasManual = manual !== undefined && isFinite(manual);
  const out: SourceCost[] = [];
  for (const source of SOURCES) {
    const a = answer[source];
    if (!a && !(source === "lcsc" && lcscEntry)) continue;
    let rung: ReturnType<typeof rungFor> = null;
    let row: Pick<SourceCost, "source" | "currency" | "stock" | "fetched" | "reason">;
    if (a && !("none" in a)) {
      rung = rungFor(a.ladder.map((r) => ({ qty: r.qty, usd: r.price })), qty);
      row = { source, currency: a.currency || "", stock: typeof a.stock === "number" && isFinite(a.stock) ? a.stock : null, fetched: a.fetched };
    } else {
      if (source === "lcsc" && lcscEntry) rung = rungFor(lcscEntry.ladder, qty);
      row = rung
        ? { source, currency: "USD", stock: null }
        : { source, currency: "", stock: null, reason: (a as { reason?: string } | undefined)?.reason || lcscEntry?.reason };
    }
    const unit = hasManual ? manual! : rung ? rung.usd : null;
    out.push({
      ...row, unit, total: unit === null ? null : unit * line.qty, lowestRung: !hasManual && !!rung?.lowest, manual: hasManual,
      cheapest: false,
      ...(hasManual ? { currency: "USD" } : {}),
      ...(!hasManual && rung && !(a && !("none" in a)) ? { fallback: true } : {}),
    });
  }
  const best = cheapestInStock(out);
  if (best >= 0) out[best].cheapest = true;
  return out;
}

export interface SourceTotal {
  currency: string;
  /** cost of the fitted lines of one board this source priced, in `currency` */
  total: number;
  /** fitted lines this source did not price */
  unpriced: number;
}

export interface BoardCost {
  /** cost of the fitted lines of one board that have a price */
  total: number;
  /** fitted lines without a price: the total is incomplete while this is above 0 */
  unpriced: number;
  /** per distributor that priced a fitted line; absent without per-source prices */
  sources?: Partial<Record<PriceSource, SourceTotal>>;
}

export function boardCost(lines: BomLine[], costs: LineCost[], perSource?: (SourceCost[] | null)[]): BoardCost {
  let total = 0;
  let unpriced = 0;
  // per source, in line order: the source's own answer (its currency), a USD-only price (manual, per-code
  // ladder) or nothing. Every fitted line is one of them, so a total is complete or says how many it lacks.
  type Part = { own: boolean; currency: string; total: number } | null;
  const parts: Record<PriceSource, Part[]> = { lcsc: [], digikey: [], mouser: [] };
  lines.forEach((l, i) => {
    if (l.dnp) return;
    if (costs[i].total === null) unpriced += 1;
    else total += costs[i].total!;
    for (const k of SOURCES) {
      const row = perSource?.[i]?.find((s) => s.source === k);
      let part: Part = null;
      if (row) {
        if (row.total !== null) part = { own: !row.manual && !row.fallback, currency: row.currency, total: row.total };
      } else if (costs[i].total !== null && (costs[i].source === "manual" || k === "lcsc")) {
        part = { own: false, currency: "USD", total: costs[i].total! };
      }
      parts[k].push(part);
    }
  });
  const sources: Partial<Record<PriceSource, SourceTotal>> = {};
  for (const k of SOURCES) {
    const own = parts[k].find((p) => p?.own && p.currency);
    const currency = own ? own.currency : parts[k].some((p) => p && !p.own) ? "USD" : "";
    if (!currency) continue; // priced nothing
    const t: SourceTotal = { currency, total: 0, unpriced: 0 };
    for (const p of parts[k]) {
      if (p && p.currency === currency) t.total += p.total;
      else t.unpriced += 1; // no price, or in another currency: never added
    }
    sources[k] = t;
  }
  return perSource?.some(Boolean) ? { total, unpriced, sources } : { total, unpriced };
}

export const money = (n: number | null): string => (n === null ? "" : n >= 1 ? n.toFixed(2) : String(+n.toFixed(4)));

/** A quantity input's text as a number of boards; anything unusable is the default. */
export function boardsOf(text: string, fallback = 10): number {
  const n = Math.floor(Number(text));
  return isFinite(n) && n >= 1 ? Math.min(n, 1_000_000) : fallback;
}

// ---- CSV ------------------------------------------------------------------------ //

const cell = (v: string | number) => (/[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
const rows = (table: (string | number)[][]) => table.map((row) => row.map(cell).join(",")).join("\n") + "\n";

/** Refs, Value, Footprint, Qty, DNP - and, with costs, the LCSC code and prices. */
export function bomCsv(lines: Pick<BomLine, "refs" | "value" | "footprint" | "qty" | "dnp">[], costs?: LineCost[], perSource?: (SourceCost[] | null)[]): string {
  if (!costs) return rows([["Refs", "Value", "Footprint", "Qty", "DNP"], ...lines.map((l) => [l.refs.join(" "), l.value, l.footprint, l.qty, l.dnp ? "DNP" : ""])]);
  if (perSource?.some(Boolean)) {
    return rows([
      ["Refs", "Value", "Footprint", "Qty", "DNP", "LCSC", "Unit price", "Line total", "Price source", "Distributor", "Currency"],
      ...lines.flatMap((l, i) => {
        const head = [l.refs.join(" "), l.value, l.footprint, l.qty, l.dnp ? "DNP" : "", (l as BomLine).lcsc || ""];
        const srcs = perSource[i];
        if (!srcs) return [[...head, money(costs[i].unit), money(costs[i].total), costs[i].source === "none" ? "" : costs[i].source, "", ""]];
        return srcs.map((s) => [...head, money(s.unit), money(s.total), s.unit === null ? "" : s.manual ? "manual" : "catalog", SOURCE_NAMES[s.source], s.unit === null ? "" : s.currency]);
      }),
    ]);
  }
  return rows([
    ["Refs", "Value", "Footprint", "Qty", "DNP", "LCSC", "Unit price", "Line total", "Price source"],
    ...lines.map((l, i) => [l.refs.join(" "), l.value, l.footprint, l.qty, l.dnp ? "DNP" : "", (l as BomLine).lcsc || "", money(costs[i].unit), money(costs[i].total), costs[i].source === "none" ? "" : costs[i].source]),
  ]);
}

/** The BOM JLCPCB / LCSC take: fitted lines only. */
export function lcscCsv(lines: BomLine[]): string {
  return rows([["Comment", "Designator", "Footprint", "LCSC Part #"], ...lines.filter((l) => !l.dnp).map((l) => [l.value, l.refs.join(","), l.footprint.split(":").pop() || "", l.lcsc])]);
}

// ---- alternatives ----------------------------------------------------------------- //

/** What the agent is asked for one line (ask mode: it can search parts, not edit). */
export function alternativesPrompt(line: Pick<BomLine, "refs" | "value" | "footprint" | "lcsc" | "qty">): string {
  return `Find alternative parts for a BOM line of this design. Use the parts search; do not change the design.\n` +
    `Line: ${line.refs.join(", ")} (${line.qty} per board)\nValue: ${line.value}\nFootprint: ${line.footprint || "none assigned"}\n` +
    `LCSC code: ${line.lcsc || "none"}\n` +
    `List up to 5 alternatives that fit the same footprint or a pin-compatible one, each with its value / MPN, footprint, LCSC code, stock and unit price, and say which one you would take and why.`;
}

/** The agent's answer to message `id`: its text lines without the tool narration. */
export function answerOf(rowsIn: ChatRow[], id: string): string {
  return rowsIn
    .filter((r) => r.id === id && r.role !== "user" && r.status !== "superseded" && !/^(→|\s{2}\{)/.test(r.text))
    .map((r) => r.text)
    .join("\n\n");
}

/** Why an alternative cannot be applied, or null. */
export function alternativeProblem(line: Pick<BomLine, "value" | "footprint">, value: string, footprint: string): string | null {
  if (!value.trim()) return "the value cannot be empty";
  if (value.trim() === line.value && footprint.trim() === line.footprint) return "value and footprint are what the line already has";
  return null;
}

const stockText = (n: number | null): string =>
  n === null ? '<span class="bom-src-stock off">stock unknown</span>'
    : n > 0 ? `<span class="bom-src-stock">${n.toLocaleString("en-US")} in stock</span>`
      : '<span class="bom-src-stock off">no stock</span>';

/** The distributor sub-rows (`tr.bom-src`) of one line: one per source, in the order of `sources`. */
export function sourceRowsHtml(line: Pick<BomLine, "dnp">, sources: SourceCost[]): string {
  const last = sources.length - 1;
  return sources.map((s, i) => {
    const when = s.fetched ? new Date(s.fetched).toLocaleString() : "";
    const price = s.unit === null
      ? `<span class="sub" title="${esc(s.reason || "no price")}">no price</span>`
      : `<span class="mono" title="${when ? esc(`${SOURCE_NAMES[s.source]} price fetched ${when}`) : ""}">${money(s.unit)} ${esc(s.currency)}</span>` +
        (s.manual ? ' <span class="tag manual">manual</span>' : "") +
        (s.lowestRung ? ' <span class="tag warn" title="The price ladder starts above the quantity needed: this is its lowest rung">lowest rung</span>' : "") +
        (s.cheapest ? ' <span class="tag best">cheapest in stock</span>' : "");
    return `<tr class="bom-src${i === last ? " last" : ""}${s.cheapest ? " best" : ""}${line.dnp ? " dnp" : ""}"><td colspan="5"><span class="bom-src-name">${SOURCE_NAMES[s.source]}</span>${stockText(s.stock)}</td>` +
      `<td></td><td>${price}</td><td></td><td class="mono">${s.total === null ? "" : `${money(s.total)} ${esc(s.currency)}`}</td><td></td></tr>`;
  }).join("");
}

export interface BomHost {
  doc(): SchDocument | null;
  show(ref: string): void;
  toast(text: string, bad?: boolean): void;
  /** Apply schematic commands as one edit; false when the server refused (it says why itself). */
  edit?(cmds: Command[], label: string): Promise<boolean>;
}

interface Alt {
  state: "waiting" | "answer" | "error";
  text: string;
  form?: boolean;
  message?: string;
}

const why = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));
const ageOf = (fetched: number, now: number): string => {
  const days = Math.floor((now - fetched) / 86400);
  return days <= 0 ? "today" : days === 1 ? "1 day old" : `${days} days old`;
};

export class BomDialog {
  private el: HTMLElement;
  private lines: BomLine[] = [];
  private prices: Record<string, PriceEntry> = {};
  private manual: Record<string, number> = {};
  private answer: MpnPriceAnswer["mpns"] = {}; // per-source prices, keyed by upper-cased MPN
  private boards = 10;
  private format: "combined" | "lcsc" = "combined";
  private alts = new Map<string, Alt>(); // line key -> the agent's answer for it
  private loads = 0;

  constructor(parent: HTMLElement, private host: BomHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "bom";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg bom" role="dialog" aria-modal="true" aria-label="Bill of materials" tabindex="-1">
      <div class="dlg-head"><b>Bill of materials</b><span class="sub bom-meta"></span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="bom-bar"><label>Boards <input class="mono" data-boards inputmode="numeric" value="10" size="5" aria-label="Number of boards" spellcheck="false"></label>
        <span class="bom-total-box" aria-live="polite"><span class="bom-total"></span><span class="bom-src-totals" hidden></span></span></div>
      <div class="bom-body"></div>
      <div class="dlg-foot"><span class="sub bom-caption">Built from the open schematic. Prices: LCSC, USD.</span><span class="spacer"></span>
        <label>Format <select data-format><option value="combined">Combined, with prices</option><option value="lcsc">LCSC / JLCPCB</option></select></label>
        <button class="btn" data-copy>Copy as CSV</button><button class="btn primary" data-save>Save CSV</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => void this.clicked(e.target as HTMLElement));
    this.el.addEventListener("input", (e) => {
      const t = e.target as HTMLInputElement;
      if (t.matches("[data-boards]")) {
        this.boards = boardsOf(t.value);
        this.paint();
      }
    });
    this.el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement | HTMLSelectElement;
      if (t.matches("[data-format]")) this.format = t.value as "combined" | "lcsc";
      else if (t.matches("[data-manual]")) void this.setManual(Number(t.dataset.manual), t.value);
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      else if (e.key === "Enter" && (e.target as HTMLElement).matches("[data-manual]")) (e.target as HTMLInputElement).blur();
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    const doc = this.host.doc();
    if (!doc) {
      this.host.toast("open a schematic first", true);
      return;
    }
    this.rebuild(doc);
    this.el.hidden = false;
    (this.el.querySelector(".dlg") as HTMLElement).focus();
    void this.loadPrices([]);
  }

  close(): void {
    this.el.hidden = true;
  }

  private rebuild(doc: SchDocument): void {
    this.lines = bomLines(doc);
    const parts = this.lines.reduce((n, l) => n + l.qty, 0);
    (this.el.querySelector(".bom-meta") as HTMLElement).textContent = `${doc.file}, ${this.lines.length} line${this.lines.length === 1 ? "" : "s"}, ${parts} part${parts === 1 ? "" : "s"}`;
    this.paint();
  }

  /** Prices of the lines' LCSC codes; a failed request leaves the BOM uncosted, without a message box. */
  private async loadPrices(refresh: string[]): Promise<void> {
    const codes = [...new Set(this.lines.map((l) => l.lcsc).filter(Boolean))];
    const mpnLines = new Map<string, MpnLine>(); // one per MPN
    for (const l of this.lines) if (l.mpn && !mpnLines.has(l.mpn.toUpperCase())) mpnLines.set(l.mpn.toUpperCase(), { mpn: l.mpn, ...(l.lcsc ? { lcsc: l.lcsc } : {}) });
    const mine = ++this.loads;
    try {
      const out = await fetchPrices(codes, refresh, [...mpnLines.values()]);
      if (mine !== this.loads && !refresh.length) return;
      this.prices = { ...this.prices, ...out.prices };
      this.manual = out.manual;
      if (out.mpns) this.answer = { ...this.answer, ...out.mpns };
    } catch {
      return; // offline or an old server: the lines stay as they are
    }
    this.paint();
  }

  private costs(): LineCost[] {
    return this.lines.map((l) => costLine(l, this.boards, this.prices[l.lcsc]?.ladder, this.manual[lineKey(l)]));
  }

  /** Per-source prices of every line; null for a line without a per-source answer. */
  private sources(): (SourceCost[] | null)[] {
    return this.lines.map((l) => (l.mpn ? sourceCosts(l, this.boards, this.answer[l.mpn.toUpperCase()], this.prices[l.lcsc], this.manual[lineKey(l)]) : null));
  }

  /** Redraw the table; a price being typed and an open "apply" form keep their text. */
  private paint(): void {
    const body = this.el.querySelector(".bom-body") as HTMLElement;
    keepInput(body, () => this.paintTable(), (el) => el.matches("[data-alt-value], [data-alt-fp]"));
  }

  private paintTable(): void {
    const body = this.el.querySelector(".bom-body") as HTMLElement;
    if (!this.lines.length) {
      body.innerHTML = '<div class="sub">No part of this schematic is marked “In BOM”.</div>';
      (this.el.querySelector(".bom-total") as HTMLElement).textContent = "";
      return;
    }
    const costs = this.costs();
    const srcs = this.sources();
    const now = Date.now() / 1000;
    const priceCell = (l: BomLine, c: LineCost): string => {
      const entry = this.prices[l.lcsc];
      if (c.source === "manual") return `<span class="mono">${money(c.unit)}</span> <span class="tag manual">manual</span>`;
      if (c.source === "catalog") {
        return `<span class="mono">${money(c.unit)}</span>${c.lowestRung ? ' <span class="tag warn" title="The price ladder starts above the quantity needed: this is its lowest rung">lowest rung</span>' : ""}` +
          (entry?.fetched ? ` <span class="sub" title="Catalog price fetched ${esc(new Date(entry.fetched * 1000).toLocaleString())}">${ageOf(entry.fetched, now)}</span>` : "");
      }
      const reason = !l.lcsc ? "this line has no LCSC code" : entry?.reason || "not fetched yet";
      return `<span class="sub" title="${esc(reason)}">${!l.lcsc || entry?.none ? "no catalog price" : "…"}</span>`;
    };
    body.innerHTML = `<table class="bom-table"><thead><tr><th>Refs</th><th>Value</th><th>Footprint</th><th>Qty</th><th>Fit</th><th>LCSC</th><th>Unit USD</th><th>Manual USD</th><th>Line USD</th><th></th></tr></thead><tbody>${this.lines
      .map((l, i) => {
        const c = costs[i];
        const alt = this.alts.get(lineKey(l));
        const man = this.manual[lineKey(l)];
        const cls = [l.dnp ? "dnp" : "", srcs[i] ? "has-src" : ""].filter(Boolean).join(" ");
        return `<tr${cls ? ` class="${cls}"` : ""}><td>${l.refs.map((r) => `<button class="link mono" data-bom-ref="${esc(r)}">${esc(r)}</button>`).join(" ")}</td>
          <td class="mono">${esc(l.value)}${srcs[i] ? `<div class="sub mono">${esc(l.mpn)}</div>` : ""}</td><td class="mono fp" title="${esc(l.footprint)}">${esc(l.footprint.split(":").pop())}</td><td class="mono">${l.qty}</td><td>${l.dnp ? "DNP" : "fit"}</td>
          <td class="mono">${esc(l.lcsc)}</td><td data-unit="${i}">${priceCell(l, c)}</td>
          <td><input class="mono bom-manual" data-manual="${i}" inputmode="decimal" value="${man === undefined ? "" : esc(man)}" placeholder="—" size="6" aria-label="Manual unit price of ${esc(l.refs.join(" "))}" spellcheck="false"></td>
          <td class="mono" data-total="${i}">${money(c.total)}</td>
          <td class="bom-acts">${l.lcsc || l.mpn ? `<button class="btn sm" data-refresh="${i}" title="Fetch this line's catalog price again">↻</button>` : ""}<button class="btn sm" data-alt="${i}" title="Ask the agent for alternative parts (it only searches)">Alternatives</button></td></tr>
          ${srcs[i] ? sourceRowsHtml(l, srcs[i]!) : ""}
          ${alt ? `<tr class="bom-alt"><td colspan="10">${this.altHtml(l, i, alt)}</td></tr>` : ""}`;
      })
      .join("")}</tbody></table>`;
    const total = boardCost(this.lines, costs, srcs);
    this.paintSourceTotals(total);
    (this.el.querySelector(".bom-total") as HTMLElement).textContent =
      `Board total ${money(total.total) || "0"} USD, ${this.boards} board${this.boards === 1 ? "" : "s"}: ${money(total.total * this.boards) || "0"} USD` +
      (total.unpriced ? ` — incomplete: ${total.unpriced} line${total.unpriced === 1 ? "" : "s"} without a price` : "");
  }

  /** The per-distributor totals line and the footer caption; both stay as they were without per-source prices. */
  private paintSourceTotals(total: BoardCost): void {
    const box = this.el.querySelector(".bom-src-totals") as HTMLElement;
    const entries = SOURCES.filter((k) => total.sources?.[k]);
    box.hidden = !total.sources;
    box.innerHTML = entries.map((k) => {
      const t = total.sources![k]!;
      return `<span><span class="bom-src-name">${SOURCE_NAMES[k]}</span> <span class="mono">${money(t.total) || "0"} ${esc(t.currency)} · ${this.boards} board${this.boards === 1 ? "" : "s"} ${money(t.total * this.boards) || "0"} ${esc(t.currency)}</span>` +
        (t.unpriced ? ` <span class="bom-src-warn">— ${t.unpriced} line${t.unpriced === 1 ? "" : "s"} without a price</span>` : "") + "</span>";
    }).join("");
    (this.el.querySelector(".bom-caption") as HTMLElement).textContent = total.sources
      ? "Built from the open schematic. Prices: LCSC, DigiKey, Mouser, each in its own currency; not converted."
      : "Built from the open schematic. Prices: LCSC, USD.";
  }

  private altHtml(l: BomLine, i: number, alt: Alt): string {
    const head = alt.state === "waiting" ? '<div class="sub">The agent is looking for alternatives…</div>'
      : alt.state === "error" ? `<div class="bom-alt-err" role="alert">${esc(alt.text)}</div>`
        : `<div class="bom-answer">${renderText(alt.text)}</div>`;
    const form = alt.form
      ? `<div class="bom-apply"><label>Value <input class="mono" data-alt-value="${i}" value="${esc(l.value)}" spellcheck="false"></label>
           <label>Footprint <input class="mono" data-alt-fp="${i}" value="${esc(l.footprint)}" size="36" spellcheck="false"></label>
           <button class="btn primary sm" data-alt-apply="${i}">Apply to ${l.symbols.length} symbol${l.symbols.length === 1 ? "" : "s"}</button>
           ${alt.message ? `<span class="bom-alt-err" role="alert">${esc(alt.message)}</span>` : ""}</div>`
      : "";
    return `${head}<div class="bom-alt-acts">${alt.state === "waiting" ? "" : `<button class="btn sm" data-alt-form="${i}">${alt.form ? "Hide the form" : "Apply an alternative…"}</button>`}<button class="btn sm" data-alt-close="${i}">Close</button></div>${form}`;
  }

  private async clicked(t: HTMLElement): Promise<void> {
    if (t === this.el || t.closest("[data-close]")) return this.close();
    const ref = t.closest<HTMLElement>("[data-bom-ref]");
    if (ref) {
      this.close();
      return this.host.show(ref.dataset.bomRef!);
    }
    const num = (attr: string) => {
      const hit = t.closest<HTMLElement>(`[${attr}]`);
      return hit ? Number(hit.getAttribute(attr)) : null;
    };
    let i: number | null;
    if ((i = num("data-refresh")) !== null) return this.loadPrices([this.lines[i].lcsc, this.lines[i].mpn].filter(Boolean));
    if ((i = num("data-alt")) !== null) return this.alternatives(this.lines[i]);
    if ((i = num("data-alt-close")) !== null) {
      this.alts.delete(lineKey(this.lines[i]));
      return this.paint();
    }
    if ((i = num("data-alt-form")) !== null) {
      const alt = this.alts.get(lineKey(this.lines[i]));
      if (alt) alt.form = !alt.form;
      return this.paint();
    }
    if ((i = num("data-alt-apply")) !== null) return this.applyAlternative(i);
    if (t.closest("[data-copy]")) {
      void navigator.clipboard.writeText(this.csv()).then(
        () => this.host.toast(`BOM copied as CSV (${this.format === "lcsc" ? "LCSC / JLCPCB" : "combined"})`),
        () => this.host.toast("the browser did not allow copying", true),
      );
    }
    if (t.closest("[data-save]")) {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([this.csv()], { type: "text/csv" }));
      a.download = `${(this.host.doc()?.file || "bom").replace(/\.kicad_sch$/, "")}-bom${this.format === "lcsc" ? "-lcsc" : ""}.csv`;
      a.click();
      URL.revokeObjectURL(a.href);
    }
  }

  private csv(): string {
    return this.format === "lcsc" ? lcscCsv(this.lines) : bomCsv(this.lines, this.costs(), this.sources());
  }

  private async setManual(i: number, text: string): Promise<void> {
    const line = this.lines[i];
    if (!line) return;
    const key = lineKey(line);
    const t = text.trim();
    const price = t === "" ? null : Number(t);
    if (price !== null && (!isFinite(price) || price < 0)) {
      this.host.toast("a manual price is a number from 0 up", true);
      return this.paint();
    }
    if (price === null) delete this.manual[key];
    else this.manual[key] = price;
    this.paint(); // at once; the server remembers it
    try {
      this.manual = (await setManualPrice(key, price)).manual;
    } catch (err) {
      this.host.toast(`manual price not saved: ${why(err)}`, true);
    }
  }

  /** Ask the agent (read-only) in the BOM's own thread and show its answer under the line. */
  private async alternatives(line: BomLine): Promise<void> {
    const key = lineKey(line);
    const alt: Alt = { state: "waiting", text: "" };
    this.alts.set(key, alt);
    this.paint();
    const fail = (text: string) => {
      if (this.alts.get(key) !== alt) return;
      Object.assign(alt, { state: "error", text });
      this.paint();
    };
    let id: string;
    try {
      const state = await chatState(BOM_CHANNEL);
      if (!state.modes.agent) return fail("The in-app agent is not set up: give it a key or a harness in Settings.");
      id = (await chatSend({ text: alternativesPrompt(line), channel: BOM_CHANNEL, mode: "ask", scope: [], items: [], apply_mode: "review" })).id;
    } catch (err) {
      return fail(`Could not ask the agent: ${why(err)}`);
    }
    // keeps asking while the dialog is closed: the answer is there when it is opened again
    for (let n = 0; n < 600 && this.alts.get(key) === alt; n++) {
      await new Promise((r) => setTimeout(r, 1000));
      let running: boolean;
      let text: string;
      try {
        const state = await chatState(BOM_CHANNEL);
        running = !!state.busy || !!state.turns?.[BOM_CHANNEL];
        text = answerOf(state.rows, id);
      } catch (err) {
        return fail(`Lost the agent's answer: ${why(err)}`);
      }
      if (this.alts.get(key) !== alt) return;
      if (!running && !text) return fail("The agent ended without an answer.");
      if (text && text !== alt.text) {
        Object.assign(alt, { state: "answer", text });
        this.paint();
      }
      if (!running) return;
    }
  }

  private async applyAlternative(i: number): Promise<void> {
    const line = this.lines[i];
    const alt = this.alts.get(lineKey(line));
    if (!line || !alt) return;
    const value = (this.el.querySelector<HTMLInputElement>(`[data-alt-value="${i}"]`)?.value || "").trim();
    const footprint = (this.el.querySelector<HTMLInputElement>(`[data-alt-fp="${i}"]`)?.value || "").trim();
    const problem = alternativeProblem(line, value, footprint);
    if (problem || !this.host.edit) {
      alt.message = problem || "the schematic cannot be edited from here";
      return this.paint();
    }
    const ok = await this.host.edit([{ op: "set-fields", uuids: line.symbols, fields: { Value: value, Footprint: footprint } }],
      `${line.refs.join(" ")}: ${value}, ${footprint.split(":").pop() || "no footprint"}`);
    if (!ok) {
      alt.message = "the change was refused (see the message at the bottom)";
      return this.paint();
    }
    const doc = this.host.doc();
    this.alts.delete(lineKey(line));
    if (doc) this.rebuild(doc);
    void this.loadPrices([]);
  }
}
