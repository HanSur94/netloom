// The editor was called eda-view: carry its saved preferences (theme, panel
// folds, pane tab, "welcome seen") over to the netloom.* keys, once.

const OLD = "eda-view.";
const NEW = "netloom.";

export function adoptLegacyStorage(store: Pick<Storage, "length" | "key" | "getItem" | "setItem" | "removeItem">): number {
  const old: string[] = [];
  for (let i = 0; i < store.length; i++) {
    const k = store.key(i);
    if (k && k.startsWith(OLD)) old.push(k);
  }
  for (const k of old) {
    const next = NEW + k.slice(OLD.length);
    const value = store.getItem(k);
    if (value !== null && store.getItem(next) === null) store.setItem(next, value);
    store.removeItem(k);
  }
  return old.length;
}

try {
  adoptLegacyStorage(localStorage);
} catch {
  /* private mode or blocked storage: nothing to carry over */
}
