// The enclosure settings of an assembly: defaults and limits mirror scripts/netloom/assembly.py
// (ENCLOSURE_NUMBERS, ENCLOSURE_SCREWS); the pure helpers map fields <-> the `enclosure` object.
import type { AsmEnclosure, Assembly, EnclosureScrew } from "../api/types";

export type EnclosureNumberKey = Exclude<keyof AsmEnclosure, "screw">;
export type EnclosureKey = keyof AsmEnclosure;

export const ENCLOSURE_SCREWS: readonly EnclosureScrew[] = ["M2", "M2.5", "M3", "M4"];

export const ENCLOSURE_DEFAULTS: Readonly<AsmEnclosure> = {
  wall: 2, clearance: 1, floor: 2, lid: 2, standoff: 6, opening_margin: 1, connector_height: 5, screw: "M3",
};

/** [low, high] in mm, inclusive. */
export const ENCLOSURE_LIMITS: Readonly<Record<EnclosureNumberKey, readonly [number, number]>> = {
  wall: [0.5, 10], clearance: [0, 5], floor: [0.5, 10], lid: [0.5, 10],
  standoff: [3, 15], opening_margin: [0, 5], connector_height: [1, 50],
};

/** The field values of an assembly: the stored ones, the backend defaults for what is missing. */
export function enclosureFields(asm: Pick<Assembly, "enclosure">): AsmEnclosure {
  return { ...ENCLOSURE_DEFAULTS, ...(asm.enclosure ?? {}) };
}

export type EnclosureSet = { ok: true; assembly: Assembly } | { ok: false; error: string };

/** A new assembly with one enclosure value set; invalid input is reported, not stored. */
export function setEnclosureField<K extends EnclosureKey>(asm: Assembly, key: K, value: unknown): EnclosureSet {
  let v: number | EnclosureScrew;
  if (key === "screw") {
    if (typeof value !== "string" || !ENCLOSURE_SCREWS.includes(value as EnclosureScrew)) {
      return { ok: false, error: `screw must be one of ${ENCLOSURE_SCREWS.join(", ")}` };
    }
    v = value as EnclosureScrew;
  } else {
    const n = typeof value === "number" ? value : typeof value === "string" && value.trim() !== "" ? Number(value) : NaN;
    if (!Number.isFinite(n)) return { ok: false, error: `${key} must be a number` };
    const [lo, hi] = ENCLOSURE_LIMITS[key as EnclosureNumberKey];
    if (n < lo || n > hi) return { ok: false, error: `${key} must be between ${lo} and ${hi} mm` };
    v = n;
  }
  return { ok: true, assembly: { ...asm, enclosure: { ...enclosureFields(asm), [key]: v } } };
}
