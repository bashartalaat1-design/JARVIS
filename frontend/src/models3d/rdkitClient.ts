// The page's only handle on RDKit: one worker, one request at a time, and a
// failure that stays a message instead of taking the app down.
import type { MoleculeData } from './chem3d';

type Pending = { resolve: (value: MoleculeData) => void; reject: (error: Error) => void; timer: number };

let worker: Worker | null = null;
let counter = 0;
const pending = new Map<number, Pending>();

function ensureWorker(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL('./rdkit.worker.ts', import.meta.url), { type: 'module' });
  worker.onmessage = (event: MessageEvent<{ id: number; ok: boolean; molecule?: MoleculeData; error?: string }>) => {
    const entry = pending.get(event.data.id);
    if (!entry) return;
    pending.delete(event.data.id);
    window.clearTimeout(entry.timer);
    if (event.data.ok && event.data.molecule) entry.resolve(event.data.molecule);
    else entry.reject(new Error(event.data.error || 'الخروج من محرك الكيمياء'));
  };
  worker.onerror = event => {
    const message = event.message || 'محرك الكيمياء وقع';
    pending.forEach(entry => {
      window.clearTimeout(entry.timer);
      entry.reject(new Error(message));
    });
    pending.clear();
    worker?.terminate();
    worker = null;
  };
  return worker;
}

export function buildMoleculeInWorker(smiles: string, timeoutMs = 25000): Promise<MoleculeData> {
  const instance = ensureWorker();
  counter += 1;
  const id = counter;
  return new Promise<MoleculeData>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      pending.delete(id);
      reject(new Error('محرك الكيمياء ماردّش في الوقت'));
    }, timeoutMs);
    pending.set(id, { resolve, reject, timer });
    instance.postMessage({ id, smiles });
  });
}

export function resetChemWorker() {
  worker?.terminate();
  worker = null;
  pending.clear();
}
