// The scene document, the material table and the unit geometry the backend also
// uses (backend/jarvis/models3d/scene.py and glb.py). One convention, two sides.
import * as THREE from 'three';

export type Primitive = 'box' | 'sphere' | 'cylinder' | 'cone' | 'torus' | 'polygon';
export type MaterialKind = 'matte' | 'metal' | 'glass' | 'emissive';

export type Part = {
  id: string;
  label: string;
  primitive: Primitive;
  position: [number, number, number];
  rotation: [number, number, number];
  scale: [number, number, number];
  color: string;
  material: MaterialKind;
  visible: boolean;
  points?: [number, number][] | null;
  shell?: boolean;
  // Torus only: how thick the ring is, as a fraction of its radius.
  tube?: number;
  // Only in build mode: parts pinned to each other hold together in the simulation.
  joints?: string[];
  fixed?: boolean;
};

export type Scene = {
  version: number;
  name: string;
  title: string;
  kind: string;
  generated_by: string;
  notes: string;
  created_at: string;
  parts: Part[];
};

export const MATERIALS: Record<MaterialKind, { density: number; restitution: number; friction: number; metalness: number; roughness: number; opacity: number }> = {
  matte: { density: 1.1, restitution: 0.25, friction: 0.75, metalness: 0.05, roughness: 0.85, opacity: 1 },
  metal: { density: 7.8, restitution: 0.45, friction: 0.4, metalness: 0.9, roughness: 0.25, opacity: 1 },
  glass: { density: 2.5, restitution: 0.6, friction: 0.2, metalness: 0.0, roughness: 0.08, opacity: 0.35 },
  emissive: { density: 0.6, restitution: 0.3, friction: 0.5, metalness: 0.0, roughness: 0.4, opacity: 1 },
};

export const MATERIAL_LABEL: Record<MaterialKind, string> = {
  matte: 'مطفي',
  metal: 'معدن',
  glass: 'زجاج',
  emissive: 'مضيء',
};

export const PRIMITIVE_LABEL: Record<Primitive, string> = {
  box: 'مكعب',
  sphere: 'كرة',
  cylinder: 'أسطوانة',
  cone: 'مخروط',
  torus: 'حلقة',
  polygon: 'مضلع',
};

/** The unit geometry for a primitive, exactly as the GLB exporter builds it. */
export function unitGeometry(primitive: Primitive, points?: [number, number][] | null, tube?: number): THREE.BufferGeometry {
  switch (primitive) {
    case 'sphere':
      return new THREE.SphereGeometry(0.5, 32, 20);
    case 'cylinder':
      return new THREE.CylinderGeometry(0.5, 0.5, 1, 32);
    case 'cone':
      return new THREE.ConeGeometry(0.5, 1, 32);
    case 'torus':
      return new THREE.TorusGeometry(0.5, tube ?? 0.2, 16, 40);
    case 'polygon': {
      const shape = new THREE.Shape();
      const list = points && points.length >= 3 ? points : [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]];
      const xs = list.map(p => p[0]);
      const ys = list.map(p => p[1]);
      const span = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys), 1e-6);
      const cx = (Math.max(...xs) + Math.min(...xs)) / 2;
      const cy = (Math.max(...ys) + Math.min(...ys)) / 2;
      list.forEach(([x, y], index) => {
        const px = (x - cx) / span;
        const py = (y - cy) / span;
        if (index === 0) shape.moveTo(px, py);
        else shape.lineTo(px, py);
      });
      shape.closePath();
      return new THREE.ExtrudeGeometry(shape, { depth: 1, bevelEnabled: false }).translate(0, 0, -0.5);
    }
    case 'box':
    default:
      return new THREE.BoxGeometry(1, 1, 1);
  }
}

export function materialFor(part: Part): THREE.MeshStandardMaterial {
  const spec = MATERIALS[part.material] ?? MATERIALS.matte;
  const color = new THREE.Color(part.color || '#7cc4ff');
  const material = new THREE.MeshStandardMaterial({
    color,
    metalness: spec.metalness,
    roughness: spec.roughness,
    transparent: spec.opacity < 1,
    opacity: spec.opacity,
    side: spec.opacity < 1 ? THREE.DoubleSide : THREE.FrontSide,
  });
  if (part.material === 'emissive') {
    material.emissive = color.clone();
    material.emissiveIntensity = 0.85;
  }
  return material;
}

export const PALETTE = ['#7cc4ff', '#ff8a3d', '#8ef0a8', '#ffd166', '#c792ff', '#ff6b8b', '#5ce1e6', '#f4f4f4'];

export function newPart(overrides: Partial<Part> = {}): Part {
  return {
    id: `part-${Math.random().toString(36).slice(2, 8)}`,
    label: '',
    primitive: 'box',
    position: [0, 0, 0],
    rotation: [0, 0, 0],
    scale: [1, 1, 1],
    color: PALETTE[Math.floor(Math.random() * PALETTE.length)],
    material: 'matte',
    visible: true,
    ...overrides,
  };
}
