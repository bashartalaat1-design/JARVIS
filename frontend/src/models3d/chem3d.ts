// Structure from RDKit (formula, molar mass, atoms, bonds) and a small 3D
// embedder. RDKit's browser build gives 2D coordinates only, so the third
// dimension comes from a position-based relaxation here: bond lengths pulled to
// their real values, 1-3 distances set for the tetrahedral angle, and atoms that
// are not bonded pushed apart. It is a geometry model, not quantum chemistry.

export type Atom = { index: number; element: string; position: [number, number, number]; mass: number };
export type Bond = { a: number; b: number; order: number; length: number };

export const ATOM_MASS: Record<string, number> = { H: 1.008, C: 12.011, N: 14.007, O: 15.999, F: 18.998, Cl: 35.45, Br: 79.904, I: 126.904, S: 32.06, P: 30.974, Na: 22.99, K: 39.098, Ca: 40.078, Mg: 24.305, Fe: 55.845, Cu: 63.546, Zn: 65.38, Ag: 107.868, Ba: 137.327, Pb: 207.2 };
export const ATOM_COLOR: Record<string, string> = { H: '#f4f4f4', C: '#5b6572', N: '#4f6bff', O: '#ff5c5c', F: '#8ef0a8', Cl: '#5ce1e6', Br: '#a0522d', I: '#8b5cf6', S: '#ffd166', P: '#ff8a3d', Na: '#c792ff', K: '#b07cff', Ca: '#9aa4b2', Mg: '#8ef0a8', Fe: '#c07a3a', Cu: '#d98b4a', Zn: '#9aa4b2', Ag: '#d7d7d7', Ba: '#8ef0a8', Pb: '#7a7a8a' };
export const COVALENT: Record<string, number> = { H: 0.31, C: 0.72, N: 0.68, O: 0.66, F: 0.57, Cl: 0.99, Br: 1.14, I: 1.33, S: 1.02, P: 1.07, Na: 1.66, K: 2.03, Ca: 1.76, Mg: 1.41, Fe: 1.32, Cu: 1.32, Zn: 1.22, Ag: 1.45, Ba: 2.15, Pb: 1.46 };

export type MoleculeData = {
  atoms: Atom[];
  bonds: Bond[];
  formula: string;
  molarMass: number;
  smiles: string;
  source: 'rdkit';
};

export function parseMolblock(block: string) {
  const lines = block.split('\n');
  const counts = lines[3].trim().split(/\s+/).map(Number);
  const atomCount = counts[0];
  const bondCount = counts[1];
  const atoms: Atom[] = [];
  for (let index = 0; index < atomCount; index += 1) {
    const line = lines[4 + index] ?? '';
    const element = line.slice(31, 34).trim() || 'C';
    atoms.push({
      index,
      element,
      position: [Number(line.slice(0, 10)) || 0, Number(line.slice(10, 20)) || 0, 0],
      mass: ATOM_MASS[element] ?? 12,
    });
  }
  const bonds: Bond[] = [];
  for (let index = 0; index < bondCount; index += 1) {
    const line = lines[4 + atomCount + index] ?? '';
    const a = Number(line.slice(0, 3)) - 1;
    const b = Number(line.slice(3, 6)) - 1;
    const order = Number(line.slice(6, 9)) || 1;
    if (a < 0 || b < 0 || a >= atoms.length || b >= atoms.length) continue;
    const length = COVALENT[atoms[a].element] ?? 0.7;
    const other = COVALENT[atoms[b].element] ?? 0.7;
    bonds.push({ a, b, order, length: order >= 2 ? (length + other) * 0.87 : (length + other) });
  }
  return { atoms, bonds };
}

export function formulaFromAtoms(atoms: Atom[]): string {
  const counts = new Map<string, number>();
  atoms.forEach(atom => counts.set(atom.element, (counts.get(atom.element) ?? 0) + 1));
  const order = ['C', 'H', ...Array.from(counts.keys()).filter(item => item !== 'C' && item !== 'H').sort()];
  return order
    .filter(element => counts.get(element))
    .map(element => `${element}${(counts.get(element) ?? 0) > 1 ? counts.get(element) : ''}`)
    .join('');
}

/** Relax the flat structure into three dimensions. */
export function embed3D(atoms: Atom[], bonds: Bond[], iterations = 260): Atom[] {
  if (!atoms.length) return atoms;
  const positions = atoms.map((atom, index) => {
    const golden = Math.acos(1 - (2 * (index + 0.5)) / atoms.length);
    const theta = Math.PI * (1 + Math.sqrt(5)) * (index + 0.5);
    const radius = 1.6 * Math.cbrt(atoms.length / 6 + 0.4);
    return [
      atom.position[0] * 0.55 + Math.sin(golden) * Math.cos(theta) * radius,
      atom.position[1] * 0.55 + Math.cos(golden) * radius * 0.6,
      Math.sin(golden) * Math.sin(theta) * radius,
    ] as [number, number, number];
  });
  const neighbours = new Map<number, number[]>();
  bonds.forEach(bond => {
    neighbours.set(bond.a, [...(neighbours.get(bond.a) ?? []), bond.b]);
    neighbours.set(bond.b, [...(neighbours.get(bond.b) ?? []), bond.a]);
  });
  const thirteenth: [number, number, number][] = [];
  neighbours.forEach((list, atom) => {
    for (let i = 0; i < list.length; i += 1) {
      for (let j = i + 1; j < list.length; j += 1) {
        const left = atoms[atom];
        const first = atoms[list[i]];
        const second = atoms[list[j]];
        const target = ((COVALENT[left.element] ?? 0.7) + (COVALENT[first.element] ?? 0.7)) * 0.82
          + ((COVALENT[left.element] ?? 0.7) + (COVALENT[second.element] ?? 0.7)) * 0.82;
        thirteenth.push([list[i], list[j], target]);
      }
    }
  });
  const push = (a: number, b: number, target: number, stiffness: number) => {
    const dx = positions[b][0] - positions[a][0];
    const dy = positions[b][1] - positions[a][1];
    const dz = positions[b][2] - positions[a][2];
    const distance = Math.hypot(dx, dy, dz) || 1e-4;
    const correction = ((distance - target) / distance) * 0.5 * stiffness;
    positions[a][0] += dx * correction;
    positions[a][1] += dy * correction;
    positions[a][2] += dz * correction;
    positions[b][0] -= dx * correction;
    positions[b][1] -= dy * correction;
    positions[b][2] -= dz * correction;
  };
  for (let step = 0; step < iterations; step += 1) {
    bonds.forEach(bond => push(bond.a, bond.b, bond.length, 0.9));
    thirteenth.forEach(([a, b, target]) => push(a, b, target, 0.35));
    for (let i = 0; i < positions.length; i += 1) {
      for (let j = i + 1; j < positions.length; j += 1) {
        const dx = positions[j][0] - positions[i][0];
        const dy = positions[j][1] - positions[i][1];
        const dz = positions[j][2] - positions[i][2];
        const distance = Math.hypot(dx, dy, dz) || 1e-4;
        const floor = ((COVALENT[atoms[i].element] ?? 0.7) + (COVALENT[atoms[j].element] ?? 0.7)) * 1.15;
        if (distance < floor) push(i, j, floor, 0.5);
      }
    }
  }
  return atoms.map((atom, index) => ({ ...atom, position: positions[index] }));
}
