// The 3D workspace: parts drawn from the scene document, and the same parts as
// rigid bodies in Rapier when the simulation runs. The React layer owns the
// document; this class owns three.js and the physics world, and reports back what
// he changed. Theme, gesture and voice layers talk to this object, not inside it.
import * as THREE from 'three';
import RAPIER from '@dimforge/rapier3d-compat';

// One shared initialisation for the whole app. RAPIER.init() is async and the
// wasm cannot be used before it resolves, so every caller awaits this same
// promise instead of racing it.
let rapierPromise: Promise<typeof RAPIER> | null = null;
export function loadRapier(): Promise<typeof RAPIER> {
  if (!rapierPromise) {
    rapierPromise = RAPIER.init().then(() => RAPIER);
  }
  return rapierPromise;
}
import { Stage } from './stage';
import { MATERIALS, materialFor, newPart, unitGeometry, type Part, type Scene } from './types';

export type ViewerStatus = {
  running: boolean;
  steps: number;
  selected: string | null;
  bodies: number;
  mode: 'orbit' | 'push' | 'joint' | 'pick';
};

type BodyEntry = { body: RAPIER.RigidBody; part: Part };

export class ViewerEngine {
  readonly stage: Stage;
  private meshes = new Map<string, THREE.Mesh>();
  private edges = new Map<string, THREE.LineSegments>();
  private joints = new Map<string, THREE.Line>();
  private bodies = new Map<string, BodyEntry>();
  private world: RAPIER.World | null = null;
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2();
  private running = false;
  private steps = 0;
  private selected: string | null = null;
  private jointPick: string[] = [];
  private dragging = false;
  private ready = false;
  private building = false;
  physicsError = '';
  private scene: Scene;
  private status: ViewerStatus = { running: false, steps: 0, selected: null, bodies: 0, mode: 'orbit' };

  onSelect: (id: string | null) => void = () => {};
  onStatus: (status: ViewerStatus) => void = () => {};
  onJoint: (a: string, b: string) => void = () => {};

  constructor(container: HTMLElement, scene: Scene) {
    this.stage = new Stage(container);
    this.scene = scene;
    this.sync(scene);
    this.stage.fit(this.stage.root);
    this.stage.onFrame(() => this.frame());
    const dom = this.stage.renderer.domElement;
    dom.addEventListener('pointerdown', this.onPointerDown);
    dom.addEventListener('pointerup', this.onPointerUp);
    void this.initPhysics();
  }

  private async initPhysics() {
    try {
      await loadRapier();
    } catch (error) {
      this.physicsError = `المحاكاة مش شغالة: ${error instanceof Error ? error.message : String(error)}`;
      console.warn('rapier init failed', error);
      this.emit();
      return;
    }
    this.ready = true;
    // The scene may already be loaded by now; build the bodies from whatever is
    // in hand once, and only once, so a body is never created on a freed world.
    try {
      this.buildWorld();
      this.sync(this.scene);
    } catch (error) {
      this.physicsError = `المحاكاة مش شغالة: ${error instanceof Error ? error.message : String(error)}`;
      console.warn('physics init failed', error);
    }
    this.emit();
  }

  private emit() {
    this.status = {
      running: this.running,
      steps: this.steps,
      selected: this.selected,
      bodies: this.bodies.size,
      mode: this.status.mode,
    };
    this.onStatus({ ...this.status });
  }

