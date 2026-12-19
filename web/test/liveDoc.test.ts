import { describe, expect, it } from "vitest";
import { LiveDoc } from "../src/app/liveDoc";

describe("LiveDoc", () => {
  it("gives back the saved document so ending a preview needs no request", () => {
    const l = new LiveDoc<{ n: number }>();
    const d = { n: 1 };
    l.save(d, "a.kicad_sch");
    expect(l.restore()).toBe(d);
    expect(l.restore()).toBeNull();
  });
  it("asks for a reload when the file changed during the preview", () => {
    const l = new LiveDoc<{ n: number }>();
    l.save({ n: 1 }, "a.kicad_sch");
    l.changed("a.kicad_sch");
    expect(l.restore()).toBeNull();
  });
  it("ignores changes to other files", () => {
    const l = new LiveDoc<{ n: number }>();
    const d = { n: 1 };
    l.save(d, "a.kicad_sch");
    l.changed("b.kicad_sch");
    expect(l.restore()).toBe(d);
  });
  it("nothing saved means reload", () => {
    const l = new LiveDoc<{ n: number }>();
    l.save(null, "");
    expect(l.restore()).toBeNull();
  });
});
