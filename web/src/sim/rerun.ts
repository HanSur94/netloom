// Re-run: the analysis of the last run is remembered (memory only) so one key
// can repeat it with the settings it ran with, whatever the form says now.

/** Free in the SIM pane, the embedded schematic editor and the shell. */
export const RERUN_KEY = ".";

export interface LastRun {
  file: string;
  analysis: Record<string, unknown>;
}

/** The analysis to repeat for the open file, or null when there is none. */
export function rerunAnalysis(last: LastRun | null, file: string): Record<string, unknown> | null {
  return last && last.file === file ? last.analysis : null;
}

/** Plain-text hint for power nets whose voltage the backend could not read. */
export function unreadableHint(nets: readonly string[]): string {
  return nets.length
    ? `No supply added for ${nets.join(", ")}: the voltage cannot be read from the name. Add a source by hand.`
    : "";
}
