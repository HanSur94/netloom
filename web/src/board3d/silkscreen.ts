// Silkscreen depth bias for the loaded board glTF. Pure three.js (no DOM, no renderer), so it can be tested.
//
// KiCad's export lays the silkscreen on the solder mask at (almost) the same height; with a plain depth
// test the two z-fight. A negative polygonOffset on the silkscreen material pulls it towards the camera
// without touching any geometry.
import * as THREE from "three";

export const SILK_OFFSET_FACTOR = -4;
export const SILK_OFFSET_UNITS = -4;

const SILK = /silk/i;

/** True when the name marks KiCad silkscreen (F.Silkscreen / B.Silkscreen / F_SilkS ...). */
export function isSilkName(name: string | undefined): boolean {
  return !!name && SILK.test(name);
}

/** Give every silkscreen material below `root` a polygonOffset. A material counts when its own name,
 *  or the name of a mesh using it, says silkscreen. Idempotent; shared materials are set once. */
export function applySilkscreenOffset(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (!mesh.isMesh) return;
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const mat of mats) {
      if (!mat || !(isSilkName(mat.name) || isSilkName(mesh.name) || isSilkName(mesh.parent?.name))) continue;
      mat.polygonOffset = true;
      mat.polygonOffsetFactor = SILK_OFFSET_FACTOR;
      mat.polygonOffsetUnits = SILK_OFFSET_UNITS;
    }
  });
}
