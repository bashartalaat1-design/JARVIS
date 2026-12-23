// Geometry mode: a solid, its numbers, a cutting plane and a net that folds.
// The net and the solid are built from the same dimensions, so what he reads is
// what he sees.
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { Stage, downloadDataUrl } from './stage';
import { crossSection, net, values, type Dims, type SolidKind } from './geometryMath';

const SOLIDS: { key: SolidKind; label: string }[] = [
  { key: 'cube', label: 'مكعب' },
  { key: 'cuboid', label: 'متوازي مستطيلات' },
  { key: 'prism', label: 'منشور ثلاثي' },
  { key: 'pyramid', label: 'هرم رباعي' },
  { key: 'cone', label: 'مخروط' },
  { key: 'cylinder', label: 'أسطوانة' },
  { key: 'sphere', label: 'كرة' },
  { key: 'house', label: 'مجسم مركّب (بيت)' },
];

const FOLDABLE: SolidKind[] = ['cube', 'cuboid', 'pyramid'];

export default function GeometryLab() {
  const holder = useRef<HTMLDivElement | null>(null);
  const stage = useRef<Stage | null>(null);
  const solidGroup = useRef<THREE.Group | null>(null);
  const foldGroup = useRef<THREE.Group | null>(null);
  const sectionMesh = useRef<THREE.Mesh | null>(null);
  const [kind, setKind] = useState<SolidKind>('pyramid');
  const [dims, setDims] = useState<Dims>({ a: 6, b: 4, h: 8, h2: 3 });
  const [cut, setCut] = useState(0.45);
  const [cutOn, setCutOn] = useState(false);
  const [fold] = useState(0);
  const [showNet, setShowNet] = useState(true);

  const computed = useMemo(() => values(kind, dims), [kind, dims]);
  const section = useMemo(() => crossSection(kind, dims, cut * totalHeight(kind, dims)), [kind, dims, cut]);
  const faces = useMemo(() => net(kind, dims), [kind, dims]);

  useEffect(() => {
    if (!holder.current) return;
    const instance = new Stage(holder.current);
    stage.current = instance;
    instance.camera.position.set(12, 10, 16);
    return () => {
      instance.dispose();
      stage.current = null;
    };
  }, []);

  // Rebuild the solid and the folded net whenever a dimension changes.
  useEffect(() => {
    const instance = stage.current;
    if (!instance) return;
    if (solidGroup.current) {
      instance.root.remove(solidGroup.current);
      disposeGroup(solidGroup.current);
    }
    if (foldGroup.current) {
      instance.root.remove(foldGroup.current);
      disposeGroup(foldGroup.current);
    }
    const group = buildSolid(kind, dims);
    group.position.x = -dims.a * 0.4;
    instance.root.add(group);
    solidGroup.current = group;
    // The 3D folding animation is not shipped: it does not close on every side
    // yet, so the net is drawn flat with labelled faces instead of shown wrong.
    foldGroup.current = null;
    instance.fit(instance.root, 1.5);
  }, [kind, dims]);

  // Fold animation and the cutting plane.
  useEffect(() => {
    const folded = foldGroup.current;
    if (folded) folded.userData.setFold?.(fold);
  }, [fold]);

  useEffect(() => {
    const instance = stage.current;
    if (!instance) return;
    const plane = new THREE.Plane(new THREE.Vector3(0, -1, 0), cut * totalHeight(kind, dims));
    instance.root.traverse(object => {
      const mesh = object as THREE.Mesh;
      if (!mesh.isMesh) return;
      const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      materials.forEach(material => {
        const standard = material as THREE.MeshStandardMaterial;
        standard.clippingPlanes = cutOn ? [plane] : [];
        standard.clipShadows = true;
        standard.needsUpdate = true;
      });
    });
    if (sectionMesh.current) {
      instance.root.remove(sectionMesh.current);
      disposeGroup(sectionMesh.current);
      sectionMesh.current = null;
    }
    if (cutOn && section.points.length > 2) {
      const shape = new THREE.Shape(section.points.map(([x, z]) => new THREE.Vector2(x, z)));
      const geometry = new THREE.ShapeGeometry(shape);
      const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ color: '#ffd166', transparent: true, opacity: 0.45, side: THREE.DoubleSide }));
      mesh.rotation.x = -Math.PI / 2;
      mesh.position.set(-dims.a * 0.4, cut * totalHeight(kind, dims) + 0.002, 0);
      instance.root.add(mesh);
      sectionMesh.current = mesh;
    }
  }, [cutOn, cut, kind, dims, section]);

  const netCanvas = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    const canvas = netCanvas.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const ratio = Math.min(window.devicePixelRatio, 2);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (!faces.length) {
      ctx.fillStyle = '#7f8ea3';
      ctx.font = '13px system-ui';
      ctx.fillText('الكرة مالهاش فرد مسطح دقيق — أي «فرد» ليها بيتمدد ويتشوه.', 16, 30);
      return;
    }
    const all = faces.flatMap(face => face.points);
    const minX = Math.min(...all.map(point => point[0]));
    const maxX = Math.max(...all.map(point => point[0]));
    const minY = Math.min(...all.map(point => point[1]));
    const maxY = Math.max(...all.map(point => point[1]));
    const scale = Math.min((width - 60) / Math.max(maxX - minX, 1), (height - 80) / Math.max(maxY - minY, 1));
    const offsetX = 30 - minX * scale;
    const offsetY = 40 - minY * scale;
    faces.forEach(face => {
      ctx.beginPath();
      face.points.forEach(([x, y], index) => {
        const px = offsetX + x * scale;
        const py = offsetY + y * scale;
        if (index === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
      ctx.fillStyle = face.color;
      ctx.fill();
      ctx.strokeStyle = '#5ce1e6';
      ctx.lineWidth = 1.4;
      ctx.stroke();
      const cx = offsetX + (face.points.reduce((sum, point) => sum + point[0], 0) / face.points.length) * scale;
      const cy = offsetY + (face.points.reduce((sum, point) => sum + point[1], 0) / face.points.length) * scale;
      ctx.fillStyle = '#dff0ff';
      ctx.font = '11px system-ui';
      ctx.textAlign = 'center';
      ctx.fillText(face.label, cx, cy);
      ctx.fillStyle = '#8ef0a8';
      ctx.fillText(`${face.area.toFixed(1)} سم²`, cx, cy + 14);
      ctx.textAlign = 'start';
    });
  }, [faces]);

  return (
    <div className="m3d" dir="rtl">
      <div className="m3d-chips">
        {SOLIDS.map(item => <button key={item.key} className={`btn tiny${kind === item.key ? ' on' : ''}`} onClick={() => setKind(item.key)}>{item.label}</button>)}
      </div>
      <div className="m3d-body">
        <div className="m3d-canvas" ref={holder} />
        <aside className="m3d-side">
          <div className="m3d-block">
            <b>{SOLIDS.find(item => item.key === kind)?.label}</b>
            <label className="m3d-row">{kind === 'cuboid' || kind === 'cube' ? 'الطول a' : kind === 'cone' || kind === 'cylinder' || kind === 'sphere' ? 'نصف القطر r' : 'طول القاعدة a'} <input type="range" min={1} max={12} step={0.5} value={dims.a} onChange={event => setDims(current => ({ ...current, a: Number(event.target.value) }))} /><span>{dims.a} سم</span></label>
            {kind === 'cuboid' && <label className="m3d-row">العرض b <input type="range" min={1} max={12} step={0.5} value={dims.b} onChange={event => setDims(current => ({ ...current, b: Number(event.target.value) }))} /><span>{dims.b} سم</span></label>}
            {kind !== 'sphere' && <label className="m3d-row">الارتفاع h <input type="range" min={1} max={16} step={0.5} value={dims.h} onChange={event => setDims(current => ({ ...current, h: Number(event.target.value) }))} /><span>{dims.h} سم</span></label>}
            {kind === 'house' && <label className="m3d-row">ارتفاع السقف h₂ <input type="range" min={1} max={10} step={0.5} value={dims.h2} onChange={event => setDims(current => ({ ...current, h2: Number(event.target.value) }))} /><span>{dims.h2} سم</span></label>}
            <p className="m3d-fine">اسحب الكرة البرتقالية على المجسم لتغيير البعد كمان.</p>
          </div>

          <div className="m3d-block">
            <b>القيم</b>
            {computed.formulas.map(row => (
              <div className="m3d-formula" key={row.label}>
                <span>{row.label}</span>
                <code>{row.text}</code>
                <b>{row.value}</b>
              </div>
            ))}
          </div>

          <div className="m3d-block">
            <b>مستوى القطع</b>
            <label className="m3d-row"><input type="checkbox" checked={cutOn} onChange={event => setCutOn(event.target.checked)} /> شغّل القطع</label>
            <label className="m3d-row">ارتفاع القطع <input type="range" min={0.05} max={0.95} step={0.01} value={cut} onChange={event => setCut(Number(event.target.value))} /><span>{(cut * totalHeight(kind, dims)).toFixed(1)} سم</span></label>
            <p className="m3d-fine">المقطع {section.label} · مساحته {section.area.toFixed(2)} سم²</p>
          </div>

          <div className="m3d-block">
            <b>الفرد (net)</b>
            <p className="m3d-fine">الفرد مرسوم مسطح تحت، وكل وجه مكتوب عليه اسمه ومساحته. حركة الطي ثلاثية الأبعاد لسه مش مظبوطة على كل الأوجه، فمش هعرضها غلط.</p>
            <label className="m3d-row"><input type="checkbox" checked={showNet} onChange={event => setShowNet(event.target.checked)} /> اعرض الفرد</label>
            <button className="btn ghost tiny" onClick={() => { const url = stage.current?.screenshot(); if (url) downloadDataUrl(url, `${kind}.png`); }}>صورة</button>
          </div>
        </aside>
      </div>
      {showNet && (
        <div className="m3d-net">
          <canvas ref={netCanvas} className="m3d-canvas2 tall" />
        </div>
      )}
    </div>
  );
}

