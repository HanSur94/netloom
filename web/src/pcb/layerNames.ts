// Friendly names, one-sentence explanations and panel groups for KiCad's PCB
// layers. The single source for the layer panel, the inspector and the
// active-layer marker.

export type LayerGroup = "Copper" | "Front side" | "Back side" | "Board" | "Notes and helpers";

export interface LayerInfo {
  name: string; // canonical KiCad name
  label: string;
  explanation: string;
  group: LayerGroup;
}

/** Pseudo-layer name used for the ratsnest (unrouted connections). */
export const RATSNEST_LAYER = "Ratsnest";

type Entry = [label: string, explanation: string];

const TABLE: Record<string, Entry> = {
  "F.Cu": ["Front copper", "The copper on the top of the board: pads, tracks and zones."],
  "B.Cu": ["Back copper", "The copper on the bottom of the board: pads, tracks and zones."],
  "F.SilkS": ["Front silkscreen", "Ink printed on top of the board, such as reference designators and outlines."],
  "B.SilkS": ["Back silkscreen", "Ink printed on the bottom of the board, such as reference designators and outlines."],
  "F.Mask": ["Front solder mask", "Openings in the top green coating where copper stays bare for soldering."],
  "B.Mask": ["Back solder mask", "Openings in the bottom green coating where copper stays bare for soldering."],
  "F.Paste": ["Front solder paste", "Where solder paste is applied on top for reflow soldering."],
  "B.Paste": ["Back solder paste", "Where solder paste is applied on the bottom for reflow soldering."],
  "F.Adhes": ["Front adhesive", "Glue dots that hold top-side parts in place during assembly."],
  "B.Adhes": ["Back adhesive", "Glue dots that hold bottom-side parts in place during assembly."],
  "F.CrtYd": ["Front courtyard", "The keep-out area around each top-side part that others must not enter."],
  "B.CrtYd": ["Back courtyard", "The keep-out area around each bottom-side part that others must not enter."],
  "F.Fab": ["Front assembly drawing", "Part outlines and notes for top-side assembly; not made into the board."],
  "B.Fab": ["Back assembly drawing", "Part outlines and notes for bottom-side assembly; not made into the board."],
  "Edge.Cuts": ["Board outline", "The shape the board is cut to."],
  "Margin": ["Edge margin", "A keep-out margin inside the board edge, for tracks and parts."],
  "Dwgs.User": ["Drawings", "Free-form drawings and dimensions that are not made into the board."],
  "Cmts.User": ["Comments", "Free-form notes for people reading the design; not made into the board."],
  "Eco1.User": ["Engineering notes 1", "A scratch layer for engineering change notes."],
  "Eco2.User": ["Engineering notes 2", "A second scratch layer for engineering change notes."],
  [RATSNEST_LAYER]: ["Unrouted connections", "Thin lines showing pads that still have to be connected by a track."],
};

const ALIASES: Record<string, string> = {
  "F.Silkscreen": "F.SilkS", "B.Silkscreen": "B.SilkS",
  "F.Courtyard": "F.CrtYd", "B.Courtyard": "B.CrtYd",
  "F.Fabrication": "F.Fab", "B.Fabrication": "B.Fab",
  "F.Adhesive": "F.Adhes", "B.Adhesive": "B.Adhes",
  "User.Drawings": "Dwgs.User", "User.Comments": "Cmts.User",
  "User.Eco1": "Eco1.User", "User.Eco2": "Eco2.User",
};

function groupOf(name: string): LayerGroup {
  if (name.endsWith(".Cu")) return "Copper";
  if (name === "Edge.Cuts" || name === "Margin") return "Board";
  if (name.startsWith("F.")) return "Front side";
  if (name.startsWith("B.")) return "Back side";
  return "Notes and helpers";
}

/** Friendly info for a KiCad layer name; unknown names keep their own name as label. */
export function layerInfo(kicadName: string): LayerInfo {
  const name = ALIASES[kicadName] ?? kicadName;
  const known = TABLE[name];
  if (known) return { name, label: known[0], explanation: known[1], group: groupOf(name) };
  const inner = /^In(\d+)\.Cu$/.exec(name);
  if (inner) {
    return {
      name, label: `Inner copper ${inner[1]}`, group: "Copper",
      explanation: `Copper layer ${inner[1]} inside the board, used for tracks and planes.`,
    };
  }
  return { name, label: name, explanation: "", group: groupOf(name) };
}
