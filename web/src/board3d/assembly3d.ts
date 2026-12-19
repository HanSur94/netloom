// 3D view of an assembly (#426): every board's glTF (the same export as the 3D
// view, board coordinates in metres) placed by its assembly transform, the cables
// as tubes between the connectors, and dragging a board across the floor.

import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { TransformControls } from "three/examples/jsm/controls/TransformControls.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { applySilkscreenOffset } from "./silkscreen";
import { isDark } from "../ui/themeMode";
import { applyBoardMaterials, tagMeshNames } from "./boardMaterials";
import { EnclosureSlot } from "./enclosure3d";
import { anglesOf, toWorld, toWorldDir, worldTransform, type Vec3 } from "../app/assemblyModel";
import type { AsmBoardInfo, AsmPlace } from "../api/types";

export interface SceneBoard {
  id: string;
  url: string | null;          // the board's glTF; null: a plain box of its outline
  mask: string | null;
  info: AsmBoardInfo;
  place: AsmPlace;
  visible: boolean;
}

export interface ScenePlug {
  center: Vec3;                // assembly mm
  along: Vec3;                 // the way the cable leaves (assembly direction)
  across: Vec3;                // the pin row
  size: Vec3;                  // mm: along, across, thick
  gender: "female" | "male" | null;
}

export interface SceneCable {
  id: string;
  radius: number;              // mm
  wires: { color: string; points: Vec3[] }[];
  plugs: ScenePlug[];
}

export type GizmoMode = "move" | "rotate" | null;

const PLUG_COLOR = { female: 0x2b2f36, male: 0xd8d2c4, none: 0x6b7280 };

interface Slot {
  outer: THREE.Group;          // position + turn
  inner: THREE.Group;          // the board's own coordinates, shifted so its outline centre is the origin
  url: string | null;
  info: AsmBoardInfo;
  place?: AsmPlace;
}

const ACCENT = 0x5b9df5;

