import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { actorColor, actorLabel, PresenceLayer, stageToWindow } from "../src/app/presence";

// vitest runs in node here: a minimal DOM stand-in, just what the feed touches.
class FakeEl {
  className = "";
  hidden = false;
  title = "";
  textContent = "";
  innerHTML = "";
  hovered = false;
  children: FakeEl[] = [];
  parent: FakeEl | null = null;
  private handlers: Record<string, (() => void)[]> = {};
  classList = { add: (c: string) => (this.className += ` ${c}`) };
  style: Record<string, string> & { setProperty: (k: string, v: string) => void } = { setProperty: (k: string, v: string) => ((this.style as Record<string, string>)[k] = v) } as never;
  attrs: Record<string, string> = {};
  setAttribute(k: string, v: string) {
    this.attrs[k] = v;
  }
  get lastElementChild() {
    return this.children[this.children.length - 1] ?? null;
  }
  appendChild(c: FakeEl) {
    c.parent = this;
    this.children.push(c);
    return c;
  }
  prepend(c: FakeEl) {
    c.remove();
    c.parent = this;
    this.children.unshift(c);
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this);
    this.parent = null;
  }
  addEventListener(ev: string, fn: () => void) {
    (this.handlers[ev] ||= []).push(fn);
  }
  click() {
    this.handlers.click?.forEach((f) => f());
  }
  querySelector(sel: string) {
    return this.find(sel.slice(1))[0] ?? new FakeEl(); // innerHTML children do not exist in this stand-in
  }
  matches(sel: string) {
    return sel === ":hover" && this.hovered;
  }
  find(cls: string): FakeEl[] {
    return this.children.flatMap((c) => [...(c.className.split(" ").includes(cls) ? [c] : []), ...c.find(cls)]);
  }
}

let feed: FakeEl;
let reduced = false;
let layer: PresenceLayer;
let logged = 0;
const rows = () => feed.find("act-row");
const rowText = (r: FakeEl) => r.innerHTML.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("document", { createElement: () => new FakeEl() });
  reduced = false;
  vi.stubGlobal("window", { setTimeout: (f: () => void, ms: number) => setTimeout(f, ms), matchMedia: () => ({ matches: reduced }) });
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => setTimeout(f, 16));
  feed = new FakeEl();
  feed.hidden = true;
  layer = new PresenceLayer(new FakeEl() as never, feed as never, () => ({ left: 0, top: 0 }), () => null, () => logged++);
  logged = 0;
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("activity feed", () => {
  it("has a tooltip and no chrome of its own: it is a tab of the bottom panel", () => {
    expect(feed.title).toMatch(/\S/);
    expect(feed.find("act-head")).toHaveLength(0);
    expect(feed.find("act-close")).toHaveLength(0);
  });
  it("reports each new row, not the edits that merge into one", () => {
    layer.log("agent", "added R1");
    layer.log("agent", "added R2");
    expect(logged).toBe(1);
    layer.log("you", "added C1");
    expect(logged).toBe(2);
  });
  it("never shows or hides itself", () => {
    layer.log("agent", "added R1");
    expect(feed.hidden).toBe(true);
  });
});

describe("actor labels", () => {
  it("speaks plain words", () => {
    expect(actorLabel("agent")).toBe("Agent");
    expect(actorLabel("you")).toBe("You");
    expect(actorLabel("external")).toBe("KiCad / outside");
    expect(actorLabel("Hermes")).toBe("Hermes");
  });
  it("labels rows", () => {
    layer.log("external", "moved R1");
    expect(rowText(rows()[0])).toContain("KiCad / outside");
  });
});

describe("grouping", () => {
  it("merges bursts of the same actor", () => {
    layer.log("agent", "added J1, C1 (a.kicad_sch)");
    layer.log("agent", "added C2; 5 wires (a.kicad_sch)");
    expect(rows()).toHaveLength(1);
    const t = rowText(rows()[0]);
    for (const w of ["J1", "C1", "C2", "5 wires"]) expect(t).toContain(w);
  });
  it("starts a new row for another actor or after the window", () => {
    layer.log("agent", "added J1");
    layer.log("you", "added C1");
    expect(rows()).toHaveLength(2);
    layer.log("you", "added C2");
    expect(rows()).toHaveLength(2);
    vi.advanceTimersByTime(20000);
    layer.log("you", "added C3");
    expect(rows()).toHaveLength(3);
  });
  it("holds at most 100 rows", () => {
    for (let i = 0; i < 120; i++) layer.log(i % 2 ? "agent" : "you", `added X${i}`);
    expect(rows()).toHaveLength(100);
    layer.log("agent", "added Y");
    layer.log("agent", "added Z");
    expect(rows()).toHaveLength(100);
  });
});

