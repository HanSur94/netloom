import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import * as THREE from "three";
import { KICAD_WRL_TO_MM, PartModel3D, parseWrl, scaleToMm } from "../src/board3d/partModel3d";

const WRL = readFileSync(new URL("../../tests/fixtures/parts/box.wrl", import.meta.url), "utf8");

const meshes = (o: THREE.Object3D) => {
  const out: THREE.Mesh[] = [];
  o.traverse((c) => { if ((c as THREE.Mesh).isMesh) out.push(c as THREE.Mesh); });
  return out;
};

function fakeHost() {
  const children: unknown[] = [];
  return {
    dataset: {} as Record<string, string>,
    clientWidth: 200,
    clientHeight: 100,
    children,
    appendChild: (c: unknown) => { children.push(c); return c; },
    removeChild: (c: unknown) => { children.splice(children.indexOf(c), 1); return c; },
  };
}

function fakeRenderer() {
  const domElement = { addEventListener() {}, removeEventListener() {}, style: {}, setPointerCapture() {}, releasePointerCapture() {}, getRootNode: () => ({ addEventListener() {}, removeEventListener() {} }) };
  return {
    domElement,
    setSize: vi.fn(),
    setPixelRatio: vi.fn(),
    render: vi.fn(),
    dispose: vi.fn(),
    forceContextLoss: vi.fn(),
  };
}

const make = () => {
  const host = fakeHost();
  const renderer = fakeRenderer();
  const viewer = new PartModel3D(host as unknown as HTMLElement, { createRenderer: () => renderer as never, animate: false });
  return { host, renderer, viewer };
};

describe("parseWrl", () => {
  it("parses the box fixture into at least one mesh", () => {
    expect(meshes(parseWrl(WRL)).length).toBeGreaterThan(0);
  });
});

describe("scaleToMm", () => {
  it("scales all three axes by 2.54", () => {
    const obj = scaleToMm(parseWrl(WRL));
    expect(KICAD_WRL_TO_MM).toBe(2.54);
    expect(obj.scale.toArray()).toEqual([2.54, 2.54, 2.54]);
    const size = new THREE.Box3().setFromObject(obj).getSize(new THREE.Vector3());
    expect(size.x).toBeCloseTo(2.54);
    expect(size.y).toBeCloseTo(2.54);
    expect(size.z).toBeCloseTo(2.54);
  });
});

describe("PartModel3D", () => {
  it("reports loaded on the host after showing a WRL", () => {
    const { host, viewer } = make();
    expect(host.dataset.model3d).toBe("loading");
    viewer.setModel(WRL);
    expect(viewer.status).toBe("loaded");
    expect(host.dataset.model3d).toBe("loaded");
  });

  it("reports no model for null and an error for unusable text", () => {
    const { host, viewer } = make();
    viewer.setModel(null);
    expect(host.dataset.model3d).toBe("none");
    viewer.setModel("this is not vrml at all");
    expect(host.dataset.model3d).toBe("error");
  });

  it("disposes: removes the canvas, releases the renderer, safe twice", () => {
    const { host, renderer, viewer } = make();
    viewer.setModel(WRL);
    expect(host.children).toContain(renderer.domElement);
    viewer.dispose();
    viewer.dispose();
    expect(host.children).not.toContain(renderer.domElement);
    expect(renderer.dispose).toHaveBeenCalledTimes(1);
    expect(renderer.forceContextLoss).toHaveBeenCalledTimes(1);
    viewer.setModel(WRL);
    expect(host.children.length).toBe(0);
  });
});
