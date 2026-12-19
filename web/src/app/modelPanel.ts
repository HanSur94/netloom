// 3D model alignment: offset, rotation and scale of a footprint's 3D model,
// previewed live on the exported board and saved into the footprint.
// Auto-align sets the model's bottom on the board and centres it on the pads.

import type { Footprint, PcbDocument } from "../api/types";
import { autoAlign, boardPointsToFootprint, modelBoxToFootprint, modelCorrection } from "../board3d/modelTransform";
import type { Box3, Mat4, ModelTransform, Placement, Vec3 } from "../board3d/modelTransform";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const placementOf = (fp: Footprint, thickness: number): Placement => ({ x: fp.at[0], y: fp.at[1], rotation: fp.rot, side: fp.side, thickness });

export const savedTransform = (fp: Footprint): ModelTransform => ({
  offset: [...(fp.model?.offset ?? [0, 0, 0])] as Vec3,
  rotate: [...(fp.model?.rotate ?? [0, 0, 0])] as Vec3,
  scale: [...(fp.model?.scale ?? [1, 1, 1])] as Vec3,
});

/** Footprints that have a 3D model, by reference. */
export function modelParts(doc: PcbDocument): Footprint[] {
  return doc.footprints.filter((f) => f.model && f.ref).sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true }));
}

const r4 = (v: number): number => Math.round(v * 1e4) / 1e4;

/** The transform that auto-align proposes for a part whose exported box is `box` (export metres). */
export function alignedTransform(fp: Footprint, thickness: number, box: Box3): ModelTransform {
  const p = placementOf(fp, thickness);
  const t = autoAlign(modelBoxToFootprint(p, box), savedTransform(fp), boardPointsToFootprint(p, fp.pads.map((q) => [q.at[0], q.at[1]])));
  return { offset: t.offset.map(r4) as Vec3, rotate: t.rotate, scale: t.scale };
}

/** Number fields -> transform, or the problem as a sentence. */
export function readTransform(values: Record<string, string>): ModelTransform | string {
  const out: ModelTransform = { offset: [0, 0, 0], rotate: [0, 0, 0], scale: [1, 1, 1] };
  for (const group of ["offset", "rotate", "scale"] as const)
    for (let i = 0; i < 3; i++) {
      const raw = (values[`${group}${i}`] ?? "").trim().replace(",", ".");
      const v = Number(raw);
      if (raw === "" || !isFinite(v)) return `${group} ${"xyz"[i]} is not a number`;
      if (group === "scale" && v === 0) return "scale must not be 0";
      out[group][i] = v;
    }
  return out;
}

export const sameTransform = (a: ModelTransform, b: ModelTransform): boolean =>
  (["offset", "rotate", "scale"] as const).every((g) => a[g].every((v, i) => Math.abs(v - b[g][i]) < 1e-9));

export interface ModelPanelHost {
  doc(): PcbDocument | null;
  thickness(): number;
  /** World box (export metres) of the part as exported, or null when the export has no body for it. */
  partBox(ref: string): Box3 | null;
  /** Show the part moved by a correction matrix; null puts it back. */
  preview(ref: string, m: Mat4 | null): void;
  save(fp: Footprint, t: ModelTransform): Promise<boolean>;
  toast(text: string, bad?: boolean): void;
}

export class ModelPanel {
  private ref = "";

