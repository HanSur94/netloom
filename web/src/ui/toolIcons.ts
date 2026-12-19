// Toolbar icons. The buttons keep their text (as the accessible name) and
// their title tooltip with the shortcut; the icon replaces the visible label
// so a tool row fits beside the docked panels without wrapping.

const PATHS: Record<string, string> = {
  // tools
  "tool:select": "M5 3l14 8-6 2-2 6z",
  "tool:wire": "M4 18h6V6h10",
  "tool:label": "M4 8h11l5 4-5 4H4z",
  "tool:parts": "M7 7h10v10H7zM12 10v4M10 12h4M4 10h3M4 14h3M17 10h3M17 14h3",
  "tool:global": "M3 8h13l4 4-4 4H3l3-4z",
  "tool:hier": "M9 7h11v10H9l-5-5z",
  "tool:no-connect": "M6 6l12 12M18 6L6 18",
  "tool:text": "M5 6h14M12 6v13",
  "tool:bus": "M4 14h16M8 14l3-6M14 14l3-6",
  "tool:bus_entry": "M6 18L18 6M4 18h4",
  "tool:route": "M4 19l6-6h5l5-6",
  "tool:via": "M12 5a7 7 0 1 0 0 14a7 7 0 0 0 0-14zM12 10a2 2 0 1 0 0 4a2 2 0 0 0 0-4z",
  "tool:measure": "M4 16L16 4l4 4L8 20zM8 12l2 2M11 9l2 2M14 6l2 2",
  "tool:probe": "M4 20l5-5M9 15l-1-4 8-8 4 4-8 8z",
  // board shapes
  "shape:line": "M5 19L19 5",
  "shape:rect": "M5 6h14v12H5z",
  "shape:circle": "M12 5a7 7 0 1 0 0 14a7 7 0 0 0 0-14z",
  "shape:arc": "M5 19a14 14 0 0 1 14-14",
  "shape:poly": "M5 9l7-5 7 5-3 10H8z",
  "shape:text": "M5 6h14M12 6v13",
  "shape:zone": "M4 5h16v14H4zM4 11l6-6M4 17L16 5M10 19L20 9M16 19l4-4",
  "shape:keepout": "M12 4a8 8 0 1 0 0 16a8 8 0 0 0 0-16zM6.5 6.5l11 11",
  // actions
  "act:undo": "M9 6L4 11l5 5M4 11h10a5 5 0 0 1 0 10h-3",
  "act:redo": "M15 6l5 5-5 5M20 11H10a5 5 0 0 0 0 10h3",
  "act:image": "M4 6h16v12H4zM4 15l5-5 4 4 3-3 4 4",
};

// Worded commands that carry an icon in front of their label (the label stays visible).
const LEAD: Record<string, string> = {
  annotate: "M5 9h14M5 15h14M10 4L8 20M16 4l-2 16",
  review: "M9 4h6v3H9zM9 5.5H6V20h12V5.5h-3M9 13.5l2 2 4-4",
  "update-pcb": "M20 11a8 8 0 0 0-14.9-3M4 5v3h3M4 13a8 8 0 0 0 14.9 3M20 19v-3h-3",
  "return-path": "M4 7h11a4.5 4.5 0 0 1 0 9H8M11 13l-3 3 3 3",
  erc: "M7 5l12 7-12 7z",
  drc: "M7 5l12 7-12 7z",
};

const NAMES: Record<string, string> = { "act:undo": "Undo", "act:redo": "Redo" };

function icon(d: string): SVGSVGElement {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ico");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

export function iconKey(b: HTMLElement): string | null {
  const d = b.dataset;
  const key = d.tool ? `tool:${d.tool}` : d.shape ? `shape:${d.shape}` : d.act ? `act:${d.act}` : "";
  return key in PATHS ? key : null;
}

/** Give every known tool button its icon (idempotent). The simulation
 * header keeps worded tools; only its undo / redo glyphs become icons.
 * A few worded commands of the editor toolbars get an icon before their label. */
export function decorateToolbars(root: ParentNode): void {
  root.querySelectorAll<HTMLButtonElement>(".toolbar button, .sim-head button[data-act]").forEach((b) => {
    const lead = LEAD[b.dataset.act || ""];
    if (lead && !b.classList.contains("lead") && b.closest(".toolbar")) {
      b.prepend(icon(lead));
      b.classList.add("lead");
      return;
    }
    const key = iconKey(b);
    if (!key || b.classList.contains("ic")) return;
    const name = NAMES[key] || (b.textContent || "").trim();
    const label = document.createElement("span");
    label.className = "tb-label";
    label.textContent = name;
    b.replaceChildren(icon(PATHS[key]), label);
    b.classList.add("ic");
    if (!b.title) b.title = name;
  });
}

const FAMILY_PATHS: Record<string, string> = {
  run: "M7 5l12 7-12 7z",
  pcb: "M4 6h16v12H4zM8 10h3v4H8zM14 9l3 3-3 3",
  sim: "M3 12h4l3-7 4 14 3-7h4",
  parts: "M7 7h10v10H7zM4 10h3M4 14h3M17 10h3M17 14h3",
  files: "M6 3h8l4 4v14H6zM14 3v4h4",
  netlist: "M5 6h4v4H5zM15 14h4v4h-4zM9 8h4a2 2 0 0 1 2 2v4",
  read: "M4 5h7a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4zM20 5h-7",
  check: "M5 12l4 4 10-10",
  generic: "M4 12h4M16 12h4M8 8h8v8H8z",
};

/** Line icon of an agent tool family; unknown families get the generic one. */
export function toolIconSvg(family: string): string {
  const d = FAMILY_PATHS[family] ?? FAMILY_PATHS.generic;
  return `<svg class="ico ch-tool-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"></path></svg>`;
}

const TOOL_PREFIXES =new Set(["run", "pcb", "sim", "parts", "files", "netlist"]);

/** Icon family of an agent tool: its prefix (run., pcb., …) or the bare names
 * read / check; anything else is "generic". */
export function toolFamily(name: string): string {
  const dot = name.indexOf(".");
  if (dot > 0) return TOOL_PREFIXES.has(name.slice(0, dot)) ? name.slice(0, dot) : "generic";
  return name === "read" || name === "check" ? name : "generic";
}