describe("grouping counts", () => {
  it("sums wire counts across a burst", () => {
    for (const r of ["J1", "C1", "C2", "J2"]) layer.log("agent", `added ${r} (rc_led.kicad_sch)`);
    for (let i = 0; i < 5; i++) layer.log("agent", "drew 1 wire (rc_led.kicad_sch)");
    expect(rows()).toHaveLength(1);
    expect(rowText(rows()[0])).toContain("added J1, C1, C2, J2; drew 5 wires (rc_led.kicad_sch)");
  });
  it("handles multi-part summaries joined with '; '", () => {
    layer.log("agent", "changed C1; drew 2 wires (rc_led.kicad_sch)");
    layer.log("agent", "drew 2 wires (rc_led.kicad_sch)");
    expect(rows()).toHaveLength(1);
    expect(rowText(rows()[0])).toContain("changed C1; drew 4 wires (rc_led.kicad_sch)");
    expect(rowText(rows()[0])).not.toContain("wires; drew");
  });
  it("sums tracks and merges nets", () => {
    layer.log("agent", "routed 2 tracks on GND");
    layer.log("agent", "routed 1 track on VCC");
    expect(rowText(rows()[0])).toContain("routed 3 tracks on GND, VCC");
  });
});

describe("jumping", () => {
  it("single row calls its callback", () => {
    const a = vi.fn();
    layer.log("agent", "added J1", a);
    rows()[0].click();
    expect(a).toHaveBeenCalledTimes(1);
  });
  it("grouped row calls the latest callback only", () => {
    const a = vi.fn();
    const b = vi.fn();
    layer.log("agent", "added J1", a);
    layer.log("agent", "added C1", b);
    rows()[0].click();
    expect(b).toHaveBeenCalledTimes(1);
    expect(a).not.toHaveBeenCalled();
  });
});

describe("presence pointer coordinates", () => {
  it("moves a stage-relative point by the stage's current window offset", () => {
    expect(stageToWindow([10, 20], { left: 236, top: 48 })).toEqual([246, 68]);
  });
  it("follows the stage when its offset changes (pane resized)", () => {
    expect(stageToWindow([10, 20], { left: 300, top: 48 })).toEqual([310, 68]);
  });
  it("keeps the actor color stable", () => {
    expect(actorColor("Hermes")).toBe(actorColor("Hermes"));
  });
});

