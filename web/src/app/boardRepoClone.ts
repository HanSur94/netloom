// "Clone to edit" for a BoardRepo preview: the decisions of the dialog (defaults, request,
// error sentences) free of the DOM, and the dialog itself.
import { ApiError } from "../api/client";
import type { BoardRepoCloneCached, BoardRepoShown } from "../api/types";
import { versionLabel } from "./boardRepoPreview";

export interface CloneForm { name: string; root: string; git: boolean }
export type CloneField = "name" | "root" | "git";

export const GIT_LABEL = "Create a git repository with the original as the first commit";

/** Name = the board, root = the first of NETLOOM_ROOTS, git ticked. */
export const cloneDefaults = (p: Pick<BoardRepoShown, "board">, roots: string[]): CloneForm =>
  ({ name: p.board, root: roots[0] ?? "", git: true });

export function cloneIntro(p: BoardRepoShown): string {
  const head = `Makes an editable project from ${p.owner}/${p.board} ${versionLabel(p.version)}.`.replace(" .", ".");
  if (!p.license && !p.author) return head;
  const what = [p.license, p.author && `by ${p.author}`].filter(Boolean).join(" ");
  return `${head} The copy keeps its licence, ${what}.`;
}

export const creates = (root: string, name: string): string => `Creates ${root.replace(/\/+$/, "")}/${name}`;

/** One readable sentence for an error code of clone-cached and the field it is about. The raw code is never shown. */
export function cloneErrorView(code: string | undefined, message: string | undefined, name: string): { field: CloneField; text: string } {
  const more = (t: string) => (message ? `${t} ${message}` : t);
  switch (code) {
    case "name_taken":
      return { field: "name", text: `A project named ${name} already exists in this folder. Choose another name.` };
    case "root_refused":
      return { field: "root", text: "Netloom may not write to this folder. Choose another one." };
    case "not_cached":
      return { field: "git", text: "The preview is no longer in the cache. Close it and open the link again." };
    case "busy":
      return { field: "git", text: "Another clone is still running. Try again in a moment." };
    case "git_identity_missing":
      return { field: "git", text: "Git has no user name or email set. Untick the git option or set them in git." };
    case "git_failed":
      return { field: "git", text: more("The project was not created because git failed.") };
    case "write_failed":
      return { field: "root", text: "The project could not be written to this folder." };
    default:
      return { field: "git", text: more("The board could not be cloned.") };
  }
}

export type CloneResult = { kind: "cloned" } | { kind: "error"; field: CloneField; text: string };

/** Confirm: one clone-cached request for the open preview; nothing is sent for an empty name. */
export async function submitClone(
  form: CloneForm,
  clone: (body: { name: string; root?: string; git: boolean }) => Promise<BoardRepoCloneCached>,
): Promise<CloneResult> {
  const name = form.name.trim();
  if (!name) return { kind: "error", field: "name", text: "Give the project a name." };
  try {
    await clone(form.root ? { name, root: form.root, git: form.git } : { name, git: form.git });
    return { kind: "cloned" };
  } catch (err) {
    const e = err instanceof ApiError ? err : null;
    return { kind: "error", ...cloneErrorView(e?.code, e?.message ?? (err instanceof Error ? err.message : ""), name) };
  }
}

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const ALERT = `<svg class="ico" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/></svg>`;

export interface CloneDialogHost {
  /** The roots of the projects listing. */
  roots(): Promise<string[]>;
  clone(body: { name: string; root?: string; git: boolean }): Promise<BoardRepoCloneCached>;
  /** The clone succeeded: open the new project. */
  cloned(): void;
}

export class CloneDialog {
  private el: HTMLElement | null = null;
  private opener: HTMLElement | null = null;
  private busy = false;
  private onKey = (e: KeyboardEvent): void => this.key(e);

  constructor(private host: CloneDialogHost) {}

  get isOpen(): boolean { return !!this.el; }

