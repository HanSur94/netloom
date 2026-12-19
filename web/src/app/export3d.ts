// 3D export (STEP / VRML): one tracker for both entry points (command menu and
// 3D toolbar). A job runs on the server; the tracker polls it until it is done
// or failed and the panel shows format, state, elapsed time and the download.

import type { ExportFormat, ExportJob } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface ExportDeps {
  start(file: string, format: ExportFormat): Promise<ExportJob>;
  status(id: string): Promise<ExportJob>;
  log(text: string, bad?: boolean): void;
  changed(): void;
  wait(ms: number): Promise<void>;
}

const POLL_MS = 700;

export class Export3DTracker {
  jobs: ExportJob[] = [];

  constructor(private deps: ExportDeps) {}

  /** One export at a time: a second start while one runs is ignored. */
  get busy(): boolean {
    return this.jobs.some((j) => j.state === "running");
  }

  async start(file: string, format: ExportFormat): Promise<void> {
    if (this.busy) return;
    let job: ExportJob;
    try {
      job = await this.deps.start(file, format);
    } catch (err) {
      job = { id: "", state: "failed", format, file, phase: "failed", elapsed_s: 0, message: errText(err) };
      this.jobs.push(job);
      return this.fail(job);
    }
    this.jobs.push(job);
    this.deps.changed();
    const at = this.jobs.length - 1;
    while (job.state === "running") {
      await this.deps.wait(POLL_MS);
      try {
        job = await this.deps.status(job.id);
      } catch (err) {
        job = { ...job, state: "failed", phase: "failed", message: errText(err) };
      }
      this.jobs[at] = job;
      this.deps.changed();
    }
    if (job.state === "failed") this.fail(job);
  }

  private fail(job: ExportJob): void {
    this.deps.log(`3D export (${job.format.toUpperCase()}) failed: ${job.message}`, true);
    this.deps.changed();
  }
}

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

export function renderJobs(jobs: ExportJob[]): string {
  return jobs
    .map((j) => {
      const head = `<b>${j.format.toUpperCase()}</b> <span class="sub">${esc(j.file)}</span>: <span class="state ${j.state}">${j.state}</span>`;
      if (j.state === "running") {
        return `<div class="job running">${head} <progress aria-label="export running"></progress> <span class="sub">${esc(j.phase)}, ${j.elapsed_s.toFixed(1)} s</span></div>`;
      }
      if (j.state === "done") {
        return `<div class="job done">${head}, <a class="link" data-download href="${esc(j.download)}" download="${esc(j.filename)}">${esc(j.filename)}</a></div>`;
      }
      return `<div class="job failed">${head}, ${esc(j.message)}</div>`;
    })
    .join("");
}
