// Pure logic of the Git panel (no DOM): rows for changed files and commits,
// and the check that runs before a commit is sent.

import type { GitCommit, GitFile, GitStatus } from "../api/client";
import { isDiffablePath } from "./gitDiff";

export interface FileRow {
  path: string;
  /** modified, added, deleted, untracked, conflicted, or a readable label of another git state. */
  state: string;
  conflicted: boolean;
  /** The button of the row; null for a conflict, which is resolved by hand. */
  action: "stage" | "unstage" | null;
  design: boolean;
  /** A schematic or board: the row gets a diff action (HEAD against the working copy). */
  diffable: boolean;
}

export interface FileRows {
  staged: FileRow[];
  unstaged: FileRow[];
  /** Some file is conflicted: the panel says it has to be resolved by hand. */
  resolveNote: boolean;
}

export interface CommitRow { hash: string; short: string; subject: string; date: string; author: string }

const LABELS: Record<string, string> = { conflict: "conflicted", typechange: "type changed", type_changed: "type changed" };

const stateLabel = (s: string) => LABELS[s] ?? s.replace(/_/g, " ");

const byPath = (a: FileRow, b: FileRow) => Number(b.conflicted) - Number(a.conflicted) || a.path.localeCompare(b.path);

/** True when the status says there is a repository (otherwise the panel offers to initialise one). */
export const hasRepo = (st: GitStatus | null | undefined): boolean => !!st?.repo;

/** The version-history question is asked only when the status reports it as pending. */
export const shouldAskVersions = (st: GitStatus | null | undefined): boolean => !!st?.git && !st.repo && st.ask === true;

export interface NoRepoView {
  /** "off": the user answered no; "none": plain no-repository state. */
  kind: "off" | "none";
  text: string;
  /** Show the snapshot switch (turning it on creates the repository). */
  switch: boolean;
}

/** What the History view says for a project without a repository. */
export function noRepoView(st: GitStatus): NoRepoView {
  if (!st.nested && st.versions === "no")
    return {
      kind: "off",
      text: "Versions are off for this project. Turn on the snapshot switch below to keep a version history; this creates a git repository in the project folder.",
      switch: true,
    };
  return { kind: "none", text: "This project is not a git repository yet.", switch: false };
}

/** Changed files as staged and unstaged rows; a conflict is listed once, unstaged, with no action. */
export function fileRows(st: GitStatus | null | undefined): FileRows {
  const staged: FileRow[] = [];
  const unstaged: FileRow[] = [];
  const row = (f: GitFile, action: FileRow["action"]): FileRow =>
    ({ path: f.path, state: stateLabel(f.state), conflicted: f.state === "conflict", action, design: f.design, diffable: isDiffablePath(f.path) });
  for (const f of st?.files ?? []) {
    if (f.state === "conflict") unstaged.push(row(f, null));
    else {
      if (f.staged) staged.push(row(f, "unstage"));
      if (f.unstaged) unstaged.push(row(f, "stage"));
    }
  }
  staged.sort(byPath);
  unstaged.sort(byPath);
  return { staged, unstaged, resolveNote: unstaged.some((r) => r.conflicted) };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function dateLabel(s: string): string {
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Log rows in server order (newest first). */
export const commitRows = (commits: GitCommit[] | null | undefined): CommitRow[] =>
  (commits ?? []).map((c) => ({ hash: c.hash, short: c.short, subject: c.subject, date: dateLabel(c.date), author: c.author }));

/** Why Commit cannot be sent, or "" when it can. */
export function commitProblem(st: GitStatus | null | undefined, message: string): string {
  if (!st?.repo) return "not a git repository";
  const files = st.files ?? [];
  if (files.some((f) => f.state === "conflict")) return "resolve the merge conflicts first";
  if (!files.some((f) => f.staged) && !st.merging) return "stage files to commit";
  if (!message.trim()) return "write a message";
  return "";
}

/** A fingerprint of what the panel shows; equal fingerprints mean a re-draw would change nothing. */
export function gitSignature(status: GitStatus | null, commits: GitCommit[], branches: string[] = []): string {
  return JSON.stringify([status, commits.map((c) => c.hash), branches]);
}

export interface ControlState { enabled: boolean; tooltip: string }

const NO_REMOTE = "No remote configured";

/** Enablement of Fetch, Merge incoming and Push; merge needs the SHA the last fetch returned. */
export function remoteControls(remotes: string[] | null | undefined, current: string | null | undefined, fetchedSha: string | null | undefined):
  { fetch: ControlState; merge: ControlState; push: ControlState } {
  if (!remotes?.length || !current) {
    const off = (): ControlState => ({ enabled: false, tooltip: NO_REMOTE });
    return { fetch: off(), merge: off(), push: off() };
  }
  return {
    fetch: { enabled: true, tooltip: "Fetch from the remote" },
    merge: fetchedSha
      ? { enabled: true, tooltip: "Merge the fetched changes" }
      : { enabled: false, tooltip: "Fetch first to get something to merge" },
    push: { enabled: true, tooltip: "Push to the remote" },
  };
}

export interface IncomingRow { path: string; state: string; diffable: boolean }

/** Incoming files as rows; only schematics and boards can be diffed. */
export const incomingRows = (files: { path: string; state: string }[] | null | undefined): IncomingRow[] =>
  (files ?? []).map((f) => ({ path: f.path, state: f.state, diffable: isDiffablePath(f.path) }));

/** "behind N · ahead M"; a missing count is 0. */
export const aheadBehindLabel = (behind: number | null | undefined, ahead: number | null | undefined): string =>
  `behind ${behind ?? 0} · ahead ${ahead ?? 0}`;
