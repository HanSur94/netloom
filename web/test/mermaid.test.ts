import { describe, expect, it } from "vitest";
import { createMermaid, diagramHtml, diagramName, type MermaidLib } from "../src/app/mermaid";

function setup(opts: { loadFails?: boolean; badSrc?: string } = {}) {
  const calls = { loads: 0, inits: [] as unknown[] };
  let lib: MermaidLib | undefined;
  const mm = createMermaid({
    loadScript: async () => {
      calls.loads++;
      if (opts.loadFails) throw new Error("boom");
      lib = {
        initialize: (c) => void calls.inits.push(c),
        render: async (_id, src) => {
          if (src === opts.badSrc) throw new Error("Parse error on line 1");
          return { svg: `<svg>${src}</svg>` };
        },
      };
    },
    lib: () => lib,
  });
  return { mm, calls };
}

describe("mermaid loader", () => {
  it("loads nothing until a diagram is rendered", () => {
    const { calls } = setup();
    expect(calls.loads).toBe(0);
  });
  it("loads once for many diagrams and repeated renders, strict and without startOnLoad", async () => {
    const { mm, calls } = setup();
    await Promise.all([mm.render("a", "graph A"), mm.render("b", "graph B")]);
    await mm.render("a", "graph A");
    await mm.render("c", "graph C");
    expect(calls.loads).toBe(1);
    expect(calls.inits).toHaveLength(1);
    expect(calls.inits[0]).toMatchObject({ securityLevel: "strict", startOnLoad: false });
  });
  it("remembers a rendered diagram", async () => {
    const { mm } = setup();
    expect(mm.peek("a", "graph A")).toBeUndefined();
    await mm.render("a", "graph A");
    expect(mm.peek("a", "graph A")).toEqual({ svg: "<svg>graph A</svg>" });
  });
  it("reports a load failure per block", async () => {
    const { mm } = setup({ loadFails: true });
    const r = await mm.render("a", "graph A");
    expect("error" in r).toBe(true);
    expect(mm.peek("a", "graph A")).toBe(r);
  });
  it("a bad block fails alone", async () => {
    const { mm } = setup({ badSrc: "nonsense" });
    const bad = await mm.render("x", "nonsense");
    const good = await mm.render("y", "graph A");
    expect(bad).toEqual({ error: "Parse error on line 1" });
    expect(good).toEqual({ svg: "<svg>graph A</svg>" });
  });
});

describe("render cleanup", () => {
  it("cleans up after good and failed renders", async () => {
    const cleaned: string[] = [];
    const mm = createMermaid({
      loadScript: async () => {},
      lib: () => ({
        initialize: () => {},
        render: async (_id, src) => {
          if (src === "bad") throw new Error("x");
          return { svg: "<svg></svg>" };
        },
      }),
      cleanup: (id) => void cleaned.push(id),
    });
    await mm.render("a", "bad");
    await mm.render("b", "good");
    expect(cleaned).toHaveLength(2);
    expect(new Set(cleaned).size).toBe(2);
  });
});

describe("diagramHtml", () => {
  it("shows a German error together with the escaped source", () => {
    const html = diagramHtml({ error: "x <b>" }, "a <script> b");
    expect(html).toContain("The diagram could not be drawn");
    expect(html).toContain("a &lt;script&gt; b");
    expect(html).not.toContain("<script>");
    expect(html).toContain("<pre");
  });
  it("passes the svg through", () => {
    expect(diagramHtml({ svg: "<svg></svg>" }, "g")).toBe("<svg></svg>");
  });
});

describe("diagramName", () => {
  const at = new Date(2026, 10, 29, 9, 5, 7);
  it("takes the frontmatter title", () => {
    expect(diagramName("---\ntitle: Power Supply Overview\n---\ngraph TD\n  A-->B", at)).toBe("power-supply-overview");
    expect(diagramName('---\ntitle: "Quoted: Title"\n---\ngraph TD', at)).toBe("quoted-title");
  });
  it("takes the title directive", () => {
    expect(diagramName("gantt\n  title Release Plan 2.0\n  section A", at)).toBe("release-plan-2-0");
    expect(diagramName('pie title Pets adopted\n  "Dogs" : 3', at)).toBe("pets-adopted");
  });
  it("replaces umlauts and other special characters", () => {
    expect(diagramName("---\ntitle: Größe für Ärzte & Öl\n---\ngraph TD", at)).toBe("groesse-fuer-aerzte-oel");
  });
  it("falls back to a timestamp without a title", () => {
    expect(diagramName("graph TD\n  A-->B", at)).toBe("diagram-20261129-090507");
    expect(diagramName("---\ntitle: ???\n---\ngraph TD", at)).toBe("diagram-20261129-090507");
  });
});
