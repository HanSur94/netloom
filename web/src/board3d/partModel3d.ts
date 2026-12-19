// Disposable 3D viewer for one part body: a KiCad VRML (.wrl) text goes in,
// a lit orbitable scene comes out. The look and camera approach follow
// view3d.ts; the host carries data-model3d (loading | loaded | none | error)
// so tests can read the state without reading pixels.

import * as THREE from "three";
import { VRMLLoader } from "three/examples/jsm/loaders/VRMLLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { isDark } from "../ui/themeMode";

/** KiCad WRL files are in units of 0.1 inch; the scene is in mm. */
export const KICAD_WRL_TO_MM = 2.54;

export type PartModelStatus = "loading" | "loaded" | "none" | "error";

/** Parse VRML text into a three.js object; throws when it holds no mesh. */
export function parseWrl(text: string): THREE.Object3D {
  const obj = new VRMLLoader().parse(text, "");
  let meshes = 0;
  obj.traverse((c) => { if ((c as THREE.Mesh).isMesh) meshes++; });
  if (!meshes) throw new Error("model has no geometry");
  return obj;
}

/** Apply the KiCad 0.1 inch -> mm scale on all axes. */
export function scaleToMm<T extends THREE.Object3D>(obj: T): T {
  obj.scale.multiplyScalar(KICAD_WRL_TO_MM);
  return obj;
}

export interface PartModel3DOptions {
  /** Tests inject a stub where WebGL is unavailable. */
  createRenderer?: () => THREE.WebGLRenderer;
  /** Run the render loop (default true). */
  animate?: boolean;
}

export class PartModel3D {
  status: PartModelStatus = "loading";
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(35, 1, 0.01, 5000);
  private controls: OrbitControls;
  private model: THREE.Object3D | null = null;
  private frame = 0;
  private disposed = false;
  private observer: ResizeObserver | null = null;
  private animate: boolean;

  constructor(private host: HTMLElement, opts: PartModel3DOptions = {}) {
    this.animate = opts.animate ?? true;
    this.renderer = opts.createRenderer ? opts.createRenderer() : new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1);
    host.appendChild(this.renderer.domElement);
    this.scene.background = new THREE.Color(isDark() ? 0x14171c : 0xeceae3);
    if (opts.createRenderer === undefined) {
      const pmrem = new THREE.PMREMGenerator(this.renderer);
      this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
      pmrem.dispose();
    }
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(80, 120, 160);
    this.scene.add(sun, new THREE.AmbientLight(0xffffff, 0.6));
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.addEventListener("change", () => this.request());
    if (typeof ResizeObserver !== "undefined") {
      this.observer = new ResizeObserver(() => this.resize());
      this.observer.observe(host);
    }
    this.setStatus("loading");
  }

  private setStatus(s: PartModelStatus): void {
    this.status = s;
    this.host.dataset.model3d = s;
  }

  /** Show a WRL text; null means the part has no model. */
  setModel(wrl: string | null): void {
    if (this.disposed) return;
    this.clearModel();
    if (wrl === null) {
      this.setStatus("none");
      return;
    }
    try {
      this.model = scaleToMm(parseWrl(wrl));
    } catch {
      this.setStatus("error");
      return;
    }
    this.scene.add(this.model);
    this.frameModel();
    this.setStatus("loaded");
    this.resize();
  }

  /** Mark a failed fetch. */
  fail(): void {
    if (this.disposed) return;
    this.clearModel();
    this.setStatus("error");
  }

  private clearModel(): void {
    if (!this.model) return;
    this.scene.remove(this.model);
    this.model.traverse((c) => {
      const m = c as THREE.Mesh;
      if (!m.isMesh) return;
      m.geometry.dispose();
      for (const mat of Array.isArray(m.material) ? m.material : [m.material]) mat.dispose();
    });
    this.model = null;
  }

  private frameModel(): void {
    if (!this.model) return;
    const box = new THREE.Box3().setFromObject(this.model);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z) || 1;
    this.controls.minDistance = radius * 0.2;
    this.controls.maxDistance = radius * 20;
    this.controls.target.copy(center);
    const dir = new THREE.Vector3(0.6, 0.9, 1.1).normalize();
    this.camera.position.copy(center).addScaledVector(dir, radius * 2.1);
    this.camera.near = radius / 100;
    this.camera.far = radius * 100;
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.request();
  }

  private resize(): void {
    if (this.disposed) return;
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.request();
  }

  private request(): void {
    if (this.frame || this.disposed || !this.animate) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      if (this.disposed) return;
      const moving = this.controls.update();
      this.renderer.render(this.scene, this.camera);
      if (moving) this.request();
    });
  }

  /** Release everything, including the WebGL context. Safe to call twice. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.observer?.disconnect();
    this.controls.dispose();
    this.clearModel();
    this.scene.environment?.dispose();
    const canvas = this.renderer.domElement;
    this.host.removeChild(canvas);
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }
}
