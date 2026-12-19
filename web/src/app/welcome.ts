// First-visit workbench: every project under NETLOOM_ROOTS plus a real agent
// composer. Examples only fill the prompt; submitting uses the existing chat.
import { createProject, draftProject, getSettings, listProjects, openProject } from "../api/client";
import type { SettingsState } from "../api/client";
import { boardRepoVisible } from "./boardRepoModel";
import type { ProjectRow } from "../api/types";
import { acceptBody, cardProblem, createFailed, draftFailed, draftReady, promptTarget, type Card, type PromptTarget } from "./projectCard";
import { ProjectCardView } from "./projectCardView";

const KEY = "netloom.welcome.seen";
/** Set before a project is created so the reloaded page opens the agent panel on its main thread. */
const OPEN_CHAT_KEY = "netloom.welcome.openchat";
const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));
const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const home = (p: string) => p.replace(/^\/Users\/[^/]+/, "~");
const EXAMPLES: [string, string][] = [
  ["RC low-pass", "Create an RC low-pass filter and simulate its frequency response."],
  ["Status LED", "Add a power LED with a suitable resistor to this project."],
  ["Design review", "Review this schematic for ERC issues and explain what to fix."],
  ["Route a net", "Route the reset net on my PCB and show me the result."],
];

export function welcomeSeen(): boolean {
  try { return localStorage.getItem(KEY) === "1"; } catch { return false; }
}
/** True once after a project was created from the card. */
export function takeOpenChat(): boolean {
  try {
    const on = sessionStorage.getItem(OPEN_CHAT_KEY) === "1";
    sessionStorage.removeItem(OPEN_CHAT_KEY);
    return on;
  } catch { return false; }
}
/** Create the project from the card and open it, on its main chat thread once the page reloads; throws when the create fails. */
export async function createAndOpen(c: Card, proposal?: { id: string; channel: string }): Promise<void> {
  // the server switches the project and pushes a reload to every tab: the flag survives it
  try { sessionStorage.setItem(OPEN_CHAT_KEY, "1"); } catch { /* private mode */ }
  try {
    await createProject(proposal ? { ...acceptBody(c), proposal: proposal.id, channel: proposal.channel } : acceptBody(c));
  } catch (err) {
    try { sessionStorage.removeItem(OPEN_CHAT_KEY); } catch { /* private mode */ }
    throw err;
  }
  location.href = `${location.pathname}?view=sch`;
}
/** The page the server just switched to (an opened or cloned project) is loaded fresh. */
export function reloadIntoProject(): void {
  location.href = `${location.pathname}?view=sch`;
}
/** The "Open from BoardRepo" entry; empty unless web access is on. */
export const boardRepoEntryHtml = (s: Pick<SettingsState, "web"> | null | undefined): string =>
  boardRepoVisible(s) ? '<button class="btn welcome-boardrepo" data-boardrepo>Open from BoardRepo</button>' : "";
function remember(): void {
  try { localStorage.setItem(KEY, "1"); } catch { /* private mode */ }
}

interface WelcomeHost {
  current(): { name: string; path: string } | null;
  /** A project with design files is open; without one the first prompt goes through the new-project card. */
  hasProject(): boolean;
  chat(text: string): void;
  toast(text: string, bad?: boolean): void;
  boardRepo(): void;
}

export class Welcome {
  private projects: ProjectRow[] = [];
  private current = "";
  private cardView: ProjectCardView;
  private busy = false;
  /** The target the user picked; null while the prompt decides. */
  private explicit: PromptTarget | null = null;

