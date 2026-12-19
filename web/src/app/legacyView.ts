// The schematic workspace for a KiCad 5 project: the server's SVG instead of
// the editor, the editing tools inactive, a banner with the convert button.

import { fetchLegacySvg, openLegacySchematic } from "../api/client";
import { LEGACY_TOOL_TITLE, convertInKiCad, legacyFileName, previewFailure } from "./legacySchematic";
import { LatestLoad } from "./latestLoad";

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const ICON = {
  lock: '<svg class="ico" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"></rect><path d="M8 11V7a4 4 0 0 1 8 0v4"></path></svg>',
  open: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 3h6v6M10 14L21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path></svg>',
  loader: '<svg class="spin" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-6.2-8.6"></path></svg>',
  alert: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01"></path></svg>',
};

export interface LegacyHost {
  toast(text: string, bad?: boolean): void;
  status(text: string): void;
  zoom(scale: number): void;
}

const TOOLS = ".toolbar button, .toolbar select, .toolbar input";
const SAVED = "legacyTitle";

export class LegacyView {
  private path: string | null = null;
  private busy = false;
  private url = "";
  private scale = 1;
  private tx = 0;
  private ty = 0;
  private readonly loads = new LatestLoad();
  private readonly banner: HTMLElement;
  private readonly stage: HTMLElement;
  private readonly sheet: HTMLElement;
  private readonly note: HTMLElement;
  private readonly empty: HTMLElement;
  private readonly button: HTMLButtonElement;

  constructor(private el: HTMLElement, private host: LegacyHost) {
    const box = el.querySelector(".canvas-box") as HTMLElement;
    box.insertAdjacentHTML("afterbegin", `<div class="legacy-banner" role="status" hidden>${ICON.lock}
      <span class="lb-main">KiCad 5 schematic: shown read-only</span>
      <span class="lb-note"></span><span class="spacer"></span>
      <button type="button" class="btn primary" data-legacy-open>${ICON.open}<span>Open in KiCad to convert</span></button></div>
      <div class="legacy-svg" hidden><div class="legacy-sheet" hidden><img alt="" draggable="false"></div>
      <div class="legacy-empty"></div></div>`);
    this.banner = box.querySelector(".legacy-banner")!;
    this.stage = box.querySelector(".legacy-svg")!;
    this.sheet = box.querySelector(".legacy-sheet")!;
    this.note = box.querySelector(".lb-note")!;
    this.empty = box.querySelector(".legacy-empty")!;
    this.button = box.querySelector("[data-legacy-open]")!;
    this.button.addEventListener("click", () => void this.convert());
    // while legacy, the toolbar does nothing: this runs before the buttons' own handlers
    const guard = (e: Event) => {
      if (!this.path) return;
      e.stopImmediatePropagation();
      e.preventDefault();
    };
    const bar = el.querySelector(".toolbar") as HTMLElement;
    bar.addEventListener("click", guard, true);
    bar.addEventListener("change", guard, true);
    this.stage.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1);
    }, { passive: false });
    let drag: { x: number; y: number } | null = null;
    this.stage.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY };
      this.stage.setPointerCapture?.(e.pointerId);
    });
    this.stage.addEventListener("pointermove", (e) => {
      if (!drag) return;
      this.tx += e.clientX - drag.x;
      this.ty += e.clientY - drag.y;
      drag = { x: e.clientX, y: e.clientY };
      this.paint();
    });
    const end = () => { drag = null; };
    this.stage.addEventListener("pointerup", end);
    this.stage.addEventListener("pointercancel", end);
  }

  get active(): boolean {
    return this.path !== null;
  }

  /** Enter the read-only view of `path` (or draw it again), or leave it with null. */
  set(path: string | null): void {
    if (path === this.path) return;
    this.path = path;
    this.loads.invalidate();
    const on = path !== null;
    this.banner.hidden = this.stage.hidden = !on;
    (this.el.querySelector("canvas") as HTMLElement).style.visibility = on ? "hidden" : "";
    this.tools(on);
    this.release();
    if (!on) return;
    const name = legacyFileName(path);
    this.note.innerHTML = `Open <span class="mono">${esc(name)}</span> in KiCad and save it once to convert it, then reopen the project.`;
    this.sheet.querySelector("img")!.alt = `Legacy schematic ${name}, read-only rendering`;
    this.stage.setAttribute("aria-label", `Legacy schematic ${name}, read-only rendering`);
    this.host.status("Read-only: KiCad 5 schematic");
    this.message("loader", "Rendering the KiCad 5 schematic…", "kicad-cli draws it as an image; nothing is written to the project.");
    void this.loads.run(
      () => fetchLegacySvg(path),
      (blob) => {
        this.url = URL.createObjectURL(blob);
        this.sheet.querySelector("img")!.src = this.url;
        this.empty.hidden = true;
        this.sheet.hidden = false;
        this.fit();
      },
      (err) => {
        const f = previewFailure(err);
        this.message("alert", f.title, f.text);
      },
    );
  }

  private release(): void {
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = "";
    this.sheet.hidden = true;
    this.sheet.querySelector("img")!.removeAttribute("src");
  }

  private message(icon: keyof typeof ICON, title: string, text: string): void {
    this.sheet.hidden = true;
    this.empty.hidden = false;
    this.empty.className = `legacy-empty ${icon}`;
    this.empty.innerHTML = `<div class="le-tile">${ICON[icon]}</div><b>${esc(title)}</b><span>${esc(text)}</span>`;
  }

  private tools(off: boolean): void {
    this.el.querySelectorAll<HTMLElement>(TOOLS).forEach((t) => {
      if (off) {
        t.dataset[SAVED] = t.getAttribute("title") ?? "";
        t.setAttribute("title", LEGACY_TOOL_TITLE);
        t.setAttribute("aria-disabled", "true");
        if (t instanceof HTMLSelectElement) t.disabled = true;
      } else if (SAVED in t.dataset) {
        t.setAttribute("title", t.dataset[SAVED]!);
        delete t.dataset[SAVED];
        t.removeAttribute("aria-disabled");
        if (t instanceof HTMLSelectElement) t.disabled = false;
      }
    });
    this.el.classList.toggle("legacy", off);
  }

  private async convert(): Promise<void> {
    if (!this.path || this.busy) return;
    this.busy = true;
    this.button.setAttribute("aria-disabled", "true");
    this.button.classList.add("busy");
    this.button.lastElementChild!.textContent = "Opening KiCad…";
    const r = await convertInKiCad(this.path, openLegacySchematic);
    this.busy = false;
    this.button.removeAttribute("aria-disabled");
    this.button.classList.remove("busy");
    this.button.lastElementChild!.textContent = "Open in KiCad to convert";
    this.host.toast(r.text, !r.ok);
  }

  fit(): void {
    this.scale = 1;
    this.tx = this.ty = 0;
    this.paint();
  }

  zoomBy(factor: number): void {
    this.scale = Math.min(20, Math.max(0.1, this.scale * factor));
    this.paint();
  }

  private paint(): void {
    this.sheet.style.transform = `translate(${this.tx}px, ${this.ty}px) scale(${this.scale})`;
    this.host.zoom(this.scale * 4);
  }
}