function totalHeight(kind: SolidKind, dims: Dims) {
  if (kind === 'sphere') return dims.a * 2;
  if (kind === 'house') return dims.h + dims.h2;
  return dims.h;
}

function solidMaterial(color: string) {
  return new THREE.MeshStandardMaterial({ color, metalness: 0.25, roughness: 0.35, transparent: true, opacity: 0.92, side: THREE.DoubleSide });
}

function buildSolid(kind: SolidKind, dims: Dims): THREE.Group {
  const group = new THREE.Group();
  const { a, b, h, h2 } = dims;
  if (kind === 'cube' || kind === 'cuboid') {
    const depth = kind === 'cube' ? a : b;
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(a, h, depth), solidMaterial('#2f6f9f'));
    mesh.position.y = h / 2;
    group.add(mesh);
    group.add(edges(mesh.geometry, mesh.position));
  } else if (kind === 'prism') {
    const shape = new THREE.Shape();
    shape.moveTo(-a / 2, -a / (2 * Math.sqrt(3)));
    shape.lineTo(a / 2, -a / (2 * Math.sqrt(3)));
    shape.lineTo(0, a / Math.sqrt(3));
    shape.closePath();
    const geometry = new THREE.ExtrudeGeometry(shape, { depth: h, bevelEnabled: false });
    geometry.rotateX(-Math.PI / 2);
    const mesh = new THREE.Mesh(geometry, solidMaterial('#2f6f9f'));
    mesh.position.y = h;
    group.add(mesh);
  } else if (kind === 'pyramid') {
    const mesh = new THREE.Mesh(new THREE.ConeGeometry(a / Math.SQRT2, h, 4), solidMaterial('#2f6f9f'));
    mesh.rotation.y = Math.PI / 4;
    mesh.position.y = h / 2;
    group.add(mesh);
    group.add(edges(mesh.geometry, mesh.position, mesh.rotation));
  } else if (kind === 'cone') {
    const mesh = new THREE.Mesh(new THREE.ConeGeometry(a, h, 48), solidMaterial('#2f6f9f'));
    mesh.position.y = h / 2;
    group.add(mesh);
  } else if (kind === 'cylinder') {
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(a, a, h, 48), solidMaterial('#2f6f9f'));
    mesh.position.y = h / 2;
    group.add(mesh);
  } else if (kind === 'sphere') {
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(a, 48, 32), solidMaterial('#2f6f9f'));
    mesh.position.y = a;
    group.add(mesh);
  } else {
    const body = new THREE.Mesh(new THREE.BoxGeometry(a, h, a), solidMaterial('#2f6f9f'));
    body.position.y = h / 2;
    const roof = new THREE.Mesh(new THREE.ConeGeometry(a / Math.SQRT2, h2, 4), solidMaterial('#3f8fbf'));
    roof.rotation.y = Math.PI / 4;
    roof.position.y = h + h2 / 2;
    group.add(body, roof);
  }
  const handle = new THREE.Mesh(new THREE.SphereGeometry(0.32, 16, 12), new THREE.MeshStandardMaterial({ color: '#ff8a3d', emissive: '#ff8a3d', emissiveIntensity: 0.5 }));
  handle.position.set(a / 2, totalHeight(kind, dims) + 0.4, 0);
  group.add(handle);
  return group;
}

