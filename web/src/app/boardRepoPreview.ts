// BoardRepo preview mode: the decisions of the "open a BoardRepo link" field and the
// preview banner, free of the DOM. A preview is a cached board that is the current
// project but may not be changed (the server refuses writes with 409 preview_readonly).
import { ApiError } from "../api/client";
import type { BoardRepoHit, BoardRepoPreviewOpened, BoardRepoShown, PreviewFields } from "../api/types";

export const WEB_OFF_TEXT = "Opening a BoardRepo board needs web access. Turn it on in Settings › Web access.";
export const IDLE_HINT = "Opens the board read-only. Clone it to edit.";
export const READONLY_TITLE = "Read-only preview: clone it to edit";
export const BANNER_NOTE = "Read-only. Nothing is saved until you clone it.";

const NOT_A_LINK = "That is not a BoardRepo link. Use owner/board, owner/board@v1 or a boardrepo.com address.";

/** One readable sentence for an error code of preview-open. The raw code is never shown. */
export function openErrorText(code: string | undefined, message: string | undefined, link: string): string {
  switch (code) {
    case "invalid_link":
    case "bad_url":
      return NOT_A_LINK;
    case "web_disabled":
      return WEB_OFF_TEXT;
    case "not_found":
      return `BoardRepo has no board ${boardOf(link)}. Check the owner and board name.`;
    case "network":
    case "timeout":
    case "unreachable":
    case "network_error":
      return "BoardRepo could not be reached. Check your connection and try again.";
    case "open_failed":
      return "The board was downloaded but could not be opened.";
    default:
      return message ? `The board could not be opened. ${message}` : "The board could not be opened.";
  }
}

/** "owner/board" of what the user typed ("boardrepo.com/o/b/v1", "o/b@v1", "https://boardrepo.com/o/b"). */
export function boardOf(link: string): string {
  const t = link.trim().replace(/^https?:\/\//i, "").replace(/^(www\.)?boardrepo\.com\//i, "").replace(/@.*$/, "");
  const parts = t.split("/").filter(Boolean);
  return parts.slice(0, 2).join("/") || t;
}

/** "v1" for "1" and for "v1". */
export const versionLabel = (v: string): string => (v ? (/^v/i.test(v) ? v : `v${v}`) : "");

/** "Preview of owner/board v1, CC BY-SA 4.0 by author"; licence and author are left out when missing. */
export function bannerText(p: Partial<BoardRepoShown>): string {
  const board = `${p.owner ?? ""}/${p.board ?? ""}`;
  const head = [`Preview of ${board}`, versionLabel(p.version ?? "")].filter(Boolean).join(" ");
  return `${head}${p.license ? `, ${p.license}` : ""}${p.author ? ` by ${p.author}` : ""}`;
}

/** The board a project response says is open as a preview, else null. */
export function previewOf(info: PreviewFields | null | undefined): BoardRepoShown | null {
  return info?.preview && info.boardrepo ? info.boardrepo : null;
}

export type SubmitResult =
  | { kind: "empty" }
  | { kind: "web_off"; text: string }
  | { kind: "opened"; shown: BoardRepoShown }
  | { kind: "error"; text: string };

/** What happens when the field is submitted. Nothing reaches the server for empty text or with web access off. */
export async function submitLink(
  raw: string,
  webEnabled: boolean,
  open: (link: string) => Promise<BoardRepoPreviewOpened>,
): Promise<SubmitResult> {
  const link = raw.trim();
  if (!link) return { kind: "empty" };
  if (!webEnabled) return { kind: "web_off", text: WEB_OFF_TEXT };
  try {
    const r = await open(link);
    return { kind: "opened", shown: { owner: r.owner, board: r.board, version: r.version, license: r.license, author: r.author } };
  } catch (err) {
    const e = err instanceof ApiError ? err : null;
    return { kind: "error", text: openErrorText(e?.code, e?.message, link) };
  }
}

/** Choosing a search hit opens exactly the link the server sent for it (markers and all untouched). */
export const chooseHit = (
  hit: Pick<BoardRepoHit, "link">,
  webEnabled: boolean,
  open: (link: string) => Promise<BoardRepoPreviewOpened>,
): Promise<SubmitResult> => submitLink(hit.link, webEnabled, open);

/** The editing controls of the schematic and PCB toolbars. Select, measure, probe, zoom and the views stay usable. */
export const EDIT_CONTROLS = [
  '[data-tool]:not([data-tool="select"]):not([data-tool="measure"]):not([data-tool="probe"])',
  "[data-shape]", "[data-draw]", "[data-power]",
  '[data-act="image"]', '[data-act="undo"]', '[data-act="redo"]', '[data-act="annotate"]', '[data-act="update-pcb"]',
].join(", ");

/** Dim (or restore) the editing controls of the schematic and PCB toolbars. */
export function setEditingDisabled(root: ParentNode, disabled: boolean): void {
  root.querySelectorAll<HTMLElement>(`[data-ws="sch"] .toolbar, [data-ws="pcb"] .toolbar`).forEach((bar) =>
    bar.querySelectorAll<HTMLElement>(EDIT_CONTROLS).forEach((el) => {
      el.classList.toggle("busy", disabled);
      if (disabled) {
        el.setAttribute("aria-disabled", "true");
        el.dataset.title0 ??= el.title;
        el.title = READONLY_TITLE;
        if (el instanceof HTMLSelectElement) el.disabled = true;
      } else {
        el.removeAttribute("aria-disabled");
        if (el.dataset.title0 !== undefined) el.title = el.dataset.title0;
        delete el.dataset.title0;
        if (el instanceof HTMLSelectElement) el.disabled = false;
      }
    }));
}

/** A click on a disabled editing control (also one made by a shortcut) does nothing. */
export const blocksClick = (target: EventTarget | null): boolean =>
  target instanceof Element && !!target.closest('.toolbar [aria-disabled="true"].busy');

