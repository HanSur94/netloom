/** The document a workspace had open before a read-only preview, kept so ending the preview
 *  puts it back without a request. A change to that file while the preview was up marks it stale. */
export class LiveDoc<D> {
  private doc: D | null = null;
  private stale = false;
  private file = "";

  /** A preview starts (call only when none is showing yet). */
  save(doc: D | null, file: string): void {
    this.doc = doc;
    this.file = file;
    this.stale = false;
  }

  /** The file `file` changed on the server while the preview was showing. */
  changed(file: string): void {
    if (file === this.file) this.stale = true;
  }

  /** The preview ends: the kept document when it is still current, else null (reload). */
  restore(): D | null {
    const d = this.stale ? null : this.doc;
    this.doc = null;
    return d;
  }
}
