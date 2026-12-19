import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  applyBoardMaterials,
  HIGHLIGHT_COLOR,
  setCopperHighlight,
  tagMeshNames,
  COPPER_MAX_SATURATION,
  COPPER_MIN_CONTRAST,
  copperTint,
  DEFAULT_MASK_COLOR,
  MASK_OPACITY,
} from "../src/board3d/boardMaterials";

// A glTF as kicad-cli 9 writes it, reduced to what matters here: nodes named "=>[0:1:1:N]",
// meshes named <project>_copper / _pad / _soldermask / _PCB, materials named mat_N, the
// component body a mesh named after its footprint. The loader keeps only the node names, so
// layers are found through tagMeshNames.
const LAYERS: [key: string, mesh: string, color: number[], alpha?: number][] = [
  ["copper", "proj_copper", [0.7, 0.61, 0, 1]],
  ["pads", "proj_pad", [0.5, 0.5, 0.5, 1]],
  ["soldermask", "proj_soldermask", [0.08, 0.2, 0.14, 0.83], 0.83],
  ["substrate", "proj_PCB", [0.42, 0.45, 0.29, 1]],
  ["U1", "SOT-223", [0.19, 0.19, 0.19, 1]],
];

async function fixture(): Promise<THREE.Object3D> {
  const gltf = {
    asset: { version: "2.0" },
    scene: 0,
    buffers: [{ byteLength: 36 }],
    bufferViews: [{ buffer: 0, byteLength: 36 }],
    accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: "VEC3", min: [0, 0, 0], max: [1, 0, 1] }],
    scenes: [{ nodes: LAYERS.map((_, i) => i) }],
    nodes: LAYERS.map((_, i) => ({ name: `=>[0:1:1:${i + 3}]`, mesh: i })),
    meshes: LAYERS.map(([, name], i) => ({ name, primitives: [{ attributes: { POSITION: 0 }, material: i, mode: 4 }] })),
    materials: LAYERS.map(([, , color, alpha], i) => ({
      name: `mat_${i}`,
      pbrMetallicRoughness: { baseColorFactor: color, metallicFactor: 0.1, roughnessFactor: 0.8 },
      ...(alpha ? { alphaMode: "BLEND" } : {}),
    })),
  };
  // binary glTF: JSON chunk (space padded) + one triangle of positions
  const json = new TextEncoder().encode(JSON.stringify(gltf) + " ".repeat(3));
  const jsonLen = json.length - (json.length % 4);
  const glb = new ArrayBuffer(12 + 8 + jsonLen + 8 + 36);
  const dv = new DataView(glb);
  dv.setUint32(0, 0x46546c67, true);
  dv.setUint32(4, 2, true);
  dv.setUint32(8, glb.byteLength, true);
  dv.setUint32(12, jsonLen, true);
  dv.setUint32(16, 0x4e4f534a, true);
  new Uint8Array(glb, 20, jsonLen).set(json.subarray(0, jsonLen));
  dv.setUint32(20 + jsonLen, 36, true);
  dv.setUint32(24 + jsonLen, 0x004e4942, true);
  new Float32Array(glb, 28 + jsonLen, 9).set([0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const loaded = await new GLTFLoader().parseAsync(glb, "");
  tagMeshNames(loaded);
  return loaded.scene;
}
const mat = (root: THREE.Object3D, key: string) => {
  const i = LAYERS.findIndex((l) => l[0] === key);
  const meshes: THREE.Mesh[] = [];
  root.traverse((o) => (o as THREE.Mesh).isMesh && meshes.push(o as THREE.Mesh));
  return meshes[i].material as THREE.MeshStandardMaterial;
};
const hsl = (c: THREE.Color) => c.getHSL({ h: 0, s: 0, l: 0 });

describe("applyBoardMaterials", () => {
  it("makes copper lighter and warmer than the mask, pads metallic, mask more opaque, bodies untouched", async () => {
    const root = await fixture();
    const body = mat(root, "U1").clone();
    const maskBefore = mat(root, "soldermask").opacity;
    applyBoardMaterials(root, null);
    const copper = mat(root, "copper");
    const mask = mat(root, "soldermask");
    expect(hsl(copper.color).l).toBeGreaterThan(hsl(mask.color).l + 0.1);
    expect(copper.color.r / copper.color.b).toBeGreaterThan(mask.color.r / mask.color.b);
    expect(mat(root, "pads").metalness).toBeGreaterThan(copper.metalness + 0.4);
    // kicad-cli's 0.83 hides the copper below; the mask must let it show through
    expect(mask.opacity).toBeLessThan(maskBefore);
    expect(mask.opacity).toBe(MASK_OPACITY);
    // what is seen: mask over copper must differ clearly in lightness from mask over bare board
    const over = (under: THREE.Color) => hsl(new THREE.Color().copy(mask.color).multiplyScalar(mask.opacity).add(under.clone().multiplyScalar(1 - mask.opacity))).l;
    expect(over(copper.color) - over(mat(root, "substrate").color)).toBeGreaterThan(0.1);
    expect(hsl(mat(root, "substrate").color).l).toBeLessThan(hsl(mask.color).l);
    const after = mat(root, "U1");
    expect(after.color.getHex()).toBe(body.color.getHex());
    expect(after.metalness).toBe(body.metalness);
    expect(after.opacity).toBe(body.opacity);
  });

  it("uses the supplied mask colour, else the default green", async () => {
    const a = await fixture();
    applyBoardMaterials(a, "#101010");
    expect(mat(a, "soldermask").color.getHexString()).toBe("101010");
    for (const none of [null, undefined]) {
      const b = await fixture();
      applyBoardMaterials(b, none);
      expect(mat(b, "soldermask").color.getHexString()).toBe(new THREE.Color(DEFAULT_MASK_COLOR).getHexString());
      expect(mat(b, "soldermask").opacity).toBe(MASK_OPACITY);
    }
  });
});

describe("setCopperHighlight", () => {
  const snap = (root: THREE.Object3D) =>
    ["copper", "pads", "soldermask", "substrate", "U1"].map((n) => {
      const m = mat(root, n);
      return [m.color.getHex(), m.opacity, m.transparent, m.metalness, m.roughness, m.depthWrite];
    });
  it("paints copper in the accent over a muted board, and restores the normal look exactly", async () => {
    const root = await fixture();
    applyBoardMaterials(root, null);
    const normal = snap(root);
    const bodyL = hsl(mat(root, "U1").color).l;
    setCopperHighlight(root, true);
    setCopperHighlight(root, true);
    expect(mat(root, "copper").color.getHex()).toBe(new THREE.Color(HIGHLIGHT_COLOR).getHex());
    expect(hsl(mat(root, "U1").color).l).toBeLessThan(bodyL);
    expect(mat(root, "soldermask").opacity).toBeLessThan(MASK_OPACITY);
    expect(hsl(mat(root, "substrate").color).l).toBeLessThan(hsl(mat(root, "copper").color).l);
    setCopperHighlight(root, false);
    expect(snap(root)).toEqual(normal);
  });
});

describe("copperTint", () => {
  const hueDist = (a: number, b: number) => Math.min(Math.abs(a - b), 1 - Math.abs(a - b));
  it.each([
    ["green", "#1f6b3a", 1],
    ["black", "#1a1a1a", 1],
    ["blue", "#1c3f8f", 1],
    ["white", "#f0f0f0", -1],
  ])("contrasts with a %s mask", (_n, hex, dir) => {
    const mask = hsl(new THREE.Color(hex));
    const tint = hsl(copperTint(hex));
    expect(Math.sign(tint.l - mask.l)).toBe(dir);
    expect(Math.abs(tint.l - mask.l)).toBeGreaterThanOrEqual(COPPER_MIN_CONTRAST - 1e-6);
    expect(tint.s).toBeLessThanOrEqual(COPPER_MAX_SATURATION + 1e-6);
    if (mask.s > 0.1) expect(hueDist(tint.h, mask.h)).toBeLessThan(0.12);
  });
});