  constructor(private el: HTMLElement, private host: ModelPanelHost) {
    el.addEventListener("click", (e) => {
      const act = (e.target as HTMLElement).closest<HTMLElement>("[data-m3]")?.dataset.m3;
      if (act === "close") this.close();
      else if (act === "align") this.align();
      else if (act === "reset") this.fill(this.part() ? savedTransform(this.part()!) : null, true);
      else if (act === "save") void this.save();
    });
    el.addEventListener("input", (e) => {
      if ((e.target as HTMLElement).matches("input")) this.live();
    });
    el.addEventListener("change", (e) => {
      const t = e.target as HTMLSelectElement;
      if (t.name === "ref") this.pick(t.value);
    });
    el.addEventListener("keydown", (e) => e.stopPropagation()); // T / B / F are view keys outside
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  toggle(ref = ""): void {
    if (this.isOpen && !ref) this.close();
    else this.open(ref);
  }

  open(ref = ""): void {
    this.el.hidden = false;
    const parts = this.host.doc() ? modelParts(this.host.doc()!) : [];
    this.ref = parts.some((f) => f.ref === ref) ? ref : parts.some((f) => f.ref === this.ref) ? this.ref : parts[0]?.ref ?? "";
    this.render();
  }

  close(): void {
    if (this.ref) this.host.preview(this.ref, null);
    this.el.hidden = true;
  }

  /** The board was exported again: saved values are the new baseline. */
  refresh(): void {
    if (this.isOpen) this.open(this.ref);
  }

  private part(): Footprint | undefined {
    return this.host.doc()?.footprints.find((f) => f.ref === this.ref && f.model);
  }

  private pick(ref: string): void {
    if (this.ref) this.host.preview(this.ref, null);
    this.ref = ref;
    this.render();
  }

  private render(): void {
    const doc = this.host.doc();
    const parts = doc ? modelParts(doc) : [];
    const fp = this.part();
    const head = `<div class="tp-head"><b>3D model</b><button class="close" data-m3="close" title="Close" aria-label="Close">×</button></div>`;
    if (!fp) {
      this.el.innerHTML = `${head}<p class="sub m3-pad">No footprint on this board has a 3D model.</p>`;
      return;
    }
    const t = savedTransform(fp);
    const row = (label: string, group: "offset" | "rotate" | "scale", unit: string, step: string) =>
      `<div class="m3-row"><span>${label} <span class="sub">${unit}</span></span>${[0, 1, 2].map((i) => `<label><span class="sub">${"XYZ"[i]}</span><input class="mono" name="${group}${i}" inputmode="decimal" step="${step}" value="${t[group][i]}" aria-label="${label} ${"XYZ"[i]}"></label>`).join("")}</div>`;
    this.el.innerHTML = `${head}
      <div class="m3-pad">
        <label class="m3-pick"><span>Part</span><select name="ref">${parts.map((f) => `<option value="${esc(f.ref)}"${f.ref === fp.ref ? " selected" : ""}>${esc(f.ref)}, ${esc(f.value)}</option>`).join("")}</select></label>
        <p class="sub mono m3-path" title="${esc(fp.model!.path)}">${esc(fp.model!.path.split("/").pop())}</p>
        ${row("Offset", "offset", "mm", "0.1")}${row("Rotation", "rotate", "°", "90")}${row("Scale", "scale", "×", "0.1")}
        <p class="sub" data-m3-note>${this.host.partBox(fp.ref) ? "Changes show at once on the board; Save writes them into the footprint." : "The export has no body for this part, so there is no live preview; Save still writes the values."}</p>
      </div>
      <div class="tp-foot"><button class="btn small" data-m3="align" title="Put the model's bottom on the board and centre it on the pads">Auto-align</button><button class="btn small" data-m3="reset">Reset</button><span class="spacer"></span><button class="btn primary" data-m3="save" disabled>Save</button></div>`;
  }

  private values(): ModelTransform | string {
    const v: Record<string, string> = {};
    this.el.querySelectorAll<HTMLInputElement>("input").forEach((i) => (v[i.name] = i.value));
    return readTransform(v);
  }

  private note(text: string, bad = false): void {
    const el = this.el.querySelector("[data-m3-note]") as HTMLElement | null;
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("bad", bad);
  }

  private fill(t: ModelTransform | null, live: boolean): void {
    if (!t) return;
    for (const g of ["offset", "rotate", "scale"] as const)
      t[g].forEach((v, i) => {
        const inp = this.el.querySelector(`input[name=${g}${i}]`) as HTMLInputElement | null;
        if (inp) inp.value = String(v);
      });
    if (live) this.live();
  }

  /** Show what the fields say on the exported board. */
  private live(): void {
    const fp = this.part();
    if (!fp) return;
    const t = this.values();
    const save = this.el.querySelector("[data-m3=save]") as HTMLButtonElement;
    if (typeof t === "string") {
      this.note(t, true);
      save.disabled = true;
      return;
    }
    const from = savedTransform(fp);
    const changed = !sameTransform(from, t);
    save.disabled = !changed;
    this.note(changed ? "Preview: not saved yet." : "Matches the saved values.");
    this.host.preview(fp.ref, changed ? modelCorrection(placementOf(fp, this.host.thickness()), from, t) : null);
  }

  private align(): void {
    const fp = this.part();
    if (!fp) return;
    const box = this.host.partBox(fp.ref);
    if (!box) return this.note("Auto-align needs the part's body in the export; this part has none.", true);
    this.fill(alignedTransform(fp, this.host.thickness(), box), true);
  }

  private async save(): Promise<void> {
    const fp = this.part();
    const t = this.values();
    if (!fp || typeof t === "string") return;
    const btn = this.el.querySelector("[data-m3=save]") as HTMLButtonElement;
    btn.disabled = true;
    if (await this.host.save(fp, t)) this.note("Saved. The board is exported again…");
    else btn.disabled = false;
  }
}
