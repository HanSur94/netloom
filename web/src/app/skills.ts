// Agent skills in the chat composer: typing `/` at the start of a message or
// line opens a list of skills; the picked one becomes a chip and is sent as a
// separate field. All rules live here, DOM-free.

export interface Skill {
  name: string;
  description: string;
  project: boolean;
  available: boolean;
  reason?: string;
}

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const pickable = (s: Skill): boolean => s.available;

/** The built-in `/compact` command: listed with the skills, but it runs at once and is never sent. */
export const COMPACT: Skill = {
  name: "compact",
  description: "Summarize this chat and continue in a new chat",
  project: false,
  available: true,
};

/** The `/` list for a query: the matching skills, then the built-in command. The command is
 *  found by the start of its name only (never by its description, so `/new` or `/chat` do not
 *  run it), comes first once its name is being typed and last on a bare `/`, and a bare `/` without
 *  any skill shows nothing. A skill of the same name gives way. */
export function matchCommands(skills: Skill[], query: string): Skill[] {
  const own = filterSkills(skills.filter((s) => s.name.toLowerCase() !== COMPACT.name), query);
  const q = query.toLowerCase();
  if (q) return COMPACT.name.startsWith(q) ? [COMPACT, ...own] : own; // typed towards its name: first
  return own.length ? [...own, COMPACT] : own;
}

/** Whether a typed message is the `/compact` command and nothing else. */
export function isCompact(text: string): boolean {
  return /^\/compact$/i.test(text.trim());
}

/** The `/word` the caret is in, only when it starts the message or a line and
 *  no skill chip exists yet. `start` is the index of the `/`. */
export function skillQuery(text: string, caret: number, hasChip: boolean): { start: number; query: string } | null {
  if (hasChip) return null;
  const m = /(^|\n)\/(\S*)$/.exec(text.slice(0, caret));
  return m ? { start: caret - m[2].length - 1, query: m[2] } : null;
}

/** Name-prefix matches first, then other substring matches in name or
 *  description; each group keeps the input order. */
export function filterSkills(skills: Skill[], query: string): Skill[] {
  const q = query.toLowerCase();
  const prefix = skills.filter((s) => s.name.toLowerCase().startsWith(q));
  const rest = skills.filter(
    (s) => !prefix.includes(s) && (s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q)),
  );
  return [...prefix, ...rest];
}

export interface SkillListState {
  matches: Skill[];
  query: string;
  selected: number;
}

export interface SkillKeyResult {
  consumed: boolean;
  selected?: number;
  query?: string;
  pick?: Skill;
  close?: boolean;
}

/** The next row from `from` in direction `dir`, wrapping around. Disabled rows
 *  can be highlighted too (their reason shows); they just cannot be picked. */
function step(matches: Skill[], from: number, dir: 1 | -1): number {
  const n = matches.length;
  return (((from + dir * 1) % n) + n) % n;
}

function commonPrefix(names: string[]): string {
  let p = names[0] ?? "";
  for (const n of names) {
    let i = 0;
    while (i < p.length && i < n.length && p[i].toLowerCase() === n[i].toLowerCase()) i++;
    p = p.slice(0, i);
  }
  return p;
}

/** What a key does while the list is open. */
export function skillKey(state: SkillListState, key: string): SkillKeyResult {
  const { matches, query, selected } = state;
  if (key === "Escape") return { consumed: true, close: true };
  if (!matches.length) return { consumed: false };
  if (key === "ArrowDown" || key === "ArrowUp") {
    const to = step(matches, selected, key === "ArrowDown" ? 1 : -1);
    return { consumed: true, selected: to };
  }
  if (key === "Enter") {
    const s = matches[selected];
    return s && pickable(s) ? { consumed: true, pick: s } : { consumed: true };
  }
  if (key === "Tab") {
    // Only names that start with the query count; description-only hits and
    // disabled skills neither block nor feed the completion.
    const q = query.toLowerCase();
    const named = matches.filter((s) => s.name.toLowerCase().startsWith(q));
    const ok = named.filter(pickable);
    const full = ok.find((s) => s.name.toLowerCase() === q);
    if (full) return { consumed: true, pick: full };
    if (ok.length === 1) return { consumed: true, pick: ok[0] };
    if (ok.length > 1) {
      const p = commonPrefix(ok.map((s) => s.name));
      return { consumed: true, query: p.length > query.length ? p : query };
    }
    return { consumed: true };
  }
  return { consumed: false };
}

/** The text without the `/word` that was picked. */
export function applySkill(text: string, q: { start: number; query: string }): string {
  return text.slice(0, q.start) + text.slice(q.start + 1 + q.query.length);
}

export function skillRow(s: Skill, selected: boolean, index: number): string {
  const off = !pickable(s);
  const cls = ["ch-skill", selected ? "sel" : "", off ? "unavailable" : ""].filter(Boolean).join(" ");
  const attrs = [
    `class="${cls}"`,
    `role="option"`,
    `data-i="${index}"`,
    selected ? `aria-selected="true"` : "",
    off ? `aria-disabled="true"` : "",
    off && s.reason ? `title="${esc(s.reason)}"` : "",
  ].filter(Boolean).join(" ");
  const tag = s.project ? `<span class="ch-tag">project</span>` : "";
  return `<div ${attrs}><span class="ch-skill-name">/${esc(s.name)}</span>${tag}<span class="sub">${esc(s.description)}</span></div>`;
}

export function skillRows(matches: Skill[], selected: number): string {
  return matches.map((s, i) => skillRow(s, i === selected, i)).join("");
}

/** Composer content (chip + text) as sent: the text without the chip, and the
 *  skill name as its own value (absent without a chip). */
export function composeSend(skill: string | null | undefined, text: string): { text: string; skill?: string } {
  return skill ? { text: text.trim(), skill } : { text: text.trim() };
}
