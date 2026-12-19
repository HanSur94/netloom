// Schematic review: findings per part beside the ERC results. The review
// itself changes nothing; each finding can be fixed by the agent, discussed in
// a new thread or dismissed (stored in the project, restorable).

import { datasheetFileUrl, schReview, schReviewDismiss } from "../api/client";
import type { ReviewFinding, ReviewResult } from "../api/types";
import { announce } from "./bottomPanel";
import { datasheetRef } from "./datasheet";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const natural = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

/** Findings grouped per ref, groups in natural order (R2 before R10). */
export function groupFindings(findings: ReviewFinding[]): [string, ReviewFinding[]][] {
  const groups = new Map<string, ReviewFinding[]>();
  for (const f of findings) groups.set(f.ref, [...(groups.get(f.ref) || []), f]);
  return [...groups.entries()].sort((a, b) => natural.compare(a[0], b[0]));
}

/** The datasheet state of a finding; the cited page is a link into the viewer (same markup as the chat's datasheet links). */
function datasheetNote(f: ReviewFinding): string {
  if (!f.datasheet_checked) return "datasheet not checked";
  const page = f.page;
  if (!f.datasheet || typeof page !== "number" || !Number.isInteger(page) || page < 1) return "checked against the datasheet";
  return `<a class="link ds-link" href="${esc(datasheetFileUrl(f.datasheet))}#page=${page}" data-datasheet="${esc(f.datasheet)}" data-page="${page}" data-ref="${esc(datasheetRef(f.datasheet, page))}" title="Open the datasheet of ${esc(f.datasheet)} at page ${page}">checked against the datasheet, page ${page}</a>`;
}

function findingRow(f: ReviewFinding): string {
  const actions = f.dismissed
    ? `<button class="btn sm" data-review="restore" data-id="${esc(f.id)}">Restore</button>`
    : `<button class="btn sm primary" data-review="fix" data-id="${esc(f.id)}" title="Send this fix to the in-app agent">Fix</button>
       <button class="btn sm" data-review="discuss" data-id="${esc(f.id)}" title="Talk about it in a new thread">Discuss</button>
       <button class="btn sm" data-review="dismiss" data-id="${esc(f.id)}" title="Hide this finding from now on">Dismiss</button>`;
  return `<div class="ck-row rv-row ${esc(f.severity)}${f.dismissed ? " gone" : ""}" data-id="${esc(f.id)}"><span class="sev">${esc(f.severity)}</span>
    <div><div>${esc(f.text)}</div>
      <div class="sub">${f.source === "llm" ? "AI review" : "rule check"}, ${datasheetNote(f)}</div>
      <div class="rv-actions">${actions}</div></div></div>`;
}

/** The panel body for one review result. */
export function reviewHtml(res: ReviewResult, showDismissed = false): string {
  const open = res.findings.filter((f) => !f.dismissed);
  const gone = res.findings.filter((f) => f.dismissed);
  const errors = open.filter((f) => f.severity === "error").length;
  const groups = groupFindings(showDismissed ? res.findings : open)
    .map(([ref, list]) => `<div class="rv-group"><div class="rv-ref mono">${esc(ref)}</div>${list.map(findingRow).join("")}</div>`)
    .join("");
  const failed = res.errors.length
    ? `<div class="rv-errors"><b>AI review did not finish</b>${res.errors.map((e) => `<div class="sub">${e.ref ? `${esc(e.ref)}: ` : ""}${esc(e.reason)}</div>`).join("")}</div>`
    : "";
  const note = res.llm === "skipped" ? '<div class="sub">Rule checks only: the AI review needs a model key in ⚙ Settings.</div>' : "";
  const hidden = gone.length
    ? `<div class="sub rv-hidden">${gone.length} dismissed, <button type="button" class="link" data-review="toggle">${showDismissed ? "hide" : "show"}</button></div>`
    : "";
  return `<div class="ck-head ${errors ? "bad" : "ok"}"><b>Review</b> ${open.length} finding${open.length === 1 ? "" : "s"}, ${esc(res.file)}
      <button class="btn sm ck-clear" data-review="close" type="button" title="Remove this review">Clear</button></div>
    ${note}${failed}${groups || '<div class="sub">clean — no findings</div>'}${hidden}`;
}

export interface ReviewHost {
  file(): string;
  /** Select / focus the parts of a finding in the schematic. */
  focus(f: ReviewFinding): void;
  /** Send text to the in-app agent (false: no agent available). */
  ask(text: string, opts?: { newThread?: boolean }): boolean;
  toast(text: string, bad?: boolean): void;
  /** Open the datasheet viewer of a part at a page. */
  datasheet(part: string, page: number): void;
}

export class ReviewPanel {
  private result: ReviewResult | null = null;
  private showDismissed = false;

  constructor(private el: HTMLElement, private host: ReviewHost) {
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const ds = t.closest<HTMLElement>("a.ds-link");
      if (ds) {
        e.preventDefault();
        return void this.host.datasheet(ds.dataset.datasheet!, Number(ds.dataset.page));
      }
      const act = t.closest<HTMLElement>("[data-review]");
      if (act) return void this.action(act.dataset.review!, act.dataset.id || "");
      const row = t.closest<HTMLElement>(".rv-row");
      const f = row && this.result?.findings.find((x) => x.id === row.dataset.id);
      if (f) this.host.focus(f);
    });
  }

  async run(): Promise<void> {
    this.el.hidden = false;
    this.el.innerHTML = '<div class="ck-head"><b>Review</b> checking the schematic part by part…</div>';
    announce(this.el, true);
    try {
      this.result = await schReview(this.host.file(), true);
      this.render();
    } catch (err) {
      this.el.innerHTML = `<div class="ck-head bad"><b>review failed</b><button class="btn sm ck-clear" data-review="close" type="button">Clear</button></div><div class="sub">${esc(err instanceof Error ? err.message : err)}</div>`;
    }
  }

  clear(): void {
    const was = !this.el.hidden;
    this.el.hidden = true;
    this.result = null;
    if (was) announce(this.el, false);
  }

  private render(): void {
    if (!this.result) return;
    this.el.innerHTML = reviewHtml(this.result, this.showDismissed);
    announce(this.el, false); // the counts changed; the panel stays as it is
  }

  private async action(act: string, id: string): Promise<void> {
    if (act === "close") return this.clear();
    if (act === "toggle") {
      this.showDismissed = !this.showDismissed;
      return this.render();
    }
    const f = this.result?.findings.find((x) => x.id === id);
    if (!f) return;
    if (act === "fix") {
      this.host.focus(f); // the finding's part travels as the selection
      this.host.ask(f.fix_prompt);
    } else if (act === "discuss") {
      this.host.ask(`Review finding on ${f.ref} (${f.severity}): ${f.text}\n\nLet's talk about it before changing anything.`, { newThread: true });
    } else if (act === "dismiss" || act === "restore") {
      f.dismissed = act === "dismiss"; // at once; the server stores it
      this.render();
      try {
        await schReviewDismiss({ ref: f.ref, severity: f.severity, text: f.text }, act === "restore");
      } catch (err) {
        f.dismissed = !f.dismissed;
        this.render();
        this.host.toast(`${act} failed: ${err instanceof Error ? err.message : err}`, true);
      }
    }
  }
}
