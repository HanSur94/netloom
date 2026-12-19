// Share a live session on the local network. The host opens the dialog,
// picks what guests may do and gets a PIN, a link and a QR code per role.
// A guest's client asks the server who it is (role and name), hides what the
// role does not allow, shows who else is here and can follow someone's view.
// The server checks every request; this file only makes the client honest
// about what will work.

import type { Command } from "../api/client";
import type { Box, Pt } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type Role = "host" | "edit" | "comment" | "view";
export interface Me { guest: boolean; role: Role; name?: string; shared: boolean; expires?: number }
export interface Access { role: Exclude<Role, "host">; label: string; pin: string; link: string; qr: string }
export type Network = "lan" | "tailnet";
export interface ShareState { active: boolean; lan: boolean; network?: Network; tailnet?: { available: boolean; reason: string }; url?: string; expires?: number; access?: Access[]; guests?: { name: string; role: string; since: number }[] }
export interface Person { actor: string; role?: string; file?: string; at?: Pt; view?: { ws: "sch" | "pcb"; box: Box } }

const COMMENT_OPS = ["add-comment", "comment-reply", "comment-resolve", "comment-reopen"];
export const ROLE_TEXT: Record<string, string> = { host: "host", edit: "can edit", comment: "can comment", view: "can view" };

let me: Me = { guest: false, role: "host", shared: false };

export const session = (): Me => me;
export function setSession(next: Me): void {
  me = next;
}

/** Why this role cannot send these commands, or "" when it can. */
export function editRefusal(role: Role, cmds: Command[]): string {
  if (role === "host" || role === "edit") return "";
  if (role === "comment" && cmds.length > 0 && cmds.every((c) => COMMENT_OPS.includes(String(c.op)))) return "";
  return role === "comment" ? "you joined to comment: you can add and answer comments, not change the design" : "you joined to view: you cannot change the design";
}

/** PIN as "123 456". */
export const pinText = (pin: string): string => pin.replace(/^(\d{3})(\d{3})$/, "$1 $2");

/** "ends in 3 h 12 min" for a unix time in seconds. */
export function endsIn(expires: number, now = Date.now() / 1000): string {
  const left = Math.max(0, Math.round((expires - now) / 60));
  if (left < 1) return "ends now";
  return left >= 60 ? `ends in ${Math.floor(left / 60)} h ${left % 60} min` : `ends in ${left} min`;
}

