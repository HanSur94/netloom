// Board point -> pixel in the 3D view (pure maths, no renderer).
import * as THREE from "three";

/** World point (export coordinates, metres) -> pixel in a w x h viewport, or null
 * when it lies behind the camera (or beyond its far plane). */
export function projectToViewport(camera: THREE.Camera, world: THREE.Vector3, w: number, h: number): [number, number] | null {
  camera.updateMatrixWorld();
  const v = world.clone().applyMatrix4(camera.matrixWorldInverse);
  if (v.z >= 0) return null; // the camera looks down -Z: z >= 0 is behind it
  v.applyMatrix4(camera.projectionMatrix);
  if (!Number.isFinite(v.x) || !Number.isFinite(v.y) || v.z > 1) return null;
  return [((v.x + 1) / 2) * w, ((1 - v.y) / 2) * h];
}

/** Board mm (x, y) at export height `height` (metres) -> world point. */
export const boardToWorld = (x: number, y: number, height: number): THREE.Vector3 => new THREE.Vector3(x / 1000, height, y / 1000);
