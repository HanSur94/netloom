// A drag handle that resizes the width of a pane: pointer drag (captured, saved on
// release like .sim-split), Left/Right (16px) and Shift+Left/Right (64px), Home and
// double-click reset. The width lives in a CSS variable; the pure helpers carry the logic.

export const MIN_WIDTH = 180;
export const MAX_FRACTION = 0.45;
// the same value as --nav-w in styles.css: the handle reports what the pane really is
export const DEFAULT_WIDTH = 248;
export const STEP = 16;
export const STEP_BIG = 64;

/** Widest allowed pane for a window of this width (never below the minimum). */
export function maxWidth(windowW: number, min = MIN_WIDTH, fraction = MAX_FRACTION): number {
  return Math.max(min, Math.floor(windowW * fraction));
}

export function clampWidth(w: number, windowW: number, min = MIN_WIDTH, fraction = MAX_FRACTION): number {
  return Math.round(Math.min(Math.max(w, min), maxWidth(windowW, min, fraction)));
}

/** A stored value as a clamped width; null when missing or not a finite number. */
export function parseStoredWidth(raw: string | null, windowW: number, min = MIN_WIDTH, fraction = MAX_FRACTION): number | null {
  if (raw === null || raw.trim() === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? clampWidth(n, windowW, min, fraction) : null;
}

/** The width after a key press; null when the key is not one the handle uses. */
export function keyWidth(
  key: string, shift: boolean, current: number, windowW: number,
  dflt = DEFAULT_WIDTH, min = MIN_WIDTH, fraction = MAX_FRACTION,
): number | null {
  return keyWidthIn(key, shift, current, dflt, min, maxWidth(windowW, min, fraction), false);
}

/**
 * Key press with explicit limits. The arrow that widens the pane is Right for a pane whose
 * handle is on its right edge, Left when `leftEdge` (the pane sits at the right).
 */
export function keyWidthIn(
  key: string, shift: boolean, current: number, dflt: number, min: number, max: number, leftEdge: boolean,
): number | null {
  const step = shift ? STEP_BIG : STEP;
  const wider = leftEdge ? "ArrowLeft" : "ArrowRight";
  const narrower = leftEdge ? "ArrowRight" : "ArrowLeft";
  const lim = (w: number) => Math.round(Math.min(Math.max(w, min), Math.max(min, max)));
  if (key === wider) return lim(current + step);
  if (key === narrower) return lim(current - step);
  if (key === "Home") return lim(dflt);
  return null;
}

/** The default dock and Agent width: the CSS default of the stage (narrower windows get less). */
export const dockDefault = () => (window.innerWidth <= 1180 ? 300 : 336);

/**
 * The Agent panel once had a width of its own. Carry a stored one over to the side panel
 * when it is the wider of the two, then forget it: every right-hand panel has one width.
 */
export function adoptAgentWidth(store: Pick<Storage, "getItem" | "setItem" | "removeItem"> = localStorage): void {
  try {
    const agent = Number(store.getItem("netloom.chat.w"));
    const dock = Number(store.getItem("netloom.dock.w"));
    if (Number.isFinite(agent) && agent > (Number.isFinite(dock) ? dock : 0)) store.setItem("netloom.dock.w", String(agent));
    store.removeItem("netloom.chat.w");
  } catch {
    // storage is not available: the default width applies
  }
}

/** Canvas width the dock and the Agent panel always leave free. */
export const CANVAS_MIN = 360;

export interface WidthHandleOpts {
  handle: HTMLElement;
  /** Element whose style carries the width variable. */
  target: HTMLElement;
  cssVar: string;
  storageKey: string;
  label: string;
  /** Width in px for the default (reset, nothing stored). */
  defaultWidth?: number | (() => number);
  /** The pane sits at the right: its handle is on its left edge and the width grows to the left. */
  leftEdge?: boolean;
  min?: number;
  /** Widest allowed width (default: 45% of the window). */
  max?: () => number;
}

/** Wires the handle; `refresh` re-reads the limits (window resize). */
export function attachWidthHandle(o: WidthHandleOpts): { width(): number; refresh(): void } {
  const { handle, target } = o;
  const leftEdge = !!o.leftEdge;
  const min = o.min ?? MIN_WIDTH;
  const max = () => Math.max(min, o.max ? o.max() : maxWidth(window.innerWidth));
  const dflt = () => (typeof o.defaultWidth === "function" ? o.defaultWidth() : o.defaultWidth ?? DEFAULT_WIDTH);
  const clamp = (w: number) => Math.round(Math.min(Math.max(w, min), max()));
  // true once a width was stored or dragged; before that the CSS default applies (no inline value)
  let custom = false;
  let width = clamp(dflt());
  const readStored = () => {
    try {
      const raw = localStorage.getItem(o.storageKey);
      const n = raw === null || raw.trim() === "" ? NaN : Number(raw);
      return Number.isFinite(n) ? clamp(n) : null;
    } catch {
      return null;
    }
  };
  const store = (v: number | null) => {
    try {
      if (v === null) localStorage.removeItem(o.storageKey);
      else localStorage.setItem(o.storageKey, String(v));
    } catch {
      // not remembered
    }
  };
  const aria = () => {
    handle.setAttribute("aria-valuenow", String(width));
    handle.setAttribute("aria-valuemin", String(min));
    handle.setAttribute("aria-valuemax", String(max()));
  };
  const apply = (w: number) => {
    custom = true;
    width = clamp(w);
    target.style.setProperty(o.cssVar, `${width}px`);
    aria();
  };
  const reset = () => {
    custom = false;
    width = clamp(dflt());
    target.style.removeProperty(o.cssVar);
    aria();
  };
  handle.setAttribute("role", "separator");
  handle.setAttribute("aria-orientation", "vertical");
  handle.setAttribute("aria-label", o.label);
  handle.tabIndex = 0;
  const first = readStored();
  if (first === null) reset();
  else apply(first);

  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add("dragging");
    // from where the drag started: the element that carries the variable is wider than the
    // pane (the icon rail sits beside it), so its edges say nothing about the pane's width
    const startX = e.clientX;
    const startW = width;
    const move = (ev: PointerEvent) => apply(startW + (leftEdge ? startX - ev.clientX : ev.clientX - startX));
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      handle.classList.remove("dragging");
      if (custom) store(width);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  });
  handle.addEventListener("dblclick", () => {
    reset();
    store(null);
  });
  handle.addEventListener("keydown", (e) => {
    const w = keyWidthIn(e.key, e.shiftKey, width, dflt(), min, max(), leftEdge);
    if (w === null) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Home") {
      reset();
      store(null);
    } else {
      apply(w);
      store(width);
    }
  });
  // limits depend on the window: re-clamp for display, keep the stored value
  const refresh = () => {
    const stored = readStored();
    if (stored !== null) apply(stored);
    else if (custom) apply(width);
    else reset();
  };
  window.addEventListener("resize", refresh);
  return { width: () => width, refresh };
}
