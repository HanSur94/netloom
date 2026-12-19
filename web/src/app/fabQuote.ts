// "Send fab package to fab house quote": after an explicit confirmation the
// server reveals the fab ZIP in Finder and opens the quote page. Nothing is
// uploaded. Only the confirm button of the dialog below calls the send endpoint.
// With the fab choice OSH Park the dialog shows a price estimate instead, and its
// confirm button uploads the fab ZIP to OSH Park (and calls nothing else).

import { FabPackage, FabSendResult, FabUploadResult, OshparkEstimate, fabPackage, fabSendToOshpark, fabSendToQuote } from "../api/client";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type Availability = { ok: true; zip: string; name: string; url: string } | { ok: false; reason: string };

export const zipName = (path: string) => path.slice(path.lastIndexOf("/") + 1);

export function quoteAvailability(pkg: FabPackage | null): Availability {
  if (!pkg) return { ok: false, reason: "checking for the fab package…" };
  if (!pkg.zip) return { ok: false, reason: "generate the fab package first" };
  if (pkg.fab_choice === "oshpark") return { ok: true, zip: pkg.zip, name: zipName(pkg.zip), url: "" };   // no quote page needed
  if (!pkg.quote_url) return { ok: false, reason: "set the quote URL in Settings" };
  return { ok: true, zip: pkg.zip, name: zipName(pkg.zip), url: pkg.quote_url };
}

export interface FlowHost {
  board(): string;
  load(file: string): Promise<FabPackage>;
  send(file: string): Promise<FabSendResult>;
  upload(file: string): Promise<FabUploadResult>;
  toast(text: string, bad?: boolean): void;
}

export type Phase = "confirm" | "uploading" | "done" | "failed";

/** What the OSH Park dialog shows. */
export interface OshparkView {
  phase: Phase;
  name: string;
  estimate: OshparkEstimate | null;
  url: string;
  error: string;
}

/** The state machine behind the menu entry and the dialog (no DOM). */
export class FabQuoteFlow {
  private pkg: FabPackage | null = null;
  private busy = false;
  private phase: Phase = "confirm";
  private url = "";
  private error = "";
  pending = false;

  constructor(private host: FlowHost) {}

  get availability(): Availability {
    return quoteAvailability(this.pkg);
  }

  /** The fab choice is OSH Park: the dialog estimates and uploads instead of handing off. */
  get oshpark(): boolean {
    return this.pkg?.fab_choice === "oshpark";
  }

  view(): OshparkView {
    const a = this.availability;
    return { phase: this.phase, name: a.ok ? a.name : "", estimate: this.pkg?.oshpark ?? null, url: this.url, error: this.error };
  }

  async refresh(): Promise<void> {
    try {
      this.pkg = await this.host.load(this.host.board());
    } catch {
      this.pkg = null;
    }
  }

  /** Open the confirmation; null (and nothing opens) while unavailable. */
  ask(): Extract<Availability, { ok: true }> | null {
    const a = this.availability;
    if (!a.ok) return null;
    this.pending = true;
    this.phase = "confirm";
    this.url = this.error = "";
    return a;
  }

  /** False while an upload runs: that request cannot be called back, so the dialog stays. */
  cancel(): boolean {
    if (this.phase === "uploading" && this.busy) return false;
    this.pending = false;
    return true;
  }

  async confirm(): Promise<void> {
    if (this.oshpark) return this.upload();
    if (!this.pending || this.busy) return;
    this.busy = true;
    this.pending = false;
    try {
      const out = await this.host.send(this.host.board());
      this.host.toast(`fab package ${zipName(out.revealed)} revealed; quote page opened`);
    } catch (err) {
      this.host.toast(`fab hand-off: ${err instanceof Error ? err.message : err}`, true);
    } finally {
      this.busy = false;
    }
  }

  private async upload(): Promise<void> {
    if (!this.pending || this.busy || (this.phase !== "confirm" && this.phase !== "failed")) return;
    this.busy = true;
    this.phase = "uploading";
    this.error = "";
    try {
      this.url = (await this.host.upload(this.host.board())).url;
      this.phase = "done";
    } catch (err) {
      this.error = err instanceof Error ? err.message : String(err);
      this.phase = "failed";
    } finally {
      this.busy = false;
    }
  }
}

