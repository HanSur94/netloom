// Bottom panel: one docked panel under the canvas with the tabs Checks (ERC,
// DRC and the review of the workspace in front), Log and Agent activity.
// Closed it takes no room; the status bar buttons open it on a tab.

export type BottomTab = "checks" | "log" | "activity";
export type Tone = "" | "warn" | "bad" | "new";

const TABS: BottomTab[] = ["checks", "log", "activity"];
const LABEL: Record<BottomTab, string> = { checks: "Checks", log: "Log", activity: "Activity" };
const HEIGHT_KEY = "netloom.bottom.h";
const MIN_H = 120;
const DEFAULT_H = 232;

/** A panel inside the Checks tab says that it has (or no longer has) something to show. */
export function announce(el: HTMLElement, open: boolean): void {
  el.dispatchEvent(new CustomEvent("findings", { bubbles: true, detail: { open } }));
}

/** The panel height that fits: at least MIN_H, at most 60 % of the stage. */
export function clampHeight(h: number, stage: number): number {
  const max = Math.max(MIN_H, Math.round(stage * 0.6));
  return Math.min(max, Math.max(MIN_H, Math.round(Number.isFinite(h) ? h : DEFAULT_H)));
}

/** Label of a status bar button: its name and, if any, the count. */
export function tabLabel(tab: BottomTab, count: number): string {
  return count > 0 ? `${LABEL[tab]} ${count}` : LABEL[tab];
}

const EMPTY: Record<string, string> = {
  sch: "No results yet. Run ERC or Review from the toolbar.",
  pcb: "No results yet. Run DRC from the toolbar.",
};
const EMPTY_OTHER = "Checks belong to a schematic or a board. Open one to run ERC or DRC.";

