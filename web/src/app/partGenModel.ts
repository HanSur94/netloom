// Part generator: the draft and what the tab does with it, without a DOM.

import type { DimSource, PartDims, PartDraft, PartGenLog, PartPin } from "../api/types";

export const PIN_TYPES = [
  "input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified",
  "power_in", "power_out", "open_collector", "open_emitter", "no_connect",
];

export type PinField = "number" | "name" | "type";
export type DimField = "pad_count" | "pitch_mm" | "pad_w" | "pad_h" | "body_w" | "body_h" | "row_span_mm" | "layout" | "smd";

export const emptyDraft = (part = ""): PartDraft => ({ part, package: "", pins: [] });

/** One cell of the pin table edited; a number that is not a positive integer is ignored. */
export function editPin(draft: PartDraft, row: number, field: PinField, value: string): PartDraft {
  const pins = draft.pins.map((p) => ({ ...p }));
  const pin = pins[row];
  if (!pin) return draft;
  if (field === "number") {
    const n = Number(value);
    if (!Number.isInteger(n) || n < 1) return draft;
    pin.number = n;
  } else if (field === "name") pin.name = value;
  else {
    pin.type = value;
    delete pin.guess;       // a type somebody chose is no guess
  }
  return { ...draft, pins };
}

/** The pins whose type was guessed, in table order. */
export const guessedPins = (draft: PartDraft): PartPin[] => draft.pins.filter((p) => p.guess);

/** The line next to the table's heading: "8 pins, 1 to check". */
export function pinCount(draft: PartDraft): string {
  const n = draft.pins.length;
  const g = guessedPins(draft).length;
  return `${n} pin${n === 1 ? "" : "s"}${g ? `, ${g} to check` : ""}`;
}

/** What to say above the table about guessed types; "" when there is none. */
export function guessNote(draft: PartDraft): string {
  const g = guessedPins(draft).map((p) => `${p.number} ${p.name}`);
  if (!g.length) return "";
  if (g.length === 1) return `Pin ${g[0]}: the type is a guess. Check it in the table.`;
  const shown = g.length > 4 ? [...g.slice(0, 3), `${g.length - 3} more`] : g;
  return `Pins ${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}: the types are guesses. Check them in the table.`;
}

/** A new row with the lowest pin number that is still free. */
export function addPin(draft: PartDraft): PartDraft {
  const used = new Set(draft.pins.map((p) => p.number));
  let n = 1;
  while (used.has(n)) n++;
  const pin: PartPin = { number: n, name: `P${n}`, type: "passive" };
  return { ...draft, pins: [...draft.pins, pin] };
}

export function removePin(draft: PartDraft, row: number): PartDraft {
  return { ...draft, pins: draft.pins.filter((_p, i) => i !== row) };
}

/** A package field edited: the draft carries its own dimensions from then on. `shown` is what the fields showed. */
export function editDim(draft: PartDraft, shown: PartDims | undefined, field: DimField, value: string): PartDraft {
  const base: PartDims = { ...(shown ?? {}), ...(draft.dims ?? {}) };
  const num = Number(value);
  const pad: [number, number] = [...(base.pad_size_mm ?? [1, 1])] as [number, number];
  const body: [number, number] = [...(base.body_size_mm ?? [1, 1])] as [number, number];
  if (field === "layout") base.layout = value as PartDims["layout"];
  else if (field === "smd") base.smd = value === "true";
  else if (!Number.isFinite(num) || num <= 0) return draft;
  else if (field === "pad_count") base.pad_count = Math.round(num);
  else if (field === "pitch_mm") base.pitch_mm = num;
  else if (field === "row_span_mm") base.row_span_mm = num;
  else if (field === "pad_w") pad[0] = num;
  else if (field === "pad_h") pad[1] = num;
  else if (field === "body_w") body[0] = num;
  else if (field === "body_h") body[1] = num;
  base.pad_size_mm = pad;
  base.body_size_mm = body;
  return { ...draft, dims: { ...base, override: true } };
}

/** A new package name: the table decides again. */
export function setPackage(draft: PartDraft, name: string): PartDraft {
  const next: PartDraft = { ...draft, package: name };
  if (next.dims?.override) delete next.dims;
  return next;
}

/** What goes to the server: no empty optionals, null dimensions dropped. */
export function requestDraft(draft: PartDraft): PartDraft {
  const out: PartDraft = {
    part: draft.part.trim(),
    pins: draft.pins.map((p) => ({ number: p.number, name: p.name.trim(), type: p.type, ...(p.page ? { page: p.page } : {}), ...(p.guess ? { guess: true } : {}) })),
  };
  for (const key of ["package", "description", "manufacturer", "datasheet"] as const) {
    const v = (draft[key] ?? "").trim();
    if (v) out[key] = v;
  }
  if (draft.dims) {
    const dims: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(draft.dims)) if (v !== null && v !== undefined) dims[k] = v;
    if (dims.layout === "single") delete dims.row_span_mm;
    out.dims = dims as PartDims;
  }
  return out;
}

export function canSave(state: { busy: boolean; draft: PartDraft | null; errors: string[] }): boolean {
  return !state.busy && !!state.draft && state.draft.pins.length > 0 && state.errors.length === 0;
}

/** The log as the server last reported it: longer wins, so a late poll never shortens it. */
export function mergeLog(shown: PartGenLog[], reported: PartGenLog[]): PartGenLog[] {
  return reported.length >= shown.length ? reported : shown;
}

export function startRequest(part: string, url: string, file: { name: string; data: string } | null): { part: string; url?: string; name?: string; data?: string } | string {
  if (!part.trim()) return "give the part a name";
  if (file) return { part: part.trim(), name: file.name, data: file.data };
  if (!/^https?:\/\//i.test(url.trim())) return "enter a datasheet link (http…) or choose a PDF or image";
  return { part: part.trim(), url: url.trim() };
}

/** Where an externally loaded draft came from. */
export interface DraftOrigin {
  datasheet: string;
  page?: number;
}

export function bannerText(o: DraftOrigin): string {
  return `Drafted by the agent from ${o.datasheet}${o.page ? `, page ${o.page}` : ""}`;
}

/** Does the draft say anywhere which datasheet page a value came from? */
export function hasPageData(draft: PartDraft): boolean {
  return draft.pins.some((p) => !!p.page) || Object.keys(draft.dims?.sources ?? {}).length > 0;
}

/** The page cell of a pin: its page, "standard table" when the draft has pages elsewhere, nothing without page data. */
export function pinPage(draft: PartDraft, pin: PartPin): string {
  if (pin.page) return String(pin.page);
  return hasPageData(draft) ? "standard table" : "";
}

const DIM_KEY: Record<DimField, keyof NonNullable<PartDims["sources"]>> = {
  layout: "layout", pad_count: "pad_count", pitch_mm: "pitch_mm", pad_w: "pad_size_mm", pad_h: "pad_size_mm",
  body_w: "body_size_mm", body_h: "body_size_mm", row_span_mm: "row_span_mm", smd: "smd",
};

/** Origin of one package field: "page N", "standard table", or nothing when the draft does not say. */
export function dimSource(draft: PartDraft, field: DimField): string {
  const s: DimSource | undefined = draft.dims?.sources?.[DIM_KEY[field]];
  if (!s) return "";
  if (s.page) return `page ${s.page}`;
  return s.standard_table ? "standard table" : "";
}
