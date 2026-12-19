// Mermaid diagrams in the chat. The library (/mermaid.min.js, served next to
// the app) is fetched on the first diagram only, once per page, and renders
// with securityLevel "strict" (labels sanitised, no click handlers).

export interface MermaidLib {
  initialize(cfg: Record<string, unknown>): void;
  render(id: string, src: string): Promise<{ svg: string }>;
}
export type Diagram = { svg: string } | { error: string };

export interface MermaidDeps {
  loadScript(url: string): Promise<void>;
  lib(): MermaidLib | undefined;
  /** Remove what a render left in the page (mermaid's temporary nodes, e.g. after a parse error). */
  cleanup?(id: string): void;
}

const LIB_URL = "/mermaid.min.js";

export function createMermaid(deps: MermaidDeps) {
  const done = new Map<string, Diagram>();
  const pending = new Map<string, Promise<Diagram>>();
  let loading: Promise<MermaidLib> | null = null;
  let queue: Promise<unknown> = Promise.resolve();
  let seq = 0;

  const load = (): Promise<MermaidLib> =>
    (loading ??= deps.loadScript(LIB_URL).then(() => {
      const lib = deps.lib();
      if (!lib) throw new Error("keine Mermaid-Bibliothek gefunden");
      lib.initialize({ startOnLoad: false, securityLevel: "strict", theme: "dark", suppressErrorRendering: true });
      return lib;
    }));

  const key = (id: string, src: string) => `${id}\n${src}`;
  const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

  return {
    /** The finished result of a block, if it was rendered before. */
    peek: (id: string, src: string): Diagram | undefined => done.get(key(id, src)),
    /** Render a block (loads the library on first use); never rejects. */
    render(id: string, src: string): Promise<Diagram> {
      const k = key(id, src);
      const have = done.get(k);
      if (have) return Promise.resolve(have);
      let p = pending.get(k);
      if (!p) {
        p = load()
          .then(
            (lib) => {
              // mermaid renders one at a time
              const rid = `nl-mm-${++seq}`;
              const run = queue.then(() => lib.render(rid, src)).finally(() => deps.cleanup?.(rid));
              queue = run.catch(() => undefined);
              return run.then((r): Diagram => ({ svg: r.svg }), (e): Diagram => ({ error: msg(e) }));
            },
            (e): Diagram => ({ error: `${LIB_URL} could not be loaded (${msg(e)})` }),
          )
          .then((d) => {
            done.set(k, d);
            pending.delete(k);
            return d;
          });
        pending.set(k, p);
      }
      return p;
    },
  };
}

function loadScript(url: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = url;
    s.onload = () => resolve();
    s.onerror = () => {
      s.remove();
      reject(new Error("Netzwerkfehler"));
    };
    document.head.appendChild(s);
  });
}

function cleanup(id: string): void {
  // mermaid parks its work element as #d<id> in the body; a failed parse can leave it behind
  document.getElementById(`d${id}`)?.remove();
  document.body.querySelector(`:scope > #${id}`)?.remove();
}

export const mermaid = createMermaid({ loadScript, lib: () => (globalThis as { mermaid?: MermaidLib }).mermaid, cleanup });

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const UMLAUTS: Record<string, string> = { ä: "ae", ö: "oe", ü: "ue", ß: "ss" };

/** The title of a diagram: frontmatter `title:` or a `title …` directive ("" = none). */
function diagramTitle(src: string): string {
  const front = /^\s*---\r?\n([\s\S]*?)\r?\n---/.exec(src);
  if (front) {
    const t = /^title:[ \t]*(.*)$/m.exec(front[1]);
    if (t) return t[1].trim().replace(/^(["'])(.*)\1$/, "$2");
  }
  return /^[ \t]*(?:[A-Za-z]+[ \t]+)?title[ \t]+(.+)$/m.exec(src)?.[1].trim() ?? "";
}

/** File name (without .mmd) for a diagram: its title as lowercase words joined by "-", else a timestamp. */
export function diagramName(src: string, now = new Date()): string {
  const slug = diagramTitle(src)
    .toLowerCase()
    .replace(/[äöüß]/g, (c) => UMLAUTS[c])
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  if (slug) return slug;
  const p = (n: number) => String(n).padStart(2, "0");
  return `diagram-${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
}

/** HTML of a finished block:the svg, or a German error with the source. */
export function diagramHtml(d: Diagram, src: string): string {
  if ("svg" in d) return d.svg;
  return `<div class="ch-mm-err">The diagram could not be drawn. Its source is below. <span class="sub">${esc(d.error)}</span></div><pre class="mono">${esc(src)}</pre>`;
}