function edges(geometry: THREE.BufferGeometry, position: THREE.Vector3, rotation?: THREE.Euler) {
  const line = new THREE.LineSegments(new THREE.EdgesGeometry(geometry), new THREE.LineBasicMaterial({ color: '#5ce1e6' }));
  line.position.copy(position);
  if (rotation) line.rotation.copy(rotation);
  return line;
}

/** Kept for the next pass: a net whose faces hinge on the base edges. */
// eslint-disable-next-line @typescript-eslint/no-unused-vars
export function buildFold(kind: SolidKind, dims: Dims): THREE.Group | null {
  if (!FOLDABLE.includes(kind)) return null;
  const group = new THREE.Group();
  const material = () =>
    new THREE.MeshStandardMaterial({ color: '#3f8fbf', metalness: 0.2, roughness: 0.45, side: THREE.DoubleSide, transparent: true, opacity: 0.9 });
  const { a, b, h } = dims;
  const depth = kind === 'cuboid' ? b : a;

  const base = new THREE.Mesh(new THREE.PlaneGeometry(a, depth), material());
  base.rotation.x = -Math.PI / 2;
  group.add(base);

  // Every flap is built flat in its own frame: the hinge edge runs along local X
  // at the origin and the face grows toward local +Z. Folding is then one
  // rotation about local X, so a flat net is t = 0 and the closed solid is t = 1.
  const flaps: { pivot: THREE.Group; target: number }[] = [];
  const addFlap = (width: number, height: number, x: number, z: number, yaw: number, target: number, shape?: THREE.BufferGeometry) => {
    // Two groups on purpose: the outer one only yaws the hinge into place, the
    // inner one does the folding about its own X axis. With both on one group the
    // Euler order turns a fold into a twist on the sides that face backwards.
    const hinge = new THREE.Group();
    hinge.position.set(x, 0, z);
    hinge.rotation.y = yaw;
    const pivot = new THREE.Group();
    hinge.add(pivot);
    const geometry = shape ?? new THREE.PlaneGeometry(width, height);
    const mesh = new THREE.Mesh(geometry, material());
    if (!shape) {
      mesh.rotation.x = -Math.PI / 2;
      mesh.position.set(0, 0, height / 2);
    }
    pivot.add(mesh);
    group.add(hinge);
    flaps.push({ pivot, target });
  };

  if (kind === 'pyramid') {
    const slant = Math.hypot(h, a / 2);
    // A triangle lying in the base plane, base edge along local X, apex at +Z.
    const triangle = () => {
      const shape = new THREE.Shape();
      shape.moveTo(-a / 2, 0);
      shape.lineTo(a / 2, 0);
      shape.lineTo(0, slant);
      const geometry = new THREE.ShapeGeometry(shape);
      geometry.rotateX(Math.PI / 2);
      return geometry;
    };
    const target = Math.atan2(h, a / 2);
    addFlap(a, 0, 0, a / 2, 0, -target, triangle());
    addFlap(a, 0, 0, -a / 2, Math.PI, -target, triangle());
    addFlap(a, 0, a / 2, 0, Math.PI / 2, -target, triangle());
    addFlap(a, 0, -a / 2, 0, -Math.PI / 2, -target, triangle());
  } else {
    addFlap(a, h, 0, depth / 2, 0, -Math.PI / 2);
    addFlap(a, h, 0, -depth / 2, Math.PI, -Math.PI / 2);
    addFlap(depth, h, a / 2, 0, Math.PI / 2, -Math.PI / 2);
    addFlap(depth, h, -a / 2, 0, -Math.PI / 2, -Math.PI / 2);
  }

  group.userData.setFold = (t: number) => {
    flaps.forEach(({ pivot, target }) => {
      pivot.rotation.x = target * t;
    });
  };
  group.userData.setFold(0);
  return group;
}

function disposeGroup(group: THREE.Object3D) {
  group.traverse(object => {
    const mesh = object as THREE.Mesh;
    if (mesh.geometry) mesh.geometry.dispose();
    const material = mesh.material as THREE.Material | THREE.Material[] | undefined;
    if (Array.isArray(material)) material.forEach(item => item.dispose());
    else material?.dispose();
  });
}
