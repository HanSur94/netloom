// The agent's parts.generate activity row -> the draft in the part generator.
// The row after the run carries `partgen.draft_ref`, the job the draft can be fetched from.

import type { PartDraft, PartGenJob } from "../api/types";
import type { DraftOrigin } from "./partGenModel";

export interface PartGenRow {
  tool?: string | null;
  idle?: boolean;
  partgen?: { part?: unknown; source?: unknown; page?: unknown; draft_ref?: unknown };
}

export interface PartGenRef {
  job: string;
  origin: (draft: PartDraft) => DraftOrigin;
}

/** What to open for an activity row, or null when the row has no fetchable draft. */
export function partGenFromActivity(row: PartGenRow): PartGenRef | null {
  const p = row.partgen;
  if (row.idle || !p || (row.tool !== "parts.generate" && row.tool !== "parts.generate-revise")) return null;
  if (typeof p.draft_ref !== "string" || !p.draft_ref.trim()) return null;
  const source = typeof p.source === "string" ? p.source.trim() : "";
  const page = typeof p.page === "number" && Number.isInteger(p.page) && p.page > 0 ? p.page : undefined;
  return {
    job: p.draft_ref.trim(),
    origin: (draft) => {
      const first = page ?? firstDraftPage(draft);
      return { datasheet: source || draft.datasheet || draft.part, ...(first ? { page: first } : {}) };
    },
  };
}

/** The smallest page the draft cites, from its pins or its package sources. */
function firstDraftPage(draft: PartDraft): number | undefined {
  const pages = [
    ...draft.pins.map((p) => p.page),
    ...Object.values(draft.dims?.sources ?? {}).map((s) => s?.page),
  ].filter((n): n is number => typeof n === "number" && Number.isInteger(n) && n > 0);
  return pages.length ? Math.min(...pages) : undefined;
}

export interface PartGenOpenHost {
  /** Switch to the library's part generator. */
  showGenerator(): void;
  fetch(job: string): Promise<PartGenJob>;
  load(draft: PartDraft, origin: DraftOrigin): void;
}

/** Open the draft of an activity row. Never throws: a draft that cannot be fetched leaves the view as it is. */
export async function openPartGenFromActivity(row: PartGenRow, host: PartGenOpenHost): Promise<boolean> {
  const ref = partGenFromActivity(row);
  if (!ref) return false;
  try {
    host.showGenerator();
    const job = await host.fetch(ref.job);
    if (job.status !== "done" || !job.draft) return false;
    host.load(job.draft, ref.origin(job.draft));
    return true;
  } catch {
    return false;
  }
}
