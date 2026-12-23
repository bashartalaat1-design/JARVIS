// Electricity and waves. The circuit is Ohm's law arithmetic with a refusal for a
// short circuit; the waves are drawn from y = A·sin(kx − ωt) and from the sum of
// two circular waves for the interference pattern.
import { useEffect, useRef, useState } from 'react';
import { grid, useCanvas } from './useCanvas';

export function CircuitPanel() {
  const [voltage, setVoltage] = useState(12);
  const [r1, setR1] = useState(6);
  const [r2, setR2] = useState(3);
  const [mode, setMode] = useState<'series' | 'parallel'>('series');

  const short = r1 <= 0 || r2 <= 0;
  const equivalent = short ? 0 : mode === 'series' ? r1 + r2 : (r1 * r2) / (r1 + r2);
  const total = short ? 0 : voltage / equivalent;
  const current1 = short ? 0 : mode === 'series' ? total : voltage / r1;
  const current2 = short ? 0 : mode === 'series' ? total : voltage / r2;
  const power = short ? 0 : voltage * total;

  return (
    <div>
      <h3 className="m3d-title">دايرة تيار مستمر</h3>
      <p className="m3d-fine">المعادلات: توالي R = R₁ + R₂ ، توازي 1/R = 1/R₁ + 1/R₂ ، V = I·R ، P = V·I.</p>
      <div className="m3d-two">
        <svg viewBox="0 0 360 220" className="m3d-svg">
          <rect x="20" y="70" width="320" height="110" fill="none" stroke="#2c3a4d" />
          <line x1="20" y1="125" x2="70" y2="125" stroke="#5ce1e6" strokeWidth="2" />
          <line x1="70" y1="110" x2="70" y2="140" stroke="#ffd166" strokeWidth="4" />
          <line x1="80" y1="110" x2="80" y2="140" stroke="#ffd166" strokeWidth="2" />
          <text x="30" y="105" fill="#ffd166" fontSize="12">بطارية {voltage} فولت</text>
          {mode === 'series' ? (
            <>
              <rect x="140" y="60" width="46" height="26" fill="none" stroke="#5ce1e6" strokeWidth="2" />
              <text x="132" y="52" fill="#9fd0ff" fontSize="12">R₁ = {r1} Ω · {current1.toFixed(2)} A</text>
              <rect x="230" y="60" width="46" height="26" fill="none" stroke="#5ce1e6" strokeWidth="2" />
              <text x="222" y="52" fill="#9fd0ff" fontSize="12">R₂ = {r2} Ω · {current2.toFixed(2)} A</text>
            </>
          ) : (
            <>
              <rect x="140" y="52" width="46" height="24" fill="none" stroke="#5ce1e6" strokeWidth="2" />
              <text x="120" y="44" fill="#9fd0ff" fontSize="12">R₁ = {r1} Ω · {current1.toFixed(2)} A</text>
              <rect x="140" y="174" width="46" height="24" fill="none" stroke="#5ce1e6" strokeWidth="2" />
              <text x="120" y="212" fill="#9fd0ff" fontSize="12">R₂ = {r2} Ω · {current2.toFixed(2)} A</text>
              <line x1="120" y1="64" x2="120" y2="186" stroke="#2c3a4d" />
              <line x1="206" y1="64" x2="206" y2="186" stroke="#2c3a4d" />
            </>
          )}
          <text x="150" y="130" fill="#8ef0a8" fontSize="12">I كلي = {total.toFixed(2)} أمبير</text>
        </svg>
        <div>
          <label className="m3d-row">الجهد <input type="range" min={1} max={48} value={voltage} onChange={e => setVoltage(Number(e.target.value))} /><span>{voltage} فولت</span></label>
          <label className="m3d-row">R₁ <input type="range" min={0} max={40} value={r1} onChange={e => setR1(Number(e.target.value))} /><span>{r1} Ω</span></label>
          <label className="m3d-row">R₂ <input type="range" min={0} max={40} value={r2} onChange={e => setR2(Number(e.target.value))} /><span>{r2} Ω</span></label>
          <div className="m3d-buttons">
            <button className={`btn tiny${mode === 'series' ? ' on' : ''}`} onClick={() => setMode('series')}>توالي</button>
            <button className={`btn tiny${mode === 'parallel' ? ' on' : ''}`} onClick={() => setMode('parallel')}>توازي</button>
          </div>
          {short ? (
            <div className="m3d-notice warn">مقاومة صفر معناها قفلة قصيرة. مش هقسم على صفر — كبّر المقاومة فوق الصفر.</div>
          ) : (
            <p className="m3d-fine">المقاومة المكافئة {equivalent.toFixed(2)} Ω · التيار الكلي {total.toFixed(2)} أمبير · القدرة {power.toFixed(1)} وات</p>
          )}
        </div>
      </div>
    </div>
  );
}

