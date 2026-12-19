import { describe, expect, it } from "vitest";
import {
  acceptBody, cardProblem, createFailed, draftFailed, draftReady, fullPath, needsCard, promptTarget, proposalCard, turnRunning, setDescription, setFolder, setName,
} from "../src/app/projectCard";

const draft = { name: "rc-filter", folder: "rc-filter", description: "A low-pass.", base: "/home/me/projects" };

describe("when the card is shown", () => {
  it("only when the viewer's folder holds no design files", () => {
    expect(needsCard([])).toBe(true);
    expect(needsCard([{ path: "a.kicad_sch", kind: "sch", rev: "1" }])).toBe(false);
  });
});

describe("card from a draft", () => {
  it("prefills the fields, keeps the prompt and shows the full path", () => {
    const c = draftReady("make a filter", draft);
    expect([c.name, c.folder, c.description, c.prompt]).toEqual(["rc-filter", "rc-filter", "A low-pass.", "make a filter"]);
    expect(fullPath(c)).toBe("/home/me/projects/rc-filter");
    expect(cardProblem(c)).toBeNull();
  });

  it("the full path follows the folder field", () => {
    const c = setFolder(draftReady("p", draft), "other");
    expect(fullPath(c)).toBe("/home/me/projects/other");
  });

  it("the folder follows the name until it was edited by hand", () => {
    let c = setName(draftReady("p", draft), "new_name");
    expect(c.folder).toBe("new_name");
    c = setFolder(c, "mine");
    c = setName(c, "third");
    expect(c.folder).toBe("mine");
    expect(c.name).toBe("third");
  });
});

describe("validation", () => {
  const ok = draftReady("p", draft);
  it("rejects names outside [A-Za-z0-9._-]{1,64}", () => {
    for (const bad of ["", "a b", "ä", "x".repeat(65), "a/b"]) expect(cardProblem(setName(ok, bad))).toMatch(/name/i);
    expect(cardProblem(setName(ok, "x".repeat(64)))).toBeNull();
  });
  it("rejects an empty folder or one with a path separator", () => {
    for (const bad of ["", "a/b", "a\\b"]) expect(cardProblem(setFolder(ok, bad))).toMatch(/folder/i);
  });
});

describe("accept payload", () => {
  it("sends the edited name and folder and edited description with the original prompt as the text", () => {
    let c = draftReady("original prompt", draft);
    c = setDescription(setFolder(setName(c, "edited"), "edited-dir"), "changed text");
    expect(acceptBody(c)).toEqual({ name: "edited", folder: "edited-dir", description: "changed text", prompt: "original prompt" });
  });
});

describe("failures", () => {
  it("a failed draft leaves an editable card with empty fields and an error", () => {
    const c = draftFailed("my prompt", "no LLM backend configured");
    expect(c.draftError).toBe("no LLM backend configured");
    expect([c.name, c.folder]).toEqual(["", ""]);
    expect(c.prompt).toBe("my prompt");
    const filled = setName(c, "abc");
    expect(filled.folder).toBe("abc");
    expect(cardProblem(filled)).toBeNull();
    expect(fullPath(c)).toBe("");
  });
  it("a failed create keeps the values and shows the server's reason", () => {
    const c = createFailed(setName(draftReady("p", draft), "keep"), "folder already exists and is not empty");
    expect(c.createError).toBe("folder already exists and is not empty");
    expect(c.name).toBe("keep");
    expect(setName(c, "keep2").createError).toBe("");
  });
});

describe("prompt target with a project open", () => {
  it("defaults to the open project", () => {
    expect(promptTarget(null, "")).toBe("open");
    expect(promptTarget(null, "Add a power LED")).toBe("open");
    expect(promptTarget(null, "a new project would be nice")).toBe("open");
  });
  it("defaults to a new project when the prompt starts with 'New project'", () => {
    for (const t of ["New project", "new project: an RC filter", "  NEW PROJECT an RC filter", "New project:"]) expect(promptTarget(null, t)).toBe("new");
    expect(promptTarget(null, "New projects are great")).toBe("open");
  });
  it("an explicit choice wins over typing", () => {
    expect(promptTarget("open", "New project: x")).toBe("open");
    expect(promptTarget("new", "Add an LED")).toBe("new");
  });
});

describe("the chat's card for the agent's proposal", () => {
  const proposal = { id: "ab12", name: "rc-filter", folder: "rc_dir", description: "A low-pass.", base: "/home/me/projects", prompt: "Draw the filter" };
  it("prefills the fields from the proposal and keeps its prompt for accept", () => {
    const c = proposalCard(proposal);
    expect([c.name, c.folder, c.description]).toEqual(["rc-filter", "rc_dir", "A low-pass."]);
    expect(fullPath(c)).toBe("/home/me/projects/rc_dir");
    expect(acceptBody(setName(c, "other"))).toEqual({ name: "other", folder: "rc_dir", description: "A low-pass.", prompt: "Draw the filter" });
  });
  it("bad names and folders keep accept disabled (the same cardProblem as the welcome card)", () => {
    for (const bad of ["a/b", "..", "/abs", ".hidden", ""]) expect(cardProblem(setFolder(proposalCard(proposal), bad))).not.toBeNull();
    for (const bad of ["a/b", "..", "/abs", ""]) expect(cardProblem(setName(proposalCard(proposal), bad))).not.toBeNull();
  });
  it("a running or queued turn of the project blocks the create", () => {
    expect(turnRunning({})).toBe(false);
    expect(turnRunning({ busy: false, turns: {} })).toBe(false);
    expect(turnRunning({ busy: true })).toBe(true);
    expect(turnRunning({ turns: { other: "queued" } })).toBe(true);
  });
});
