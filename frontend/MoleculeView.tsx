// Molecule mode: RDKit gives the structure, the same Rapier engine runs the
// dynamics. Bonds are springs, atoms carry mass, temperature is how hard they
// jitter. Classical molecular dynamics, not quantum chemistry.
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import RAPIER from '@dimforge/rapier3d-compat';
import { loadRapier } from './viewer';
import { Stage } from './stage';
import { studioApi, type Molecule } from './api';
import { ATOM_COLOR, ATOM_MASS, COVALENT, embed3D, type Atom, type Bond, type MoleculeData } from './chem3d';
import { buildMoleculeInWorker, resetChemWorker } from './rdkitClient';

type Body = { body: RAPIER.RigidBody; mesh: THREE.Mesh };

export default function MoleculeView() {
  const holder = useRef<HTMLDivElement | null>(null);
  const stage = useRef<Stage | null>(null);
  const world = useRef<RAPIER.World | null>(null);
  const bodies = useRef<Body[]>([]);
  const bondMeshes = useRef<THREE.Mesh[]>([]);
  const molecule = useRef<MoleculeData | null>(null);
  const bonds = useRef<Bond[]>([]);
  const running = useRef(true);
  const temperature = useRef(300);
  const [data, setData] = useState<MoleculeData | null>(null);
  const [query, setQuery] = useState('water');
  const [library, setLibrary] = useState<Molecule[]>([]);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [playing, setPlaying] = useState(true);
  const [temp, setTemp] = useState(300);
  const [frames, setFrames] = useState(0);

  useEffect(() => {
    if (!holder.current) return;
    stage.current = new Stage(holder.current);
    void studioApi.molecules().then(result => setLibrary(result.molecules)).catch(() => undefined);
    void load('water');
    return () => {
      world.current?.free();
      stage.current?.dispose();
    };
  }, []);

  async function load(text: string) {
    setBusy('load');
    setError('');
    try {
      const resolved = await studioApi.resolveMolecule(text);
      const smiles = resolved.molecule?.smiles ?? text;
      const built = await buildMoleculeInWorker(smiles);
      molecule.current = built;
      bonds.current = built.bonds;
      setData(built);
      rebuild(built);
    } catch (err) {
      resetChemWorker();
      setError(`محرك الكيمياء مش شغال: ${err instanceof Error ? err.message : String(err)} — باقي البرنامج شغال عادي.`);
    } finally {
      setBusy('');
    }
  }

  async function rebuild(built: MoleculeData) {
    const instance = stage.current;
    if (!instance) return;
    await loadRapier();
    for (const entry of bodies.current) {
      instance.root.remove(entry.mesh);
      entry.mesh.geometry.dispose();
      (entry.mesh.material as THREE.Material).dispose();
    }
    for (const mesh of bondMeshes.current) {
      instance.root.remove(mesh);
      mesh.geometry.dispose();
      (mesh.material as THREE.Material).dispose();
    }
    bodies.current = [];
    bondMeshes.current = [];
    world.current?.free();
    world.current = new RAPIER.World({ x: 0, y: 0, z: 0 });
    world.current.timestep = 1 / 120;

    built.atoms.forEach(atom => {
      const radius = (COVALENT[atom.element] ?? 0.7) * 0.62 + 0.12;
      const mesh = new THREE.Mesh(
        new THREE.SphereGeometry(radius, 24, 16),
        new THREE.MeshStandardMaterial({
          color: ATOM_COLOR[atom.element] ?? '#9aa4b2',
          metalness: 0.15,
          roughness: 0.35,
          emissive: new THREE.Color(ATOM_COLOR[atom.element] ?? '#9aa4b2').multiplyScalar(0.18),
        }),
      );
      mesh.position.set(...atom.position);
      instance.root.add(mesh);
      const body = world.current!.createRigidBody(
        RAPIER.RigidBodyDesc.dynamic()
          .setTranslation(atom.position[0], atom.position[1], atom.position[2])
          .setLinearDamping(2.2)
          .setAngularDamping(4)
          .setCcdEnabled(false),
      );
      world.current!.createCollider(RAPIER.ColliderDesc.ball(radius * 0.55).setDensity(atom.mass / (radius * radius * radius + 0.05)), body);
      bodies.current.push({ body, mesh });
    });
    built.bonds.forEach(() => {
      const mesh = new THREE.Mesh(
        new THREE.CylinderGeometry(0.07, 0.07, 1, 10),
        new THREE.MeshStandardMaterial({ color: '#c9d4e2', metalness: 0.4, roughness: 0.4 }),
      );
      instance.root.add(mesh);
      bondMeshes.current.push(mesh);
    });
    instance.fit(instance.root, 2.4);
    setFrames(0);
  }

  useEffect(() => {
    const instance = stage.current;
    if (!instance) return;
    const off = instance.onFrame(() => {
      const current = world.current;
      if (!current) return;
      const atomBodies = bodies.current;
      if (running.current && atomBodies.length) {
        const jitter = Math.sqrt(Math.max(temperature.current, 1)) * 0.00055;
        // Bonds as springs, and a 1-3 distance term so the angles hold.
        bonds.current.forEach(bond => {
          const first = atomBodies[bond.a];
          const second = atomBodies[bond.b];
          if (!first || !second) return;
          const a = first.body.translation();
          const b = second.body.translation();
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const dz = b.z - a.z;
          const distance = Math.hypot(dx, dy, dz) || 1e-4;
          const stretch = distance - bond.length;
          const stiffness = bond.order >= 2 ? 900 : 520;
          const force = stiffness * stretch;
          const nx = dx / distance;
          const ny = dy / distance;
          const nz = dz / distance;
          first.body.applyImpulse({ x: nx * force * 0.0009, y: ny * force * 0.0009, z: nz * force * 0.0009 }, true);
          second.body.applyImpulse({ x: -nx * force * 0.0009, y: -ny * force * 0.0009, z: -nz * force * 0.0009 }, true);
        });
        atomBodies.forEach(entry => {
          entry.body.applyImpulse(
            { x: (Math.random() - 0.5) * jitter * entry.body.mass() * 60, y: (Math.random() - 0.5) * jitter * entry.body.mass() * 60, z: (Math.random() - 0.5) * jitter * entry.body.mass() * 60 },
            true,
          );
        });
        current.step();
        atomBodies.forEach(entry => {
          const t = entry.body.translation();
          entry.mesh.position.set(t.x, t.y, t.z);
        });
        bonds.current.forEach((bond, index) => {
          const mesh = bondMeshes.current[index];
          const first = atomBodies[bond.a]?.mesh.position;
          const second = atomBodies[bond.b]?.mesh.position;
          if (!mesh || !first || !second) return;
          const middle = first.clone().add(second).multiplyScalar(0.5);
          const direction = second.clone().sub(first);
          const length = direction.length() || 0.001;
          mesh.position.copy(middle);
          mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.clone().normalize());
          mesh.scale.set(bond.order >= 2 ? 1.7 : 1, length, bond.order >= 2 ? 1.7 : 1);
        });
        setFrames(value => value + 1);
      }
    });
    return off;
  }, []);

  function reset() {
    const current = molecule.current;
    if (!current) return;
    const reEmbedded = embed3D(current.atoms, bonds.current, 120);
    void rebuild({ ...current, atoms: reEmbedded });
  }

  function addAtom() {
    const current = molecule.current;
    if (!current) return;
    const index = current.atoms.length;
    const last = current.atoms[index - 1] ?? current.atoms[0];
    const atom: Atom = {
      index,
      element: 'C',
      mass: ATOM_MASS.C,
      position: [last.position[0] + 1.4, last.position[1] + 0.4, last.position[2] + 0.6],
    };
    const nextAtoms = [...current.atoms, atom];
    const nextBonds: Bond[] = [...bonds.current, { a: index - 1, b: index, order: 1, length: 1.5 }];
    const built = { ...current, atoms: embed3D(nextAtoms, nextBonds, 200), bonds: nextBonds, formula: `${current.formula}+C` };
    molecule.current = built;
    bonds.current = nextBonds;
    setData(built);
    void rebuild(built);
  }

  return (
    <div className="m3d" dir="rtl">
      <div className="m3d-bar">
        <input className="m3d-input" value={query} onChange={event => setQuery(event.target.value)} placeholder="اسم جزيء أو صيغة أو SMILES" onKeyDown={event => event.key === 'Enter' && void load(query)} />
        <button className="btn" onClick={() => void load(query)} disabled={busy === 'load'}>{busy === 'load' ? 'بيحسب…' : 'ابنِ الجزيء'}</button>
        <select className="m3d-select" onChange={event => { setQuery(event.target.value); void load(event.target.value); }} defaultValue="">
          <option value="" disabled>من المكتبة…</option>
          {library.map(item => <option key={item.key} value={item.key}>{item.name_ar} · {item.formula}</option>)}
        </select>
      </div>

      <div className="m3d-body">
        <div className="m3d-canvas" ref={holder} />
        <aside className="m3d-side">
          <div className="m3d-block">
            <b>{data ? `${data.formula}` : '—'}</b>
            <p className="m3d-fine">الكتلة المولية: {data ? `${data.molarMass} جم/مول` : '—'} · ذرات: {data?.atoms.length ?? 0} · روابط: {data?.bonds.length ?? 0}</p>
            <p className="m3d-fine">الصيغة والكتلة محسوبة بـRDKit من التركيب نفسه، مش مكتوبة بالإيد.</p>
          </div>
          <div className="m3d-block">
            <b>محاكاة جزيئية كلاسيكية</b>
            <p className="m3d-fine">الروابط زنبرك حقيقي، والذرات كتلتها من الجدول الدوري. الحرارة بتخلي الذرات تهتز أسرع. دي ميكانيكا كلاسيكية، مش كيمياء كمومية.</p>
            <label className="m3d-row">الحرارة <input type="range" min={0} max={1200} step={10} value={temp} onChange={event => { const value = Number(event.target.value); setTemp(value); temperature.current = value; }} /><span>{temp} كلفن</span></label>
            <div className="m3d-buttons">
              <button className="btn tiny" onClick={() => { running.current = !running.current; setPlaying(running.current); }}>{playing ? 'إيقاف' : 'تشغيل'}</button>
              <button className="btn tiny" onClick={reset}>إعادة</button>
              <button className="btn tiny" onClick={addAtom}>أضف ذرة كربون</button>
            </div>
            <p className="m3d-fine">إطارات المحاكاة: {frames}</p>
          </div>
          <div className="m3d-block">
            <b>روابط حقيقية</b>
            <p className="m3d-fine">لون كل ذرة بحسب العنصر: C رمادي، O أحمر، N أزرق، H أبيض. عدد الروابط المزدوجة بيظهر في سماكة الرابطة.</p>
          </div>
          {error && <div className="alert" role="alert">{error}</div>}
        </aside>
      </div>
    </div>
  );
}
