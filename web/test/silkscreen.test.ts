import * as THREE from "three";
import { describe, expect, it } from "vitest";
import { applySilkscreenOffset } from "../src/board3d/silkscreen";

function mesh(name: string, matName: string, mat?: THREE.Material) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), mat ?? new THREE.MeshStandardMaterial({ name: matName }));
  m.name = name;
  return m;
}

describe("applySilkscreenOffset", () => {
  const build = () => {
    const root = new THREE.Group();
    const shared = new THREE.MeshStandardMaterial({ name: "F.Silkscreen" });
    const parts = {
      fSilk: mesh("F_Silkscreen", "F.Silkscreen", shared),
      fSilk2: mesh("F_Silkscreen_2", "F.Silkscreen", shared),
      bSilk: mesh("B_Silkscreen", "B.Silkscreen"),
      fMask: mesh("F_Mask", "F.Mask"),
      bMask: mesh("B_Mask", "B.Mask"),
      copper: mesh("F_Cu", "copper"),
      board: mesh("Board", "board"),
      part: mesh("R1", "plastic"),
    };
    Object.values(parts).forEach((p) => root.add(p));
    return { root, parts };
  };

  it("pulls silkscreen towards the camera", () => {
    const { root, parts } = build();
    applySilkscreenOffset(root);
    for (const p of [parts.fSilk, parts.fSilk2, parts.bSilk]) {
      const m = p.material as THREE.Material;
      expect(m.polygonOffset).toBe(true);
      expect(m.polygonOffsetFactor).toBeLessThan(0);
      expect(m.polygonOffsetUnits).toBeLessThan(0);
    }
  });

  it("leaves mask, copper, board and parts alone", () => {
    const { root, parts } = build();
    applySilkscreenOffset(root);
    for (const p of [parts.fMask, parts.bMask, parts.copper, parts.board, parts.part]) {
      expect((p.material as THREE.Material).polygonOffset).toBe(false);
    }
  });

  it("is idempotent and does not touch geometry", () => {
    const { root, parts } = build();
    const before = Array.from(parts.fSilk.geometry.attributes.position.array);
    applySilkscreenOffset(root);
    const f = (parts.fSilk.material as THREE.Material).polygonOffsetFactor;
    applySilkscreenOffset(root);
    expect((parts.fSilk.material as THREE.Material).polygonOffsetFactor).toBe(f);
    expect(Array.from(parts.fSilk.geometry.attributes.position.array)).toEqual(before);
  });

  it("matches by mesh name when the material is unnamed", () => {
    const root = new THREE.Group();
    const m = mesh("B_Silkscreen", "");
    root.add(m);
    applySilkscreenOffset(root);
    expect((m.material as THREE.Material).polygonOffset).toBe(true);
  });
});
