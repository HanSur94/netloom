// The welcome's new-project card: pure state and decisions, no DOM. The prompt
// stays untouched in `prompt`; name, folder and the edited description go to the server with it
// (the description is context only: never the message text).
import type { ChatState, ProjectDraft, ProjectProposal } from "../api/types";

export const NAME_RE = /^[A-Za-z0-9._-]{1,64}$/;

export interface Card {
  prompt: string;        // the text submitted when the card appeared
  name: string;
  folder: string;
  description: string;
  base: string;          // directory the folder is created in
  folderEdited: boolean; // false: the folder follows the name
  draftError: string;
  createError: string;
}

/** No project open = the viewer's folder holds no design files. */
export const needsCard = (files: readonly unknown[], legacy?: string | null): boolean => files.length === 0 && !legacy;

export const draftReady = (prompt: string, d: ProjectDraft): Card => ({
  prompt, name: d.name, folder: d.folder, description: d.description, base: d.base,
  folderEdited: d.folder !== d.name, draftError: "", createError: "",
});

/** The chat's card for the agent's proposal: the proposed prompt goes along on accept. */
export const proposalCard = (p: ProjectProposal): Card => draftReady(p.prompt, p);

/** An agent turn runs or waits in this project: create_project would refuse until it ends. */
export const turnRunning = (st: Pick<ChatState, "busy" | "turns">): boolean => !!st.busy || Object.keys(st.turns ?? {}).length > 0;

export const draftFailed = (prompt: string, reason: string): Card => ({
  prompt, name: "", folder: "", description: "", base: "", folderEdited: false, draftError: reason, createError: "",
});

export const setName = (c: Card, name: string): Card => ({
  ...c, name, folder: c.folderEdited ? c.folder : name, createError: "",
});
export const setFolder = (c: Card, folder: string): Card => ({ ...c, folder, folderEdited: true, createError: "" });
export const setDescription = (c: Card, description: string): Card => ({ ...c, description });
export const createFailed = (c: Card, reason: string): Card => ({ ...c, createError: reason });

/** Why accept is disabled, or null when the card can be accepted. */
export function cardProblem(c: Card): string | null {
  if (!NAME_RE.test(c.name) || c.name.includes("..")) return "Name: 1–64 letters, digits, . _ -";
  if (!c.folder || /[\\/]/.test(c.folder) || c.folder.startsWith(".") || c.folder.includes("..")) return "Folder: one folder name, no / or \\";
  return null;
}

/** The resolved target; empty while the base is unknown (failed draft) or the folder is empty. */
export const fullPath = (c: Card): string =>
  c.base && c.folder ? `${c.base.replace(/[\\/]+$/, "")}/${c.folder}` : "";

export type PromptTarget = "open" | "new";

/** Where a prompt goes while a project is open: an explicit choice wins, else a prompt starting with 'New project' means a new one. */
export const promptTarget = (explicit: PromptTarget | null, prompt: string): PromptTarget =>
  explicit ?? (/^\s*new project(?![\w-])/i.test(prompt) ? "new" : "open");

export const acceptBody = (c: Card) => ({ name: c.name, folder: c.folder, description: c.description, prompt: c.prompt });
