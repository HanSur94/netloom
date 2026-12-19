// A KiCad 5 project has a .sch the editor cannot open. The viewer shows the
// server's SVG of it, read-only, and lets the user convert it once in KiCad.

import type { ProjectFile } from "../api/types";

export type SchematicView = { mode: "edit" } | { mode: "legacy"; path: string };

/** Editable unless the project names a legacy schematic and has no .kicad_sch. */
export function schematicView(info: { files: readonly ProjectFile[]; legacy_schematic?: string | null }): SchematicView {
  if (info.legacy_schematic && !info.files.some((f) => f.path.endsWith(".kicad_sch"))) return { mode: "legacy", path: info.legacy_schematic };
  return { mode: "edit" };
}

export const legacyFileName = (path: string): string => path.split("/").pop() || path;

export const LEGACY_TOOL_TITLE = "Read-only: KiCad 5 schematic. Convert it in KiCad first";

const message = (err: unknown): string => (err instanceof Error ? err.message : String(err));

/** Ask the server to start KiCad on the file; the result is the toast to show. */
export async function convertInKiCad(path: string, open: (path: string) => Promise<unknown>): Promise<{ ok: boolean; text: string }> {
  try {
    await open(path);
    return { ok: true, text: `Opened ${legacyFileName(path)} in KiCad. Save it there, then reopen the project.` };
  } catch (err) {
    return { ok: false, text: message(err) };
  }
}

/** What the canvas area says when the SVG could not be drawn. */
export const previewFailure = (err: unknown): { title: string; text: string } => ({ title: "No preview of the schematic", text: message(err) });
