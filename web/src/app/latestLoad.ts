/** Latest-request-wins loading for a workspace. Every load() belongs to the preview/file state it was
 *  requested in; invalidate() starts a new state (preview change, file switch), and a response that
 *  arrives after that, or after a newer load, is dropped without calling apply or fail. */
export class LatestLoad {
  private gen = 0;

  /** A new preview/file state begins: responses of everything requested so far are stale. */
  invalidate(): void {
    this.gen++;
  }

  async run<T>(fetch: () => Promise<T>, apply: (v: T) => void, fail: (err: unknown) => void): Promise<void> {
    const mine = ++this.gen;
    try {
      const v = await fetch();
      if (mine === this.gen) apply(v);
    } catch (err) {
      if (mine === this.gen) fail(err);
    }
  }
}
