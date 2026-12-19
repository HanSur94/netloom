// Look of the board in the 3D view: after kicad-cli's glTF is loaded, copper,
// exposed pads and solder mask are found by the node / material names the
// export writes (copper tracks and zones, "pad", "soldermask"; component bodies
// are named after their reference) and their materials adjusted so traces read
// against the mask. Works on a loaded scene graph, no renderer needed.

import * as THREE from "three";

/** Solder mask colour when the board's stackup names none. */
export const DEFAULT_MASK_COLOR = "#1f6b3a";
/** Mask opacity. kicad-cli writes ~0.83, which hides the copper below almost entirely;
 *  at this value the tinted copper still shows through the mask as traces. */
export const MASK_OPACITY = 0.6;
/** The bare board under the mask is the mask colour at this fraction of its lightness,
 *  so the lighter copper stands out against it (kicad-cli's olive substrate would wash it out). */
export const SUBSTRATE_LIGHTNESS = 0.4;
/** Minimum lightness (HSL, 0..1) between the mask and the copper under it. */
export const COPPER_MIN_CONTRAST = 0.22;
/** Hue (0..1) copper is pulled toward, and how far (fraction of the way). */
export const COPPER_HUE = 0.07;
export const COPPER_HUE_PULL = 0.15;
/** Copper under the mask keeps at least this saturation (grey masks gain a copper cast). */
export const COPPER_MIN_SATURATION = 0.3;
/** ...and at most this, so a saturated mask does not give a neon fill. */
export const COPPER_MAX_SATURATION = 0.6;
/** Masks below this saturation have no hue worth keeping. */
export const NEUTRAL_SATURATION = 0.1;
/** Above this lightness the copper tint goes darker than the mask instead of lighter. */
export const COPPER_MAX_LIGHTNESS = 0.85;
export const COPPER_METALNESS = 0.15;
export const COPPER_ROUGHNESS = 0.55;
/** Exposed pads: gold (ENIG-like) metal. */
export const PAD_COLOR = "#d9b24c";
export const PAD_METALNESS = 0.95;
export const PAD_ROUGHNESS = 0.28;

/** Highlight mode (routing check): one strong accent for all copper over a muted board. */
export const HIGHLIGHT_COLOR = "#ffd21f";
/** The rest of the board is pulled this far (0..1) toward MUTED_COLOR... */
export const MUTED_COLOR = "#2a2d33";
export const MUTED_AMOUNT = 0.75;
/** ...and the solder mask gets this opaque, so the accent copper below shows through. */
export const MUTED_MASK_OPACITY = 0.2;

export type BoardLayer = "copper" | "pad" | "mask" | "substrate";

/** Copper tint for a given mask colour: lighter on dark masks, darker on light ones,
 *  hue kept (nudged toward copper), never a flat neon fill. */
export function copperTint(mask: THREE.ColorRepresentation): THREE.Color {
  const hsl = { h: 0, s: 0, l: 0 };
  new THREE.Color(mask).getHSL(hsl);
  let h = hsl.h;
  if (hsl.s < NEUTRAL_SATURATION) {
    h = COPPER_HUE;
  } else {
    let d = COPPER_HUE - h;
    if (d > 0.5) d -= 1;
    if (d < -0.5) d += 1;
    h = (h + d * COPPER_HUE_PULL + 1) % 1;
  }
  const up = hsl.l + COPPER_MIN_CONTRAST;
  const l = up <= COPPER_MAX_LIGHTNESS ? up : hsl.l - COPPER_MIN_CONTRAST;
  return new THREE.Color().setHSL(h, Math.min(Math.max(hsl.s, COPPER_MIN_SATURATION), COPPER_MAX_SATURATION), l);
}

const materialNames = (m: THREE.Material | THREE.Material[]): string => (Array.isArray(m) ? m : [m]).map((x) => x.name).join(" ");

const MESH_NAME = "glbMeshName";

/** GLTFLoader names a mesh after its node ("=>[0:1:1:10]" in kicad-cli's export), so the
 *  glTF mesh name ("<project>_copper", "<project>_pad", "<project>_soldermask", "<project>_PCB")
 *  is lost. Put it back from the loader's associations into mesh.userData. */
export function tagMeshNames(gltf: { scene: THREE.Object3D; parser: { json: { meshes?: { name?: string }[] }; associations: Map<unknown, { meshes?: number }> } }): void {
  gltf.scene.traverse((o) => {
    const idx = gltf.parser.associations.get(o)?.meshes;
    const name = idx === undefined ? undefined : gltf.parser.json.meshes?.[idx]?.name;
    if (name && (o as THREE.Mesh).isMesh) o.userData[MESH_NAME] = name;
  });
}

