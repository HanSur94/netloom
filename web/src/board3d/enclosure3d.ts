// The enclosure object of the assembly 3D view: at most one, in the boards' coordinate system.
// build123d writes the glTF from the plan (x right, y down, z up, mm); the glTF writer turns
// that into y up and metres as (x, z, -y), while the scene puts the plan's y on +z (see
// assemblyModel.toWorld). So the model is mirrored along z; the faces are drawn on both sides.

import * as THREE from "three";

export class EnclosureSlot {
  private holder: THREE.Group | null = null;

  constructor(private parent: THREE.Object3D) {}

  get has(): boolean {
    return this.holder !== null;
  }

  /** Replace the enclosure by `model` (null: remove it). The old one is gone before the new one is added. */
  set(model: THREE.Object3D | null): void {
    if (this.holder) {
      this.parent.remove(this.holder);
      disposeTree(this.holder);
      this.holder = null;
    }
    if (!model) return;
    const holder = new THREE.Group();
    holder.name = "enclosure";
    holder.scale.set(1, 1, -1);
    holder.add(model);
    holder.traverse((o) => {
      if (!(o instanceof THREE.Mesh)) return;
      o.material = new THREE.MeshStandardMaterial({
        color: 0xc9ccd1, roughness: 0.7, metalness: 0, transparent: true, opacity: 0.2, side: THREE.DoubleSide, depthWrite: false,
      });
      o.raycast = () => {};   // boards inside stay pickable
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(o.geometry, 30), new THREE.LineBasicMaterial({ color: 0xe6e8ec, transparent: true, opacity: 0.55 }));
      edges.raycast = () => {};
      o.add(edges);
    });
    this.parent.add(holder);
    this.holder = holder;
  }
}

function disposeTree(root: THREE.Object3D): void {
  root.traverse((o) => {
    const m = o as THREE.Mesh;
    m.geometry?.dispose?.();
    for (const mat of Array.isArray(m.material) ? m.material : m.material ? [m.material] : []) mat.dispose();
  });
}
