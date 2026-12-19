// A resolved symbol (document geometry, mm, Y down) as a standalone SVG for
// previews (parts drawer): body graphics, pins, pin names / numbers and the
// reference / value, in KiCad's light colours so it reads like eeschema.

import type { Pt, SymbolItem, TextPrim } from "../api/types";
import { arcCircle } from "../core/geom";

const C = { body: "#840000", fill: "#ffffc2", pin: "#840000", name: "#006464", num: "#a90000", field: "#006464" };
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const f = (n: number) => +n.toFixed(3);
const pts = (list: Pt[]) => list.map((p) => `${f(p[0])},${f(p[1])}`).join(" ");

function fill(kind: string): string {
  return kind === "outline" ? C.body : kind === "background" || kind === "color" ? C.fill : "none";
}

function text(t: { text: string; at: Pt; angle: number; size: number; jh: string; jv: string }, color: string): string {
  if (!t.text || t.text === "~") return "";
  const anchor = t.jh === "left" ? "start" : t.jh === "right" ? "end" : "middle";
  const base = t.jv === "top" ? "hanging" : t.jv === "bottom" ? "alphabetic" : "central";
  const rot = t.angle === 90 ? ` transform="rotate(-90 ${f(t.at[0])} ${f(t.at[1])})"` : "";
  return `<text x="${f(t.at[0])}" y="${f(t.at[1])}" font-size="${f(t.size * 1.25)}" fill="${color}" text-anchor="${anchor}" dominant-baseline="${base}"${rot}>${esc(t.text.replace(/[{}~]/g, ""))}</text>`;
}

export function symbolSvg(sym: SymbolItem, opts: { reference?: string; value?: string } = {}): string {
  const out: string[] = [];
  let [x0, y0, x1, y1] = sym.bbox;
  const grow = (p: Pt, pad = 0) => {
    x0 = Math.min(x0, p[0] - pad);
    y0 = Math.min(y0, p[1] - pad);
    x1 = Math.max(x1, p[0] + pad);
    y1 = Math.max(y1, p[1] + pad);
  };
  for (const g of sym.graphics) {
    if (g.t === "text") {
      out.push(text(g, C.body));
      continue;
    }
    const sw = f(Math.max(g.w, 0.254));
    const common = `stroke="${C.body}" stroke-width="${sw}" fill="${fill(g.fill)}" stroke-linejoin="round" stroke-linecap="round"`;
    if (g.t === "rect") {
      out.push(`<rect x="${f(Math.min(g.a[0], g.b[0]))}" y="${f(Math.min(g.a[1], g.b[1]))}" width="${f(Math.abs(g.b[0] - g.a[0]))}" height="${f(Math.abs(g.b[1] - g.a[1]))}" ${common}/>`);
    } else if (g.t === "poly") {
      out.push(`<polyline points="${pts(g.pts)}" ${common}/>`);
    } else if (g.t === "bezier" && g.pts.length === 4) {
      const [a, b, c, d] = g.pts;
      out.push(`<path d="M${f(a[0])} ${f(a[1])}C${f(b[0])} ${f(b[1])} ${f(c[0])} ${f(c[1])} ${f(d[0])} ${f(d[1])}" ${common}/>`);
    } else if (g.t === "circle") {
      out.push(`<circle cx="${f(g.c[0])}" cy="${f(g.c[1])}" r="${f(g.r)}" ${common}/>`);
    } else if (g.t === "arc") {
      const a = arcCircle(g.s, g.m, g.e);
      if (!a) {
        out.push(`<polyline points="${pts([g.s, g.e])}" ${common}/>`);
        continue;
      }
      // sample the arc (canvas semantics: ccw = decreasing angle on screen)
      const tau = Math.PI * 2;
      let span = a.ccw ? a.a0 - a.a1 : a.a1 - a.a0;
      span = ((span % tau) + tau) % tau;
      const n = Math.max(8, Math.ceil((span * 180) / Math.PI / 10));
      const list: Pt[] = [];
      for (let i = 0; i <= n; i++) {
        const t = a.a0 + (a.ccw ? -1 : 1) * (span * i) / n;
        list.push([a.c[0] + a.r * Math.cos(t), a.c[1] + a.r * Math.sin(t)]);
      }
      out.push(`<polyline points="${pts(list)}" ${common}/>`);
    }
  }
  for (const p of sym.pins) {
    if (p.hidden) continue;
    out.push(`<line x1="${f(p.at[0])}" y1="${f(p.at[1])}" x2="${f(p.end[0])}" y2="${f(p.end[1])}" stroke="${C.pin}" stroke-width="0.254"/>`);
    out.push(`<circle cx="${f(p.at[0])}" cy="${f(p.at[1])}" r="0.3" fill="none" stroke="${C.pin}" stroke-width="0.12"/>`);
    grow(p.at, 0.5);
  }
  for (const t of sym.pin_texts as TextPrim[]) out.push(text(t, t.role === "pin-number" ? C.num : C.name));
  const ref = sym.fields.find((x) => x.name === "Reference");
  const val = sym.fields.find((x) => x.name === "Value");
  for (const [fld, label] of [[ref, opts.reference], [val, opts.value]] as const) {
    if (!fld || fld.hidden) continue;
    out.push(text({ ...fld, text: label ?? fld.text }, C.field));
    grow(fld.at, fld.size * 3);
  }
  const pad = 2;
  const w = x1 - x0 + 2 * pad;
  const h = y1 - y0 + 2 * pad;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${f(x0 - pad)} ${f(y0 - pad)} ${f(w)} ${f(h)}" font-family="ui-monospace, Menlo, monospace">${out.join("")}</svg>`;
}
