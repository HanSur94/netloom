// Find box: project-wide search as you type (refs, values, MPN / LCSC and
// other fields, nets, labels, sheets, text, in every schematic and board),
// a result list to walk with ↑ ↓, ⏎ to jump there in the right workspace.
// The same list offers Netloom's commands (the menu's entries) that match the text.

import { searchProject } from "../api/client";
import type { SearchHit } from "../api/types";

export interface FindHost {
  currentFile(): string;
  reveal(hit: SearchHit): Promise<void>;
  /** Fallback when the search finds nothing: the workspace's own lookup. */
  localFind(q: string): boolean;
  toast(text: string, bad?: boolean): void;
  /** The menu's commands, to be found by name next to the project's objects. */
  commands?(): FindCommand[];
}

export interface FindCommand {
  label: string;
  /** The menu group it belongs to, e.g. "Export". */
  group: string;
  key?: string | string[];
  disabled?: boolean;
  why?: string;
  run(): void;
}

export const COMMAND_HITS = 6;

/** Whether a key press is the find shortcut (⌘K on macOS, Ctrl+K elsewhere). */
export function isFindKey(e: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey">, mac: boolean): boolean {
  return e.key.toLowerCase() === "k" && !e.shiftKey && !e.altKey && (mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey);
}

/** The shortcut as shown in the menu and the tooltip. */
export const findLabel = (mac: boolean): string => (mac ? "⌘K" : "Ctrl+K");

/** Tooltip of the find field. */
export const findTitle = (mac: boolean): string => `Find a part, net or command (${findLabel(mac)}, or / outside a text field)`;

/**
 * Commands whose name or group holds every word of the query. Ranked by how the words meet the
 * name: each a whole word of it, then each the start of one of its words, then anywhere in it,
 * then only in the group. Within a rank a name that starts with the query comes first, then the
 * shorter name ("drc": "Run DRC" before "Checks (ERC, DRC, review)"), then menu order.
 * Commands that cannot run now are left out.
 */
export function matchCommands(q: string, commands: FindCommand[], max = COMMAND_HITS): FindCommand[] {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const hits = commands.filter((c) => {
    if (c.disabled) return false;
    const text = `${c.label} ${c.group}`.toLowerCase();
    return words.every((w) => text.includes(w));
  });
  const fit = (label: string, tokens: string[], w: string) =>
    tokens.includes(w) ? 0 : tokens.some((t) => t.startsWith(w)) ? 1 : label.includes(w) ? 2 : 3;
  const key = (c: FindCommand) => {
    const label = c.label.toLowerCase();
    const tokens = label.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
    return [Math.max(...words.map((w) => fit(label, tokens, w))), label.startsWith(words[0]) ? 0 : 1, label.length];
  };
  return hits
    .map((c, i) => ({ c, i, k: key(c) }))
    .sort((a, b) => a.k[0] - b.k[0] || a.k[1] - b.k[1] || a.k[2] - b.k[2] || a.i - b.i)
    .slice(0, max)
    .map((x) => x.c);
}

type Row = { cmd: FindCommand } | { hit: SearchHit };

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const KIND_LABEL: Record<SearchHit["kind"], string> = {
  symbol: "part", footprint: "footprint", net: "net", label: "label", sheet: "sheet", text: "text", zone: "zone",
};

export class FindBox {
  private hits: Row[] = [];
  private active = 0;
  private timer = 0;
  private seq = 0;
  private pending: Promise<void> | null = null;
  /** The text the listed hits belong to (null: none listed, or a search is still on its way). */
  private hitsFor: string | null = null;

