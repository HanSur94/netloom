// The project's commits as a graph (no DOM): which lane each commit sits in,
// the lines of its row, search and filters, and the labels of a row.

export interface GraphCommit {
  hash: string;
  short: string;
  subject: string;
  author: string;
  date: string;
  parents: string[];
  files: string[];
  who?: "ai" | "you";
  refs?: { name: string; kind: "branch" | "tag" }[];
  head?: boolean;
}

/** A line of one row, in lane columns; y runs 0 (top), 1 (the dot) to 2 (bottom). */
export interface GraphLine { from: number; to: number; half: "top" | "bottom"; lane: number }

export interface GraphRow {
  hash: string;
  lane: number;
  lines: GraphLine[];
  /** Lanes in use in this row: the width the row needs. */
  width: number;
}

/** Lay the commits (newest first) out in lanes. A line that reaches a commit
 *  another lane already leads to bends into that lane right below its dot. A
 *  parent outside the list ends its line. */
export function layout(commits: GraphCommit[]): GraphRow[] {
  const known = new Set(commits.map((c) => c.hash));
  const lanes: (string | null)[] = [];
  const free = () => {
    const i = lanes.indexOf(null);
    if (i >= 0) return i;
    lanes.push(null);
    return lanes.length - 1;
  };
  const rows: GraphRow[] = [];
  for (const c of commits) {
    let lane = lanes.indexOf(c.hash);
    const tip = lane < 0;            // nothing above leads here: a branch tip
    if (tip) {
      lane = free();
      lanes[lane] = c.hash;
    }
    const lines: GraphLine[] = [];
    const before = [...lanes];
    before.forEach((h, i) => {
      if (h === null) return;
      if (i === lane) {
        if (!tip) lines.push({ from: i, to: i, half: "top", lane: i });
      } else if (h === c.hash) {
        lines.push({ from: i, to: lane, half: "top", lane: i }); // a branch that started at this commit
        lanes[i] = null;
      } else lines.push({ from: i, to: i, half: "top", lane: i });
    });
    // lanes that only pass by
    lanes.forEach((h, i) => {
      if (h !== null && i !== lane) lines.push({ from: i, to: i, half: "bottom", lane: i });
    });
    lanes[lane] = null;
    c.parents.filter((p) => known.has(p)).forEach((p, n) => {
      let at = lanes.indexOf(p);
      if (at < 0) {
        at = n === 0 ? lane : free();
        lanes[at] = p;
      }
      lines.push({ from: lane, to: at, half: "bottom", lane: n === 0 ? lane : at });
    });
    while (lanes.length && lanes[lanes.length - 1] === null) lanes.pop();
    rows.push({ hash: c.hash, lane, lines, width: Math.max(before.length, lanes.length, lane + 1) });
  }
  return rows;
}

export interface GraphFilter { query: string; ai: boolean; you: boolean; file: string }

export const NO_FILTER: GraphFilter = { query: "", ai: false, you: false, file: "" };

export const filtersActive = (f: GraphFilter): boolean => !!(f.query.trim() || f.ai !== f.you || f.file);

/** The commits a search and the filters leave, and how many they hide. AI and
 *  You together are the same as neither: every author. */
export function filterCommits<T extends GraphCommit>(commits: T[], f: GraphFilter): { shown: T[]; hidden: number } {
  const q = f.query.trim().toLowerCase();
  const who = f.ai === f.you ? "" : f.ai ? "ai" : "you";
  const shown = commits.filter((c) => {
    if (who && (c.who ?? "you") !== who) return false;
    if (f.file && !c.files.includes(f.file)) return false;
    if (!q) return true;
    return [c.subject, c.hash, c.author, ...(c.refs ?? []).map((r) => r.name)].some((t) => t.toLowerCase().includes(q));
  });
  return { shown, hidden: commits.length - shown.length };
}

/** "6", or "2 of 6" while a search or filter is on. */
export const countLabel = (shown: number, all: number, filtered: boolean): string => (filtered ? `${shown} of ${all}` : String(all));

export const hiddenLabel = (n: number): string => `${n} other commit${n === 1 ? "" : "s"} hidden`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "21:40" for today, "4 Dec" this year, "4 Dec 2025" before. */
export function whenLabel(date: string, now = new Date()): string {
  const d = new Date(date);
  if (Number.isNaN(d.getTime())) return date;
  const pad = (n: number) => String(n).padStart(2, "0");
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() === now.getFullYear() ? "" : ` ${d.getFullYear()}`}`;
}

/** The branch a commit was made on: the one whose own line (first parents from
 *  its tip) reaches it in the fewest steps. "" when no branch in the list does. */
export function branchOf(commits: GraphCommit[], hash: string): string {
  const by = new Map(commits.map((c) => [c.hash, c]));
  let best = "";
  let bestSteps = Infinity;
  for (const tip of commits) {
    for (const ref of tip.refs ?? []) {
      if (ref.kind !== "branch") continue;
      let at: GraphCommit | undefined = tip;
      for (let steps = 0; at && steps < bestSteps; steps++) {
        if (at.hash === hash) {
          best = ref.name;
          bestSteps = steps;
          break;
        }
        at = by.get(at.parents[0] ?? "");
      }
    }
  }
  return best;
}

/** A name for a branch started at a commit, from its subject: "from-add-c2-decoupling". */
export function branchNameFor(c: GraphCommit, taken: string[]): string {
  const slug = c.subject.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32).replace(/-+$/, "") || c.short;
  let name = `from-${slug}`;
  for (let i = 2; taken.includes(name); i++) name = `from-${slug}-${i}`;
  return name;
}

/** The commits a branch contains: everything its tip reaches, in list order.
 *  An unknown branch gives the whole list. */
export function onBranch<T extends GraphCommit>(commits: T[], branch: string): T[] {
  const tip = commits.find((c) => (c.refs ?? []).some((r) => r.kind === "branch" && r.name === branch));
  if (!tip) return commits;
  const by = new Map(commits.map((c) => [c.hash, c]));
  const seen = new Set<string>();
  const todo = [tip.hash];
  while (todo.length) {
    const h = todo.pop()!;
    if (seen.has(h) || !by.has(h)) continue;
    seen.add(h);
    todo.push(...by.get(h)!.parents);
  }
  return commits.filter((c) => seen.has(c.hash));
}

/** What a commit did to one file, for its row: the change in words for a
 *  schematic or board ("added 2 tracks"), else added, modified or deleted. */
export function fileChange(state: string, summary: string | undefined): string {
  if (state === "added" || state === "deleted" || !summary) return state;
  return summary;
}