  // ------------------------------------------------------------------ document
  sync(scene: Scene) {
    const hadMeshes = this.meshes.size > 0;
    this.scene = scene;
    const seen = new Set<string>();
    for (const part of scene.parts) {
      seen.add(part.id);
      let mesh = this.meshes.get(part.id);
      if (!mesh) {
        mesh = new THREE.Mesh(unitGeometry(part.primitive, part.points, part.tube), materialFor(part));
        mesh.castShadow = true;
        mesh.userData.partId = part.id;
        this.stage.root.add(mesh);
        this.meshes.set(part.id, mesh);
        const edge = new THREE.LineSegments(
          new THREE.EdgesGeometry(mesh.geometry, 25),
          new THREE.LineBasicMaterial({ color: '#5ce1e6', transparent: true, opacity: 0.55 }),
        );
        mesh.add(edge);
        this.edges.set(part.id, edge);
      }
      mesh.geometry.dispose();
      mesh.geometry = unitGeometry(part.primitive, part.points, part.tube);
      const spec = MATERIALS[part.material] ?? MATERIALS.matte;
      const material = mesh.material as THREE.MeshStandardMaterial;
      material.color.set(part.color);
      material.metalness = spec.metalness;
      material.roughness = spec.roughness;
      material.transparent = spec.opacity < 1;
      material.opacity = spec.opacity;
      if (part.material === 'emissive') {
        material.emissive.set(part.color);
        material.emissiveIntensity = 0.85;
      } else {
        material.emissive.set('#000000');
      }
      const edge = this.edges.get(part.id);
      if (edge) {
        edge.geometry.dispose();
        edge.geometry = new THREE.EdgesGeometry(mesh.geometry, 25);
        (edge.material as THREE.LineBasicMaterial).color.set(part.id === this.selected ? '#ffd166' : '#5ce1e6');
        (edge.material as THREE.LineBasicMaterial).opacity = part.id === this.selected ? 1 : 0.45;
      }
      mesh.visible = part.visible;
      if (!this.running) {
        mesh.position.set(...part.position);
        mesh.rotation.set(
          THREE.MathUtils.degToRad(part.rotation[0]),
          THREE.MathUtils.degToRad(part.rotation[1]),
          THREE.MathUtils.degToRad(part.rotation[2]),
        );
        mesh.scale.set(...part.scale);
      }
    }
    for (const [id, mesh] of this.meshes) {
      if (!seen.has(id)) {
        this.stage.root.remove(mesh);
        mesh.geometry.dispose();
        (mesh.material as THREE.Material).dispose();
        this.meshes.delete(id);
        this.edges.delete(id);
      }
    }
    this.drawJoints();
    // A scene that lands before Rapier finished starting up still gets bodies:
    // build them here, once, guarded so a freed world is never touched.
    if (this.ready && this.scene.parts.length > 0 && this.bodies.size === 0 && !this.building) {
      this.building = true;
      try {
        this.buildWorld();
      } catch (error) {
        console.warn('physics build failed', error);
      } finally {
        this.building = false;
      }
    }
    // A scene that arrives from the backend is framed once, so he sees the whole
    // model instead of the inside of one sphere.
    if (!hadMeshes && this.meshes.size > 0) this.stage.fit(this.stage.root, 1.7);

  }

