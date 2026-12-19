// Pure model of the open datasheet tabs (no DOM): dedupe by part, last-used order,
// LRU eviction at MAX_TABS, close, and (de)serialisation for per-project persistence.

export const MAX_TABS = 8;

export interface DatasheetTab {
  part: string;
  label: string;
  url?: string;
  /** last page shown */
  page: number;
  /** last-used counter; higher = more recent */
  used: number;
}

export interface DatasheetTabs {
  tabs: DatasheetTab[];
  active: string | null;
}

export const emptyTabs = (): DatasheetTabs => ({ tabs: [], active: null });

const maxUsed = (tabs: DatasheetTab[]): number => tabs.reduce((m, t) => Math.max(m, t.used), 0);
const mostRecent = (tabs: DatasheetTab[]): DatasheetTab | undefined =>
  tabs.reduce<DatasheetTab | undefined>((b, t) => (!b || t.used > b.used ? t : b), undefined);

/** Open a part's tab, or focus the one it already has and jump to `page`. */
export function openTab(s: DatasheetTabs, part: string, page: number, opts: { label?: string; url?: string } = {}): DatasheetTabs {
  const used = maxUsed(s.tabs) + 1;
  const existing = s.tabs.find((t) => t.part === part);
  if (existing) {
    const next: DatasheetTab = { ...existing, page, used };
    if (opts.label) next.label = opts.label;
    if (opts.url) next.url = opts.url;
    return { tabs: s.tabs.map((t) => (t === existing ? next : t)), active: part };
  }
  const tab: DatasheetTab = { part, label: opts.label || part, page, used };
  if (opts.url) tab.url = opts.url;
  let tabs = [...s.tabs, tab];
  if (tabs.length > MAX_TABS) {
    const drop = tabs.filter((t) => t !== tab).reduce((b, t) => (t.used < b.used ? t : b));
    tabs = tabs.filter((t) => t !== drop);
  }
  return { tabs, active: part };
}

/** Make an existing tab active (counts as a use). Unknown parts change nothing. */
export function switchTab(s: DatasheetTabs, part: string): DatasheetTabs {
  const t = s.tabs.find((x) => x.part === part);
  if (!t) return s;
  const used = maxUsed(s.tabs) + 1;
  return { tabs: s.tabs.map((x) => (x === t ? { ...x, used } : x)), active: part };
}

export function closeTab(s: DatasheetTabs, part: string): DatasheetTabs {
  const tabs = s.tabs.filter((t) => t.part !== part);
  if (tabs.length === s.tabs.length) return s;
  if (s.active !== part) return { tabs, active: s.active };
  return { tabs, active: mostRecent(tabs)?.part ?? null };
}

export const tabsStorageKey = (projectIdentity: string): string => `netloom.datasheets.${projectIdentity}`;

export const serializeTabs = (s: DatasheetTabs): string => JSON.stringify({ v: 1, active: s.active, tabs: s.tabs });

/** Never throws: anything unusable becomes an empty list. */
export function deserializeTabs(raw: string | null | undefined): DatasheetTabs {
  if (!raw) return emptyTabs();
  let data: unknown;
  try { data = JSON.parse(raw); } catch { return emptyTabs(); }
  const d = data as { v?: unknown; active?: unknown; tabs?: unknown } | null;
  if (!d || typeof d !== "object" || d.v !== 1 || !Array.isArray(d.tabs)) return emptyTabs();
  const seen = new Set<string>();
  const tabs: DatasheetTab[] = [];
  for (const r of d.tabs as Array<Record<string, unknown> | null>) {
    if (!r || typeof r !== "object" || typeof r.part !== "string" || !r.part || seen.has(r.part)) continue;
    seen.add(r.part);
    const tab: DatasheetTab = {
      part: r.part,
      label: typeof r.label === "string" && r.label ? r.label : r.part,
      page: typeof r.page === "number" && Number.isFinite(r.page) && r.page >= 1 ? Math.floor(r.page) : 1,
      used: typeof r.used === "number" && Number.isFinite(r.used) ? r.used : 0,
    };
    if (typeof r.url === "string" && r.url) tab.url = r.url;
    tabs.push(tab);
  }
  const kept = tabs.length > MAX_TABS
    ? [...tabs].sort((a, b) => b.used - a.used).slice(0, MAX_TABS).sort((a, b) => tabs.indexOf(a) - tabs.indexOf(b))
    : tabs;
  const active = typeof d.active === "string" && kept.some((t) => t.part === d.active) ? d.active : mostRecent(kept)?.part ?? null;
  return { tabs: kept, active };
}
