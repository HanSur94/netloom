// KiCad simulation model fields (Sim.Device / Sim.Type / Sim.Params) as the
// inspector edits them: Sim.Params is "key=value key=\"quoted value\" ...".

export type SimParams = [string, string][];

export function parseParams(text: string): SimParams {
  const out: SimParams = [];
  const re = /([A-Za-z_][\w.]*)\s*=\s*("(?:[^"\\]|\\.)*"|\S+)/g;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    const v = m[2].startsWith('"') ? m[2].slice(1, -1).replace(/\\(.)/g, "$1") : m[2];
    out.push([m[1], v]);
  }
  return out;
}

export function formatParams(params: SimParams): string {
  return params
    .filter(([, v]) => v.trim() !== "")
    .map(([k, v]) => (/[\s"=]/.test(v) ? `${k}="${v.replace(/(["\\])/g, "\\$1")}"` : `${k}=${v}`))
    .join(" ");
}

/** Human labels for the parameters of KiCad's built-in source models. */
const LABELS: Record<string, Record<string, string>> = {
  SIN: { dc: "offset", ampl: "amplitude", f: "frequency", td: "delay", theta: "damping", phase: "phase °", ac: "AC mag" },
  PULSE: { y1: "initial", y2: "pulsed", td: "delay", tr: "rise", tf: "fall", tw: "width", per: "period", ac: "AC mag" },
  EXP: { y1: "initial", y2: "pulsed", td1: "rise delay", tau1: "rise τ", td2: "fall delay", tau2: "fall τ" },
  DC: { dc: "value", ac: "AC mag" },
  PWL: { pwl: "t v pairs" },
};

/** Parameters a source type should always offer, in display order. */
const DEFAULTS: Record<string, string[]> = {
  SIN: ["dc", "ampl", "f", "td", "phase", "ac"],
  PULSE: ["y1", "y2", "td", "tr", "tf", "tw", "per", "ac"],
  EXP: ["y1", "y2", "td1", "tau1", "td2", "tau2"],
  PWL: ["pwl"],
};

export function paramLabel(type: string, key: string): string {
  return LABELS[type.toUpperCase()]?.[key] || key;
}

/** Existing params plus the empty slots its type usually has. */
export function editableParams(type: string, params: SimParams): SimParams {
  const out: SimParams = [...params];
  for (const k of DEFAULTS[type.toUpperCase()] || []) if (!out.some(([p]) => p === k)) out.push([k, ""]);
  return out;
}

export interface SimFields {
  device: string; // V, I, D, NPN, SUBCKT, ... ("" = inferred from the reference)
  type: string;
  params: string;
  hasModel: boolean;
}

export function simFields(fields: { name: string; text: string }[]): SimFields {
  const get = (n: string) => fields.find((f) => f.name === n)?.text ?? "";
  const device = get("Sim.Device");
  return { device, type: get("Sim.Type"), params: get("Sim.Params"), hasModel: !!device || fields.some((f) => f.name === "Sim.Params") };
}

/** Is the value field the thing to edit (R/C/L/DC sources) rather than params? */
export function valueIsModel(ref: string, sim: SimFields): boolean {
  if (!sim.hasModel) return /^[RCL]\d/i.test(ref);
  return (sim.device === "V" || sim.device === "I") && (sim.type === "DC" || sim.type === "") && !sim.params;
}
