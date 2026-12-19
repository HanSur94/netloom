// Command menu: every editor command in one place, grouped, with its
// shortcut. It only triggers what the toolbars and keys already do, so a
// command has one implementation.

export interface MenuItem {
  label: string;
  /** One chip per entry. */
  key?: string | string[];
  /** Shown but not triggerable; `why` says what is missing. */
  disabled?: boolean;
  why?: string;
  run(): void;
}
export interface MenuGroup {
  title: string;
  items: MenuItem[];
}

/** The shortcut chips of a row: one <kbd> per shortcut, side by side when there are several. */
const keys = (k: string | string[] | undefined): string => {
  const list = [k ?? []].flat();
  if (list.length < 2) return list.map((x) => `<kbd>${esc(x)}</kbd>`).join("");
  return `<span class="kbds">${list.map((x) => `<kbd>${esc(x)}</kbd>`).join("")}</span>`;
};

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export class CommandMenu {
  private items: MenuItem[] = [];

  constructor(private btn: HTMLElement, private el: HTMLElement, private groups: () => MenuGroup[], private onOpen?: () => void) {
    btn.setAttribute("aria-haspopup", "menu");
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", () => {
      if (this.isOpen) return this.close();
      this.open();
      this.onOpen?.(); // once per user open; rerender() never fires it
    });
    el.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-cmd]");
      if (!b) return;
      const item = this.items[Number(b.dataset.cmd)];
      if (item?.disabled) return;
      this.close();
      item?.run();
    });
    el.addEventListener("keydown", (e) => {
      const rows = [...el.querySelectorAll<HTMLElement>("[data-cmd]:not([disabled])")];
      const at = rows.indexOf(document.activeElement as HTMLElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        rows[(at + (e.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length]?.focus();
      } else if (e.key === "Escape") {
        this.close();
        btn.focus();
      }
      e.stopPropagation(); // editor shortcuts stay out while the menu has the keys
    });
    document.addEventListener("pointerdown", (e) => {
      if (this.isOpen && !el.contains(e.target as Node) && !btn.contains(e.target as Node)) this.close();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /** Redraw an open menu (an entry's state arrived late); focus stays on the same row. */
  rerender(): void {
    if (!this.isOpen) return;
    const at = (document.activeElement as HTMLElement | null)?.dataset.cmd;
    this.open();
    if (at !== undefined) this.el.querySelector<HTMLElement>(`[data-cmd="${at}"]:not([disabled])`)?.focus();
  }

  open(): void {
    this.items = [];
    this.el.innerHTML = this.groups()
      .filter((g) => g.items.length)
      .map((g) => `<div class="menu-group" role="group" aria-label="${esc(g.title)}"><div class="menu-title">${esc(g.title)}</div>${g.items
        .map((it) => {
          this.items.push(it);
          const off = it.disabled ? ` disabled aria-disabled="true" title="${esc(it.why ?? "")}"` : "";
          const why = it.disabled && it.why ? `<small class="why">${esc(it.why)}</small>` : "";
          return `<button type="button" role="menuitem" data-cmd="${this.items.length - 1}"${off}><span>${esc(it.label)}</span>${keys(it.key)}${why}</button>`;
        })
        .join("")}</div>`)
      .join("");
    const r = this.btn.getBoundingClientRect();
    this.el.style.left = `${Math.max(8, r.left)}px`;
    this.el.style.top = `${r.bottom + 4}px`;
    this.el.hidden = false;
    this.btn.setAttribute("aria-expanded", "true");
    this.el.querySelector<HTMLElement>("[data-cmd]:not([disabled])")?.focus();
  }

  close(): void {
    this.el.hidden = true;
    this.btn.setAttribute("aria-expanded", "false");
  }
}
