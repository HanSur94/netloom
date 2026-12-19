// Shared by the symbol and footprint editors: where a pointer is in the
// drawing's coordinates. The stage redraws its SVG on every edit, so the
// mapping is computed from the element's box and the drawing's view box.

import type { Pt } from "../api/types";

export type Box = [number, number, number, number];

/** Drawing coordinates of a client point for an SVG with preserveAspectRatio="xMidYMid meet". */
export function toDrawing(rect: { left: number; top: number; width: number; height: number }, box: Box, clientX: number, clientY: number): Pt {
  const vw = box[2] - box[0];
  const vh = box[3] - box[1];
  const scale = Math.min(rect.width / vw, rect.height / vh) || 1;
  const ox = rect.left + (rect.width - vw * scale) / 2;
  const oy = rect.top + (rect.height - vh * scale) / 2;
  return [box[0] + (clientX - ox) / scale, box[1] + (clientY - oy) / scale];
}

export const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const options = (list: string[], current: string, label: (v: string) => string = (v) => v) =>
  list.map((v) => `<option value="${esc(v)}"${v === current ? " selected" : ""}>${esc(label(v))}</option>`).join("");

/** Findings as a list; an empty list says so. */
export function findingsHtml(checks: { level: string; text: string }[], clean = "No findings."): string {
  if (!checks.length) return `<p class="lib-ok">${esc(clean)}</p>`;
  return `<ul class="lib-findings">${checks.map((c, i) => `<li class="${c.level === "error" ? "bad" : "warn"}" data-finding="${i}"><span>${c.level === "error" ? "Error" : "Warning"}</span>${esc(c.text)}</li>`).join("")}</ul>`;
}
