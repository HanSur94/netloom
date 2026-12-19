// 3D board viewer: kicad-cli exports the board (with component models,
// copper, mask and silk) as binary glTF; three.js shows it with orbit
// controls. The export is cached per board revision on the server and is in
// board coordinates (metres, X = x, Z = y, Y up), so footprints without a
// model can get a stand-in box at their courtyard.

import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { applySilkscreenOffset } from "./silkscreen";
import { boardToWorld, projectToViewport } from "./project";
import { isDark } from "../ui/themeMode";
import { applyBoardMaterials, tagMeshNames, setCopperHighlight } from "./boardMaterials";

export interface Placeholder {
  ref: string;
  side: "F" | "B";
  bbox: [number, number, number, number]; // board mm
  tht: boolean;
}

export class Board3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(35, 1, 0.1, 5000);
  private controls: OrbitControls;
  private model: THREE.Object3D | null = null;
  private stand: THREE.Group | null = null;
  private radius = 0.05;
  private loaded = "";
  private highlight = false;
  private frame = 0;
  active = false;
  /** Parts shown moved by a preview: their matrix as exported. */
  private moved = new Map<string, { obj: THREE.Object3D; matrix: THREE.Matrix4; auto: boolean }>();

  constructor(private host: HTMLElement, private onStatus: (text: string, bad?: boolean) => void) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(window.devicePixelRatio || 1);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    host.appendChild(this.renderer.domElement);
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(80, 120, 160);
    this.scene.add(sun, new THREE.AmbientLight(0xffffff, 0.35));
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.zoomToCursor = true;
    this.controls.addEventListener("change", () => this.request());
    new ResizeObserver(() => this.resize()).observe(host);
    this.applyTheme();
  }

  applyTheme(): void {
    this.scene.background = new THREE.Color(isDark() ? 0x14171c : 0xeceae3);
    this.request();
  }

  private resize(): void {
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
    if (this.frame || !this.active) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      const moving = this.controls.update();
      this.clip();
      this.renderer.render(this.scene, this.camera);
      if (moving) this.request();
    });
  }

  /** Near / far planes that follow the camera: fixed planes clip the board
   * when zooming in close to a part or far out. */
  private clip(): void {
    const d = this.camera.position.distanceTo(this.controls.target);
    const near = Math.max(d / 500, this.radius / 1e5);
    const far = d + this.radius * 8;
    if (near !== this.camera.near || far !== this.camera.far) {
      this.camera.near = near;
      this.camera.far = far;
      this.camera.updateProjectionMatrix();
    }
  }

  show(): void {
    this.active = true;
    this.resize();
    this.request();
  }

  hide(): void {
    this.active = false;
  }

  /** Load the board's glTF unless this revision is already showing.
   *  Resolves true when that revision is the one on screen. */
  async load(url: string, maskColor?: string | null): Promise<boolean> {
    if (url === this.loaded) return true;
    this.loaded = url;
    this.onStatus("exporting 3D model with kicad-cli…");
    try {
      const gltf = await new GLTFLoader().loadAsync(url);
      if (url !== this.loaded) return false;
      if (this.model) this.scene.remove(this.model);
      this.moved.clear();
      this.model = gltf.scene;
      applySilkscreenOffset(this.model);
      tagMeshNames(gltf);
      applyBoardMaterials(this.model, maskColor);
      if (this.highlight) setCopperHighlight(this.model, true);
      this.scene.add(this.model);
      this.frameModel();
      this.onStatus("3D view. drag: orbit, right-drag: pan, wheel: zoom, F: fit");
      return true;
    } catch (err) {
      this.loaded = "";
      this.onStatus(`3D export failed: ${err instanceof Error ? err.message : err}`, true);
      return false;
    }
  }

  /** Routing-check look; stays on for boards loaded later. */
  setHighlight(on: boolean): void {
    this.highlight = on;
    if (this.model) setCopperHighlight(this.model, on);
    this.request();
  }

  frameModel(): void {
    if (!this.model) return;
    const box = new THREE.Box3().setFromObject(this.model);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z) || 0.05;
    this.radius = radius;
    this.controls.minDistance = radius * 0.01;
    this.controls.maxDistance = radius * 20;
    this.controls.target.copy(center);
    const dir = new THREE.Vector3(0.6, 0.9, 1.1).normalize();
    this.camera.position.copy(center).addScaledVector(dir, radius * 2.1);
    this.controls.update();
    this.clip();
    this.request();
  }

  /** Board point (mm) -> pixel in the view (host-relative), at the height of the orbit target;
   * null when nothing is shown or the point is behind the camera. */
  project(x: number, y: number): [number, number] | null {
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    if (!this.model || !this.active || !w || !h) return null;
    return projectToViewport(this.camera, boardToWorld(x, y, this.controls.target.y), w, h);
  }

  /** The board area (mm) the view's corners see at the orbit target's height, with the
   * pixels per mm there; null when nothing is shown or a corner looks past the board plane. */
  visibleArea(): { area: [number, number, number, number]; pxPerMm: number } | null {
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    if (!this.model || !this.active || !w || !h) return null;
    this.camera.updateMatrixWorld();
    const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -this.controls.target.y);
    const ray = new THREE.Raycaster();
    const xs: number[] = [];
    const ys: number[] = [];
    for (const [nx, ny] of [[-1, 1], [1, 1], [-1, -1], [1, -1]]) {
      ray.setFromCamera(new THREE.Vector2(nx, ny), this.camera);
      const p = ray.ray.intersectPlane(plane, new THREE.Vector3());
      if (!p) return null;
      xs.push(p.x * 1000);
      ys.push(p.z * 1000);
    }
    const area: [number, number, number, number] = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    return { area, pxPerMm: w / Math.max(area[2] - area[0], 1e-6) };
  }

  private part(ref: string): THREE.Object3D | null {
    return this.model?.getObjectByName(ref) ?? this.model?.getObjectByName(ref.replace(/[^A-Za-z0-9_-]/g, "_")) ?? null;
  }

  /** Box of a part as exported (export coordinates, metres), or null when it has no body. */
  partBox(ref: string): { min: [number, number, number]; max: [number, number, number] } | null {
    const obj = this.part(ref);
    if (!obj) return null;
    const moved = this.moved.get(ref);
    const shown = obj.matrix.clone();
    if (moved) obj.matrix.copy(moved.matrix);
    obj.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(obj);
    if (moved) {
      obj.matrix.copy(shown);
      obj.updateMatrixWorld(true);
    }
    if (box.isEmpty()) return null;
    return { min: [box.min.x, box.min.y, box.min.z], max: [box.max.x, box.max.y, box.max.z] };
  }

  /** Show a part moved by `m` (row-major 4x4 in export coordinates); null puts it back as exported. */
  previewPart(ref: string, m: number[] | null): void {
    const obj = this.part(ref);
    if (!obj) return;
    let saved = this.moved.get(ref);
    if (!saved) {
      obj.updateMatrix();
      saved = { obj, matrix: obj.matrix.clone(), auto: obj.matrixAutoUpdate };
      this.moved.set(ref, saved);
    }
    obj.matrixAutoUpdate = false;
    obj.matrix.copy(saved.matrix);
    if (m) {
      // world' = C · world  =>  local' = parentWorld⁻¹ · C · parentWorld · local
      obj.parent?.updateMatrixWorld(true);
      const parent = obj.parent ? obj.parent.matrixWorld.clone() : new THREE.Matrix4();
      const c = new THREE.Matrix4().set(m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8], m[9], m[10], m[11], m[12], m[13], m[14], m[15]);
      obj.matrix.premultiply(parent).premultiply(c).premultiply(parent.clone().invert());
    } else {
      obj.matrixAutoUpdate = saved.auto;
      this.moved.delete(ref);
    }
    obj.updateMatrixWorld(true);
    this.request();
  }

  /** Stand-in boxes for footprints the export has no 3D body for. */
  setPlaceholders(list: Placeholder[], thicknessMm: number): void {
    if (this.stand) this.scene.remove(this.stand);
    this.stand = new THREE.Group();
    const mat = new THREE.MeshStandardMaterial({ color: 0xe0a83a, transparent: true, opacity: 0.55, roughness: 0.6 });
    const edge = new THREE.LineBasicMaterial({ color: 0xb07a14 });
    const t = thicknessMm / 1000;
    for (const p of list) {
      const [x0, y0, x1, y1] = p.bbox;
      const h = (p.tht ? 5 : 1) / 1000;
      const geo = new THREE.BoxGeometry(Math.max(x1 - x0, 0.2) / 1000, h, Math.max(y1 - y0, 0.2) / 1000);
      const box = new THREE.Mesh(geo, mat);
      box.position.set((x0 + x1) / 2000, p.side === "F" ? t + h / 2 : -h / 2, (y0 + y1) / 2000);
      box.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), edge));
      box.name = `placeholder:${p.ref}`;
      this.stand.add(box);
    }
    this.scene.add(this.stand);
    this.request();
  }

  view(side: "top" | "bottom"): void {
    if (!this.model) return;
    const box = new THREE.Box3().setFromObject(this.model);
    const center = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3());
    const d = Math.max(size.x, size.z, size.y) * 2.2;
    // glTF from KiCad is Y-up with the board in the XZ plane
    this.camera.position.set(center.x, center.y + (side === "top" ? d : -d), center.z + 0.001);
    this.controls.target.copy(center);
    this.controls.update();
    this.request();
  }
}
