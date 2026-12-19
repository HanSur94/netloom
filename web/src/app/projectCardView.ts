// The new-project card's DOM, shared by the welcome screen and the chat. The state
// and the decisions live in projectCard.ts; the host decides what Accept and Decline do.
import { cardProblem, fullPath, setDescription, setFolder, setName, type Card } from "./projectCard";

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export interface CardHooks {
  accept(card: Card): void;
  decline(): void;
}

export class ProjectCardView {
  private card: Card | null = null;
  private busy = false;
  private waiting = "";

  constructor(private el: HTMLElement, private hooks: CardHooks) {}

  get current(): Card | null { return this.card; }

  /** Show `card` (null hides the card). Redraws the fields. */
  show(card: Card | null): void {
    this.card = card;
    this.busy = false;
    this.waiting = "";
    this.render();
  }

  /** Replace the card's state (e.g. a create error) without redrawing the fields. */
  update(card: Card): void {
    this.card = card;
    this.sync();
  }

  setBusy(busy: boolean): void { this.busy = busy; this.sync(); }

  /** A line under the fields while Accept waits for something ("" clears it). */
  setWaiting(text: string): void { this.waiting = text; this.sync(); }

  private render(): void {
    const el = this.el;
    const c = this.card;
    el.hidden = !c;
    if (!c) { el.innerHTML = ""; return; }
    el.innerHTML = `<h3>New project</h3>
      ${c.draftError ? `<div class="err">Could not draft a proposal: ${esc(c.draftError)}. Fill in the fields yourself.</div>` : ""}
      <label>Name<input class="mono" data-f="name" value="${esc(c.name)}" maxlength="64" autocomplete="off"></label>
      <label>Folder<input class="mono" data-f="folder" value="${esc(c.folder)}" autocomplete="off"></label>
      <div class="sub mono welcome-card-path"></div>
      <label>Description<textarea rows="3" data-f="description">${esc(c.description)}</textarea></label>
      <div class="err welcome-card-hint"></div>
      <div class="err welcome-card-create" role="alert"></div>
      <div class="sub welcome-card-wait" role="status"></div>
      <div class="welcome-card-actions"><button class="btn primary" data-accept>Create project and send prompt</button><button class="btn" data-decline>Decline</button></div>`;
    el.querySelectorAll<HTMLInputElement>("[data-f]").forEach((input) => input.addEventListener("input", () => {
      const f = input.dataset.f;
      this.card = f === "name" ? setName(this.card!, input.value) : f === "folder" ? setFolder(this.card!, input.value) : setDescription(this.card!, input.value);
      if (f === "name") el.querySelector<HTMLInputElement>('[data-f="folder"]')!.value = this.card.folder;
      this.sync();
    }));
    el.querySelector("[data-accept]")!.addEventListener("click", () => { if (this.card) this.hooks.accept(this.card); });
    el.querySelector("[data-decline]")!.addEventListener("click", () => this.hooks.decline());
    this.sync();
  }

  /** The derived parts: full path, validation hint, create error, waiting line, accept state. */
  private sync(): void {
    const c = this.card;
    if (!c) return;
    const el = this.el;
    const problem = cardProblem(c);
    el.querySelector(".welcome-card-path")!.textContent = fullPath(c) ? `Will be created in ${fullPath(c)}` : "";
    el.querySelector(".welcome-card-hint")!.textContent = problem || "";
    el.querySelector(".welcome-card-create")!.textContent = c.createError;
    el.querySelector(".welcome-card-wait")!.textContent = this.waiting;
    el.querySelector<HTMLButtonElement>("[data-accept]")!.disabled = !!problem || this.busy;
  }
}