// ---- OSH Park dialog html ---------------------------------------------------- //

const icon = (paths: string, size = 14, cls = "") =>
  `<svg class="ico fq-ico${cls}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
const I_INFO = icon('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>');
const I_FILE = icon('<path d="M4 22V4a2 2 0 0 1 2-2h8l6 6v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><path d="M10 6h2M10 10h2M10 14h2"/>');
const I_SHIELD = icon('<path d="M20 13c0 5-3.5 7.5-7.7 9a1 1 0 0 1-.6 0C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.2-2.7a1.2 1.2 0 0 1 1.6 0C14.5 3.8 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>', 16);
const I_OK = icon('<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>', 16);
const I_BAD = icon('<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>', 16);
const I_EXT = icon('<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>');
const I_SPIN = icon('<path d="M21 12a9 9 0 1 1-6.2-8.6"/>', 14, " fq-spin");

const num = (n: number) => String(+n.toFixed(2));

function estimateHtml(e: OshparkEstimate | null): string {
  let rows = "";
  let price: string;
  if (!e || e.width_mm == null || e.height_mm == null || e.area_in2 == null) {
    // no outline: the server's reason is all there is to say
    price = `<p class="fq-nop">${I_INFO}<span>${esc(e?.reason || "No OSH Park estimate for this board")}</span></p>`;
  } else {
    const n = e.layers;
    rows = `<div class="fq-row"><span>Board</span><b>${num(e.width_mm)} × ${num(e.height_mm)} mm</b></div>
        <div class="fq-row"><span>Area</span><b>${num(e.area_in2)} in²</b></div>
        <div class="fq-row"><span>Copper</span><b>${n} layer${n === 1 ? "" : "s"}</b></div>`;
    if (e.price == null) {
      price = `<p class="fq-nop">${I_INFO}<span>No OSH Park price for ${n} layers</span></p>
        <p class="fq-cap">OSH Park publishes prices for 2- and 4-layer boards only.</p>`;
    } else {
      price = `<p class="fq-price"><b>$${e.price.toFixed(2)}</b><span>per ${e.per} boards</span></p>
        <p class="fq-cap">estimate from published prices ($${n === 2 ? 5 : 10} per in² per ${e.per} boards, ${n} layers)</p>`;
    }
  }
  return `<div class="fq-est"><h4>OSH Park estimate</h4>${rows}${price}</div>`;
}

/** The OSH Park dialog for each phase (same head and estimate box in all of them). */
export function oshparkDialogHtml(v: OshparkView): string {
  const busy = v.phase === "uploading";
  const dim = busy ? ' aria-disabled="true"' : "";
  let middle: string;
  let actions: string;
  if (v.phase === "done") {
    middle = `<div class="fq-res ok">${I_OK}<div><b>Uploaded ${esc(v.name)} to OSH Park</b><p class="mono">${esc(v.url)}</p></div></div>`;
    actions = `<a class="btn primary" data-open href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">Open on OSH Park ${I_EXT}</a>
          <button class="btn" data-close>Close</button>`;
  } else {
    middle = `<p>These design files will be sent to OSH Park:</p>
        <div class="fq-file">${I_FILE}<b class="mono" data-zip>${esc(v.name)}</b><span class="mono">→ oshpark.com/import.json</span></div>
        <p class="fq-drc">${I_SHIELD}<span>OSH Park's import returns no fab audit. Netloom's own DRC is the check: run it before you upload.</span></p>`;
    if (v.phase === "failed") {
      middle += `<div class="fq-res bad" role="alert">${I_BAD}<div><b>Upload failed. Nothing was opened.</b><p>${esc(v.error)}</p></div></div>`;
    }
    const label = busy ? `${I_SPIN} Uploading…` : v.phase === "failed" ? "Upload again" : "Upload to OSH Park";
    actions = `<button class="btn primary${busy ? " busy" : ""}" data-act="confirm"${dim}>${label}</button>
          <button class="btn${busy ? " busy" : ""}" data-close${dim}>${v.phase === "failed" ? "Close" : "Cancel"}</button>
          ${busy ? `<span class="fq-note" aria-live="polite">Sending to OSH Park, up to 60 s</span>` : ""}`;
  }
  return `<div class="dlg fabq osh" role="dialog" aria-modal="true" aria-label="Send fab package to OSH Park" tabindex="-1">
      <div class="dlg-head"><b>Send fab package to OSH Park</b><button class="x${busy ? " busy" : ""}" data-close title="Cancel (Esc)"${dim}>×</button></div>
      <div class="dlg-body">
        ${estimateHtml(v.estimate)}
        ${middle}
        <div class="actions">${actions}</div>
      </div></div>`;
}

export interface FabQuoteHost {
  board(): string;
  toast(text: string, bad?: boolean): void;
}

export class FabQuote {
  readonly flow: FabQuoteFlow;
  private el: HTMLElement;

  constructor(parent: HTMLElement, host: FabQuoteHost) {
    this.flow = new FabQuoteFlow({
      board: host.board,
      load: fabPackage,
      send: fabSendToQuote,
      upload: fabSendToOshpark,
      toast: host.toast,
    });
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "fab-quote";
    this.el.hidden = true;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.dataset.close !== undefined) this.cancel();
      else if (t.dataset.act === "confirm" || t.closest("[data-act=confirm]")) void this.confirm();
    });
    document.addEventListener("keydown", (e) => {
      if (this.el.hidden) return;
      if (e.key === "Escape") {
        e.stopPropagation();
        e.preventDefault();
        this.cancel();
      } else if (e.key === "Tab") {
        const btns = [...this.el.querySelectorAll<HTMLElement>("button, a[href]")];
        const last = btns[btns.length - 1];
        if (e.shiftKey && document.activeElement === btns[0]) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          btns[0].focus();
        }
      }
    }, true);
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /** The menu entry: label, and why it is disabled when it is. */
  entry(): { disabled: boolean; reason: string } {
    const a = this.flow.availability;
    return { disabled: !a.ok, reason: a.ok ? "" : a.reason };
  }

  refresh(): Promise<void> {
    return this.flow.refresh();
  }

  request(): void {
    const a = this.flow.ask();
    if (!a) return;
    if (this.flow.oshpark) {
      this.renderOshpark("[data-close].btn");
      this.el.hidden = false;
      this.el.querySelector<HTMLElement>("[data-close].btn")?.focus();
      return;
    }
    this.el.innerHTML = `<div class="dlg fabq" role="dialog" aria-modal="true" aria-label="Send fab package to fab house quote" tabindex="-1">
      <div class="dlg-head"><b>Send fab package to fab house quote</b><button class="x" data-close title="Cancel (Esc)">×</button></div>
      <div class="dlg-body">
        <p>The file <b data-zip>${esc(a.name)}</b> will be shown in Finder and this quote page will open in your browser:</p>
        <p class="mono" data-url>${esc(a.url)}</p>
        <p class="hint">Nothing is uploaded. Drag the file from Finder into the quote form yourself.</p>
        <div class="actions">
          <button class="btn primary" data-act="confirm">Show file and open quote page</button>
          <button class="btn" data-close>Cancel</button>
        </div>
      </div></div>`;
    this.el.hidden = false;
    this.el.querySelector<HTMLElement>("[data-close].btn")?.focus();
  }

  private renderOshpark(focus: string): void {
    this.el.innerHTML = oshparkDialogHtml(this.flow.view());
    this.el.querySelector<HTMLElement>(focus)?.focus();
  }

  private cancel(): void {
    if (!this.flow.cancel()) return;     // an upload is running: it cannot be called back
    this.el.hidden = true;
  }

  private async confirm(): Promise<void> {
    if (this.flow.oshpark) {
      if (this.flow.view().phase === "uploading") return;
      const run = this.flow.confirm();   // sets "uploading" before its first await
      this.renderOshpark("[data-act=confirm]");
      await run;
      this.renderOshpark(this.flow.view().phase === "done" ? "[data-open]" : "[data-close].btn");
      return;
    }
    this.el.hidden = true;               // closed before the request: never stuck open
    await this.flow.confirm();
  }
}