  constructor(form: HTMLFormElement, private input: HTMLInputElement, private list: HTMLElement, private host: FindHost) {
    input.addEventListener("input", () => {
      clearTimeout(this.timer);
      this.timer = window.setTimeout(() => void this.search(), 120);
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!this.hits.length) return;
        this.active = (this.active + (e.key === "ArrowDown" ? 1 : -1) + this.hits.length) % this.hits.length;
        this.render();
      } else if (e.key === "Escape") {
        this.close();
      }
    });
    input.addEventListener("focus", () => {
      if (this.hits.length) this.open();
    });
    input.addEventListener("blur", () => setTimeout(() => this.close(), 150));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      void this.submit();
    });
    list.addEventListener("mousedown", (e) => e.preventDefault()); // keep focus for the click
    list.addEventListener("click", (e) => {
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-i]");
      if (row) void this.choose(this.hits[Number(row.dataset.i)]);
    });
  }

  private search(): Promise<void> {
    const q = this.input.value.trim();
    const seq = ++this.seq;
    this.hitsFor = null;
    if (!q) {
      this.hits = [];
      this.close();
      return Promise.resolve();
    }
    // commands are known here: they show at once, the project's objects follow
    const cmds: Row[] = matchCommands(q, this.host.commands?.() ?? []).map((cmd) => ({ cmd }));
    const show = (found: SearchHit[]) => {
      this.hits = [...cmds, ...found.map((hit) => ({ hit }))];
      this.active = Math.min(this.active, Math.max(0, this.hits.length - 1));
      this.render();
      if (document.activeElement === this.input) this.open();
    };
    this.active = 0;
    if (cmds.length) show([]);
    this.pending = searchProject(q, this.host.currentFile())
      .then((out) => {
        if (seq !== this.seq) return;
        show(out.results);
        this.hitsFor = q;
      })
      .catch(() => {
        if (seq !== this.seq) return;
        show([]); // no project open: the commands are still there
        this.hitsFor = q;
      })
      .finally(() => {
        if (seq === this.seq) this.pending = null;
      });
    return this.pending;
  }

  private async submit(): Promise<void> {
    const q = this.input.value.trim();
    if (!q) return;
    clearTimeout(this.timer);
    // Enter acts on the text in the field: hits of an earlier text are searched again
    if (this.hitsFor !== q) await this.search();
    const hit = this.hits[this.active];
    if (hit) await this.choose(hit);
    else if (!this.host.localFind(q)) this.host.toast(`nothing named “${q}”`, true);
  }

  private async choose(row: Row | undefined): Promise<void> {
    if (!row) return;
    this.close();
    this.input.blur();
    if ("cmd" in row) {
      this.input.value = "";
      this.hits = [];
      this.hitsFor = null;
      row.cmd.run();
    } else await this.host.reveal(row.hit);
  }

  private render(): void {
    const here = this.host.currentFile();
    this.list.innerHTML = this.hits.length
      ? this.hits
          .map((row, i) => {
            const head = `<div class="fr-row${"cmd" in row ? " fr-cmd" : ""}${i === this.active ? " sel" : ""}" data-i="${i}" role="option" aria-selected="${i === this.active}">`;
            if ("cmd" in row) {
              const c = row.cmd;
              return `${head}<span class="fr-kind k-cmd">command</span><b>${esc(c.label)}</b>
            <span class="fr-detail">${esc(c.group)}</span><span class="fr-file">${[c.key ?? []].flat().map((k) => `<kbd class="kbd">${esc(k)}</kbd>`).join("")}</span></div>`;
            }
            const h = row.hit;
            return `${head}<span class="fr-kind k-${h.kind}">${KIND_LABEL[h.kind]}</span><b class="mono">${esc(h.label)}</b>
            <span class="fr-detail">${esc(h.detail)}</span><span class="fr-file${h.file === here ? " here" : ""}">${esc(h.file)}</span></div>`;
          })
          .join("")
      : '<div class="sub fr-empty">no match: no part, net or command has that name</div>';
    this.list.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
  }

  private open(): void {
    // Fixed under the field: the top bar scrolls sideways, which would clip a list laid out inside it.
    const field = this.input.getBoundingClientRect();
    const width = Math.min(560, window.innerWidth - 16);
    const left = Math.max(8, Math.min(field.left, window.innerWidth - width - 8));
    Object.assign(this.list.style, { top: `${field.bottom + 6}px`, left: `${left}px`, width: `${width}px` });
    this.list.hidden = false;
    this.input.setAttribute("aria-expanded", "true");
  }

  close(): void {
    this.list.hidden = true;
    this.input.setAttribute("aria-expanded", "false");
  }
}
