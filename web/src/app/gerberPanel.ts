// The "Gerber overlay" panel floating over the PCB canvas: one checkbox per
// layer of a fab job and a Hide button. It only calls back; the overlay itself
// lives in the PCB renderer.

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface GerberPanelHooks {
  toggle(index: number, visible: boolean): void;
  hide(): void;
}

const EYE_OFF =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.7 5.1A10.4 10.4 0 0 1 12 5c7 0 10 7 10 7a13.2 13.2 0 0 1-1.7 2.7"/><path d="M6.6 6.6A13.2 13.2 0 0 0 2 12s3 7 10 7a9.7 9.7 0 0 0 5.4-1.6"/><path d="m2 2 20 20"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';

/** Builds the panel for a job's layer names; the caller appends it to the canvas box. */
export function gerberPanel(jobId: string, names: string[], hooks: GerberPanelHooks): HTMLElement {
  const el = document.createElement("div");
  el.className = "gerber-panel";
  el.setAttribute("aria-label", "Gerber overlay");
  el.setAttribute("role", "group");
  const caption = `Fab job ${esc(jobId)} · ${names.length} ${names.length === 1 ? "layer" : "layers"}`;
  const body = names.length
    ? `<div class="gerber-list">${names
        .map((n, i) => `<label class="gerber-row"><input type="checkbox" data-layer="${i}" checked><span>${esc(n)}</span></label>`)
        .join("")}</div>`
    : '<div class="gerber-empty">No layers in this job. The fab job made no Gerber files to show.</div>';
  el.innerHTML = `<div class="gerber-head"><div><div class="gerber-title">Gerber overlay</div><div class="gerber-caption">${caption}</div></div>
    <button class="btn gerber-hide" data-hide type="button">${EYE_OFF}Hide</button></div>${body}`;
  // clicks and keys in the panel must not reach the editor
  for (const type of ["pointerdown", "pointerup", "mousedown", "mouseup", "click", "dblclick", "wheel", "keydown", "keyup", "contextmenu"]) {
    el.addEventListener(type, (e) => e.stopPropagation());
  }
  el.addEventListener("change", (e) => {
    const box = e.target as HTMLInputElement;
    if (box.dataset.layer === undefined) return;
    box.closest("label")?.classList.toggle("off", !box.checked);
    hooks.toggle(Number(box.dataset.layer), box.checked);
  });
  el.querySelector("[data-hide]")!.addEventListener("click", () => hooks.hide());
  return el;
}