  async open(shown: BoardRepoShown): Promise<void> {
    if (this.el) return;
    this.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    let roots: string[] = [];
    try { roots = await this.host.roots(); } catch { /* the select stays empty; the server picks its default root */ }
    if (this.el) return;
    const d = cloneDefaults(shown, roots);
    const el = document.createElement("div");
    el.className = "dlg-back clone-dlg";
    el.innerHTML = `<div class="dlg" role="dialog" aria-modal="true" aria-labelledby="clone-title">
      <div class="dlg-head"><b id="clone-title">Clone to edit</b><button type="button" class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="dlg-body">
        <p class="clone-intro">${esc(cloneIntro(shown))}</p>
        <label class="row"><span>Name</span><input name="name" class="mono" autocomplete="off" spellcheck="false" value="${esc(d.name)}"></label>
        <div class="hint bad" data-err="name" hidden></div>
        <label class="row"><span>Folder</span><select name="root" class="mono">${roots.map((r) => `<option value="${esc(r)}"${r === d.root ? " selected" : ""}>${esc(r)}</option>`).join("")}</select></label>
        <div class="hint bad" data-err="root" hidden></div>
        <label class="check"><input type="checkbox" name="git"${d.git ? " checked" : ""}><span>${GIT_LABEL}</span></label>
        <div class="hint bad" data-err="git" hidden></div>
        <div class="clone-path mono" data-path></div>
      </div>
      <div class="dlg-foot"><span class="spacer"></span>
        <button type="button" class="btn" data-close>Cancel</button>
        <button type="button" class="btn primary" data-go>Clone and open</button></div>
    </div>`;
    document.body.appendChild(el);
    this.el = el;
    const name = this.input("name");
    const root = this.select();
    const path = () => { el.querySelector("[data-path]")!.textContent = creates(root.value, name.value.trim()); };
    path();
    name.addEventListener("input", path);
    root.addEventListener("change", path);
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (e.target === el || t.closest("[data-close]")) this.close();
      else if (t.closest("[data-go]")) void this.confirm();
    });
    document.addEventListener("keydown", this.onKey, true);
    name.focus();
    name.select();
  }

  close(): void {
    if (this.busy) return;
    this.el?.remove();
    this.el = null;
    document.removeEventListener("keydown", this.onKey, true);
    this.opener?.focus();
    this.opener = null;
  }

  private input(n: string): HTMLInputElement { return this.el!.querySelector(`input[name=${n}]`) as HTMLInputElement; }
  private select(): HTMLSelectElement { return this.el!.querySelector("select[name=root]") as HTMLSelectElement; }

  private key(e: KeyboardEvent): void {
    if (!this.el) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); this.close(); return; }
    if (e.key === "Enter" && e.target === this.input("name")) { e.preventDefault(); void this.confirm(); return; }
    if (e.key !== "Tab") return;
    const order = [this.input("name"), this.select(), this.input("git"), ...this.el.querySelectorAll<HTMLElement>(".dlg-foot [data-close], [data-go], .dlg-head [data-close]")]
      .filter((x, i, a) => a.indexOf(x) === i);
    const at = order.indexOf(document.activeElement as HTMLElement);
    const next = order[(at + (e.shiftKey ? -1 : 1) + order.length) % order.length];
    e.preventDefault();
    next.focus();
  }

  private showError(field: CloneField | null, text = ""): void {
    const el = this.el!;
    el.querySelectorAll<HTMLElement>("[data-err]").forEach((h) => {
      const on = h.dataset.err === field;
      h.hidden = !on;
      h.innerHTML = on ? `${ALERT}<span>${esc(text)}</span>` : "";
    });
    this.input("name").classList.toggle("bad", field === "name");
    this.input("name").setAttribute("aria-invalid", String(field === "name"));
  }

  private async confirm(): Promise<void> {
    if (this.busy || !this.el) return;
    this.busy = true;
    const go = this.el.querySelector<HTMLElement>("[data-go]")!;
    go.textContent = "Cloning…";
    go.setAttribute("aria-disabled", "true");
    go.classList.add("busy");
    this.showError(null);
    const r = await submitClone({ name: this.input("name").value, root: this.select().value, git: this.input("git").checked }, this.host.clone);
    this.busy = false;
    if (r.kind === "cloned") {
      this.opener = null;
      this.close();
      this.host.cloned();
      return;
    }
    go.textContent = "Clone and open";
    go.removeAttribute("aria-disabled");
    go.classList.remove("busy");
    this.showError(r.field, r.text);
  }
}
