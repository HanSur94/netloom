// UI-free model of the Files tab: groups, visible rows and keyboard moves.
import type { FileNode } from "../api/types";

export type GroupId = "design" | "simulation" | "docs" | "outputs" | "libraries" | "backups";
export interface FileGroup { id: GroupId; label: string; count: number; files: FileNode[] }

const GROUPS: { id: GroupId; label: string }[] = [
  { id: "design", label: "Design" },
  { id: "simulation", label: "Simulation" },
  { id: "docs", label: "Docs" },
  { id: "outputs", label: "Outputs" },
  { id: "libraries", label: "Libraries" },
  { id: "backups", label: "Backups" },
];

const GROUP_OF_KIND: Record<string, GroupId> = {
  schematic: "design", board: "design", "kicad-project": "design",
  netlist: "simulation",
  fab: "outputs", "bom-csv": "outputs",
  "library-table": "libraries", "model-3d": "libraries",
  backup: "backups",
};

/** Group of a file kind; anything unlisted (pdf, image, diagram, other) is a doc. */
export const groupOfKind = (kind: string): GroupId => GROUP_OF_KIND[kind] ?? "docs";

const OUTPUT_FOLDERS = new Set(["renders", "fab", "reports", "output", "outputs"]);

/** Group of a file: render and fabrication folders are outputs whatever the kind
 *  (a PNG under renders/ is a render); backups stay backups; the rest goes by kind. */
export function groupOfFile(f: FileNode): GroupId {
  const g = groupOfKind(f.kind);
  if (g === "backups") return g;
  const top = f.path.split("/")[0];
  return f.path.includes("/") && OUTPUT_FOLDERS.has(top.toLowerCase()) ? "outputs" : g;
}

/** Every file of the tree sorted into the six groups (all always present). */
export function groupFiles(root: FileNode, showHidden: boolean): FileGroup[] {
  const groups: FileGroup[] = GROUPS.map((g) => ({ ...g, count: 0, files: [] }));
  const byId = new Map(groups.map((g) => [g.id, g]));
  const walk = (n: FileNode) => {
    for (const c of n.children ?? []) {
      if (c.hidden && !showHidden) continue;
      if (c.kind === "folder") walk(c);
      else byId.get(groupOfFile(c))!.files.push(c);
    }
  };
  walk(root);
  for (const g of groups) g.count = g.files.length;
  return groups;
}

export interface FileRow {
  path: string;
  name: string;
  depth: number;
  node: FileNode;
  isFolder: boolean;
  folded: boolean;
  /** Set on a 'more...' marker row: how many entries the server left out. */
  more?: number;
}
export interface RowOptions { showHidden: boolean; filter: string; folded: ReadonlySet<string> }

/** Flat list of the rows to draw: hidden entries dropped, filter applied
 *  (matches plus their parent folders), folded folders without descendants. */
export function visibleRows(root: FileNode, opts: RowOptions): FileRow[] {
  const needle = opts.filter.trim().toLowerCase();
  const matches = (n: FileNode) => n.name.toLowerCase().includes(needle) || n.path.toLowerCase().includes(needle);
  const keep = (n: FileNode): boolean =>
    !(n.hidden && !opts.showHidden) &&
    (!needle || matches(n) || (n.children ?? []).some(keep));
  const rows: FileRow[] = [];
  const walk = (n: FileNode, depth: number) => {
    for (const c of n.children ?? []) {
      if (!keep(c)) continue;
      const isFolder = c.kind === "folder";
      const folded = isFolder && opts.folded.has(c.path);
      rows.push({ path: c.path, name: c.name, depth, node: c, isFolder, folded });
      if (isFolder && !folded) walk(c, depth + 1);
    }
    if (n.omitted && n.omitted > 0 && !needle) {
      rows.push({ path: `${n.path ? n.path + "/" : ""}…more`, name: "more...", depth, node: n, isFolder: false, folded: false, more: n.omitted });
    }
  };
  walk(root, 0);
  return rows;
}

/** Path selected after Up/Down; marker rows are skipped, the ends stay put. */
export function moveSelection(rows: FileRow[], selected: string | null, key: string): string | null {
  const list = rows.filter((r) => r.more === undefined);
  if (!list.length || (key !== "ArrowUp" && key !== "ArrowDown")) return selected;
  const at = list.findIndex((r) => r.path === selected);
  if (at < 0) return list[key === "ArrowDown" ? 0 : list.length - 1].path;
  const next = Math.min(list.length - 1, Math.max(0, at + (key === "ArrowDown" ? 1 : -1)));
  return list[next].path;
}

export type ViewerKind = "editor" | "pdf" | "image" | "details";

/** Which view opens a file: its editor (schematic, board, simulation, diagram),
 *  the PDF viewer, the image viewer or the details panel. */
export function viewerFor(path: string): ViewerKind {
  if (/\.(kicad_sch|kicad_pcb|cir|sp|spice|net|mmd)$/i.test(path) || path.startsWith("sim/")) return "editor";
  if (/\.pdf$/i.test(path)) return "pdf";
  if (/\.(png|jpe?g|svg|webp)$/i.test(path)) return "image";
  return "details";
}

/** "1.4 MB" style size. */
export function humanSize(n: number): string {
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let v = n / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

export function findNode(n: FileNode, path: string): FileNode | null {
  if (n.path === path) return n;
  for (const c of n.children ?? []) {
    const hit = findNode(c, path);
    if (hit) return hit;
  }
  return null;
}

/** New folded set after Right (unfold) or Left (fold) on the selected folder. */
export function foldKey(selected: string | null, key: string, folded: ReadonlySet<string>, root: FileNode): Set<string> {
  const next = new Set(folded);
  if (selected === null || (key !== "ArrowRight" && key !== "ArrowLeft")) return next;
  const node = findNode(root, selected);
  if (!node || node.kind !== "folder") return next;
  if (key === "ArrowRight") next.delete(selected);
  else next.add(selected);
  return next;
}

/** Whether there is a board to fetch: an explicit file, or at least one board among the project files. */
export function hasBoard(file: string, boards: readonly unknown[]): boolean {
  return !!file || boards.length > 0;
}
