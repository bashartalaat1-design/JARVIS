// The studio panel: one mode switch, five workspaces. Every mode is its own
// component, so a new one can be added without touching the others.
import { useState } from 'react';
import SceneViewer from './SceneViewer';
import MoleculeView from './MoleculeView';
import ReactionLab from './ReactionLab';
import PhysicsLab from './PhysicsLab';
import GeometryLab from './GeometryLab';
import StudioBoundary from './StudioBoundary';

type Mode = 'scene' | 'chem' | 'physics' | 'geometry' | 'build';

const MODES: { key: Mode; label: string; hint: string }[] = [
  { key: 'scene', label: 'مشهد 3D', hint: 'موديل وتعديل ومحاكاة' },
  { key: 'chem', label: 'كيمياء', hint: 'جزيئات وتفاعلات' },
  { key: 'physics', label: 'فيزياء', hint: 'قذيفة، دايرة، موجات' },
  { key: 'geometry', label: 'هندسة', hint: 'مجسمات ومقاطع' },
  { key: 'build', label: 'بناء', hint: 'ابنِ بنفسك' },
];

export default function ModelStudio() {
  const [mode, setMode] = useState<Mode>('scene');
  const [chemistry, setChemistry] = useState<'molecule' | 'reaction'>('molecule');
  return (
    <div className="m3d-studio" dir="rtl">
      <div className="m3d-tabs">
        {MODES.map(item => (
          <button key={item.key} type="button" className={`m3d-tab${mode === item.key ? ' on' : ''}`} onClick={() => setMode(item.key)}>
            <b>{item.label}</b>
            <span>{item.hint}</span>
          </button>
        ))}
      </div>
      <StudioBoundary key={mode}>
      {mode === 'scene' && <SceneViewer mode="scene" />}
      {mode === 'build' && <SceneViewer mode="build" />}
      {mode === 'chem' && (
        <div>
          <div className="m3d-subtabs">
            <button className={`btn tiny${chemistry === 'molecule' ? ' on' : ''}`} onClick={() => setChemistry('molecule')}>جزيء 3D</button>
            <button className={`btn tiny${chemistry === 'reaction' ? ' on' : ''}`} onClick={() => setChemistry('reaction')}>تفاعل</button>
          </div>
          {chemistry === 'molecule' ? <MoleculeView /> : <ReactionLab />}
        </div>
      )}
      {mode === 'physics' && <PhysicsLab />}
      {mode === 'geometry' && <GeometryLab />}
      </StudioBoundary>
    </div>
  );
}
