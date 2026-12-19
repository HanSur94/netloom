// @-mentions in the chat composer: the parts and nets of the open document,
// picked into tokens and sent as names plus the ids of what they stand for.

import type { ChatMention } from "../api/types";
import type { Outline } from "./context";

export type { ChatMention };

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const MAX_CANDIDATES = 50;

/** Parts (by ref) then nets (by name) of the outline that contain the query. */
export function filterMentions(outline: { parts: Outline["parts"]; nets: Pick<Outline["nets"][number], "name" | "pins">[] }, query: string): (ChatMention & { detail: string })[] {
  const q = query.toLowerCase();
  const hit = (name: string) => name.toLowerCase().includes(q);
  return [
    ...outline.parts.filter((p) => hit(p.ref)).map((p) => ({ kind: "part" as const, name: p.ref, detail: p.value })),
    ...outline.nets.filter((n) => hit(n.name)).map((n) => ({ kind: "net" as const, name: n.name, detail: n.pins == null ? "" : `${n.pins} pins` })),
  ].slice(0, MAX_CANDIDATES);
}

/** The `@word` the caret is in (a word that starts at the text start or after whitespace). */
export function mentionQuery(text: string, caret: number): { start: number; query: string } | null {
  const m = /(^|\s)@(\S*)$/.exec(text.slice(0, caret));
  return m ? { start: caret - m[2].length - 1, query: m[2] } : null;
}

/** Ids in order, first occurrence wins. */
export function mergeItems(...lists: string[][]): string[] {
  return [...new Set(lists.flat())];
}

/** Keep the mentions that exist in the open document (lookup returns their
 *  item ids, null when absent) and append their ids after the selection. */
export function resolveMentions(
  picked: ChatMention[],
  selection: string[],
  lookup: (kind: ChatMention["kind"], name: string) => string[] | null,
): { mentions: ChatMention[]; items: string[] } {
  const seen = new Set<string>();
  const mentions: ChatMention[] = [];
  const ids: string[][] = [];
  for (const m of picked) {
    const key = `${m.kind}:${m.name}`;
    if (seen.has(key)) continue;
    const found = lookup(m.kind, m.name);
    if (!found) continue;
    seen.add(key);
    mentions.push({ kind: m.kind, name: m.name });
    ids.push(found);
  }
  return { mentions, items: mergeItems(selection, ...ids) };
}

/** A mention as shown in the composer, the popover and the transcript. */
export function mentionChip(m: ChatMention): string {
  return `<span class="ch-mention ${m.kind}" title="${m.kind}">@${esc(m.name)}</span>`;
}

export function mentionChips(mentions: ChatMention[] | undefined): string {
  return mentions?.length ? `<div class="ch-mentions">${mentions.map(mentionChip).join("")}</div>` : "";
}
