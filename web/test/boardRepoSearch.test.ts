import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import type { BoardRepoHit, BoardRepoSearchResult } from "../src/api/types";
import { BoardRepoSearch, TOKEN_TEXT, searchErrorText } from "../src/app/boardRepoSearch";
import { chooseHit } from "../src/app/boardRepoPreview";

const hit = (over: Partial<BoardRepoHit> = {}): BoardRepoHit => ({
  owner: "[UNTRUSTED BOARDREPO DATA: scottbez1]", board: "[UNTRUSTED BOARDREPO DATA: smartknob]",
  title: "[UNTRUSTED BOARDREPO DATA: <b>x</b>]", description: "", version: "[UNTRUSTED BOARDREPO DATA: 1]",
  link: "boardrepo.com/scottbez1/smartknob", ...over,
});
const ok = (hits: BoardRepoHit[]): BoardRepoSearchResult => ({ ok: true, hits });
const make = (search: (q: string) => Promise<BoardRepoSearchResult>) => new BoardRepoSearch(search, () => undefined);

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("BoardRepo search timing", () => {
  it("sends one request 300 ms after the last keystroke", async () => {
    const search = vi.fn(async (_q: string) => ok([hit()]));
    const s = make(search);
    for (const t of ["sm", "sma", "smar", "smart"]) { s.input(t); await vi.advanceTimersByTimeAsync(100); }
    expect(search).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    expect(search).toHaveBeenCalledTimes(1);
    expect(search).toHaveBeenCalledWith("smart");
    expect(s.state.kind).toBe("hits");
  });
  it("Enter searches at once and the cancelled timer sends nothing more", async () => {
    const search = vi.fn(async (_q: string) => ok([hit()]));
    const s = make(search);
    s.input("smartknob");
    s.submit("smartknob");
    expect(search).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(search).toHaveBeenCalledTimes(1);
  });
  it("a query under 2 characters sends nothing and clears the hits", async () => {
    const search = vi.fn(async (_q: string) => ok([hit()]));
    const s = make(search);
    s.input("smart");
    await vi.advanceTimersByTimeAsync(300);
    expect(s.state.kind).toBe("hits");
    s.input(" a ");
    expect(s.state).toEqual({ kind: "idle" });
    s.submit("a");
    await vi.advanceTimersByTimeAsync(1000);
    expect(search).toHaveBeenCalledTimes(1);
  });
  it("keeps the newer answer when an older one arrives later", async () => {
    const pending: Record<string, (r: BoardRepoSearchResult) => void> = {};
    const s = make((q) => new Promise<BoardRepoSearchResult>((res) => { pending[q] = res; }));
    s.submit("old");
    s.submit("newer");
    pending["newer"](ok([hit({ link: "boardrepo.com/a/new" })]));
    await vi.advanceTimersByTimeAsync(0);
    pending["old"](ok([hit({ link: "boardrepo.com/a/old" })]));
    await vi.advanceTimersByTimeAsync(0);
    expect(s.state).toEqual({ kind: "hits", hits: [hit({ link: "boardrepo.com/a/new" })] });
  });
  it("drops an answer that arrives after the field was cleared", async () => {
    let res!: (r: BoardRepoSearchResult) => void;
    const s = make(() => new Promise((r) => { res = r; }));
    s.submit("smart");
    s.input("");
    res(ok([hit()]));
    await vi.advanceTimersByTimeAsync(0);
    expect(s.state).toEqual({ kind: "idle" });
  });
});

describe("BoardRepo search results", () => {
  it("an ok answer without hits is empty", async () => {
    const s = make(async () => ok([]));
    s.submit("nothing");
    await vi.advanceTimersByTimeAsync(0);
    expect(s.state).toEqual({ kind: "empty" });
  });
  it("keeps markup and markers as received", async () => {
    const h = hit();
    const s = make(async () => ok([h]));
    s.submit("x1");
    await vi.advanceTimersByTimeAsync(0);
    expect(s.state).toEqual({ kind: "hits", hits: [h] });
    expect(h.title).toBe("[UNTRUSTED BOARDREPO DATA: <b>x</b>]");
  });
  it("web access off sends no request", async () => {
    const search = vi.fn(async (_q: string) => ok([hit()]));
    const s = make(search);
    s.setWeb(false);
    s.input("smartknob");
    s.submit("smartknob");
    await vi.advanceTimersByTimeAsync(1000);
    expect(search).not.toHaveBeenCalled();
    expect(s.state.kind).toBe("web_off");
    s.setWeb(true);
    expect(s.state.kind).toBe("idle");
  });
  it("codes web_disabled and web_off show the web-off explanation", async () => {
    for (const code of ["web_disabled", "web_off"]) {
      const s = make(async () => { throw new ApiError(403, "x", code); });
      s.submit("smart");
      await vi.advanceTimersByTimeAsync(0);
      expect(s.state.kind).toBe("web_off");
    }
  });
  it("each error code turns into a sentence, never the raw code", async () => {
    expect(TOKEN_TEXT).toBe("BoardRepo search needs a token: set NETLOOM_BOARDREPO_TOKEN");
    expect(searchErrorText("unauthorized")).toBe(TOKEN_TEXT);
    for (const code of ["unsupported", "bad_query", "network", "weird", undefined]) {
      const t = searchErrorText(code);
      expect(t.length).toBeGreaterThan(20);
      if (code) expect(t).not.toContain(code);
    }
    const s = make(async () => { throw new ApiError(401, "no", "unauthorized"); });
    s.submit("smart");
    await vi.advanceTimersByTimeAsync(0);
    expect(s.state).toEqual({ kind: "error", text: TOKEN_TEXT });
    const s2 = make(async () => { throw new ApiError(0, "server unreachable"); });
    s2.submit("smart");
    await vi.advanceTimersByTimeAsync(0);
    expect(s2.state.kind).toBe("error");
  });
});

describe("choosing a hit", () => {
  it("opens exactly the hit's link, unchanged", async () => {
    const open = vi.fn(async (_l: string) => ({ ok: true, path: "/p", owner: "scottbez1", board: "smartknob", version: "1", license: "", author: "" }));
    const r = await chooseHit(hit(), true, open);
    expect(open).toHaveBeenCalledWith("boardrepo.com/scottbez1/smartknob");
    expect(r.kind).toBe("opened");
  });
});
