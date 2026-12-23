// The Iron Man layer: a skin over the same viewer, never a second viewer.
// It changes what the scene looks like and nothing about what it does - the
// camera, the parts, the physics and every action are the ones already running.
// One switch calls apply(false) and the plain HUD is back, untouched.
import * as THREE from 'three';
import type { Stage } from './stage';

const IRON_BG = '#02060b';
const PLAIN_BG = '#070c14';
const CYAN = '#5ff3ff';

export class ThemeLayer {
  private fadeGrid: THREE.Mesh | null = null;
  private on = false;

  constructor(private stage: Stage) {}

  get enabled() {
    return this.on;
  }

  apply(on: boolean) {
    this.on = on;
    this.stage.scene.background = new THREE.Color(on ? IRON_BG : PLAIN_BG);
    this.stage.grid.visible = !on;
    this.stage.setBloom(on);
    if (on) this.addFadeGrid();
    else this.removeFadeGrid();
    this.stage.root.traverse(object => {
      if (object instanceof THREE.LineSegments) {
        const material = object.material as THREE.LineBasicMaterial;
        // The selection colour is set by the viewer; only the resting accent
        // changes here, and it is restored to the plain palette when switched off.
        if (!object.userData.selected) {
          material.color.set(on ? CYAN : '#5ce1e6');
          material.opacity = on ? 0.85 : 0.45;
        }
      }
    });
  }

  /** A grid on the floor that fades out with distance instead of ending in a wall. */
  private addFadeGrid() {
    if (this.fadeGrid) return;
    const geometry = new THREE.PlaneGeometry(260, 260, 1, 1);
    const material = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      uniforms: {
        uColor: { value: new THREE.Color(CYAN) },
        uNear: { value: 4 },
        uFar: { value: 62 },
        uStrength: { value: 0.32 },
      },
      vertexShader: `
        varying vec3 vWorld;
        void main() {
          vec4 world = modelMatrix * vec4(position, 1.0);
          vWorld = world.xyz;
          gl_Position = projectionMatrix * viewMatrix * world;
        }
      `,
      fragmentShader: `
        varying vec3 vWorld;
        uniform vec3 uColor;
        uniform float uNear;
        uniform float uFar;
        uniform float uStrength;
        void main() {
          vec2 coord = vWorld.xz;
          vec2 cell = abs(fract(coord - 0.5) - 0.5) / fwidth(coord);
          float line = 1.0 - min(min(cell.x, cell.y), 1.0);
          // A second, coarser grid every 5 cm keeps the near field readable.
          vec2 coarse = abs(fract(coord / 5.0 - 0.5) - 0.5) / fwidth(coord / 5.0);
          float major = 1.0 - min(min(coarse.x, coarse.y), 1.0);
          float distanceToCamera = distance(vWorld.xz, cameraPosition.xz);
          float fade = 1.0 - smoothstep(uNear, uFar, distanceToCamera);
          float alpha = max(line * 0.55, major) * fade * uStrength;
          if (alpha < 0.004) discard;
          gl_FragColor = vec4(uColor, alpha);
        }
      `,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.rotation.x = -Math.PI / 2;
    mesh.position.y = -0.03;
    mesh.renderOrder = -1;
    this.stage.scene.add(mesh);
    this.fadeGrid = mesh;
  }

  private removeFadeGrid() {
    if (!this.fadeGrid) return;
    this.stage.scene.remove(this.fadeGrid);
    this.fadeGrid.geometry.dispose();
    (this.fadeGrid.material as THREE.Material).dispose();
    this.fadeGrid = null;
  }

  dispose() {
    this.apply(false);
  }
}
