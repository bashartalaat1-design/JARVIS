// Reactions: a rule library, balanced equations, and an energy diagram drawn
// from the sign of the enthalpy. Outside the library it says so.
import { useState } from 'react';
import { studioApi, type ReactionResult } from './api';

const EXAMPLES = ['CH4 + O2', 'HCl + NaOH', 'NaCl + AgNO3', 'Zn + HCl', 'CaCO3', 'CaCO3 + HCl', 'Pb(NO3)2 + KI'];

export default function ReactionLab() {
  const [input, setInput] = useState('CH4 + O2');
  const [result, setResult] = useState<ReactionResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function solve(text = input) {
    setBusy(true);
    setError('');
    try {
      setResult(await studioApi.reaction(text));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const exothermic = (result?.enthalpy_kj ?? 0) < 0;

  return (
    <div className="m3d" dir="rtl">
      <div className="m3d-bar">
        <input className="m3d-input" value={input} onChange={event => setInput(event.target.value)} placeholder="المتفاعلات: CH4 + O2" onKeyDown={event => event.key === 'Enter' && void solve()} />
        <button className="btn" onClick={() => void solve()} disabled={busy}>{busy ? 'بيحسب…' : 'حلّ'}</button>
      </div>
      <div className="m3d-chips">
        {EXAMPLES.map(item => <button key={item} className="btn ghost tiny" onClick={() => { setInput(item); void solve(item); }}>{item}</button>)}
      </div>

      <div className="m3d-body m3d-body-tall">
        <div className="m3d-panel">
          <p className="m3d-fine">مكتبة قواعد للمناهج: احتراق، تعادل حمض وقاعدة، ترسيب، إحلال مفرد ومزدوج، وتفكك حراري. كل معادلة بتتوازن بحساب، وبتتراجع عنصر عنصر قبل ما تظهر. اللي مش في المكتبة بيتقال عليه «مش موجود» بدل ما نخترع نواتج.</p>
          {!result && <p className="m3d-fine">اكتب متفاعلين أو اختار مثال.</p>}
          {result && result.status !== 'solved' && (
            <div className="m3d-notice warn">{result.message}</div>
          )}
          {result && result.status === 'solved' && (
            <div className="m3d-reaction">
              <div className="m3d-equation">{result.equation}</div>
              <p className="m3d-fine">{result.kind_ar} · {result.energy_ar} · ΔH ≈ {result.enthalpy_kj} كيلوجول/مول <span className="m3d-tag">قيمة مرجعية</span></p>
              <div className="m3d-cols">
                <div>
                  <b>المتفاعلات</b>
                  {(result.reactants ?? []).map(item => <p key={item.formula} className="m3d-fine">{item.coefficient} × {item.formula} — {item.name}</p>)}
                </div>
                <div>
                  <b>النواتج</b>
                  {(result.products ?? []).map(item => <p key={item.formula} className="m3d-fine">{item.coefficient} × {item.formula} — {item.name}</p>)}
                </div>
              </div>
              <b>اللي بتشوفه</b>
              {(result.observations ?? []).map(item => <p key={item} className="m3d-fine">• {item}</p>)}
              <p className="m3d-fine">{result.balanced_check}</p>
              <EnergyDiagram exothermic={exothermic} enthalpy={result.enthalpy_kj ?? 0} />
            </div>
          )}
          {error && <div className="alert" role="alert">{error}</div>}
        </div>
      </div>
    </div>
  );
}

function EnergyDiagram({ exothermic, enthalpy }: { exothermic: boolean; enthalpy: number }) {
  const reactantY = exothermic ? 96 : 150;
  const productY = exothermic ? 150 : 96;
  const peakY = 40;
  return (
    <svg viewBox="0 0 320 200" className="m3d-svg" role="img" aria-label="رسم الطاقة">
      <line x1="30" y1="180" x2="300" y2="180" stroke="#2c3a4d" />
      <line x1="30" y1="20" x2="30" y2="180" stroke="#2c3a4d" />
      <text x="286" y="196" fill="#7f8ea3" fontSize="10">مسار التفاعل</text>
      <text x="6" y="30" fill="#7f8ea3" fontSize="10">طاقة</text>
      <path d={`M40 ${reactantY} L110 ${reactantY} Q160 ${peakY} 200 ${productY} L290 ${productY}`} fill="none" stroke="#5ce1e6" strokeWidth="2.5" />
      <line x1="40" y1={reactantY} x2="290" y2={reactantY} stroke="#3d4d63" strokeDasharray="4 4" />
      <text x="44" y={reactantY - 6} fill="#9fd0ff" fontSize="11">المتفاعلات</text>
      <text x="240" y={productY - 6} fill="#9fd0ff" fontSize="11">النواتج</text>
      <text x="120" y={peakY - 8} fill="#ffd166" fontSize="11">طاقة التنشيط</text>
      <text x="150" y="196" fill={exothermic ? '#8ef0a8' : '#ff8a3d'} fontSize="11">ΔH = {enthalpy} كج/مول · {exothermic ? 'طارد للحرارة' : 'ماص للحرارة'}</text>
    </svg>
  );
}