describe("in-app agent pointer", () => {
  let host: FakeEl;
  let pointer: PresenceLayer;
  const strip = { left: 100, top: 10, width: 40, height: 20 };
  const pts = () => host.find("agent-pointer");
  const pos = () => pts()[0].style.transform;
  beforeEach(() => {
    host = new FakeEl();
    pointer = new PresenceLayer(host as never, feed as never, () => ({ left: 5, top: 7 }), () => null, () => undefined, () => strip);
  });
  const settle = () => vi.advanceTimersByTime(1500);

  it("starts at the agent strip on the first event, then moves to the target", () => {
    pointer.agentPointer({ at: () => [300, 200] }, "placing C1");
    expect(pos()).toBe("translate(120px, 20px)");
    settle();
    expect(pos()).toBe("translate(305px, 207px)");
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("placing C1");
  });
  it("keeps the position and only changes the tag without an exact place", () => {
    pointer.agentPointer({ at: () => [300, 200] }, "placing C1");
    settle();
    pointer.agentPointer(null, "thinking");
    settle();
    expect(pos()).toBe("translate(305px, 207px)");
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("thinking");
  });
  it("follows the projection when the view pans", () => {
    let p: [number, number] = [10, 10];
    pointer.agentPointer({ at: () => p }, "x");
    settle();
    p = [50, 60];
    settle();
    expect(pos()).toBe("translate(55px, 67px)");
  });
  it("sits on the centre of a control rectangle for off-screen places", () => {
    pointer.agentPointer({ el: () => ({ left: 200, top: 50, width: 60, height: 30 }) }, "PCB: open");
    settle();
    expect(pos()).toBe("translate(230px, 65px)");
  });
  it("stays on screen between calls and goes two seconds after the idle event", () => {
    pointer.agentPointer({ at: () => [1, 1] }, "a");
    vi.advanceTimersByTime(10000);
    expect(pts().length).toBe(1);
    pointer.agentIdle();
    vi.advanceTimersByTime(1500);
    expect(pts().length).toBe(1);
    vi.advanceTimersByTime(1000);
    expect(pts().length).toBe(0);
  });
  it("removes itself after the inactivity timeout even without an idle event", () => {
    pointer.agentPointer({ at: () => [1, 1] }, "a");
    vi.advanceTimersByTime(13000);
    expect(pts().length).toBe(1);
    vi.advanceTimersByTime(2000);
    expect(pts().length).toBe(0);
  });
  it("jumps with no glide under prefers-reduced-motion", () => {
    reduced = true;
    pointer.agentPointer({ at: () => [300, 200] }, "x");
    vi.advanceTimersByTime(40);
    expect(pos()).toBe("translate(305px, 207px)");
  });
  it("calls the tag's navigation only on click", () => {
    const go = vi.fn();
    pointer.agentPointer({ el: () => ({ left: 0, top: 0, width: 2, height: 2 }) }, "PCB: open", go);
    settle();
    expect(go).not.toHaveBeenCalled();
    pts()[0].find("agent-tag")[0].click();
    expect(go).toHaveBeenCalledTimes(1);
  });
  it("is aria-hidden, and the one cursor for everything the agent does", () => {
    pointer.agentPointer({ at: () => [1, 1] }, "x");
    pointer.setPresence([{ actor: "agent", file: "a.kicad_sch", at: [1, 1], note: "routing" }]);
    pointer.flyTo("agent", "a.kicad_sch", [5, 5], "moved R1");
    pointer.setAgentRunning(true);
    pointer.flyTo("external", "a.kicad_sch", [9, 9], "file changed"); // the agent's tools wrote the file
    pointer.flyTo("hermes", "a.kicad_sch", [9, 9], "added C2");
    vi.advanceTimersByTime(100);
    expect(pts()[0].attrs["aria-hidden"]).toBe("true");
    expect(host.find("agent-cursor").length).toBe(1);
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("added C2");
  });
  it("leaves the people of a shared session their own cursors", () => {
    pointer.agentPointer({ at: () => [1, 1] }, "x");
    pointer.setPresence([
      { actor: "Host", role: "host", file: "a.kicad_sch", at: [1, 1] },
      { actor: "Ada", role: "guest", file: "a.kicad_sch", at: [2, 2] },
    ]);
    pointer.flyTo("Ada", "a.kicad_sch", [5, 5], "moved R1");
    vi.advanceTimersByTime(100);
    expect(pts().length).toBe(1);
    expect(host.find("agent-cursor").length).toBe(3);
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("x");
  });
  it("moves the pointer only for a new post, and keeps what a click on the tag does", () => {
    const go = vi.fn();
    const post = [{ actor: "hermes", file: "a.kicad_sch", at: [1, 1] as [number, number], note: "routing" }];
    pointer.setPresence(post);
    pointer.agentPointer({ el: () => ({ left: 0, top: 0, width: 2, height: 2 }) }, "PCB: open", go);
    pointer.setPresence(post); // the same list again, as every presence event sends it
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("PCB: open");
    pointer.setPresence([{ ...post[0], note: "placing" }]);
    expect(pts()[0].find("agent-tag")[0].textContent).toBe("placing");
    pts()[0].find("agent-tag")[0].click();
    expect(go).toHaveBeenCalledTimes(1);
  });
  it("shows a save from outside as its own cursor once the turn has ended, even while the pointer fades", () => {
    pointer.agentPointer({ at: () => [1, 1] }, "x");
    pointer.agentIdle();
    pointer.flyTo("external", "a.kicad_sch", [9, 9], "saved in KiCad");
    vi.advanceTimersByTime(100);
    expect(host.find("agent-cursor").length).toBe(2);
  });
  it("starts the agent's pointer for a change of the agent, and keeps your own and outside changes apart", () => {
    pointer.flyTo("external", "a.kicad_sch", [9, 9], "saved in KiCad"); // no agent at work: an outside change
    pointer.flyTo("you", "a.kicad_sch", [3, 3], "moved R2");
    vi.advanceTimersByTime(100);
    expect(pts().length).toBe(0);
    expect(host.find("agent-cursor").length).toBe(2);
    pointer.flyTo("agent", "a.kicad_sch", [5, 5], "moved R1");
    vi.advanceTimersByTime(100);
    expect(pts().length).toBe(1);
    expect(host.find("agent-cursor").length).toBe(3);
  });
  it("styles the tag readably and the strip as a live region", () => {
    const css = readFileSync(resolve(__dirname, "../src/styles.css"), "utf8");
    expect(css).toMatch(/\.agent-pointer \.agent-tag \{[^}]*background: #1[0-9a-f]{5}/);
    expect(css).toMatch(/prefers-reduced-motion[^{]*\{[^}]*agent-pointer/);
    const html = readFileSync(resolve(__dirname, "../index.html"), "utf8");
    expect(html).toMatch(/id="agent-strip"[^>]*role="status"[^>]*aria-live="polite"/);
  });
});
