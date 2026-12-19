// Where the in-app agent's pointer goes: turns an activity event's `place`
// plus a description of the UI into a pointer target. DOM-free, so the
// placement rules are unit-tested without a browser.

import type { AgentPlace } from "../api/client";

export type PaneState = "open" | "folded" | "closed";

/** What the resolver needs to know about the UI right now. */
export interface UiState {
  view: string;
  /** Open file per view. */
  files: Partial<Record<string, string>>;
  /** Docked panes by place name; a missing pane counts as closed. */
  panes: Partial<Record<string, PaneState>>;
  /** Dialogs by place name: true when open; a missing one counts as closed. */
  dialogs: Partial<Record<string, boolean>>;
}

/** What a click on the tag does. The shell performs it; the resolver never does. */
export type Nav =
  | { kind: "view"; view: string; file?: string; at?: [number, number]; ids?: string[] }
  | { kind: "pane"; pane: string };

export type PlaceTarget =
  | { kind: "canvas"; view: string; file?: string; at?: [number, number]; ids?: string[]; tag: string; nav: null }
  | { kind: "pane"; selector: string; tag: string; nav: null }
  | { kind: "control"; selector: string; tag: string; nav: Nav }
  | { kind: "keep"; tag: string };

const VIEW_LABEL: Record<string, string> = { sch: "Schematic", pcb: "PCB" };

/** A pane selector for the shown workspace: `{v}` stands for its id (ERC and DRC live per workspace). */
export const paneSel = (sel: string, view: string): string => sel.split("{v}").join(view);

/** Per pane or dialog: its element when open, the control that opens it, a name for the tag. */
export const PANES: Record<string, { el: string; opener: string; label: string }> = {
  checks: { el: "[data-ws={v}] aside.checks", opener: "[data-ws={v}] [data-act=erc], [data-ws={v}] [data-act=drc]", label: "Checks (ERC/DRC)" },
  parts: { el: "#parts", opener: "#parts-btn", label: "Parts" },
  chat: { el: "#chat", opener: "#chat-btn", label: "Agent chat" },
  datasheet: { el: "#datasheet", opener: "#parts-btn", label: "Datasheet" },
  bom: { el: "#bom", opener: "#menu-btn", label: "BOM" },
  fab: { el: "#fab", opener: "#menu-btn", label: "Fabrication export" },
  sim: { el: "#views [data-view=sim]", opener: "#views [data-view=sim]", label: "Simulation" },
  "board-setup": { el: "#board-setup", opener: "#views [data-view=pcb]", label: "Board setup" },
  comments: { el: "[data-ws=sch] aside.comments", opener: "[data-ws=sch] [data-act=comments]", label: "Comments" },
  library: { el: "#views [data-view=lib]", opener: "#views [data-view=lib]", label: "Library" },
};

const point = (v: unknown): [number, number] | undefined =>
  Array.isArray(v) && typeof v[0] === "number" && typeof v[1] === "number" ? [v[0], v[1]] : undefined;

/** Resolve an activity place: an exact canvas spot, a control that leads there, or keep. */
export function resolvePlace(place: AgentPlace | undefined | null, ui: UiState, fallbackTag = "working"): PlaceTarget {
  if (!place) return { kind: "keep", tag: fallbackTag };
  // the "what" is the activity label; the server's place.tag is only the kind of place
  const tag = fallbackTag !== "working" ? fallbackTag : place.tag || fallbackTag;
  if ("keep" in place) return { kind: "keep", tag };
  if ("pane" in place) {
    const spec = PANES[place.pane];
    if (!spec) return { kind: "keep", tag };
    const open = place.pane in ui.dialogs ? !!ui.dialogs[place.pane] : ui.panes[place.pane] === "open";
    if (open) return { kind: "pane", selector: paneSel(spec.el, ui.view), tag: `${tag}: ${spec.label}`, nav: null };
    return { kind: "control", selector: paneSel(spec.opener, ui.view), tag: `${tag}: ${spec.label}`, nav: { kind: "pane", pane: place.pane } };
  }
  if (!("view" in place)) return { kind: "keep", tag };
  const { view } = place;
  const at = point(place.at);
  const ids = place.ids?.length ? place.ids : undefined;
  const shown = ui.files[view];
  const file = place.file || shown;
  const selector = `#views [data-view=${view}]`;
  // the 3D view shows the board: a board spot is projected through its camera
  if (ui.view === "3d" && view === "pcb" && at) return { kind: "canvas", view: "3d", at, tag, nav: null };
  if (ui.view !== view) {
    const nav: Nav = { kind: "view", view, file, at, ids };
    return { kind: "control", selector, tag: `${tag}: ${VIEW_LABEL[view] || view}${file ? ` ${file}` : ""}`, nav };
  }
  if (place.file && place.file !== shown) {
    const nav: Nav = { kind: "view", view, file: place.file, at, ids };
    return { kind: "control", selector, tag: `${tag}: ${place.file}`, nav };
  }
  return { kind: "canvas", view, file, at, ids, tag, nav: null };
}
