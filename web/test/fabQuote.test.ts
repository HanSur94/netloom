import { describe, expect, it } from "vitest";
import { FabQuoteFlow, oshparkDialogHtml, quoteAvailability, zipName } from "../src/app/fabQuote";
import type { FabPackage } from "../src/api/client";

const pkg = { ok: true, board: "a.kicad_pcb", zip: "fab/a-fab.zip", quote_url: "https://fab.example/quote" };
const ready = { ok: true, zip: "fab/a-fab.zip", name: "a-fab.zip", url: "https://fab.example/quote" };

describe("fab quote availability", () => {
  it("is ready when the ZIP exists and a URL is set", () => {
    expect(quoteAvailability(pkg)).toEqual(ready);
  });
  it("says to generate the fab package first when there is no ZIP", () => {
    const a = quoteAvailability({ ...pkg, zip: null });
    expect(a.ok).toBe(false);
    expect(!a.ok && a.reason).toMatch(/generate the fab package first/i);
  });
  it("points to Settings when no URL is set", () => {
    const a = quoteAvailability({ ...pkg, quote_url: "" });
    expect(!a.ok && a.reason).toMatch(/Settings/);
  });
  it("is unavailable before the state is known", () => {
    expect(quoteAvailability(null).ok).toBe(false);
  });
  it("takes the file name from the path", () => {
    expect(zipName("fab/x-fab.zip")).toBe("x-fab.zip");
  });
});

function flow(opts: { fail?: string } = {}) {
  const sent: (string | undefined)[] = [];
  const toasts: [string, boolean][] = [];
  const f = new FabQuoteFlow({
    board: () => "a.kicad_pcb",
    load: async () => pkg,
    send: async (file) => {
      sent.push(file);
      if (opts.fail) throw new Error(opts.fail);
      return { ok: true, revealed: "fab/a-fab.zip", opened: "https://fab.example/quote" };
    },
    upload: async () => { throw new Error("must not upload"); },
    toast: (t, bad = false) => void toasts.push([t, bad]),
  });
  return { f, sent, toasts };
}

describe("fab quote flow", () => {
  it("refreshing sends nothing", async () => {
    const { f, sent } = flow();
    await f.refresh();
    expect(sent).toEqual([]);
  });
  it("asking opens the confirmation but sends nothing; cancel closes it", async () => {
    const { f, sent } = flow();
    await f.refresh();
    expect(f.ask()).toEqual(ready);
    expect(f.pending).toBe(true);
    f.cancel();
    expect(f.pending).toBe(false);
    expect(sent).toEqual([]);
  });
  it("does not open the confirmation when unavailable", () => {
    const { f } = flow();
    expect(f.ask()).toBeNull();
    expect(f.pending).toBe(false);
  });
  it("confirming sends exactly one request, acknowledges and closes", async () => {
    const { f, sent, toasts } = flow();
    await f.refresh();
    f.ask();
    await Promise.all([f.confirm(), f.confirm()]);
    expect(sent).toEqual(["a.kicad_pcb"]);
    expect(f.pending).toBe(false);
    expect(toasts).toHaveLength(1);
    expect(toasts[0][1]).toBe(false);
  });
  it("shows a server error as a bad toast and closes the dialog", async () => {
    const { f, toasts } = flow({ fail: "no Finder" });
    await f.refresh();
    f.ask();
    await f.confirm();
    expect(f.pending).toBe(false);
    expect(toasts).toEqual([["fab hand-off: no Finder", true]]);
  });
  it("confirm without a prior ask sends nothing", async () => {
    const { f, sent } = flow();
    await f.refresh();
    await f.confirm();
    expect(sent).toEqual([]);
  });
});

// ---- OSH Park ---------------------------------------------------------------- //

const est = { width_mm: 30, height_mm: 18, area_in2: 0.84, layers: 2, price: 4.19, per: 3, reason: null };
const opkg = { ...pkg, quote_url: "", fab_choice: "oshpark" as const, oshpark: est };

function oflow(opts: { fail?: string; pkg?: FabPackage } = {}) {
  const uploads: string[] = [];
  const sends: string[] = [];
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const f = new FabQuoteFlow({
    board: () => "a.kicad_pcb",
    load: async () => opts.pkg ?? opkg,
    send: async (file) => { sends.push(file); return { ok: true, revealed: "fab/a-fab.zip", opened: "" }; },
    upload: async (file) => {
      uploads.push(file);
      await gate;
      if (opts.fail) throw new Error(opts.fail);
      return { ok: true, url: "https://oshpark.com/projects/abc" };
    },
    toast: () => {},
  });
  return { f, uploads, sends, release };
}

