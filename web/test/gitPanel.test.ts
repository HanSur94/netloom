import { describe, expect, it } from "vitest";
import { aheadBehindLabel, commitProblem, commitRows, fileRows, gitSignature, hasRepo, incomingRows, noRepoView, remoteControls, shouldAskVersions } from "../src/app/gitPanelModel";
import type { GitCommit, GitFile, GitStatus } from "../src/api/client";

const f = (path: string, state: string, staged: boolean, unstaged: boolean): GitFile => ({ path, state, staged, unstaged, design: false });
const st = (files: GitFile[], extra: Partial<GitStatus> = {}): GitStatus => ({ git: true, repo: true, files, ...extra });

describe("git panel file rows", () => {
  it("splits into staged and unstaged, a file in both appears twice, untracked is unstaged", () => {
    const r = fileRows(st([f("b", "modified", true, true), f("a", "added", true, false), f("n", "untracked", false, true)]));
    expect(r.staged.map((x) => x.path)).toEqual(["a", "b"]);
    expect(r.unstaged.map((x) => x.path)).toEqual(["b", "n"]);
    expect(r.unstaged[1].state).toBe("untracked");
  });
  it("offers unstage in staged rows and stage in unstaged rows", () => {
    const r = fileRows(st([f("a", "modified", true, true)]));
    expect(r.staged[0].action).toBe("unstage");
    expect(r.unstaged[0].action).toBe("stage");
  });
  it("maps states to readable labels", () => {
    const r = fileRows(st([f("a", "deleted", false, true), f("b", "renamed", true, false), f("c", "typechange", true, false), f("d", "conflict", false, true)]));
    const by = Object.fromEntries([...r.staged, ...r.unstaged].map((x) => [x.path, x.state]));
    expect(by).toMatchObject({ a: "deleted", b: "renamed", c: "type changed", d: "conflicted" });
  });
  it("lists conflicts first, once, without an action, and asks for the resolve note", () => {
    const r = fileRows(st([f("a", "modified", false, true), f("z", "conflict", true, true)]));
    expect(r.staged).toEqual([]);
    expect(r.unstaged.map((x) => x.path)).toEqual(["z", "a"]);
    expect(r.unstaged[0]).toMatchObject({ state: "conflicted", action: null, conflicted: true });
    expect(r.resolveNote).toBe(true);
    expect(fileRows(st([f("a", "modified", false, true)])).resolveNote).toBe(false);
  });
  it("recognises a missing repository and handles missing files", () => {
    expect(hasRepo({ git: true, repo: false })).toBe(false);
    expect(hasRepo(null)).toBe(false);
    expect(hasRepo(st([]))).toBe(true);
    expect(fileRows({ git: true, repo: true })).toMatchObject({ staged: [], unstaged: [] });
  });
});

describe("git panel commit rows", () => {
  const c = (short: string, subject: string, date: string): GitCommit => ({ hash: short + "0000", short, author: "x", date, subject, parents: [], files: [], design: [] });
  it("keeps server order and exposes subject, short hash and date", () => {
    const r = commitRows([c("bbb", "second", "2026-11-26T12:50:52+00:00"), c("aaa", "first", "2026-11-25T09:12:00+00:00")]);
    expect(r.map((x) => x.short)).toEqual(["bbb", "aaa"]);
    expect(r[0].subject).toBe("second");
    expect(r[0].date).toMatch(/26 Nov 2026/);
  });
  it("yields nothing for empty or missing lists, and keeps unparseable dates", () => {
    expect(commitRows([])).toEqual([]);
    expect(commitRows(undefined)).toEqual([]);
    expect(commitRows([c("a", "s", "garbage")])[0].date).toBe("garbage");
  });
});

describe("git panel commit pre-check", () => {
  it("explains each problem and passes when ready", () => {
    const ok = st([f("a", "modified", true, false)]);
    expect(commitProblem(null, "x")).not.toBe("");
    expect(commitProblem(st([f("a", "modified", false, true)]), "x")).not.toBe("");
    expect(commitProblem(ok, "   ")).not.toBe("");
    expect(commitProblem(st([f("a", "conflict", true, true)]), "x")).toMatch(/conflict/);
    expect(commitProblem(ok, "add R3")).toBe("");
    expect(commitProblem(st([], { merging: true }), "merge")).toBe("");
  });
});

describe("git panel signature", () => {
  const c = (hash: string) => ({ hash, short: hash.slice(0, 7), subject: "s", date: "d", author: "a", design: [] }) as unknown as GitCommit;
  it("changes when a new commit or file list arrives, not otherwise", () => {
    const a = gitSignature(st([f("a", "modified", false, true)]), [c("1")], ["master"]);
    expect(gitSignature(st([f("a", "modified", false, true)]), [c("1")], ["master"])).toBe(a);
    expect(gitSignature(st([]), [c("2"), c("1")], ["master"])).not.toBe(a);
    expect(gitSignature(st([]), [c("1")], ["master"])).not.toBe(a);
  });
});

