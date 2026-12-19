import { describe, expect, it } from "vitest";
import { RATSNEST_LAYER, layerInfo } from "../src/pcb/layerNames";

describe("friendly layer names", () => {
  const labels: [string, string][] = [
    ["F.Cu", "Front copper"], ["B.Cu", "Back copper"],
    ["F.SilkS", "Front silkscreen"], ["B.SilkS", "Back silkscreen"],
    ["F.Mask", "Front solder mask"], ["B.Mask", "Back solder mask"],
    ["Edge.Cuts", "Board outline"], ["Margin", "Edge margin"],
    ["F.CrtYd", "Front courtyard"], ["B.CrtYd", "Back courtyard"],
    ["F.Fab", "Front assembly drawing"], ["B.Fab", "Back assembly drawing"],
    ["Dwgs.User", "Drawings"], ["Cmts.User", "Comments"],
  ];
  it.each(labels)("%s -> %s with an explanation", (name, label) => {
    const i = layerInfo(name);
    expect(i.label).toBe(label);
    expect(i.explanation.length).toBeGreaterThan(10);
    expect(i.explanation.endsWith(".")).toBe(true);
  });

  it("names inner copper layers", () => {
    expect(layerInfo("In1.Cu")).toMatchObject({ label: "Inner copper 1", group: "Copper" });
    expect(layerInfo("In2.Cu").label).toBe("Inner copper 2");
    expect(layerInfo("In3.Cu").label).toBe("Inner copper 3");
    expect(layerInfo("In4.Cu")).toMatchObject({ label: "Inner copper 4", group: "Copper" });
    expect(layerInfo("In5.Cu")).toMatchObject({ label: "Inner copper 5", group: "Copper" });
    expect(layerInfo("In6.Cu")).toMatchObject({ label: "Inner copper 6", group: "Copper" });
    expect(layerInfo("In12.Cu")).toMatchObject({ label: "Inner copper 12", group: "Copper" });
  });

  it("describes the ratsnest pseudo-layer", () => {
    const i = layerInfo(RATSNEST_LAYER);
    expect(i.label).toBe("Unrouted connections");
    expect(i.group).toBe("Notes and helpers");
    expect(i.explanation).not.toBe("");
  });

  it("resolves long-form names like the short ones", () => {
    expect(layerInfo("F.Silkscreen")).toEqual(layerInfo("F.SilkS"));
    expect(layerInfo("B.Silkscreen")).toEqual(layerInfo("B.SilkS"));
    expect(layerInfo("F.Courtyard")).toEqual(layerInfo("F.CrtYd"));
    expect(layerInfo("User.Drawings")).toEqual(layerInfo("Dwgs.User"));
    expect(layerInfo("User.Comments")).toEqual(layerInfo("Cmts.User"));
  });

  it("groups layers", () => {
    expect(layerInfo("F.Cu").group).toBe("Copper");
    expect(layerInfo("B.Cu").group).toBe("Copper");
    expect(layerInfo("F.Fab").group).toBe("Front side");
    expect(layerInfo("B.Mask").group).toBe("Back side");
    expect(layerInfo("Edge.Cuts").group).toBe("Board");
    expect(layerInfo("Margin").group).toBe("Board");
    expect(layerInfo("Dwgs.User").group).toBe("Notes and helpers");
    expect(layerInfo("User.1").group).toBe("Notes and helpers");
  });

  it("falls back to the KiCad name for unknown layers", () => {
    const i = layerInfo("F.Weird");
    expect(i.label).toBe("F.Weird");
    expect(() => layerInfo("")).not.toThrow();
  });
});