describe("OSH Park availability", () => {
  it("needs no quote URL", () => {
    expect(quoteAvailability(opkg).ok).toBe(true);
  });
  it("is disabled with the reason to generate the fab package first without a ZIP", () => {
    const a = quoteAvailability({ ...opkg, zip: null });
    expect(!a.ok && a.reason).toMatch(/generate the fab package first/i);
  });
});

describe("OSH Park dialog html", () => {
  it("shows the estimate for rc_led and the upload confirm", async () => {
    const { f } = oflow();
    await f.refresh();
    f.ask();
    const h = oshparkDialogHtml(f.view());
    expect(h).toContain("30 × 18 mm");
    expect(h).toContain("0.84 in²");
    expect(h).toContain("2 layers");
    expect(h).toContain("$4.19");
    expect(h).toContain("per 3 boards");
    expect(h).toContain("estimate from published prices");
    expect(h).toContain("will be sent to OSH Park");
    expect(h).toContain("a-fab.zip");
    expect(h).toMatch(/no fab audit/);
    expect(h).toContain("Netloom's own DRC is the check");
    expect(h).toContain('data-act="confirm"');
    expect(h).not.toContain("Open on OSH Park");
  });
  it("says there is no price for a layer count without one, and shows no amount", async () => {
    const six = { ...est, layers: 6, price: null, reason: "OSH Park has no price for 6 copper layers (2 or 4 only)" };
    const { f } = oflow({ pkg: { ...opkg, oshpark: six } });
    await f.refresh();
    f.ask();
    const h = oshparkDialogHtml(f.view());
    expect(h).toContain("No OSH Park price for 6 layers");
    expect(h).not.toMatch(/\$\d/);
  });
});

describe("OSH Park upload flow", () => {
  it("asking and cancelling send nothing", async () => {
    const { f, uploads, sends } = oflow();
    await f.refresh();
    f.ask();
    f.cancel();
    expect(uploads).toEqual([]);
    expect(sends).toEqual([]);
  });
  it("confirm uploads once, double click included, never calls the quote hand-off", async () => {
    const { f, uploads, sends, release } = oflow();
    await f.refresh();
    f.ask();
    const a = f.confirm();
    const b = f.confirm();
    expect(f.view().phase).toBe("uploading");
    release();
    await Promise.all([a, b]);
    expect(uploads).toEqual(["a.kicad_pcb"]);
    expect(sends).toEqual([]);
  });
  it("uploading cannot be cancelled", async () => {
    const { f, release } = oflow();
    await f.refresh();
    f.ask();
    const p = f.confirm();
    expect(f.cancel()).toBe(false);
    expect(f.view().phase).toBe("uploading");
    expect(oshparkDialogHtml(f.view())).toContain("Uploading…");
    release();
    await p;
  });
  it("success shows the Open on OSH Park link to the returned url in a new tab", async () => {
    const { f, release } = oflow();
    await f.refresh();
    f.ask();
    const p = f.confirm();
    release();
    await p;
    const h = oshparkDialogHtml(f.view());
    expect(f.view().phase).toBe("done");
    expect(h).toContain('href="https://oshpark.com/projects/abc"');
    expect(h).toContain('target="_blank"');
    expect(h).toContain('rel="noopener noreferrer"');
    expect(h).toContain("Open on OSH Park");
  });
  it("an error shows the server's message and no link", async () => {
    const { f, release } = oflow({ fail: "OSH Park did not answer within 60 seconds <b>" });
    await f.refresh();
    f.ask();
    const p = f.confirm();
    release();
    await p;
    const h = oshparkDialogHtml(f.view());
    expect(f.view().phase).toBe("failed");
    expect(h).toContain("OSH Park did not answer within 60 seconds &lt;b&gt;");
    expect(h).toContain("Nothing was opened");
    expect(h).not.toContain("Open on OSH Park");
    expect(h).not.toContain("<a ");
    expect(h).toContain("Upload again");
  });
  it("with fab choice other the flow still hands off and never uploads", async () => {
    const { f, uploads, sends, release } = oflow({ pkg: { ...opkg, fab_choice: "other", quote_url: "https://fab.example/quote" } });
    release();
    await f.refresh();
    f.ask();
    await f.confirm();
    expect(uploads).toEqual([]);
    expect(sends).toEqual(["a.kicad_pcb"]);
  });
});
