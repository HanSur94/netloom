// Schematic / board render export (PDF / SVG) from the command menu. Same shape as
// the 3D tracker: one job at a time, polled until done or failed. A finished job
// downloads by itself; a running one shows a hint, a failed one a red log line.

import type { DxfOptions, RenderFormat, RenderJob } from "../api/types";

export interface RenderExportDeps {
  start(file: string, format: RenderFormat, dxf?: DxfOptions): Promise<RenderJob>;
  status(id: string): Promise<RenderJob>;
  download(url: string, filename: string): void;
  log(text: string, bad?: boolean): void;
  /** The running indicator (status bar); "" clears it. */
  hint(text: string): void;
  wait(ms: number): Promise<void>;
}

const POLL_MS = 700;

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

export function renderLabel(file: string, format: RenderFormat): string {
  return `Export ${file.endsWith(".kicad_sch") ? "schematic" : "board"} as ${format.toUpperCase()}`;
}

export class RenderExportTracker {
  private running = false;

  constructor(private deps: RenderExportDeps) {}

  /** One export at a time: a second start while one runs is ignored. */
  get busy(): boolean {
    return this.running;
  }

  async start(file: string, format: RenderFormat, dxf?: DxfOptions): Promise<void> {
    if (this.running) return;
    this.running = true;
    const label = renderLabel(file, format);
    try {
      this.deps.hint(`${label}: running`);
      let job = await this.deps.start(file, format, dxf);
      while (job.state === "running") {
        this.deps.hint(`${label}: ${job.phase}, ${job.elapsed_s.toFixed(0)} s`);
        await this.deps.wait(POLL_MS);
        job = await this.deps.status(job.id);
      }
      if (job.state === "failed") throw new Error(job.message || "export failed");
      this.deps.download(job.download ?? "", job.filename ?? "");
    } catch (err) {
      this.deps.log(`${label} failed: ${errText(err)}`, true);
    } finally {
      this.running = false;
      this.deps.hint("");
    }
  }
}