export function WavesPanel() {
  const [frequency, setFrequency] = useState(1.2);
  const [amplitude, setAmplitude] = useState(0.7);
  const [wavelength, setWavelength] = useState(1.5);
  const [view, setView] = useState<'string' | 'interference'>('string');

  const string = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const middle = height / 2;
    ctx.strokeStyle = '#5ce1e6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let x = 0; x <= width; x += 2) {
      const k = (2 * Math.PI) / wavelength;
      const omega = 2 * Math.PI * frequency;
      const y = middle - Math.sin(k * (x / 60) - omega * time) * amplitude * (height / 3);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    const speed = frequency * wavelength;
    ctx.fillText(`y = A·sin(kx − ωt) · سرعة الموجة v = f·λ = ${speed.toFixed(2)} م/ث`, 12, 18);
  }, [frequency, amplitude, wavelength]);

  const interference = useCanvas((ctx, width, height, time) => {
    const image = ctx.createImageData(Math.max(1, Math.floor(width)), Math.max(1, Math.floor(height)));
    const omega = 2 * Math.PI * frequency;
    const k = (2 * Math.PI) / wavelength;
    const s1 = { x: width * 0.35, y: height * 0.5 };
    const s2 = { x: width * 0.65, y: height * 0.5 };
    for (let y = 0; y < image.height; y += 1) {
      for (let x = 0; x < image.width; x += 1) {
        const d1 = Math.hypot(x - s1.x, y - s1.y) / 40;
        const d2 = Math.hypot(x - s2.x, y - s2.y) / 40;
        const a1 = Math.sin(k * d1 - omega * time);
        const a2 = Math.sin(k * d2 - omega * time);
        const intensity = Math.min(1, ((a1 + a2) / 2) ** 2);
        const index = (y * image.width + x) * 4;
        image.data[index] = 12 + intensity * 60;
        image.data[index + 1] = 30 + intensity * 200;
        image.data[index + 2] = 50 + intensity * 205;
        image.data[index + 3] = 255;
      }
    }
    ctx.putImageData(image, 0, 0);
  }, [frequency, wavelength]);

  return (
    <div>
      <h3 className="m3d-title">الموجات</h3>
      <p className="m3d-fine">موجة على وتر: y = A·sin(kx − ωt) بحيث k = 2π/λ و ω = 2πf. التداخل: شدة = (A₁ + A₂)² من مصدرين متساويين.</p>
      <div className="m3d-buttons">
        <button className={`btn tiny${view === 'string' ? ' on' : ''}`} onClick={() => setView('string')}>وتر</button>
        <button className={`btn tiny${view === 'interference' ? ' on' : ''}`} onClick={() => setView('interference')}>تداخل مصدرين</button>
      </div>
      <div className="m3d-two">
        {view === 'string' ? <canvas ref={string} className="m3d-canvas2" /> : <canvas ref={interference} className="m3d-canvas2" />}
        <div>
          <label className="m3d-row">التردد f <input type="range" min={0.2} max={4} step={0.1} value={frequency} onChange={e => setFrequency(Number(e.target.value))} /><span>{frequency.toFixed(1)} هرتز</span></label>
          <label className="m3d-row">السعة A <input type="range" min={0.1} max={1} step={0.05} value={amplitude} onChange={e => setAmplitude(Number(e.target.value))} /><span>{amplitude.toFixed(2)}</span></label>
          <label className="m3d-row">الطول الموجي λ <input type="range" min={0.4} max={4} step={0.1} value={wavelength} onChange={e => setWavelength(Number(e.target.value))} /><span>{wavelength.toFixed(1)} م</span></label>
          <p className="m3d-fine">التردد {frequency.toFixed(1)} هرتز · الدور {(1 / frequency).toFixed(2)} ث · سرعة الانتشار {(frequency * wavelength).toFixed(2)} م/ث</p>
        </div>
      </div>
    </div>
  );
}

export function useAnimationFrame(callback: (time: number) => void) {
  const ref = useRef(callback);
  ref.current = callback;
  useEffect(() => {
    let frame = 0;
    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      ref.current(now / 1000);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, []);
}
