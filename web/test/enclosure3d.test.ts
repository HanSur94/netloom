import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { EnclosureSlot } from "../src/board3d/enclosure3d";

const model = () => {
  const g = new THREE.Group();
  g.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial()));
  return g;
};

describe("EnclosureSlot", () => {
  it("holds at most one enclosure: a new one replaces the old", () => {
    const parent = new THREE.Group();
    const slot = new EnclosureSlot(parent);
    const a = model();
    slot.set(a);
    const b = model();
    slot.set(b);
    expect(parent.children).toHaveLength(1);
    expect(parent.children[0].children[0]).toBe(b);
    expect(parent.getObjectByName("enclosure")).toBe(parent.children[0]);
    expect(a.parent?.parent).toBeNull();   // the old holder left the scene
  });
  it("clears the scene with null", () => {
    const parent = new THREE.Group();
    const slot = new EnclosureSlot(parent);
    slot.set(model());
    slot.set(null);
    expect(parent.children).toHaveLength(0);
    expect(slot.has).toBe(false);
  });
  it("puts the plan's y on the scene's +z, translucent", () => {
    const parent = new THREE.Group();
    const slot = new EnclosureSlot(parent);
    slot.set(model());
    const holder = parent.children[0];
    expect(holder.scale.z).toBe(-1);
    let mesh: THREE.Mesh | undefined;
    holder.traverse((o) => { if (o instanceof THREE.Mesh) mesh = o; });
    const mat = mesh!.material as THREE.MeshStandardMaterial;
    expect(mat.transparent).toBe(true);
    expect(mat.opacity).toBeLessThan(0.5);
    expect(mat.side).toBe(THREE.DoubleSide);
  });
});
