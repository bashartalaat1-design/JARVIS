/// <reference lib="webworker" />
// RDKit runs here, never on the page. A wasm abort in this worker kills the
// worker, not the app: the mode says the chemistry engine failed and everything
// else keeps working.
import initRDKit from '@rdkit/rdkit';
import { embed3D, formulaFromAtoms, parseMolblock, type Bond, type MoleculeData } from './chem3d';

type Request = { id: number; smiles: string };
type Reply =
  | { id: number; ok: true; molecule: MoleculeData }
  | { id: number; ok: false; error: string };

let modulePromise: Promise<Awaited<ReturnType<typeof initRDKit>>> | null = null;

function load() {
  if (!modulePromise) {
    modulePromise = initRDKit({ locateFile: (file: string) => (file.endsWith('.wasm') ? '/rdkit/RDKit_minimal.wasm' : file) } as never) as Promise<Awaited<ReturnType<typeof initRDKit>>>;
  }
  return modulePromise;
}

self.onmessage = async (event: MessageEvent<Request>) => {
  const { id, smiles } = event.data;
  const reply = (payload: Reply) => (self as unknown as Worker).postMessage(payload);
  try {
    const rdkit = await load();
    const mol = rdkit.get_mol(smiles);
    if (!mol) {
      reply({ id, ok: false, error: 'SMILES مش مفهوم' });
      return;
    }
    mol.add_hs_in_place();
    mol.get_new_coords();
    const parsed = parseMolblock(mol.get_molblock());
    const descriptors = JSON.parse(mol.get_descriptors()) as { amw: number };
    const atoms = embed3D(parsed.atoms, parsed.bonds);
    const formula = formulaFromAtoms(parsed.atoms);
    mol.delete();
    if (!atoms.length) {
      reply({ id, ok: false, error: 'التركيب طلع فاضي' });
      return;
    }
    reply({ id, ok: true, molecule: { atoms, bonds: parsed.bonds as Bond[], formula, molarMass: Number(descriptors.amw.toFixed(3)), smiles, source: 'rdkit' } });
  } catch (error) {
    reply({ id, ok: false, error: error instanceof Error ? error.message : String(error) });
  }
};
