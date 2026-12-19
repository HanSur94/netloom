// Library workspace: the part generator, the symbol editor and the footprint
// editor for the project library (local-parts/). Each is a pane; one shows.

import type { DocChanged } from "../api/client";
import type { PartDraft, Pt } from "../api/types";
import type { AppContext, Workspace } from "./context";
import { FpEditPane } from "./fpEdit";
import { PartGenPane } from "./partGen";
import type { DraftOrigin } from "./partGenModel";
import { SymEditPane } from "./symEdit";

type Mode = "gen" | "sym" | "fp";
const MODES: Mode[] = ["gen", "sym", "fp"];

export class LibWorkspace implements Workspace {
  readonly id = "lib" as const;
  readonly fileKind = null;
  file = "";
  private mode: Mode = "gen";
  private gen: PartGenPane;
  private sym: SymEditPane;
  private fp: FpEditPane;

  constructor(private el: HTMLElement, private ctx: AppContext) {
    const host = {
      toast: (t: string, bad?: boolean) => ctx.toast(t, bad),
      saved: () => {
        void this.sym.refresh();
        void this.fp.refresh();
      },
    };
    this.gen = new PartGenPane(el.querySelector("[data-pane=gen]") as HTMLElement, host);
    this.sym = new SymEditPane(el.querySelector("[data-pane=sym]") as HTMLElement, host);
    this.fp = new FpEditPane(el.querySelector("[data-pane=fp]") as HTMLElement, host);
    el.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((b) => b.addEventListener("click", () => this.setMode(b.dataset.mode as Mode)));
    try {
      const saved = new URLSearchParams(location.search).get("lib") as Mode | null;
      if (saved && MODES.includes(saved)) this.mode = saved;
    } catch {
      // keep the default
    }
    this.sync();
  }

  setMode(mode: Mode): void {
    this.mode = mode;
    this.sync();
    const url = new URL(location.href);
    url.searchParams.set("lib", mode);
    history.replaceState(null, "", url);
  }

  /** Show a finished draft (from the agent) in the part generator. */
  openDraft(draft: PartDraft, origin: DraftOrigin): void {
    this.setMode("gen");
    this.gen.load(draft, origin);
  }

  /** Open a project-library part in its editor. */
  edit(kind: "sym" | "fp", id: string): void {
    this.setMode(kind);
    void (kind === "sym" ? this.sym.open(id) : this.fp.open(id));
  }

  /** Crash recovery: show an autosaved symbol or footprint in its editor. */
  restoreDraft(kind: "symbol" | "footprint", data: unknown): boolean {
    this.setMode(kind === "symbol" ? "sym" : "fp");
    return kind === "symbol" ? this.sym.restoreDraft(data as never) : this.fp.restoreDraft(data as never);
  }

  private sync(): void {
    this.el.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((b) => {
      const on = b.dataset.mode === this.mode;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-selected", String(on));
    });
    this.el.querySelectorAll<HTMLElement>("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== this.mode));
  }

  show(): void {
    this.el.hidden = false;
    void this.sym.refresh();
    void this.fp.refresh();
    this.sync();
    this.ctx.meta("lib", "project library: local-parts/", "");
  }

  hide(): void {
    this.el.hidden = true;
  }

  async load(_keepView: boolean): Promise<void> {
    await Promise.all([this.sym.refresh(), this.fp.refresh()]);
  }

  async setFile(_file: string): Promise<void> {
    // the library is the project's, not a file's
  }

  onChanged(_ev: DocChanged): void {
    // design files do not change the library
  }

  key(_e: KeyboardEvent): boolean {
    return false;
  }

  find(_q: string): boolean {
    return false;
  }

  fit(): void {
    // the drawings always fit
  }

  toScreen(_p: Pt): Pt | null {
    return null;
  }

  themeChanged(): void {
    // the editors use their own paper colours
  }
}
