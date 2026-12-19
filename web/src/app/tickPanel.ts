// A floating review list over the canvas: rows with tick boxes in groups,
// one Apply button. It does not cover the drawing, so the ghost preview of
// what the ticks would do stays visible. Auto-connect and cleanup use it.

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface TickRow { id: string; group: string; text: string; sub?: string }

export interface TickPanelSpec {
  title: string;
  rows: TickRow[];
  /** Label of the apply button for n ticked rows. */
  apply(n: number, extra: boolean): string;
  /** Sentence shown when there is no row. */
  empty: string;
  /** An extra option under the list (e.g. "join collinear wires"). */
  extra?: { label: string; checked: boolean; count: number };
  changed(ticked: Set<string>, extra: boolean): void;
  hover?(id: string | null): void;
  run(ticked: string[], extra: boolean): Promise<boolean>;
  closed(): void;
}

/** Rows by group, in first-seen order. */
export function groupRows(rows: TickRow[]): { group: string; rows: TickRow[] }[] {
  const out: { group: string; rows: TickRow[] }[] = [];
  for (const r of rows) {
    const g = out.find((x) => x.group === r.group);
    if (g) g.rows.push(r);
    else out.push({ group: r.group, rows: [r] });
  }
  return out;
}

export class TickPanel {
  private spec: TickPanelSpec | null = null;
  private ticked = new Set<string>();
  private busy = false;

  constructor(private el: HTMLElement) {
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-close]")) return this.close();
      if (t.closest("[data-apply]")) return void this.apply();
      const all = t.closest<HTMLElement>("[data-all]");
      if (all && this.spec) {
        const on = all.dataset.all === "1";
        this.ticked = new Set(on ? this.spec.rows.map((r) => r.id) : []);
        this.render();
        this.spec.changed(this.ticked, this.extra());
      }
    });
    el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (!this.spec) return;
      if (t.dataset.tick !== undefined) {
        if (t.checked) this.ticked.add(t.dataset.tick);
        else this.ticked.delete(t.dataset.tick);
      }
      this.gate();
      this.spec.changed(this.ticked, this.extra());
    });
    el.addEventListener("mouseover", (e) => this.spec?.hover?.((e.target as HTMLElement).closest<HTMLElement>("[data-row]")?.dataset.row ?? null));
    el.addEventListener("mouseleave", () => this.spec?.hover?.(null));
    el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /** Show a list with every row ticked. */
  open(spec: TickPanelSpec): void {
    this.spec = spec;
    this.ticked = new Set(spec.rows.map((r) => r.id));
    this.el.hidden = false;
    this.render();
    spec.changed(this.ticked, this.extra());
    (this.el.querySelector("[data-apply]") as HTMLElement | null)?.focus();
  }

  close(): void {
    if (this.el.hidden) return;
    this.el.hidden = true;
    const spec = this.spec;
    this.spec = null;
    spec?.closed();
  }

  private extra(): boolean {
    return (this.el.querySelector("[data-extra]") as HTMLInputElement | null)?.checked ?? false;
  }

  private render(): void {
    const spec = this.spec!;
    const keepExtra = this.el.querySelector("[data-extra]") ? this.extra() : spec.extra?.checked ?? false;
    const groups = groupRows(spec.rows)
      .map(
        (g) => `<div class="tp-group"><h3>${esc(g.group)} <span class="sub">${g.rows.length}</span></h3>
        ${g.rows.map((r) => `<label class="tp-row" data-row="${esc(r.id)}"><input type="checkbox" data-tick="${esc(r.id)}"${this.ticked.has(r.id) ? " checked" : ""}><span>${esc(r.text)}</span>${r.sub ? `<span class="sub mono">${esc(r.sub)}</span>` : ""}</label>`).join("")}</div>`,
      )
      .join("");
    this.el.innerHTML = `<div class="tp-head"><b>${esc(spec.title)}</b><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="tp-body" tabindex="-1">${spec.rows.length ? groups : `<p class="sub">${esc(spec.empty)}</p>`}</div>
      ${spec.extra ? `<label class="tp-extra"><input type="checkbox" data-extra${keepExtra ? " checked" : ""}${spec.extra.count ? "" : " disabled"}> ${esc(spec.extra.label)} <span class="sub">${spec.extra.count}</span></label>` : ""}
      <div class="tp-foot">${spec.rows.length > 1 ? `<button class="btn small" data-all="1">All</button><button class="btn small" data-all="0">None</button>` : ""}<span class="spacer"></span>
        <button class="btn" data-close>Cancel</button><button class="btn primary" data-apply></button></div>`;
    this.gate();
  }

  private gate(): void {
    const spec = this.spec;
    const btn = this.el.querySelector("[data-apply]") as HTMLButtonElement | null;
    if (!spec || !btn) return;
    const extra = this.extra() && !!spec.extra?.count;
    btn.textContent = spec.apply(this.ticked.size, extra);
    btn.disabled = this.busy || (!this.ticked.size && !extra);
  }

  private async apply(): Promise<void> {
    const spec = this.spec;
    if (!spec || this.busy) return;
    this.busy = true;
    this.gate();
    try {
      const done = await spec.run([...this.ticked], this.extra());
      if (done) this.close();
    } finally {
      this.busy = false;
      if (this.spec) this.gate();
    }
  }
}
