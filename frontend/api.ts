// The studio's backend calls. One base path, one place.
export const API = 'http://127.0.0.1:8765';

export type SceneSummary = { name: string; title: string; kind: string; parts: number; generated_by: string; updated_at: number; glb: boolean };
export type CreateResult = { status: string; name?: string; title?: string; path?: string; glb_path?: string; part_count?: number; kind?: string; generated_by?: string; note?: string; scene?: any; message?: string };
export type Molecule = { key: string; name_ar: string; name_en: string; smiles: string; formula: string; molar_mass: number; elements: Record<string, number>; note: string; source: string };
export type ReactionSpecies = { formula: string; coefficient: number; name: string };
export type ReactionResult = {
  status: string;
  kind?: string;
  kind_ar?: string;
  equation?: string;
  equation_plain?: string;
  reactants?: ReactionSpecies[];
  products?: ReactionSpecies[];
  enthalpy_kj?: number;
  energy?: 'exothermic' | 'endothermic' | 'neutral';
  energy_ar?: string;
  observations?: string[];
  note?: string;
  balanced_check?: string;
  message?: string;
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, { headers: { 'Content-Type': 'application/json' }, ...init });
  const text = await response.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    throw new Error(text.slice(0, 200) || `HTTP ${response.status}`);
  }
  if (!response.ok) throw new Error(body?.detail || body?.message || `HTTP ${response.status}`);
  return body as T;
}

export const studioApi = {
  create: (prompt: string, useModel = true) => call<CreateResult>('/api/models3d/create', { method: 'POST', body: JSON.stringify({ prompt, use_model: useModel }) }),
  scenes: () => call<{ scenes: SceneSummary[]; root: string }>('/api/models3d/scenes'),
  load: (name: string) => call<{ scene: any }>(`/api/models3d/scenes/${encodeURIComponent(name)}`),
  save: (name: string, scene: any, asNew = false) => call<{ status: string; name: string; path: string; glb_path: string; glb_bytes: number }>('/api/models3d/scenes', { method: 'POST', body: JSON.stringify({ name, scene, as_new: asNew }) }),
  exportGlb: (name: string) => call<{ status: string; path: string; bytes: number }>(`/api/models3d/scenes/${encodeURIComponent(name)}/export`, { method: 'POST' }),
  glbUrl: (name: string) => `${API}/api/models3d/scenes/${encodeURIComponent(name)}/glb`,
  molecules: () => call<{ molecules: Molecule[] }>('/api/models3d/molecules'),
  resolveMolecule: (text: string) => call<{ status: string; molecule?: Molecule; message?: string }>('/api/models3d/molecules/resolve', { method: 'POST', body: JSON.stringify({ text }) }),
  reaction: (reactants: string) => call<ReactionResult>('/api/models3d/reactions', { method: 'POST', body: JSON.stringify({ reactants }) }),
};