const SUFFIX: Record<string, BoardLayer> = { copper: "copper", pad: "pad", pads: "pad", soldermask: "mask", pcb: "substrate" };

/** Which board layer a mesh belongs to: by the suffix of its glTF mesh name when known
 *  (see tagMeshNames), else by its own, its parents' and its material's names. */
export function classify(mesh: THREE.Mesh): BoardLayer | null {
  const glb = mesh.userData[MESH_NAME] as string | undefined;
  if (glb) return SUFFIX[(glb.toLowerCase().split("_").pop() ?? "")] ?? null;
  const names: string[] = [mesh.name, materialNames(mesh.material)];
  for (let p = mesh.parent; p; p = p.parent) names.push(p.name);
  const all = names.join(" ").toLowerCase();
  if (/mask/.test(all)) return "mask";
  if (/pad/.test(all)) return "pad";
  if (/copper|track|zone|(^|[^a-z])cu([^a-z]|$)/.test(all)) return "copper";
  return null;
}

/** Retint the board layers of a loaded model. `maskColor` is the stackup's solder mask
 *  colour ("#rrggbb"); missing or null gives the default green. Other meshes stay as exported. */
export function applyBoardMaterials(root: THREE.Object3D, maskColor?: string | null): void {
  const mask = new THREE.Color(maskColor || DEFAULT_MASK_COLOR);
  const tint = copperTint(mask);
  const hsl = { h: 0, s: 0, l: 0 };
  const done = new Set<THREE.Material>();
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const layer = classify(mesh);
    if (!layer) return;
    for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
      const mat = m as THREE.MeshStandardMaterial;
      if (done.has(mat) || !mat.color) continue;
      done.add(mat);
      if (layer === "mask") {
        mat.color.copy(mask);
        mat.opacity = MASK_OPACITY;
        mat.transparent = mat.opacity < 1;
        mat.depthWrite = !mat.transparent;
      } else if (layer === "substrate") {
        mask.getHSL(hsl);
        mat.color.setHSL(hsl.h, hsl.s, hsl.l * SUBSTRATE_LIGHTNESS);
        mat.metalness = 0;
        mat.roughness = 0.8;
      } else if (layer === "pad") {
        mat.color.set(PAD_COLOR);
        mat.metalness = PAD_METALNESS;
        mat.roughness = PAD_ROUGHNESS;
      } else {
        mat.color.copy(tint);
        mat.metalness = COPPER_METALNESS;
        mat.roughness = COPPER_ROUGHNESS;
      }
      mat.needsUpdate = true;
    }
  });
}

interface Look {
  color: THREE.Color;
  opacity: number;
  transparent: boolean;
  depthWrite: boolean;
  metalness: number;
  roughness: number;
}
const LOOK = "boardLook";

/** Switch the routing-check look on or off. Off puts back exactly what applyBoardMaterials
 *  (or the export) left; call it after applyBoardMaterials, also on a newly loaded model. */
export function setCopperHighlight(root: THREE.Object3D, on: boolean): void {
  const done = new Set<THREE.Material>();
  root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const layer = classify(mesh);
    for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
      const mat = m as THREE.MeshStandardMaterial;
      if (done.has(mat) || !mat.color) continue;
      done.add(mat);
      const saved = mat.userData[LOOK] as Look | undefined;
      if (!on) {
        if (!saved) continue;
        mat.color.copy(saved.color);
        Object.assign(mat, { opacity: saved.opacity, transparent: saved.transparent, depthWrite: saved.depthWrite, metalness: saved.metalness, roughness: saved.roughness });
        delete mat.userData[LOOK];
      } else {
        if (saved) continue;
        mat.userData[LOOK] = { color: mat.color.clone(), opacity: mat.opacity, transparent: mat.transparent, depthWrite: mat.depthWrite, metalness: mat.metalness, roughness: mat.roughness } satisfies Look;
        if (layer === "copper" || layer === "pad") {
          mat.color.set(HIGHLIGHT_COLOR);
          mat.metalness = COPPER_METALNESS;
          mat.roughness = COPPER_ROUGHNESS;
        } else {
          mat.color.lerp(new THREE.Color(MUTED_COLOR), MUTED_AMOUNT);
          if (layer === "mask") {
            mat.opacity = MUTED_MASK_OPACITY;
            mat.transparent = true;
            mat.depthWrite = false;
          }
        }
      }
      mat.needsUpdate = true;
    }
  });
}