describe("version-history question", () => {
  const noRepo = (extra: Partial<GitStatus> = {}): GitStatus => ({ git: true, repo: false, auto: true, versions: "", ask: true, ...extra });
  it("asks only when the status reports the question as pending", () => {
    expect(shouldAskVersions(noRepo())).toBe(true);
    expect(shouldAskVersions(noRepo({ ask: false, versions: "no" }))).toBe(false);
    expect(shouldAskVersions(noRepo({ ask: false, versions: "yes" }))).toBe(false);
    expect(shouldAskVersions(st([], { ask: false }))).toBe(false);
    expect(shouldAskVersions(noRepo({ nested: true, ask: false }))).toBe(false);
    expect(shouldAskVersions(st([]))).toBe(false);
    expect(shouldAskVersions(null)).toBe(false);
  });
  it("does not ask when git is missing", () => {
    expect(shouldAskVersions({ git: false, repo: false, ask: true })).toBe(false);
  });
  it("says versions are off after 'no' and points at the snapshot switch", () => {
    const v = noRepoView(noRepo({ ask: false, versions: "no" }));
    expect(v.kind).toBe("off");
    expect(v.text).toMatch(/versions are off/i);
    expect(v.text).toMatch(/snapshot switch/i);
    expect(v.switch).toBe(true);
  });
  it("keeps the plain text for an unanswered or nested project, with no switch", () => {
    expect(noRepoView(noRepo()).kind).toBe("none");
    expect(noRepoView(noRepo()).switch).toBe(false);
    expect(noRepoView(noRepo({ nested: true, ask: false, versions: "" })).kind).toBe("none");
  });
});

describe("git panel diff action", () => {
  const by = (list: { path: string; diffable: boolean }[]) => Object.fromEntries(list.map((r) => [r.path, r.diffable]));
  it("marks only changed .kicad_sch / .kicad_pcb rows as diffable", () => {
    const rows = fileRows(st([
      f("a.kicad_sch", "modified", false, true), f("b.kicad_pcb", "deleted", true, false), f("c.txt", "modified", false, true),
      f("d.kicad_pro", "modified", false, true),
    ]));
    expect(by(rows.unstaged)).toEqual({ "a.kicad_sch": true, "c.txt": false, "d.kicad_pro": false });
    expect(by(rows.staged)).toEqual({ "b.kicad_pcb": true });
  });
  it("keeps the deleted state, which the pane turns into an empty working copy", () => {
    expect(fileRows(st([f("b.kicad_pcb", "deleted", false, true)])).unstaged[0].state).toBe("deleted");
  });
});

describe("remote controls", () => {
  it("disables Fetch, Merge incoming and Push with a tooltip when there is no remote", () => {
    for (const c of [remoteControls([], "", ""), remoteControls(["origin"], "", "abc"), remoteControls([], "origin", "abc")]) {
      expect(c.fetch).toEqual({ enabled: false, tooltip: "No remote configured" });
      expect(c.merge).toEqual({ enabled: false, tooltip: "No remote configured" });
      expect(c.push).toEqual({ enabled: false, tooltip: "No remote configured" });
    }
  });
  it("enables Fetch and Push with a remote; Merge only after a fetch returned a SHA", () => {
    const none = remoteControls(["origin"], "origin", "");
    expect(none.fetch.enabled).toBe(true);
    expect(none.push.enabled).toBe(true);
    expect(none.merge.enabled).toBe(false);
    expect(remoteControls(["origin"], "origin", null).merge.enabled).toBe(false);
    const some = remoteControls(["origin"], "origin", "abc123");
    expect(some.merge.enabled).toBe(true);
    expect(some.merge.tooltip).not.toBe("No remote configured");
  });
});

describe("incoming rows", () => {
  it("maps files to rows; only schematics and boards are diffable", () => {
    const r = incomingRows([{ path: "a.kicad_sch", state: "modified" }, { path: "b.kicad_pcb", state: "added" }, { path: "c.txt", state: "deleted" }]);
    expect(r).toEqual([
      { path: "a.kicad_sch", state: "modified", diffable: true },
      { path: "b.kicad_pcb", state: "added", diffable: true },
      { path: "c.txt", state: "deleted", diffable: false },
    ]);
    expect(incomingRows(undefined)).toEqual([]);
  });
});

describe("ahead/behind label", () => {
  it("shows both counts, zero as 0, missing as 0", () => {
    expect(aheadBehindLabel(3, 2)).toBe("behind 3 · ahead 2");
    expect(aheadBehindLabel(0, 0)).toBe("behind 0 · ahead 0");
    expect(aheadBehindLabel(undefined, null)).toBe("behind 0 · ahead 0");
  });
});