/** "12 s ago", "3 min ago", "2 h ago". */
export function agoText(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return `${Math.floor(s / 3600)} h ago`;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The line at the right of the bottom panel's head. */
export function summaryText(o: { kind: string; ran: number; errors: number; warnings: number; review: number }, now = Date.now()): string {
  return `${o.kind} ran ${agoText(now - o.ran)}, ${plural(o.errors, "error")}, ${plural(o.warnings, "warning")}${o.review ? `, review ${o.review}` : ""}`;
}

export class BottomPanel {
  private current: BottomTab = "checks";
  private view = "sch";
  private height = DEFAULT_H;
  private shown: ((tab: BottomTab) => void)[] = [];

  constructor(private el: HTMLElement, private stage: HTMLElement, private buttons: HTMLElement) {
    try {
      this.height = Number(localStorage.getItem(HEIGHT_KEY)) || DEFAULT_H;
    } catch {
      // storage blocked: the default height
    }
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const tab = t.closest<HTMLElement>("[data-bottom]");
      if (tab) this.open(tab.dataset.bottom as BottomTab);
      if (t.closest("[data-bottom-close]")) this.close();
    });
    buttons.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-bottom-open]");
      if (b) this.toggle(b.dataset.bottomOpen as BottomTab);
    });
    // the tabs are one tab stop: arrows move between them
    el.querySelector(".bt-tabs")!.addEventListener("keydown", (e) => {
      const k = (e as KeyboardEvent).key;
      if (k !== "ArrowLeft" && k !== "ArrowRight") return;
      e.preventDefault();
      const next = TABS[(TABS.indexOf(this.current) + (k === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length];
      this.open(next);
      this.tabButton(next).focus();
    });
    this.pane("checks").addEventListener("findings", (e) => {
      if ((e as CustomEvent<{ open: boolean }>).detail.open) this.open("checks");
      this.syncChecks(true);
    });
    this.bindResize();
    window.setInterval(() => this.summarize(), 5000); // "ran 12 s ago" ages
    this.syncChecks(false);
    this.mark();
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  get tab(): BottomTab {
    return this.current;
  }

  /** Called whenever a tab comes into view (panel opened or tab switched). */
  onShow(fn: (tab: BottomTab) => void): void {
    this.shown.push(fn);
  }

  open(tab: BottomTab = this.current): void {
    const was = this.isOpen;
    this.current = tab;
    this.el.hidden = false;
    for (const t of TABS) this.pane(t).hidden = t !== tab;
    this.layout();
    this.mark();
    this.summarize();
    for (const fn of this.shown) fn(tab);
    if (!was) this.refit();
  }

  close(): void {
    if (!this.isOpen) return;
    this.el.hidden = true;
    this.layout();
    this.mark();
    this.refit();
  }

  /** A status bar button: open on its tab, or close when that tab is in view. */
  toggle(tab: BottomTab): void {
    if (this.isOpen && this.current === tab) this.close();
    else this.open(tab);
  }

  /** The workspace in front: the Checks tab shows its results only. */
  setView(view: string): void {
    this.view = view;
    this.syncChecks(false);
  }

  /** Count on a tab and on its status bar button; the tone colours the button. */
  setCount(tab: BottomTab, count: number, tone: Tone = ""): void {
    const badge = this.tabButton(tab).querySelector<HTMLElement>(".bt-count")!;
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.hidden = count <= 0;
    badge.className = `bt-count${tone ? ` ${tone}` : ""}`;
    const btn = this.buttons.querySelector<HTMLElement>(`[data-bottom-open="${tab}"]`);
    if (!btn) return;
    btn.textContent = tabLabel(tab, count);
    btn.classList.remove("warn", "bad", "new");
    if (tone) btn.classList.add(tone);
  }

  /** Errors and warnings of the workspace in front, as listed in the Checks tab. */
  findings(): { errors: number; warnings: number } {
    const group = this.group();
    const rows = group ? [...group.querySelectorAll<HTMLElement>(".ck-row:not(.gone)")].filter((r) => !r.closest("[hidden]")) : [];
    const errors = rows.filter((r) => r.classList.contains("error")).length;
    return { errors, warnings: rows.length - errors };
  }

  private group(): HTMLElement | null {
    return this.pane("checks").querySelector<HTMLElement>(`.bt-group[data-for="${this.view}"]`);
  }

  /** Show the results of the workspace in front, count them, and close an emptied Checks tab. */
  private syncChecks(mayClose: boolean): void {
    const pane = this.pane("checks");
    let any = false;
    for (const g of pane.querySelectorAll<HTMLElement>(".bt-group")) {
      g.hidden = g.dataset.for !== this.view;
      if (!g.hidden) any = [...g.children].some((c) => !(c as HTMLElement).hidden);
    }
    const empty = pane.querySelector<HTMLElement>(".bt-empty")!;
    empty.hidden = any;
    empty.textContent = EMPTY[this.view] || EMPTY_OTHER;
    const { errors, warnings } = this.findings();
    this.setCount("checks", errors + warnings, errors ? "bad" : warnings ? "warn" : "");
    this.summarize();
    if (mayClose && !any && this.isOpen && this.current === "checks") this.close();
  }

  /** The line at the right of the head: the last check of the workspace in front. */
  private summarize(): void {
    const out = this.el.querySelector<HTMLElement>(".bt-summary");
    if (!out) return;
    const group = this.group();
    const ck = group?.querySelector<HTMLElement>(".checks:not([hidden])");
    const review = group ? group.querySelectorAll(".review:not([hidden]) .rv-row:not(.gone)").length : 0;
    out.textContent = this.current === "checks" && ck?.dataset.ran
      ? summaryText({ kind: ck.dataset.kind || "", ran: Number(ck.dataset.ran), errors: Number(ck.dataset.errors), warnings: Number(ck.dataset.warnings), review })
      : "";
  }

  private pane(tab: BottomTab): HTMLElement {
    return this.el.querySelector<HTMLElement>(`[data-pane="${tab}"]`)!;
  }

  private tabButton(tab: BottomTab): HTMLElement {
    return this.el.querySelector<HTMLElement>(`[data-bottom="${tab}"]`)!;
  }

  private mark(): void {
    for (const t of TABS) {
      const on = t === this.current;
      const b = this.tabButton(t);
      b.classList.toggle("sel", on);
      b.setAttribute("aria-selected", String(on));
      b.tabIndex = on ? 0 : -1;
      const btn = this.buttons.querySelector<HTMLElement>(`[data-bottom-open="${t}"]`);
      btn?.setAttribute("aria-expanded", String(this.isOpen && on));
      btn?.classList.toggle("sel", this.isOpen && on);
    }
  }

  /** The stage leaves the panel its height: workspaces end above it. */
  private layout(): void {
    const h = this.isOpen ? clampHeight(this.height, this.stage.clientHeight) : 0;
    this.stage.style.setProperty("--bottom-h", `${h}px`);
    this.stage.classList.toggle("bottom-open", this.isOpen);
  }

  private refit(): void {
    window.dispatchEvent(new Event("resize")); // canvases refit to the new height
  }

  private bindResize(): void {
    const grip = this.el.querySelector<HTMLElement>(".bt-resize")!;
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      const startY = e.clientY;
      const startH = clampHeight(this.height, this.stage.clientHeight);
      const move = (m: PointerEvent) => {
        this.height = clampHeight(startH + startY - m.clientY, this.stage.clientHeight);
        this.layout();
        this.refit();
      };
      const up = () => {
        grip.removeEventListener("pointermove", move);
        grip.removeEventListener("pointerup", up);
        grip.removeEventListener("pointercancel", up);
        try {
          localStorage.setItem(HEIGHT_KEY, String(this.height));
        } catch {
          // not remembered
        }
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
      grip.addEventListener("pointercancel", up);
    });
    window.addEventListener("resize", () => {
      if (this.isOpen) this.layout(); // a smaller window may need a lower panel
    });
  }
}
