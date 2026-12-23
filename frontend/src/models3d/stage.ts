// One three.js stage shared by the 3D scene, the molecule, the build mode and the
// geometry lab: renderer, camera, orbit controls, resize and the frame loop.
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

export class Stage {
  readonly renderer: THREE.WebGLRenderer;
  readonly scene: THREE.Scene;
  readonly camera: THREE.PerspectiveCamera;
  readonly controls: OrbitControls;
  readonly root: THREE.Group;
  private frames: ((dt: number, elapsed: number) => void)[] = [];
  private clock = new THREE.Clock();
  private raf = 0;
  private observer: ResizeObserver | null = null;

  constructor(private container: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(container.clientWidth || 640, container.clientHeight || 420);
    this.renderer.localClippingEnabled = true;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#070c14');

    this.camera = new THREE.PerspectiveCamera(45, (container.clientWidth || 640) / (container.clientHeight || 420), 0.1, 400);
    this.camera.position.set(6, 5, 9);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.minDistance = 1.5;
    this.controls.maxDistance = 90;

    this.root = new THREE.Group();
    this.scene.add(this.root);

    const key = new THREE.DirectionalLight('#dfefff', 3.4);
    key.position.set(6, 10, 8);
    const fill = new THREE.DirectionalLight('#6aa8ff', 1.5);
    fill.position.set(-8, -4, -6);
    const rim = new THREE.HemisphereLight('#9fd0ff', '#0a1220', 1.5);
    const ambient = new THREE.AmbientLight('#4a6a8a', 0.9);
    this.scene.add(key, fill, rim, ambient);

    const grid = new THREE.GridHelper(40, 40, '#1d3450', '#122033');
    grid.position.y = -0.02;
    this.scene.add(grid);

    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(container);
    this.loop();
  }

  onFrame(callback: (dt: number, elapsed: number) => void) {
    this.frames.push(callback);
    return () => {
      this.frames = this.frames.filter(item => item !== callback);
    };
  }

  private loop = () => {
    this.raf = requestAnimationFrame(this.loop);
    const dt = Math.min(this.clock.getDelta(), 0.05);
    const elapsed = this.clock.elapsedTime;
    this.frames.forEach(callback => callback(dt, elapsed));
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  };

  resize() {
    const width = this.container.clientWidth || 640;
    const height = this.container.clientHeight || 420;
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
  }

  fit(object: THREE.Object3D, padding = 1.25) {
    const box = new THREE.Box3().setFromObject(object);
    if (box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3());
    const centre = box.getCenter(new THREE.Vector3());
    const radius = Math.max(Math.max(size.x, size.y, size.z) * 0.5, 0.8);
    const distance = (radius * padding) / Math.sin((this.camera.fov * Math.PI) / 360);
    const direction = new THREE.Vector3(0.7, 0.55, 1).normalize();
    this.camera.position.copy(centre.clone().add(direction.multiplyScalar(distance)));
    this.controls.target.copy(centre);
    this.controls.update();
    this.camera.far = Math.max(200, distance * 6);
    this.camera.updateProjectionMatrix();
  }

  screenshot(): string {
    this.renderer.render(this.scene, this.camera);
    return this.renderer.domElement.toDataURL('image/png');
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.observer?.disconnect();
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}

export function downloadDataUrl(dataUrl: string, filename: string) {
  const link = document.createElement('a');
  link.href = dataUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
}