  constructor(private el: HTMLElement, private host: WelcomeHost) {
    el.innerHTML = `<div class="welcome-shell">
      <button class="welcome-x" data-close title="Close welcome" aria-label="Close welcome">×</button>
      <div class="welcome-kicker mono">LOCAL KICAD WORKBENCH</div>
      <h1>What do you want to build?</h1>
      <p class="welcome-lead">Open a project, or tell the agent what you want to design.</p>
      <div class="welcome-columns">
        <section class="welcome-files">
          <div class="welcome-heading"><h2>Projects</h2><span class="sub welcome-count"></span></div>
          <div class="welcome-boardrepo-slot"></div>
          <div class="welcome-projects"></div>
        </section>
        <section class="welcome-agent">
          <h2>Start with the agent</h2>
          <form class="welcome-form">
            <fieldset class="welcome-target" role="radiogroup" aria-label="Where the prompt goes" hidden>
              <label><input type="radio" name="welcome-target" value="open"><span class="welcome-target-open"></span></label>
              <label><input type="radio" name="welcome-target" value="new"><span>New project</span></label>
            </fieldset>
            <textarea rows="4" required placeholder="Describe a circuit, a change, or a check you want to run…" aria-label="Agent prompt"></textarea>
            <button class="btn primary" type="submit">Start conversation →</button>
          </form>
          <div class="welcome-card" hidden></div>
          <div class="sub welcome-examples-label">Try an example</div>
          <div class="welcome-examples">${EXAMPLES.map(([label, text]) => `<button class="welcome-example" data-example="${esc(text)}">${esc(label)}</button>`).join("")}</div>
          <div class="sub welcome-note">Examples fill the prompt. You can edit before sending.</div>
        </section>
      </div>
      <div class="welcome-footer"><button class="btn welcome-continue" data-close>Continue current project</button><span class="sub">Schematic, PCB, 3D, SPICE, files stay on disk</span></div>
    </div>`;
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest("[data-close]")) { this.dismiss(); return; }
      const example = t.closest<HTMLElement>("[data-example]");
      if (example) {
        const input = this.textarea();
        input.value = example.dataset.example!;
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
        return;
      }
      if (t.closest("[data-boardrepo]")) { this.dismiss(); this.host.boardRepo(); return; }
      const project = t.closest<HTMLElement>("[data-project]");
      if (project) void this.open(project.dataset.project!);
    });
    this.cardView = new ProjectCardView(this.$(".welcome-card"), {
      accept: () => void this.accept(),
      decline: () => this.cardView.show(null),
    });
    this.$<HTMLFormElement>(".welcome-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = this.textarea().value.trim();
      if (!text) return;
      if (this.host.hasProject() && this.target() === "open") {
        this.dismiss();
        this.host.chat(text);
      } else void this.draft(text);
    });
    this.$(".welcome-target").addEventListener("change", (e) => {
      this.explicit = (e.target as HTMLInputElement).value as PromptTarget;
      this.syncTarget();
    });
    this.textarea().addEventListener("input", () => this.syncTarget());
  }

  private $ = <T extends HTMLElement>(sel: string) => this.el.querySelector(sel) as T;
  private textarea(): HTMLTextAreaElement { return this.$<HTMLTextAreaElement>(".welcome-form textarea"); }

  get isOpen(): boolean { return !this.el.hidden; }

  private target(): PromptTarget { return promptTarget(this.explicit, this.textarea().value); }

  /** The target control (only with a project open) and the submit label that follows it. */
  private syncTarget(): void {
    const has = this.host.hasProject();
    const target = has ? this.target() : "new";
    const group = this.$(".welcome-target");
    group.hidden = !has;
    this.$(".welcome-target-open").textContent = `Send to ${this.host.current()?.name ?? "open project"}`;
    group.querySelectorAll<HTMLInputElement>("input").forEach((i) => { i.checked = i.value === target; });
    this.$(".welcome-form button[type=submit]").textContent = target === "new" && has ? "Start new project →" : "Start conversation →";
  }

  /** `newProject` preselects the new-project target (the App menu entry). */
  show(newProject = false): void {
    if (newProject) this.explicit = "new";
    this.syncTarget();
    this.el.hidden = false;
    void this.load();
  }

  dismiss(): void {
    remember();
    this.el.hidden = true;
  }

  private async draft(prompt: string): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const submit = this.$<HTMLButtonElement>(".welcome-form button[type=submit]");
    submit.disabled = true;
    try {
      this.cardView.show(draftReady(prompt, await draftProject(prompt)));
    } catch (err) {
      this.cardView.show(draftFailed(prompt, errText(err)));
    }
    this.busy = false;
    submit.disabled = false;
  }

  private async accept(): Promise<void> {
    const c = this.cardView.current;
    if (!c || this.busy || cardProblem(c)) return;
    this.busy = true;
    this.cardView.setBusy(true);
    try {
      await createAndOpen(c);
      this.dismiss();
    } catch (err) {
      this.busy = false;
      this.cardView.update(createFailed(c, errText(err)));
      this.cardView.setBusy(false);
    }
  }

  private async load(): Promise<void> {
    // settings that cannot be read leave the entry out
    void getSettings().then((s) => s, () => null).then((s) => { this.$(".welcome-boardrepo-slot").innerHTML = boardRepoEntryHtml(s); });
    try {
      const out = await listProjects();
      this.projects = out.projects;
      this.current = out.current || this.host.current()?.path || "";
      this.$(".welcome-count").textContent = `${this.projects.length}`;
      this.$(".welcome-projects").innerHTML = this.projects.length ? this.projects.map((p) => `<button class="welcome-project${p.path === this.current ? " current" : ""}" data-project="${esc(p.path)}" title="${esc(p.path)}">
        <span class="welcome-project-top"><b>${esc(p.name)}</b>${p.path === this.current ? '<span class="chip mono">current</span>' : ""}</span>
        <span class="sub mono welcome-path">${esc(home(p.path))}</span>
        <span class="sub">${p.sch ? `${p.sch} schematic${p.sch === 1 ? "" : "s"}` : "no schematics"}${p.pcb ? `, ${p.pcb} board${p.pcb === 1 ? "" : "s"}` : ""}</span>
      </button>`).join("") : '<div class="sub">No KiCad projects found under NETLOOM_ROOTS.</div>';
      const current = this.projects.find((p) => p.path === this.current);
      const continueButton = this.$<HTMLButtonElement>(".welcome-continue");
      continueButton.textContent = current ? `Continue ${current.name}` : "Continue current project";
      continueButton.disabled = !current && !this.host.current();
    } catch (err) {
      this.$(".welcome-projects").innerHTML = `<div class="err">${esc(err instanceof Error ? err.message : err)}</div>`;
    }
  }

  private async open(path: string): Promise<void> {
    if (path === this.current) { this.dismiss(); return; }
    try {
      await openProject(path);
      this.dismiss();
      reloadIntoProject();
    } catch (err) {
      this.host.toast(`open project: ${err instanceof Error ? err.message : err}`, true);
    }
  }
}
