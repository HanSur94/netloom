// BoardRepo search of the projects pane, free of the DOM: the debounce, the guard against
// answers of older queries, the minimum length and the sentence for each error code.
// A hit is only ever shown as text; it is opened by its server-built `link`, unchanged.
import { ApiError } from "../api/client";
import type { BoardRepoHit, BoardRepoSearchResult } from "../api/types";

export const DEBOUNCE_MS = 300;
export const MIN_QUERY = 2;
export const IDLE_TEXT = "Type at least 2 letters to search.";
export const TOKEN_TEXT = "BoardRepo search needs a token: set NETLOOM_BOARDREPO_TOKEN";

export type SearchState =
  | { kind: "idle" }
  | { kind: "searching" }
  | { kind: "hits"; hits: BoardRepoHit[] }
  | { kind: "empty" }
  | { kind: "web_off" }
  | { kind: "error"; text: string };

/** One readable sentence for an error code of the search. The raw code is never shown. */
export function searchErrorText(code: string | undefined): string {
  switch (code) {
    case "unauthorized":
      return TOKEN_TEXT;
    case "unsupported":
      return "This server cannot search BoardRepo. Paste a link below instead.";
    case "bad_query":
      return "BoardRepo could not use that search. Try other words.";
    default:
      return "BoardRepo search failed. Check your connection and try again.";
  }
}

export class BoardRepoSearch {
  state: SearchState = { kind: "idle" };
  private timer: ReturnType<typeof setTimeout> | null = null;
  private seq = 0;
  private query = "";
  private webOn: boolean | null = null;

  constructor(
    private search: (query: string) => Promise<BoardRepoSearchResult>,
    private onChange: (s: SearchState) => void,
  ) {}

  /** Web access as the settings say (null: unknown, the server decides). */
  setWeb(on: boolean | null): void {
    if (on === this.webOn) return;
    this.webOn = on;
    if (on === false) {
      this.cancel();
      this.set({ kind: "web_off" });
    } else if (this.state.kind === "web_off") {
      this.set({ kind: "idle" });
      if (this.query.length >= MIN_QUERY) this.schedule();
    }
  }

  /** The text of the field changed: search once, 300 ms after the last change. */
  input(text: string): void {
    if (this.prepare(text)) this.schedule();
  }

  /** Enter: search now and drop the pending timer. */
  submit(text: string): void {
    if (this.prepare(text)) void this.run();
  }

  /** Stop what is pending; true when the text is a query to send. */
  private prepare(text: string): boolean {
    this.query = text.trim();
    this.cancel();
    if (this.webOn === false) this.set({ kind: "web_off" });
    else if (this.query.length < MIN_QUERY) this.set({ kind: "idle" });
    else return true;
    return false;
  }

  private schedule(): void {
    this.timer = setTimeout(() => { this.timer = null; void this.run(); }, DEBOUNCE_MS);
  }

  /** Stop the timer and drop the answer of any search still running. */
  private cancel(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.seq++;
  }

  private set(s: SearchState): void {
    this.state = s;
    this.onChange(s);
  }

  private async run(): Promise<void> {
    const mine = ++this.seq;
    this.set({ kind: "searching" });
    let next: SearchState;
    try {
      const r = await this.search(this.query);
      next = Array.isArray(r.hits) && r.hits.length ? { kind: "hits", hits: r.hits } : { kind: "empty" };
    } catch (err) {
      const code = err instanceof ApiError ? err.code : undefined;
      next = code === "web_disabled" || code === "web_off" ? { kind: "web_off" } : { kind: "error", text: searchErrorText(code) };
    }
    if (mine === this.seq) this.set(next);
  }
}
