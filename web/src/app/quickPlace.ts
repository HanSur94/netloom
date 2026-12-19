// Quick-place keys of the schematic editor: one key starts placing a common
// part (R, C, LED, GND ...). The rows live in the user settings; the
// workspace asks this module which row a key press stands for.

export interface QuickKey { key: string; lib_id: string; value: string }

let rows: QuickKey[] = [];

export function setQuickKeys(next: QuickKey[] | undefined): void {
  rows = (next ?? []).map((r) => ({ ...r }));
}

export const quickKeys = (): QuickKey[] => rows.map((r) => ({ ...r }));

/** The row a key press stands for. Case matters ("d" is D, "D" is Shift+D);
 *  a press with Ctrl, Cmd or Alt is never a quick-place key. */
export function quickKeyFor(e: { key: string; metaKey?: boolean; ctrlKey?: boolean; altKey?: boolean }, list: QuickKey[] = rows): QuickKey | null {
  if (e.metaKey || e.ctrlKey || e.altKey || e.key.length !== 1) return null;
  return list.find((r) => r.key === e.key) ?? null;
}

/** First problem in the rows as one sentence, or "" when they can be saved. */
export function quickKeyProblem(list: QuickKey[], reserved: string): string {
  const seen = new Set<string>();
  for (const r of list) {
    if (!/^[A-Za-z0-9]$/.test(r.key)) return `“${r.key}” is not a key: use one letter or digit`;
    if (reserved.includes(r.key)) return `key ${r.key} is already used by the editor`;
    if (seen.has(r.key)) return `key ${r.key} is used twice`;
    if (!/^[^\s:"\\/]+:[^\s:"\\/]+$/.test(r.lib_id)) return `key ${r.key}: the symbol must look like Library:Symbol`;
    seen.add(r.key);
  }
  return "";
}

/** How a key reads in a hint: "D" is shown as "Shift+D". */
export const keyLabel = (key: string): string => (/^[A-Z]$/.test(key) ? `Shift+${key}` : key.toUpperCase());
