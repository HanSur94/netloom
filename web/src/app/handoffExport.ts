// "Hand off to another EDA tool…" from the command menu: one ZIP with the KiCad
// project, fab data and netlists. Same shape as the render tracker: one job at a
// time, polled until it ends. A finished job downloads by itself; warnings go to
// the Log, a failure to a red toast.

import type { HandoffJob } from "../api/types";

export interface HandoffDeps {
  start(file: string): Promise<HandoffJob>;
  status(id: string): Promise<HandoffJob>;
  download(url: string, filename: string): void;
  /** A Log line only. */
  log(text: string, bad?: boolean): void;
  /** A toast (it goes into the Log as well). */
  toast(text: string, bad?: boolean): void;
  /** The running indicator (status bar); "" clears it. */
  hint(text: string): void;
  wait(ms: number): Promise<void>;
}

const POLL_MS = 700;
export const HANDOFF_LABEL = "Hand off to another EDA tool";

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

export class HandoffTracker {
  private running = false;

  constructor(private deps: HandoffDeps) {}

  /** One hand-off at a time: a second start while one runs is ignored. */
  get busy(): boolean {
    return this.running;
  }

  async start(file: string): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      this.deps.hint(`${HANDOFF_LABEL}: running`);
      let job = await this.deps.start(file);
      while (job.state === "running") {
        this.deps.hint(`${HANDOFF_LABEL}: ${job.phase}, ${job.elapsed_s.toFixed(0)} s`);
        await this.deps.wait(POLL_MS);
        job = await this.deps.status(job.id);
      }
      if (job.state === "failed") throw new Error(job.message || "export failed");
      const name = job.filename ?? "";
      this.deps.download(job.download ?? "", name);
      const warnings = job.warnings ?? [];
      for (const w of warnings) this.deps.log(`${HANDOFF_LABEL}: ${w}`, true);
      this.deps.toast(warnings.length
        ? `${name} saved with ${warnings.length} warning${warnings.length === 1 ? "" : "s"}: see Log and README.txt in the ZIP`
        : `${name} saved`);
    } catch (err) {
      this.deps.toast(`${HANDOFF_LABEL} failed: ${errText(err)}`, true);
    } finally {
      this.running = false;
      this.deps.hint("");
    }
  }
}
