// Mounting holes in the PCB workspace: a small panel with the hole diameter
// and the distance from the edge. Place puts one hole in each corner as one
// undo step; a refusal says which corner and what is in the way.

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** The library holes: the screw size the server takes, the drill it stands for
 *  and the radius of the courtyard circle of the library footprint. */
export const HOLE_SIZES = [
  { size: "M2", mm: 2.2, courtyard: 2.45 },
  { size: "M2.5", mm: 2.7, courtyard: 2.95 },
  { size: "M3", mm: 3.2, courtyard: 3.45 },
] as const;

/** How a hole reads in the diameter field: the drill, then the screw. */
export const holeLabel = (h: { size: string; mm: number }) => `${h.mm.toFixed(1)} mm, ${h.size}`;

export const INSET_DEFAULT = 4;
export const INSET_MIN = 2;
export const INSET_MAX = 20;

/** The distance from the edge as typed, or why it cannot be used. */
export function insetOf(text: string): { inset: number } | { error: string } {
  const n = Number(text.trim().replace(",", "."));
  if (!text.trim() || !isFinite(n) || n < INSET_MIN || n > INSET_MAX) {
    return { error: `The distance from the edge must be ${INSET_MIN} to ${INSET_MAX} mm.` };
  }
  return { inset: n };
}

/** What the panel says when the server placed nothing. */
export function refusalText(why: string): string {
  const s = why.trim().replace(/\.$/, "");
  return `Not placed: ${s}. The board is unchanged.`;
}

export interface HolesHost {
  /** Places the four holes; resolves to the reason when nothing was placed. */
  place(size: string, inset: number): Promise<string | null>;
  /** Starts the hole tool: one hole of `size`, placed where the user clicks. */
  placeOne(size: string): void;
}

export class HolesPopover {
  private size = "M3";
  private inset = String(INSET_DEFAULT);
  private busy = false;

  constructor(private el: HTMLElement, private host: HolesHost) {
    el.classList.add("holes");
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-label", "Mounting holes");
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-close]")) this.close();
      else if (t.closest("[data-place-one]")) this.placeOne();
      else if (t.closest("[data-place]")) void this.place();
    });
    el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      else if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT") void this.place();
      e.stopPropagation();
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  open(): void {
    const options = HOLE_SIZES.map((h) =>
      `<option value="${h.size}"${h.size === this.size ? " selected" : ""}>${holeLabel(h)}</option>`).join("");
    this.el.innerHTML = `<div class="ho-head"><b>Mounting holes</b><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="ho-fields">
        <label>Diameter<select data-opt="size" class="mono">${options}</select></label>
        <label>From the edge<span class="ho-mm"><input data-opt="inset" inputmode="decimal" class="mono" value="${esc(this.inset)}" spellcheck="false" aria-label="Distance from the edge in mm"><i>mm</i></span></label>
      </div>
      <div class="ho-out" role="alert" hidden></div>
      <div class="ho-foot"><span class="sub">4 corners, one undo step</span><span class="spacer"></span><button class="btn" data-place-one title="Place one hole where you click (Esc leaves)">Place one</button><button class="btn primary" data-place>Place</button></div>`;
    this.el.hidden = false;
    (this.el.querySelector("[data-place]") as HTMLElement).focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private out(text: string): void {
    const el = this.el.querySelector(".ho-out") as HTMLElement;
    el.textContent = text;
    el.hidden = !text;
  }

  /** Remembers the diameter, hides the panel and hands the size to the hole tool. */
  placeOne(): void {
    if (!this.isOpen) return;
    this.size = (this.el.querySelector("[data-opt=size]") as HTMLSelectElement).value;
    this.close();
    this.host.placeOne(this.size);
  }

  async place(): Promise<void> {
    if (this.busy || !this.isOpen) return;
    this.size = (this.el.querySelector("[data-opt=size]") as HTMLSelectElement).value;
    this.inset = (this.el.querySelector("[data-opt=inset]") as HTMLInputElement).value;
    const made = insetOf(this.inset);
    if ("error" in made) return this.out(made.error);
    const btn = this.el.querySelector("[data-place]") as HTMLButtonElement;
    this.busy = btn.disabled = true;
    try {
      const why = await this.host.place(this.size, made.inset);
      if (why) this.out(refusalText(why));
      else this.close();
    } finally {
      this.busy = btn.disabled = false;
    }
  }
}
