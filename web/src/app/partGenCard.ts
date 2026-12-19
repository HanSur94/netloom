// The chat's card for parts.generate / parts.generate-revise: the part, its
// datasheet link, small symbol and footprint previews, the lib_id once saved
// and "Open in Part generator" with exactly the draft of this call.

import { datasheetFileUrl, partGenPreview } from "../api/client";
import type { PartDraft, PartGenPreview, ToolCall } from "../api/types";
import { symbolSvg } from "../sch/symbolSvg";
import { footprintSvg } from "./fpBrowser";
import { requestDraft, type DraftOrigin } from "./partGenModel";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export interface PartGenResult {
  part: string;
  draft: PartDraft;
  pages: number[];
  libId: string;
}

/** What the card shows for a finished call; null for other tools, failed calls and results without a draft. */
export function partGenResult(c: ToolCall): PartGenResult | null {
  if ((c.name !== "parts.generate" && c.name !== "parts.generate-revise") || c.status !== "done") return null;
  const r = c.result;
  if (!r || typeof r !== "object") return null;
  const o = r as Record<string, unknown>;
  const draft = o.draft as PartDraft | undefined;
  if (!draft || typeof draft !== "object" || !Array.isArray(draft.pins)) return null;
  const pages = Array.isArray(o.pages) ? o.pages.filter((p): p is number => Number.isInteger(p) && (p as number) > 0) : [];
  return {
    part: typeof o.part === "string" && o.part ? o.part : draft.part,
    draft,
    pages,
    libId: o.saved === true && typeof o.lib_id === "string" ? o.lib_id : "",
  };
}

/** The banner's origin: the datasheet the call named (else the part) and the first page it read. */
export function partGenOrigin(r: PartGenResult, args: unknown): DraftOrigin {
  const src = args && typeof args === "object" ? (args as Record<string, unknown>).source : undefined;
  const datasheet = (typeof src === "string" && src.trim()) || r.draft.datasheet || r.part;
  return { datasheet, ...(r.pages.length ? { page: r.pages[0] } : {}) };
}

/** What "Open in Part generator" loads for the call with this id: exactly its own draft and origin. */
export function partGenOpening(calls: ToolCall[], id: string): { draft: PartDraft; origin: DraftOrigin } | null {
  const c = calls.find((x) => x.id === id);
  const r = c && partGenResult(c);
  return c && r ? { draft: r.draft, origin: partGenOrigin(r, c.args) } : null;
}

/** Rendered previews by call id: the chat re-renders its log often, the preview is fetched once. */
const shown = new Map<string, { sym: string; fp: string }>();

/** The card's body (below the header); "" for calls that are not a finished parts.generate. */
export function partGenCard(c: ToolCall): string {
  const r = partGenResult(c);
  if (!r) return "";
  const page = r.pages[0] ?? 1;
  const prev = shown.get(c.id);
  const link = `<a class="link ds-link" href="${esc(datasheetFileUrl(r.part))}${r.pages.length ? `#page=${page}` : ""}" data-datasheet="${esc(r.part)}" data-page="${page}" title="Open the datasheet of ${esc(r.part)} at page ${page}">datasheet:${esc(r.part)}${r.pages.length ? `#page=${page}` : ""}</a>`;
  return `<div class="ch-pg" data-pg="${esc(c.id)}">
    <div class="ch-pg-prev"><span class="ch-pg-sym" data-pg-sym>${prev?.sym ?? ""}</span><span class="ch-pg-fp" data-pg-fp>${prev?.fp ?? ""}</span></div>
    <div class="ch-pg-info"><b class="ch-pg-name">${esc(r.part)}</b> ${link}${r.libId ? ` <span class="chip mono" data-pg-lib title="Saved to the project library">${esc(r.libId)}</span>` : ""}</div>
    <button type="button" class="btn ch-pg-open" data-pg-open="${esc(c.id)}">Open in Part generator</button>
  </div>`;
}

/** Fill the preview slots of the cards in `root`; a missing or failing preview leaves a slot empty. */
export async function hydratePartGenCards(
  root: ParentNode,
  calls: ToolCall[],
  preview: (draft: PartDraft) => Promise<PartGenPreview> = partGenPreview,
): Promise<void> {
  await Promise.all(calls.map(async (c) => {
    const r = partGenResult(c);
    const card = r && [...root.querySelectorAll<HTMLElement>("[data-pg]")].find((el) => el.dataset.pg === c.id);
    if (!r || !card || card.querySelector("svg") || shown.has(c.id)) return;
    try {
      const view = await preview(requestDraft(r.draft));
      const done = {
        sym: view.symbol ? symbolSvg(view.symbol, { value: r.part }) : "",
        fp: view.footprint ? footprintSvg(view.footprint) : "",
      };
      shown.set(c.id, done);
      card.querySelector("[data-pg-sym]")!.innerHTML = done.sym;
      card.querySelector("[data-pg-fp]")!.innerHTML = done.fp;
    } catch {
      // no preview: the card stays as it is
    }
  }));
}
