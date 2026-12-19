import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { boardToWorld, projectToViewport } from "../src/board3d/project";

function cam(pos: [number, number, number], target: [number, number, number]): THREE.PerspectiveCamera {
  const c = new THREE.PerspectiveCamera(35, 2, 0.01, 10);
  c.position.set(...pos);
  c.lookAt(...target);
  c.updateMatrixWorld();
  return c;
}

describe("projectToViewport", () => {
  const target = boardToWorld(50, 30, 0);
  it("puts the look-at target at the viewport centre", () => {
    const p = projectToViewport(cam([0.2, 0.3, 0.4], [0.05, 0, 0.03]), target, 800, 400)!;
    expect(p[0]).toBeCloseTo(400, 3);
    expect(p[1]).toBeCloseTo(200, 3);
  });
  it("changes when the camera moves", () => {
    const a = projectToViewport(cam([0.2, 0.3, 0.4], [0.05, 0, 0.03]), target, 800, 400)!;
    const b = projectToViewport(cam([0.2, 0.3, 0.4], [0, 0, 0]), target, 800, 400)!;
    expect(Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1])).toBeGreaterThan(10);
  });
  it("returns null behind the camera", () => {
    expect(projectToViewport(cam([0.2, 0.3, 0.4], [0.05, 0, 0.03]), new THREE.Vector3(0.4, 0.6, 0.8), 800, 400)).toBeNull();
  });
});
