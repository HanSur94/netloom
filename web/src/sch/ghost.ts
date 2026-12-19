// Place a library preview symbol (resolved at the origin, 0 deg) at a world
// position and quarter-turn rotation, for the placement ghost.

import type { Pt, SymbolItem } from "../api/types";

const ROT: Record<number, [number, number, number, number]> = {
  0: [1, 0, 0, 1],
  90: [0, 1, -1, 0],
  180: [-1, 0, 0, -1],
  270: [0, -1, 1, 0],
};

export function placeGhost(sym: SymbolItem, at: Pt, rot: number): SymbolItem {
  const [a, b, c, d] = ROT[((rot % 360) + 360) % 360] || ROT[0];
  const tp = (p: Pt): Pt => [at[0] + a * p[0] + b * p[1], at[1] + c * p[0] + d * p[1]];
  const turn = (angle: number) => (rot % 180 === 0 ? angle : angle === 90 ? 0 : 90);
  return {
    ...sym,
    at,
    graphics: sym.graphics.map((g) => {
      switch (g.t) {
        case "rect":
          return { ...g, a: tp(g.a), b: tp(g.b) };
        case "poly":
        case "bezier":
          return { ...g, pts: g.pts.map(tp) };
        case "circle":
          return { ...g, c: tp(g.c) };
        case "arc":
          return { ...g, s: tp(g.s), m: tp(g.m), e: tp(g.e) };
        case "text":
          return { ...g, at: tp(g.at), angle: turn(g.angle) };
      }
    }),
    pins: sym.pins.map((p) => ({ ...p, at: tp(p.at), end: tp(p.end) })),
    pin_texts: sym.pin_texts.map((t) => ({ ...t, at: tp(t.at), angle: turn(t.angle) })),
    fields: [],
  };
}