/** People of a presence list who are part of the share (they carry a role), without yourself. */
export function people(list: Person[], self: string): Person[] {
  return list.filter((p) => p.role && p.actor !== self).sort((a, b) => a.actor.localeCompare(b.actor));
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, body === undefined ? { cache: "no-store" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = (await res.json().catch(() => ({}))) as T & { ok?: boolean; reason?: string };
  if (!res.ok || out.ok === false) throw new Error(out.reason || `HTTP ${res.status}`);
  return out;
}

export const fetchMe = () => call<Me>("/api/v1/share/me");
export const shareState = () => call<ShareState>("/api/v1/share");
export const shareDo = (action: "start" | "stop" | "access" | "kick", body: Record<string, unknown> = {}) => call<ShareState>(`/api/v1/share/${action}`, body);

const ICON = (d: string, size: number) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const I_WIFI = ICON('<path d="M12 20h.01"/><path d="M2 8.82a15 15 0 0 1 20 0"/><path d="M5 12.859a10 10 0 0 1 14 0"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/>', 14);
const I_GLOBE_LOCK = ICON('<path d="M15.686 15A14.5 14.5 0 0 1 12 22a14.5 14.5 0 0 1 0-20 10 10 0 1 0 9.542 13"/><path d="M2 12h8.5"/><path d="M20 6V4a2 2 0 1 0-4 0v2"/><rect width="8" height="5" x="14" y="6" rx="1"/>', 14);
const I_INFO = ICON('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>', 13);
const I_LOCK = ICON('<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>', 14);
const I_ALERT = ICON('<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>', 14);

/** What the dialog remembers while it is open: the chosen network and the last start error. */
export interface ShareView { network: Network; error: string }

/** The body of the start request. Local network is the default. */
export const startRequest = (role: string | undefined, hours: string | undefined, network: Network) => ({ role, hours: Number(hours), network });

const hostOf = (url?: string): string => {
  try {
    return new URL(url ?? "").hostname;
  } catch {
    return "";
  }
};

/** The caption after the dialog title: only a running tailnet share has one. */
export const shareCaption = (st: ShareState): string => (st.active && st.network === "tailnet" ? "over your tailnet, HTTPS" : "");

/** The dialog body for a share state and the host's choices. Pure, so tests can read it. */
export function shareBody(st: ShareState, view: ShareView): string {
  const running = st.active;
  const tailUp = st.tailnet?.available ?? true;
  const network: Network = running ? (st.network === "tailnet" ? "tailnet" : "lan") : view.network === "tailnet" && tailUp ? "tailnet" : "lan";
  const warn = `<p class="sh-warn">Guests reach this project over your local network. The connection is not encrypted, so share only on a network you trust. Guests never see your settings, the agent chat, other projects or git.</p>`;
  const name = hostOf(st.url);
  const note = `<div class="sh-note">${I_LOCK}<div><p>Guests on your tailnet join over HTTPS, so the connection is encrypted.</p><p>Your machine name (like ${esc(name || "studio-mac.tail3a9c.ts.net")}) appears in public Certificate Transparency logs once its HTTPS certificate is issued.</p><p class="sub">Guests never see your settings, the agent chat, other projects or git.</p></div></div>`;
  const notice = network === "tailnet" ? note : warn;
  if (!running) {
    const sel = (n: Network) => (network === n ? ' class="sel"' : "");
    const why = st.tailnet?.reason || "";
    const noLan = network === "lan" && !st.lan;
    return `<div class="row top"><span>Network</span><div>
        <div class="seg" role="group" aria-label="Network">
          <button type="button"${sel("lan")} data-net="lan" aria-pressed="${network === "lan"}">${I_WIFI}Local network</button>
          <button type="button"${sel("tailnet")} data-net="tailnet" aria-pressed="${network === "tailnet"}"${tailUp ? "" : ` aria-disabled="true" title="${esc(why)}" aria-describedby="sh-net-hint"`}>${I_GLOBE_LOCK}Tailnet</button>
        </div>
        ${tailUp ? "" : `<p class="sh-hint" id="sh-net-hint">${I_INFO}<span>${esc(why)}</span></p>`}
      </div></div>
      ${notice}
      <label class="row"><span>Guests</span><select name="role"><option value="view">can view</option><option value="comment">can view and comment</option><option value="edit">can edit the design</option></select></label>
      <label class="row"><span>For</span><select name="hours"><option value="1">1 hour</option><option value="4" selected>4 hours</option><option value="12">12 hours</option></select></label>
      ${noLan ? '<p class="err">No local network address was found. Connect to a network first.</p>' : ""}
      ${view.error ? `<div class="sh-fail" role="alert">${I_ALERT}<div><b>Sharing could not start</b><p class="mono">${esc(view.error)}</p></div></div>` : ""}
      <div class="actions"><button class="btn primary" data-sh="start"${noLan ? " disabled" : ""}>Start sharing</button></div>`;
  }
  const used = new Set((st.access ?? []).map((a) => a.role));
  const more = (["view", "comment", "edit"] as const).filter((r) => !used.has(r));
  return `${notice}
      <p class="sub">Guests open <b class="mono">${esc(st.url)}</b> and type a PIN, or scan a code. ${esc(endsIn(st.expires ?? 0))}.</p>
      <div class="sh-access">${(st.access ?? [])
        .map((a) => `<div class="sh-card"><div class="sh-role">${esc(a.label)}</div><div class="sh-pin mono" aria-label="PIN for guests who ${esc(a.label)}">${esc(pinText(a.pin))}</div>
          ${a.qr ? `<div class="sh-qr" role="img" aria-label="QR code of the link">${a.qr}</div>` : ""}
          <div class="sh-acts"><button class="btn small" data-copy="${esc(a.link)}">Copy link</button><button class="btn small" data-sh="access" data-role="${a.role}" title="New PIN and link for this role; the old ones stop working">New PIN</button></div></div>`)
        .join("")}</div>
      ${more.length ? `<div class="git-row"><span class="sub">Add access:</span>${more.map((r) => `<button class="btn small" data-sh="access" data-role="${r}">${ROLE_TEXT[r]}</button>`).join("")}</div>` : ""}
      <h3>Guests <span class="sub">${st.guests?.length ?? 0}</span></h3>
      ${(st.guests ?? []).map((g) => `<div class="sh-guest"><span>${esc(g.name)}</span><span class="sub">${esc(ROLE_TEXT[g.role] ?? g.role)}</span><button class="btn small" data-sh="kick" data-name="${esc(g.name)}">Remove</button></div>`).join("") || '<p class="sub">Nobody has joined yet.</p>'}
      <div class="actions"><button class="btn" data-sh="refresh">Refresh</button><button class="btn danger" data-sh="stop">Stop sharing</button></div>`;
}

export interface ShareHost {
  /** Where this client is looking: file, workspace, cursor and visible box. */
  viewport(): { ws: "sch" | "pcb"; file: string; at: Pt | null; box: Box } | null;
  /** Show someone else's view: open the file, show the box. */
  show(ws: "sch" | "pcb", file: string, box: Box): void;
  toast(text: string, bad?: boolean): void;
}

/** Host dialog + the participants strip + presence posting + follow. */
export class ShareUi {
  private dlg: HTMLElement;
  private strip: HTMLElement;
  private state: ShareState | null = null;
  private list: Person[] = [];
  private following = "";
  private timer = 0;
  private last = "";
  private busy = false;
  private view: ShareView = { network: "lan", error: "" };

  constructor(parent: HTMLElement, strip: HTMLElement, private btn: HTMLElement, private host: ShareHost) {
    this.strip = strip;
    this.dlg = document.createElement("div");
    this.dlg.className = "dlg-back";
    this.dlg.id = "share";
    this.dlg.hidden = true;
    this.dlg.innerHTML = `<div class="dlg shr" role="dialog" aria-modal="true" aria-label="Share this session" tabindex="-1">
      <div class="dlg-head"><b>Share this session</b><button class="close" data-close title="Close (Esc)">×</button></div>
      <div class="sh-body"></div></div>`;
    parent.appendChild(this.dlg);
    this.dlg.addEventListener("click", (e) => void this.onClick(e));
    this.dlg.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") this.close();
    });
    btn.addEventListener("click", () => void this.open());
    strip.addEventListener("click", (e) => {
      const chip = (e.target as HTMLElement).closest<HTMLElement>("[data-follow]");
      if (chip) this.follow(chip.dataset.follow === this.following ? "" : chip.dataset.follow!);
      if ((e.target as HTMLElement).closest("[data-leave]")) void this.leave();
    });
  }

  /** Ask the server who this client is and set the page up for it. */
  async init(): Promise<Me> {
    try {
      setSession(await fetchMe());
    } catch {
      setSession({ guest: false, role: "host", shared: false });
    }
    const m = session();
    document.body.classList.toggle("guest", m.guest);
    for (const r of ["edit", "comment", "view"]) document.body.classList.toggle(`role-${r}`, m.guest && m.role === r);
    this.btn.hidden = m.guest;
    this.btn.classList.toggle("on", m.shared);
    if (m.guest || m.shared) this.startPosting();
    this.renderStrip();
    return m;
  }

  private selfName(): string {
    return session().guest ? session().name || "Guest" : "Host";
  }

  // ---- presence: post where this client looks, follow someone ------------ //

  private startPosting(): void {
    if (this.timer) return;
    this.timer = window.setInterval(() => this.post(), 1500);
  }

  private stopPosting(): void {
    clearInterval(this.timer);
    this.timer = 0;
    void call("/api/v1/presence", { actor: this.selfName(), leave: true }).catch(() => undefined);
  }

  private post(): void {
    const v = this.host.viewport();
    if (!v || document.hidden) return;
    const body = { actor: this.selfName(), role: session().role, file: v.file, at: v.at ?? [(v.box[0] + v.box[2]) / 2, (v.box[1] + v.box[3]) / 2], view: { ws: v.ws, box: v.box.map((n) => Math.round(n * 100) / 100) } };
    const key = JSON.stringify(body);
    // an unchanged view is re-posted every few ticks so the entry does not time out
    if (key === this.last && Math.random() > 0.2) return;
    this.last = key;
    void call("/api/v1/presence", body).catch(() => undefined);
  }

  /** The server's presence list changed. */
  presence(list: Person[]): void {
    this.list = people(list, this.selfName());
    if (this.following && !this.list.some((p) => p.actor === this.following)) this.follow("");
    const lead = this.list.find((p) => p.actor === this.following);
    if (lead?.view && lead.file) this.host.show(lead.view.ws, lead.file, lead.view.box);
    this.renderStrip();
  }

  private follow(actor: string): void {
    this.following = actor;
    if (actor) this.host.toast(`following ${actor}: your view moves with theirs, click the name again to stop`);
    this.renderStrip();
  }

  private renderStrip(): void {
    const m = session();
    const show = m.guest || m.shared || this.list.length > 0;
    this.strip.hidden = !show;
    if (!show) return;
    this.strip.innerHTML =
      `<span class="sp-me" title="${m.guest ? `You joined as ${esc(m.name)}: ${ROLE_TEXT[m.role]}` : "You are sharing this session"}">${m.guest ? `${esc(m.name)}, ${ROLE_TEXT[m.role]}` : "Sharing"}</span>` +
      this.list.map((p) => `<button type="button" class="sp-chip${p.actor === this.following ? " on" : ""}" data-follow="${esc(p.actor)}" aria-pressed="${p.actor === this.following}" title="${esc(p.actor)}, ${ROLE_TEXT[p.role || ""] ?? ""}, click to ${p.actor === this.following ? "stop following" : "follow their view"}">${esc(p.actor)}</button>`).join("") +
      (m.guest ? '<button type="button" class="sp-chip leave" data-leave title="Leave the session">Leave</button>' : "");
  }

  private async leave(): Promise<void> {
    this.stopPosting();
    await call("/share/leave", {}).catch(() => undefined);
    location.href = "/";
  }

  // ---- host dialog ---------------------------------------------------------- //

  get isOpen(): boolean {
    return !this.dlg.hidden;
  }

  async open(): Promise<void> {
    this.dlg.hidden = false;
    (this.dlg.querySelector(".dlg") as HTMLElement).focus();
    await this.refresh();
  }

  close(): void {
    this.dlg.hidden = true;
  }

  private async refresh(): Promise<void> {
    const body = this.dlg.querySelector(".sh-body") as HTMLElement;
    try {
      this.state = await shareState();
    } catch (err) {
      body.innerHTML = `<p class="err">${esc(err instanceof Error ? err.message : err)}</p>`;
      return;
    }
    this.render();
    const active = !!this.state.active;
    setSession({ ...session(), shared: active });
    this.btn.classList.toggle("on", active);
    if (active) this.startPosting();
    else if (!session().guest) this.stopPosting();
    this.renderStrip();
  }

  private render(): void {
    const st = this.state!;
    if (!st.active && st.tailnet && !st.tailnet.available) this.view.network = "lan";
    const keep = (n: string) => this.dlg.querySelector<HTMLSelectElement>(`select[name=${n}]`)?.value;
    const kept = { role: keep("role"), hours: keep("hours") };
    const body = this.dlg.querySelector(".sh-body") as HTMLElement;
    this.dlg.querySelector(".sh-cap")?.remove();
    const cap = shareCaption(st);
    if (cap) this.dlg.querySelector(".dlg-head b")!.insertAdjacentHTML("afterend", `<span class="sh-cap">${cap}</span>`);
    body.innerHTML = shareBody(st, this.view);
    for (const [n, v] of Object.entries(kept)) {
      const el = body.querySelector<HTMLSelectElement>(`select[name=${n}]`);
      if (el && v) el.value = v;
    }
  }

  private async onClick(e: Event): Promise<void> {
    const t = e.target as HTMLElement;
    if (t === this.dlg || t.closest("[data-close]")) return this.close();
    const copy = t.closest<HTMLElement>("[data-copy]");
    if (copy) {
      try {
        await navigator.clipboard.writeText(copy.dataset.copy!);
        this.host.toast("link copied");
      } catch {
        window.prompt("Copy the link", copy.dataset.copy!);
      }
      return;
    }
    const net = t.closest<HTMLElement>("[data-net]");
    if (net) {
      if (net.getAttribute("aria-disabled") === "true" || !this.state || this.state.active) return;
      this.view = { network: net.dataset.net === "tailnet" ? "tailnet" : "lan", error: "" };
      this.render();
      return;
    }
    const b = t.closest<HTMLElement>("[data-sh]");
    if (!b || this.busy) return;
    const act = b.dataset.sh!;
    if (act === "refresh") return void (await this.refresh());
    this.busy = true;
    try {
      const q = (n: string) => (this.dlg.querySelector(`select[name=${n}]`) as HTMLSelectElement | null)?.value;
      if (act === "start") {
        this.view.error = "";
        try {
          await shareDo("start", startRequest(q("role"), q("hours"), this.view.network));
        } catch (err) {
          // the reason stays in the dialog, next to the form that keeps its values
          this.view.error = err instanceof Error ? err.message : String(err);
          this.render();
          return;
        }
      } else if (act === "stop") await shareDo("stop");
      else if (act === "access") await shareDo("access", { role: b.dataset.role });
      else if (act === "kick") await shareDo("kick", { name: b.dataset.name });
      await this.refresh();
    } catch (err) {
      this.host.toast(`share: ${err instanceof Error ? err.message : err}`, true);
    } finally {
      this.busy = false;
    }
  }
}