  private drawJoints() {
    for (const line of this.joints.values()) {
      this.stage.root.remove(line);
      line.geometry.dispose();
    }
    this.joints.clear();
    for (const part of this.scene.parts) {
      for (const otherId of part.joints ?? []) {
        if (otherId < part.id) continue;
        const a = this.meshes.get(part.id);
        const b = this.meshes.get(otherId);
        if (!a || !b) continue;
        const geometry = new THREE.BufferGeometry().setFromPoints([a.position.clone(), b.position.clone()]);
        const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: '#ff8a3d', linewidth: 2 }));
        this.stage.root.add(line);
        this.joints.set(`${part.id}-${otherId}`, line);
      }
    }
  }

  select(id: string | null) {
    this.selected = id;
    this.emit();
    this.onSelect(id);
    this.sync(this.scene);
  }

  setMode(mode: ViewerStatus['mode']) {
    this.status.mode = mode;
    this.jointPick = [];
    this.emit();
  }

  // ------------------------------------------------------------------- physics
  private colliderFor(part: Part): RAPIER.ColliderDesc {
    const [sx, sy, sz] = part.scale;
    const spec = MATERIALS[part.material] ?? MATERIALS.matte;
    let desc: RAPIER.ColliderDesc;
    switch (part.primitive) {
      case 'sphere':
        desc = RAPIER.ColliderDesc.ball(Math.max(sx, sy, sz) * 0.5);
        break;
      case 'cylinder':
        desc = RAPIER.ColliderDesc.cylinder(Math.abs(sy) * 0.5, Math.max(sx, sz) * 0.5);
        break;
      case 'cone':
        desc = RAPIER.ColliderDesc.cone(Math.abs(sy) * 0.5, Math.max(sx, sz) * 0.5);
        break;
      case 'torus':
        desc = RAPIER.ColliderDesc.cylinder(Math.abs(sy) * 0.2, Math.max(sx, sz) * 0.7);
        break;
      default:
        desc = RAPIER.ColliderDesc.cuboid(Math.abs(sx) * 0.5, Math.abs(sy) * 0.5, Math.abs(sz) * 0.5);
    }
    return desc.setDensity(spec.density).setRestitution(spec.restitution).setFriction(spec.friction);
  }

  private buildWorld(gravity = 9.81) {
    if (!this.ready) return;
    this.world?.free();
    this.world = new RAPIER.World({ x: 0, y: -gravity, z: 0 });
    this.world.timestep = 1 / 60;
    this.bodies.clear();
    const groundBody = this.world.createRigidBody(RAPIER.RigidBodyDesc.fixed().setTranslation(0, -0.5, 0));
    this.world.createCollider(RAPIER.ColliderDesc.cuboid(30, 0.5, 30).setFriction(0.9).setRestitution(0.1), groundBody);
    for (const part of this.scene.parts) {
      if (!part.visible) continue;
      const [x, y, z] = part.position;
      const desc = RAPIER.RigidBodyDesc.dynamic()
        .setTranslation(x, y, z)
        .setRotation(new THREE.Quaternion().setFromEuler(new THREE.Euler(
          THREE.MathUtils.degToRad(part.rotation[0]),
          THREE.MathUtils.degToRad(part.rotation[1]),
          THREE.MathUtils.degToRad(part.rotation[2]),
        )))
        .setLinearDamping(0.05)
        .setAngularDamping(0.1);
      const body = this.world.createRigidBody(desc);
      this.world.createCollider(this.colliderFor(part), body);
      this.bodies.set(part.id, { body, part });
    }
    for (const part of this.scene.parts) {
      for (const otherId of part.joints ?? []) {
        if (otherId < part.id) continue;
        const a = this.bodies.get(part.id);
        const b = this.bodies.get(otherId);
        if (!a || !b) continue;
        const joint = RAPIER.JointData.fixed(
          { x: 0, y: 0, z: 0 },
          { x: 0, y: 0, z: 0, w: 1 },
          { x: b.body.translation().x - a.body.translation().x, y: b.body.translation().y - a.body.translation().y, z: b.body.translation().z - a.body.translation().z },
          { x: 0, y: 0, z: 0, w: 1 },
        );
        this.world.createImpulseJoint(joint, a.body, b.body, true);
      }
    }
    this.steps = 0;
    this.emit();
  }

  setGravity(value: number) {
    if (!this.world) return;
    this.world.gravity = { x: 0, y: -Math.abs(value), z: 0 };
  }

  play() {
    if (!this.world) return;
    this.running = true;
    this.emit();
  }

  pause() {
    this.running = false;
    this.commitToDocument();
    this.emit();
  }

  reset() {
    this.running = false;
    this.steps = 0;
    this.buildWorld(Math.abs(this.world?.gravity.y ?? 9.81));
    this.sync(this.scene);
    this.emit();
  }

  explode(strength: number) {
    if (!this.world) return;
    const centre = new THREE.Vector3();
    let count = 0;
    for (const { body } of this.bodies.values()) {
      const t = body.translation();
      centre.add(new THREE.Vector3(t.x, t.y, t.z));
      count += 1;
    }
    if (!count) return;
    centre.divideScalar(count);
    for (const { body } of this.bodies.values()) {
      const t = body.translation();
      const direction = new THREE.Vector3(t.x - centre.x, t.y - centre.y, t.z - centre.z);
      if (direction.lengthSq() < 1e-6) direction.set(Math.random() - 0.5, Math.random(), Math.random() - 0.5);
      direction.normalize();
      const magnitude = strength * body.mass() * 0.12;
      body.applyImpulse({ x: direction.x * magnitude, y: direction.y * magnitude + magnitude * 0.15, z: direction.z * magnitude }, true);
    }
    this.running = true;
    this.emit();
  }

  drop(height = 4) {
    if (!this.world) return;
    for (const { body } of this.bodies.values()) {
      const t = body.translation();
      body.setTranslation({ x: t.x, y: t.y + height, z: t.z }, true);
      body.setLinvel({ x: 0, y: 0, z: 0 }, true);
      body.setAngvel({ x: 0, y: 0, z: 0 }, true);
    }
    this.running = true;
    this.emit();
  }

  throwSelected() {
    const entry = this.selected ? this.bodies.get(this.selected) : null;
    if (!entry) return;
    const direction = new THREE.Vector3();
    this.stage.camera.getWorldDirection(direction);
    const magnitude = entry.body.mass() * 12;
    entry.body.applyImpulse({ x: direction.x * magnitude, y: direction.y * magnitude + magnitude * 0.2, z: direction.z * magnitude }, true);
    this.running = true;
    this.emit();
  }

  private push(direction: number) {
    const entry = this.selected ? this.bodies.get(this.selected) : null;
    if (!entry) return;
    const forward = new THREE.Vector3();
    this.stage.camera.getWorldDirection(forward);
    const magnitude = entry.body.mass() * 2.4 * direction;
    entry.body.applyImpulse({ x: forward.x * magnitude, y: forward.y * magnitude, z: forward.z * magnitude }, true);
    this.running = true;
  }

  private commitToDocument() {
    if (!this.world) return;
    for (const part of this.scene.parts) {
      const entry = this.bodies.get(part.id);
      if (!entry) continue;
      const t = entry.body.translation();
      const r = entry.body.rotation();
      const euler = new THREE.Euler().setFromQuaternion(new THREE.Quaternion(r.x, r.y, r.z, r.w));
      part.position = [round(t.x), round(t.y), round(t.z)];
      part.rotation = [round(THREE.MathUtils.radToDeg(euler.x)), round(THREE.MathUtils.radToDeg(euler.y)), round(THREE.MathUtils.radToDeg(euler.z))];
    }
  }

  /** Bakes the simulated positions into the document so an edit does not snap back. */
  settle(): Scene {
    this.commitToDocument();
    this.running = false;
    this.emit();
    return { ...this.scene, parts: this.scene.parts.map(part => ({ ...part })) };
  }

  private frame() {
    const world = this.world;
    if (!world || this.building) return;
    if (this.running) {
      world.step();
      this.steps += 1;
      for (const [id, entry] of this.bodies) {
        const mesh = this.meshes.get(id);
        if (!mesh) continue;
        const t = entry.body.translation();
        const r = entry.body.rotation();
        mesh.position.set(t.x, t.y, t.z);
        mesh.quaternion.set(r.x, r.y, r.z, r.w);
      }
      for (const line of this.joints.values()) line.geometry.attributes.position.needsUpdate = true;
      if (this.steps % 10 === 0) this.emit();
    }
  }

  // ------------------------------------------------------------------- picking
  private setPointer(event: PointerEvent) {
    const rect = this.stage.renderer.domElement.getBoundingClientRect();
    this.pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
  }

  private pick(): string | null {
    this.raycaster.setFromCamera(this.pointer, this.stage.camera);
    const visible = [...this.meshes.values()].filter(mesh => mesh.visible);
    const hits = this.raycaster.intersectObjects(visible, false);
    return hits.length ? String(hits[0].object.userData.partId) : null;
  }

  private onPointerDown = (event: PointerEvent) => {
    if (event.button !== 0) return;
    this.setPointer(event);
    const hit = this.pick();
    if (this.status.mode === 'joint' && hit) {
      this.jointPick.push(hit);
      if (this.jointPick.length === 2) {
        this.onJoint(this.jointPick[0], this.jointPick[1]);
        this.jointPick = [];
      }
      return;
    }
    if (hit) this.select(hit);
    else this.select(null);
    if (this.status.mode === 'push' && hit) {
      this.dragging = true;
      this.select(hit);
    }
  };

  private onPointerUp = () => {
    this.dragging = false;
  };

  /** Push or pull the selected part while the pointer is held. */
  applyDragForce() {
    if (!this.dragging) return;
    this.push(1);
  }

  /** Parts he adds himself go through the same document as generated ones. */
  addPart(scene: Scene, overrides: Partial<Part> = {}): Scene {
    const part = newPart({
      position: [0, 1.5, 0],
      scale: [1, 1, 1],
      ...overrides,
    });
    return { ...scene, parts: [...scene.parts, part] };
  }


  // ------------------------------------------------------- actions from a layer
  // Hand, voice and mouse all land here, so one place decides what an action does
  // and every input reaches the same state.
  orbitBy(dx: number, dy: number) {
    const camera = this.stage.camera;
    const offset = camera.position.clone().sub(this.stage.controls.target);
    const spherical = new THREE.Spherical().setFromVector3(offset);
    spherical.theta -= dx * 0.01;
    spherical.phi = Math.max(0.12, Math.min(Math.PI - 0.12, spherical.phi - dy * 0.01));
    offset.setFromSpherical(spherical);
    camera.position.copy(this.stage.controls.target).add(offset);
    this.stage.controls.update();
  }

  zoomBy(factor: number) {
    const camera = this.stage.camera;
    const offset = camera.position.clone().sub(this.stage.controls.target);
    const distance = Math.max(1.2, Math.min(90, offset.length() * factor));
    offset.setLength(distance);
    camera.position.copy(this.stage.controls.target).add(offset);
    this.stage.controls.update();
  }

  /** A grab at a screen point: the part under it becomes the one being moved. */
  grabAtScreen(clientX: number, clientY: number): string | null {
    const rect = this.stage.renderer.domElement.getBoundingClientRect();
    this.pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    const hit = this.pick();
    if (hit) this.select(hit);
    return hit;
  }

  /** Move the grabbed part in the camera plane, in centimetres. */
  moveGrabbed(dx: number, dy: number) {
    if (!this.selected) return;
    const mesh = this.meshes.get(this.selected);
    const part = this.scene.parts.find(item => item.id === this.selected);
    if (!mesh || !part) return;
    const right = new THREE.Vector3();
    const up = new THREE.Vector3();
    this.stage.camera.matrixWorld.extractBasis(right, up, new THREE.Vector3());
    const move = right.multiplyScalar(dx).add(up.multiplyScalar(-dy));
    const next: [number, number, number] = [part.position[0] + move.x, part.position[1] + move.y, part.position[2] + move.z];
    part.position = next;
    mesh.position.set(...next);
    const entry = this.bodies.get(part.id);
    if (entry) entry.body.setTranslation({ x: next[0], y: next[1], z: next[2] }, true);
  }

  releaseGrabbed() {
    this.dragging = false;
  }

  rotateStep(degrees: number) {
    this.stage.root.rotation.y += THREE.MathUtils.degToRad(degrees);
  }

  deleteSelected() {
    if (!this.selected) return null;
    const id = this.selected;
    this.scene.parts = this.scene.parts.filter(part => part.id !== id);
    this.selected = null;
    this.sync(this.scene);
    this.emit();
    return id;
  }

  get selectedId() {
    return this.selected;
  }

  screenshot(): string {
    return this.stage.screenshot();
  }

  dispose() {
    const dom = this.stage.renderer.domElement;
    dom.removeEventListener('pointerdown', this.onPointerDown);
    dom.removeEventListener('pointerup', this.onPointerUp);
    this.world?.free();
    this.stage.dispose();
  }
}

function round(value: number) {
  return Math.round(value * 1000) / 1000;
}