export class Assembly3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(35, 1, 0.001, 50);
  private controls: OrbitControls;
  private boards = new THREE.Group();
  private cables = new THREE.Group();
  private enclosure = new EnclosureSlot(this.scene);
  private slots = new Map<string, Slot>();
  private gltfs = new Map<string, Promise<THREE.Object3D | null>>();
  private outline: THREE.BoxHelper | null = null;
  private selected: { kind: "board" | "cable"; id: string } | null = null;
  private frame = 0;
  private framed = false;
  private drag: { id: string; plane: THREE.Plane; start: THREE.Vector3; place: AsmPlace } | null = null;
  private gizmo: TransformControls;
  private mode: GizmoMode = null;   // move: arrows, rotate: rings, on the selected board
  private turned = false;       // the last press turned the gizmo (not a click on the scene)
  active = false;

  constructor(
    private host: HTMLElement,
    private on: {
      status(text: string, bad?: boolean): void;
      pick(kind: "board" | "cable" | null, id: string): void;
      moving(id: string, place: AsmPlace): void;
      moved(id: string, place: AsmPlace): void;
    },
  ) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(window.devicePixelRatio || 1);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    host.appendChild(this.renderer.domElement);
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(0.08, 0.12, 0.16);
    this.scene.add(sun, new THREE.AmbientLight(0xffffff, 0.35), this.boards, this.cables);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.zoomToCursor = true;
    this.controls.addEventListener("change", () => this.request());
    new ResizeObserver(() => this.resize()).observe(host);
    const el = this.renderer.domElement;
    el.addEventListener("pointerdown", (e) => this.down(e));
    el.addEventListener("pointermove", (e) => this.move(e));
    el.addEventListener("pointerup", (e) => this.up(e));
    // rotation rings about the board's own x, y and z plus a sphere to turn it freely,
    // pivoting on the centre of its bottom face
    this.gizmo = new TransformControls(this.camera, el);
    this.gizmo.setRotationSnap((5 * Math.PI) / 180);
    this.gizmo.setTranslationSnap(0.5 / 1000);
    this.gizmo.setSize(0.9);
    this.gizmo.addEventListener("change", () => this.request());
    let before = "";
    this.gizmo.addEventListener("dragging-changed", (e) => {
      const on = Boolean((e as unknown as { value: boolean }).value);
      this.controls.enabled = !on;
      if (this.selected?.kind !== "board") return;
      const place = this.gizmoPlace(this.selected.id);
      if (on) {
        this.turned = true;
        before = JSON.stringify(place);
      } else if (JSON.stringify(place) !== before) {
        this.on.moved(this.selected.id, place);       // a press that moved nothing saves nothing
      }
    });
    this.gizmo.addEventListener("objectChange", () => {
      if (this.selected?.kind !== "board") return;
      const id = this.selected.id;
      this.on.moving(id, this.gizmoPlace(id));
      this.outline?.update();
    });
    this.scene.add(this.gizmo.getHelper());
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
      this.outline?.update();
      this.renderer.render(this.scene, this.camera);
      if (moving) this.request();
    });
  }

  show(): void {
    this.active = true;
    this.resize();
    this.request();
  }

  hide(): void {
    this.active = false;
  }

  // ---- boards ---------------------------------------------------------------- //

  private loadGltf(url: string, mask: string | null): Promise<THREE.Object3D | null> {
    let hit = this.gltfs.get(url);
    if (!hit) {
      hit = new GLTFLoader().loadAsync(url).then(
        (gltf) => {
          applySilkscreenOffset(gltf.scene);
          tagMeshNames(gltf);
          applyBoardMaterials(gltf.scene, mask);
          return gltf.scene;
        },
        (err) => {
          this.on.status(`3D export failed: ${err instanceof Error ? err.message : err}; showing the outline`, true);
          return null;
        },
      );
      this.gltfs.set(url, hit);
    }
    return hit;
  }

  /** Plain board of the outline's size: shown while the export runs, or when it fails. */
  private standIn(info: AsmBoardInfo, mask: string | null): THREE.Object3D {
    const [x0, y0, x1, y1] = info.outline;
    const t = info.thickness / 1000;
    const geo = new THREE.BoxGeometry(Math.max(x1 - x0, 1) / 1000, t, Math.max(y1 - y0, 1) / 1000);
    const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: mask ?? 0x2a7a3c, roughness: 0.6 }));
    mesh.position.set((x0 + x1) / 2000, t / 2, (y0 + y1) / 2000);
    mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({ color: 0x0b0d11 })));
    mesh.name = "stand-in";
    return mesh;
  }

  /** The enclosure GLB at `url` next to the boards (null: none). Only one is ever in the scene;
   *  the camera stays where it is. A GLB that does not load throws and leaves the scene as it was. */
  async setEnclosure(url: string | null): Promise<void> {
    if (url === null) this.enclosure.set(null);
    else this.enclosure.set((await new GLTFLoader().loadAsync(url)).scene);
    this.request();
  }

  /** Show these boards; a board whose glTF url did not change keeps its model. */
  setBoards(list: SceneBoard[]): void {
    const keep = new Set(list.map((b) => b.id));
    for (const [id, slot] of this.slots) {
      if (!keep.has(id)) {
        this.boards.remove(slot.outer);
        this.slots.delete(id);
      }
    }
    for (const b of list) {
      let slot = this.slots.get(b.id);
      if (!slot) {
        const outer = new THREE.Group();
        const inner = new THREE.Group();
        outer.add(inner);
        outer.userData.boardId = b.id;
        this.boards.add(outer);
        slot = { outer, inner, url: undefined as unknown as string | null, info: b.info };
        this.slots.set(b.id, slot);
      }
      slot.info = b.info;
      this.place(slot, b.place);
      slot.outer.visible = b.visible;
      if (slot.url !== b.url) {
        slot.url = b.url;
        slot.inner.clear();
        slot.inner.add(this.standIn(b.info, b.mask));
        if (b.url) {
          const url = b.url;
          void this.loadGltf(url, b.mask).then((model) => {
            const now = this.slots.get(b.id);
            if (!model || !now || now.url !== url) return;
            now.inner.clear();
            now.inner.add(model.clone());
            this.updateOutline();
            this.request();
          });
        }
      }
    }
    this.updateOutline();
    if (!this.framed && list.length) {
      this.framed = true;
      this.fit();
    }
    this.request();
  }

  /** Move: arrows along the assembly's x, y and z and handles for its planes (G); rotate:
   *  rings about the board's own axes and a sphere to turn it freely (R); null: neither. */
  setGizmo(mode: GizmoMode): void {
    this.mode = mode;
    if (mode === "move") {
      this.gizmo.setMode("translate");
      this.gizmo.setSpace("world");
    } else if (mode === "rotate") {
      this.gizmo.setMode("rotate");
      this.gizmo.setSpace("local");
    }
    this.attachGizmo();
  }

  private attachGizmo(): void {
    const slot = this.mode && this.selected?.kind === "board" ? this.slots.get(this.selected.id) : undefined;
    if (slot?.outer.visible) this.gizmo.attach(slot.outer);
    else this.gizmo.detach();
    this.request();
  }

  /** The place of a board as the gizmo has moved or turned it, rounded to 0.1. */
  private gizmoPlace(id: string): AsmPlace {
    const round = (v: number) => Math.round(v * 10) / 10 + 0;
    const p = this.placeOf(id);
    if (this.mode !== "rotate") return { ...p, x: round(p.x), y: round(p.y), z: round(p.z) };
    const slot = this.slots.get(id)!;
    const e = new THREE.Matrix4().makeRotationFromQuaternion(slot.outer.quaternion).elements;   // column-major
    const turn = anglesOf([e[0], e[4], e[8], e[1], e[5], e[9], e[2], e[6], e[10]]);
    return { ...this.placeOf(id), ...turn };
  }

  private place(slot: Slot, place: AsmPlace): void {
    slot.place = { ...place };
    const t = worldTransform(slot.info, place);
    slot.inner.position.set(...t.offset);
    slot.outer.position.set(...t.position);
    const m = t.matrix;
    slot.outer.quaternion.setFromRotationMatrix(new THREE.Matrix4().set(
      m[0], m[1], m[2], 0, m[3], m[4], m[5], 0, m[6], m[7], m[8], 0, 0, 0, 0, 1));
    slot.outer.updateMatrixWorld(true);
  }

  /** Move one board without rebuilding the scene (typing in the inspector). */
  movePreview(id: string, place: AsmPlace): void {
    const slot = this.slots.get(id);
    if (!slot) return;
    this.place(slot, place);
    this.updateOutline();
    this.request();
  }

  // ---- cables ---------------------------------------------------------------- //

  setCables(list: SceneCable[]): void {
    this.cables.clear();
    for (const c of list) {
      const group = new THREE.Group();
      group.userData.cableId = c.id;
      const sel = this.selected?.kind === "cable" && this.selected.id === c.id;
      for (const w of c.wires) {
        if (w.points.length < 2) continue;
        const curve = new THREE.CatmullRomCurve3(w.points.map((p) => new THREE.Vector3(...toWorld(p))));
        const r = (c.radius / 1000) * (sel ? 1.2 : 1);
        const geo = new THREE.TubeGeometry(curve, 48, r, 6, false);
        const mat = new THREE.MeshStandardMaterial({ color: w.color, roughness: 0.5, emissive: sel ? ACCENT : 0x000000, emissiveIntensity: sel ? 0.25 : 0 });
        group.add(new THREE.Mesh(geo, mat));
      }
      for (const p of c.plugs) group.add(this.plug(p, sel));
      this.cables.add(group);
    }
    this.request();
  }

  /** A plug housing: dark for a female plug (a socket on a pin header), light with pins
   *  showing for a male one. */
  private plug(p: ScenePlug, sel: boolean): THREE.Object3D {
    const along = new THREE.Vector3(...toWorldDir(p.along)).normalize();
    const across = new THREE.Vector3(...toWorldDir(p.across)).normalize();
    const thick = new THREE.Vector3().crossVectors(along, across).normalize();
    const group = new THREE.Group();
    group.matrixAutoUpdate = false;
    group.matrix.makeBasis(along, across, thick).setPosition(...toWorld(p.center));
    const [l, w, h] = p.size.map((v) => v / 1000);
    const color = p.gender ? PLUG_COLOR[p.gender] : PLUG_COLOR.none;
    const mat = new THREE.MeshStandardMaterial({ color, roughness: 0.6, emissive: sel ? ACCENT : 0x000000, emissiveIntensity: sel ? 0.2 : 0 });
    group.add(new THREE.Mesh(new THREE.BoxGeometry(l, w, h), mat));
    if (p.gender === "male") {        // pins sticking out toward the board's connector
      const pin = new THREE.MeshStandardMaterial({ color: 0xd4af37, metalness: 0.8, roughness: 0.3 });
      const n = Math.max(1, Math.round(w / 0.00254));
      for (let i = 0; i < n; i++) {
        const m = new THREE.Mesh(new THREE.BoxGeometry(l * 0.35, 0.0006, 0.0006), pin);
        m.position.set(-l * 0.6, (i - (n - 1) / 2) * (w / n), 0);
        group.add(m);
      }
    }
    group.updateMatrixWorld(true);
    return group;
  }

  // ---- selection --------------------------------------------------------------- //

  select(sel: { kind: "board" | "cable"; id: string } | null): void {
    this.selected = sel;
    this.updateOutline();
    this.attachGizmo();
  }

  private updateOutline(): void {
    if (this.outline) {
      this.scene.remove(this.outline);
      this.outline.dispose();
      this.outline = null;
    }
    const slot = this.selected?.kind === "board" ? this.slots.get(this.selected.id) : undefined;
    if (slot?.outer.visible) {
      this.outline = new THREE.BoxHelper(slot.outer, ACCENT);
      this.scene.add(this.outline);
    }
  }

  private ray(e: PointerEvent): THREE.Raycaster {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), this.camera);
    return ray;
  }

  private hit(e: PointerEvent): { kind: "board" | "cable"; id: string; point: THREE.Vector3 } | null {
    const ray = this.ray(e);
    const hits = ray.intersectObjects([this.boards, this.cables], true);
    for (const h of hits) {
      let o: THREE.Object3D | null = h.object;
      while (o) {
        if (!o.visible) break;
        if (o.userData.boardId) return { kind: "board", id: o.userData.boardId, point: h.point };
        if (o.userData.cableId) return { kind: "cable", id: o.userData.cableId, point: h.point };
        o = o.parent;
      }
    }
    return null;
  }

  private downAt: [number, number] | null = null;

  private down(e: PointerEvent): void {
    if (e.button !== 0) return;
    this.turned = false;
    this.downAt = [e.clientX, e.clientY];
    // with handles shown only the handles move the board: a touch or pen press has no hover
    // before it, so the gizmo may not know yet that the press is on one of its handles
    if (this.gizmo.object) return;
    const h = this.hit(e);
    if (h?.kind === "board" && this.selected?.kind === "board" && this.selected.id === h.id) {
      // drag the selected board across the plane of its bottom face
      const slot = this.slots.get(h.id)!;
      const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -slot.outer.position.y);
      const start = this.ray(e).ray.intersectPlane(plane, new THREE.Vector3());
      if (start) {
        this.drag = { id: h.id, plane, start, place: this.placeOf(h.id) };
        this.controls.enabled = false;
        this.renderer.domElement.setPointerCapture(e.pointerId);
      }
    }
  }

  private placeOf(id: string): AsmPlace {
    const s = this.slots.get(id)!;
    const o = s.outer;
    return { ...(s.place ?? { rot: 0, rx: 0, ry: 0 }), x: o.position.x * 1000, y: o.position.z * 1000, z: o.position.y * 1000 } as AsmPlace;
  }

  private dragged(e: PointerEvent): AsmPlace | null {
    if (!this.drag) return null;
    const p = this.ray(e).ray.intersectPlane(this.drag.plane, new THREE.Vector3());
    if (!p) return null;
    const round = (v: number) => Math.round(v * 10) / 10;
    return { ...this.drag.place, x: round(this.drag.place.x + (p.x - this.drag.start.x) * 1000), y: round(this.drag.place.y + (p.z - this.drag.start.z) * 1000) };
  }

  private move(e: PointerEvent): void {
    const place = this.dragged(e);
    if (!place || !this.drag) return;
    this.movePreview(this.drag.id, place);
    this.on.moving(this.drag.id, place);
  }

  private up(e: PointerEvent): void {
    const click = !this.turned && this.downAt && Math.hypot(e.clientX - this.downAt[0], e.clientY - this.downAt[1]) < 4;
    this.downAt = null;
    if (this.drag) {
      const place = this.dragged(e);
      const id = this.drag.id;
      this.drag = null;
      this.controls.enabled = true;
      if (place && !click) return this.on.moved(id, place);
    }
    if (click) {
      const h = this.hit(e);
      this.on.pick(h?.kind ?? null, h?.id ?? "");
    }
  }

  // ---- camera ------------------------------------------------------------------ //

  private bounds(): THREE.Box3 {
    const box = new THREE.Box3();
    for (const s of this.slots.values()) if (s.outer.visible) box.expandByObject(s.outer);
    if (!box.isEmpty()) box.expandByObject(this.cables);      // a cable arcing above the boards stays in view
    if (box.isEmpty()) box.setFromCenterAndSize(new THREE.Vector3(), new THREE.Vector3(0.1, 0.01, 0.1));
    return box;
  }

  fit(): void {
    const box = this.bounds();
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.length() / 2, 0.01);
    this.controls.minDistance = radius * 0.04;
    this.controls.maxDistance = radius * 40;
    this.camera.near = radius / 250;
    this.camera.far = radius * 120;
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(center);
    this.camera.position.copy(center).addScaledVector(new THREE.Vector3(0.6, 0.9, 1.1).normalize(), this.distance(radius));
    this.controls.update();
    this.request();
  }

  /** How far the camera stands so a sphere of this radius fits the narrower side of the stage. */
  private distance(radius: number): number {
    const vfov = (this.camera.fov * Math.PI) / 180;
    const hfov = 2 * Math.atan(Math.tan(vfov / 2) * this.camera.aspect);
    return (radius * 1.08) / Math.sin(Math.min(vfov, hfov) / 2);
  }

  view(kind: "top" | "iso"): void {
    if (kind === "iso") return this.fit();
    const box = this.bounds();
    const center = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3());
    this.camera.position.set(center.x, center.y + this.distance(Math.hypot(size.x, size.z) / 2), center.z + 0.0001);
    this.controls.target.copy(center);
    this.controls.update();
    this.request();
  }

  // ---- export ------------------------------------------------------------------- //

  /** The placed boards as one binary glTF (cables, outline and helpers left out). */
  async exportGlb(): Promise<ArrayBuffer> {
    const { GLTFExporter } = await import("three/examples/jsm/exporters/GLTFExporter.js");
    const root = new THREE.Group();
    for (const s of this.slots.values()) if (s.outer.visible) root.add(s.outer.clone(true));
    return (await new GLTFExporter().parseAsync(root, { binary: true })) as ArrayBuffer;
  }
}
