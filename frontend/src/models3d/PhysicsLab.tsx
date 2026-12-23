// Physics mode: mechanics and electricity, every number from the equations shown
// next to it. The projectile, pendulum and spring integrate their own equations
// of motion; the circuit is Ohm's law arithmetic; the waves are the wave equation.
import { useMemo, useState } from 'react';
import { grid, useCanvas } from './useCanvas';
import { CircuitPanel, WavesPanel } from './PhysicsWaves';

type Tab = 'projectile' | 'pendulum' | 'incline' | 'spring' | 'collision' | 'circuit' | 'waves';

const TABS: { key: Tab; label: string }[] = [
  { key: 'projectile', label: 'قذيفة' },
  { key: 'pendulum', label: 'بندول' },
  { key: 'incline', label: 'مستوى مائل' },
  { key: 'spring', label: 'زنبرك' },
  { key: 'collision', label: 'تصادم' },
  { key: 'circuit', label: 'دايرة كهربية' },
  { key: 'waves', label: 'موجات' },
];

export default function PhysicsLab() {
  const [tab, setTab] = useState<Tab>('projectile');
  return (
    <div className="m3d" dir="rtl">
      <div className="m3d-chips">
        {TABS.map(item => <button key={item.key} className={`btn tiny${tab === item.key ? ' on' : ''}`} onClick={() => setTab(item.key)}>{item.label}</button>)}
      </div>
      <div className="m3d-body m3d-body-tall">
        <div className="m3d-panel">
          {tab === 'projectile' && <Projectile />}
          {tab === 'pendulum' && <Pendulum />}
          {tab === 'incline' && <Incline />}
          {tab === 'spring' && <Spring />}
          {tab === 'collision' && <Collision />}
          {tab === 'circuit' && <CircuitPanel />}
          {tab === 'waves' && <WavesPanel />}
        </div>
      </div>
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="m3d-row">{label}{children}</label>;
}

// --------------------------------------------------------------- projectile
function Projectile() {
  const [angle, setAngle] = useState(45);
  const [speed, setSpeed] = useState(25);
  const [gravity, setGravity] = useState(9.81);
  const [drag, setDrag] = useState(0);
  const [running, setRunning] = useState(true);
  const [tick, setTick] = useState(0);

  const state = useMemo(() => {
    const rad = (angle * Math.PI) / 180;
    let x = 0;
    let y = 0;
    let vx = speed * Math.cos(rad);
    let vy = speed * Math.sin(rad);
    const dt = 1 / 240;
    const trail: [number, number][] = [];
    let maxHeight = 0;
    let flight = 0;
    for (let step = 0; step < 240 * 12; step += 1) {
      const v = Math.hypot(vx, vy);
      const ax = -drag * v * vx * 0.02;
      const ay = -gravity - drag * v * vy * 0.02;
      vx += ax * dt;
      vy += ay * dt;
      x += vx * dt;
      y += vy * dt;
      flight = step * dt;
      if (y > maxHeight) maxHeight = y;
      if (step % 4 === 0) trail.push([x, y]);
      if (y < 0) break;
    }
    return { trail, maxHeight, range: x, flight, endVx: vx, endVy: vy };
  }, [angle, speed, gravity, drag]);

  const canvas = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const scale = Math.min((width - 80) / Math.max(state.range, 1), (height - 60) / Math.max(state.maxHeight * 1.4, 1));
    const originX = 40;
    const originY = height - 30;
    ctx.strokeStyle = 'rgba(92,225,230,0.35)';
    ctx.beginPath();
    ctx.moveTo(originX, originY);
    ctx.lineTo(width - 10, originY);
    ctx.stroke();
    ctx.strokeStyle = '#5ce1e6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    state.trail.forEach(([px, py], index) => {
      const sx = originX + px * scale;
      const sy = originY - py * scale;
      if (index === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
    ctx.stroke();
    const progress = running ? (time % 6) / 6 : 1;
    const index = Math.min(state.trail.length - 1, Math.floor(progress * state.trail.length));
    const [bx, by] = state.trail[index] ?? [0, 0];
    ctx.fillStyle = '#ff8a3d';
    ctx.beginPath();
    ctx.arc(originX + bx * scale, originY - by * scale, 6, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    ctx.fillText(`أقصى ارتفاع ${state.maxHeight.toFixed(1)} م`, 12, 18);
    ctx.fillText(`المدى ${state.range.toFixed(1)} م`, 12, 36);
    if (running && tick % 240 === 0) setTick(value => value + 1);
  }, [state, running]);

  return (
    <div>
      <h3 className="m3d-title">حركة القذيفة</h3>
      <p className="m3d-fine">المعادلة: x = v₀cosθ·t ، y = v₀sinθ·t − ½gt² (مع مقاومة هواء اختيارية). كل الأرقام محسوبة بتكامل رقمي بخطوة 1/240 ثانية.</p>
      <div className="m3d-two">
        <canvas ref={canvas} className="m3d-canvas2" />
        <div>
          <Row label="الزاوية"> <input type="range" min={5} max={85} value={angle} onChange={e => setAngle(Number(e.target.value))} /><span>{angle}°</span></Row>
          <Row label="السرعة"> <input type="range" min={5} max={60} value={speed} onChange={e => setSpeed(Number(e.target.value))} /><span>{speed} م/ث</span></Row>
          <Row label="الجاذبية"> <input type="range" min={1} max={25} step={0.1} value={gravity} onChange={e => setGravity(Number(e.target.value))} /><span>{gravity} م/ث²</span></Row>
          <Row label="مقاومة الهواء"> <input type="range" min={0} max={5} step={0.1} value={drag} onChange={e => setDrag(Number(e.target.value))} /><span>{drag}</span></Row>
          <button className="btn tiny" onClick={() => setRunning(value => !value)}>{running ? 'إيقاف' : 'تشغيل'}</button>
          <p className="m3d-fine">زمن الطيران {state.flight.toFixed(2)} ث · سرعة الهبوط أفقية {Math.abs(state.endVx).toFixed(1)} م/ث · رأسية {Math.abs(state.endVy).toFixed(1)} م/ث</p>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pendulum
function Pendulum() {
  const [length, setLength] = useState(1.2);
  const [mass, setMass] = useState(1);
  const [start, setStart] = useState(35);
  const theory = 2 * Math.PI * Math.sqrt(length / 9.81);

  const measured = useMemo(() => {
    let theta = (start * Math.PI) / 180;
    let omega = 0;
    const dt = 1 / 480;
    let crossings = 0;
    let first = -1;
    let last = -1;
    for (let step = 0; step < 480 * 12; step += 1) {
      omega += (-(9.81 / length) * Math.sin(theta)) * dt;
      const previous = theta;
      theta += omega * dt;
      if (previous > 0 && theta <= 0) {
        crossings += 1;
        if (first < 0) first = step * dt;
        last = step * dt;
      }
    }
    if (crossings < 3) return 0;
    return ((last - first) / (crossings - 1)) * 2;
  }, [length, start]);

  const canvas = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const pivotX = width / 2;
    const pivotY = 40;
    const pixels = Math.min((height - 80) / Math.max(length, 0.4), 260);
    const theta = (start * Math.PI) / 180 * Math.cos((2 * Math.PI * time) / Math.max(measured || theory, 0.2));
    const bobX = pivotX + Math.sin(theta) * length * pixels;
    const bobY = pivotY + Math.cos(theta) * length * pixels;
    ctx.strokeStyle = '#9fd0ff';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(pivotX, pivotY);
    ctx.lineTo(bobX, bobY);
    ctx.stroke();
    ctx.fillStyle = '#ff8a3d';
    ctx.beginPath();
    ctx.arc(bobX, bobY, 12 + Math.min(mass, 5) * 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    ctx.fillText(`T نظري ${theory.toFixed(3)} ث · T مقاس ${measured.toFixed(3)} ث`, 12, 18);
  }, [length, start, mass, measured, theory]);

  return (
    <div>
      <h3 className="m3d-title">البندول البسيط</h3>
      <p className="m3d-fine">المعادلة: θ″ = −(g/L)·sin θ. الدور النظري T = 2π√(L/g) — الرقم المقاس جاي من محاكاة الحركة نفسها.</p>
      <div className="m3d-two">
        <canvas ref={canvas} className="m3d-canvas2" />
        <div>
          <Row label="الطول"> <input type="range" min={0.3} max={3} step={0.05} value={length} onChange={e => setLength(Number(e.target.value))} /><span>{length.toFixed(2)} م</span></Row>
          <Row label="الكتلة"> <input type="range" min={0.2} max={5} step={0.1} value={mass} onChange={e => setMass(Number(e.target.value))} /><span>{mass.toFixed(1)} كجم</span></Row>
          <Row label="زاوية البداية"> <input type="range" min={5} max={80} value={start} onChange={e => setStart(Number(e.target.value))} /><span>{start}°</span></Row>
          <p className="m3d-fine">الفرق بين النظري والمقاس بيزيد مع الزاوية الكبيرة — ده طبيعي لأن المعادلة الخطية تقريب.</p>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------- incline
function Incline() {
  const [angle, setAngle] = useState(30);
  const [friction, setFriction] = useState(0.2);
  const [mass, setMass] = useState(2);
  const rad = (angle * Math.PI) / 180;
  const acceleration = Math.max(0, 9.81 * (Math.sin(rad) - friction * Math.cos(rad)));
  const slides = Math.tan(rad) > friction;

  const canvas = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const baseY = height - 40;
    const run = width * 0.7;
    const top = baseY - run * Math.tan(rad);
    ctx.strokeStyle = '#5ce1e6';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(40, baseY);
    ctx.lineTo(40 + run, top);
    ctx.lineTo(40 + run, baseY);
    ctx.stroke();
    const distance = slides ? Math.min(0.5 * acceleration * (time % 3) * (time % 3), run / Math.cos(rad)) : 0;
    const px = 40 + Math.cos(rad) * distance * 40;
    const py = baseY - Math.sin(rad) * distance * 40;
    ctx.save();
    ctx.translate(px, py - 14);
    ctx.rotate(-rad);
    ctx.fillStyle = '#ff8a3d';
    ctx.fillRect(-16, -16, 32, 32);
    ctx.restore();
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    ctx.fillText(`θ=${angle}°  μ=${friction}`, 12, 18);
    ctx.fillText(slides ? `a = ${acceleration.toFixed(2)} م/ث²` : 'مش هينزلق: الاحتكاك أكبر من الميل', 12, 36);
  }, [angle, friction]);

  return (
    <div>
      <h3 className="m3d-title">المستوى المائل</h3>
      <p className="m3d-fine">المعادلة: a = g(sinθ − μcosθ). لو tanθ ≤ μ الجسم يفضل واقف.</p>
      <div className="m3d-two">
        <canvas ref={canvas} className="m3d-canvas2" />
        <div>
          <Row label="الزاوية"> <input type="range" min={5} max={75} value={angle} onChange={e => setAngle(Number(e.target.value))} /><span>{angle}°</span></Row>
          <Row label="الاحتكاك μ"> <input type="range" min={0} max={1} step={0.01} value={friction} onChange={e => setFriction(Number(e.target.value))} /><span>{friction.toFixed(2)}</span></Row>
          <Row label="الكتلة"> <input type="range" min={0.5} max={20} step={0.5} value={mass} onChange={e => setMass(Number(e.target.value))} /><span>{mass} كجم</span></Row>
          <p className="m3d-fine">{slides ? `التسارع ${acceleration.toFixed(2)} م/ث² · القوة المحصلة ${(mass * acceleration).toFixed(1)} نيوتن` : 'الجسم ثابت، قوة الاحتكاك بتوازن مركبة الوزن'}</p>
        </div>
      </div>
    </div>
  );
}

// -------------------------------------------------------------------- spring
function Spring() {
  const [k, setK] = useState(20);
  const [mass, setMass] = useState(1);
  const [damping, setDamping] = useState(0.1);
  const theory = 2 * Math.PI * Math.sqrt(mass / k);

  const measured = useMemo(() => {
    let x = 0.6;
    let v = 0;
    const dt = 1 / 600;
    let crossings = 0;
    let first = -1;
    let last = -1;
    for (let step = 0; step < 600 * 15; step += 1) {
      const a = (-k * x - damping * v) / mass;
      v += a * dt;
      const previous = x;
      x += v * dt;
      if (previous > 0 && x <= 0) {
        crossings += 1;
        if (first < 0) first = step * dt;
        last = step * dt;
      }
    }
    if (crossings < 3) return 0;
    return (last - first) / (crossings - 1);
  }, [k, mass, damping]);

  const canvas = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const centreX = width / 2;
    const wallY = 60;
    const amplitude = 0.6 * Math.min(220, width / 3) / 0.6;
    const omega = Math.sqrt(k / mass);
    const decay = Math.exp((-damping / (2 * mass)) * time);
    const offset = amplitude * decay * Math.cos(omega * time);
    ctx.strokeStyle = '#5ce1e6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let index = 0; index <= 40; index += 1) {
      const ratio = index / 40;
      const y = wallY + ratio * (height - wallY - 60);
      const x = centreX + Math.sin(ratio * Math.PI * 12) * 14;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.fillStyle = '#ff8a3d';
    ctx.fillRect(centreX - 30 + offset, height - 90, 60, 40);
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    ctx.fillText(`T نظري ${theory.toFixed(3)} ث · T مقاس ${measured.toFixed(3)} ث`, 12, 18);
  }, [k, mass, damping, measured, theory]);

  return (
    <div>
      <h3 className="m3d-title">الزنبرك</h3>
      <p className="m3d-fine">المعادلة: m·x″ = −k·x − c·x′. الدور النظري T = 2π√(m/k)، والمقاس من الحركة نفسها.</p>
      <div className="m3d-two">
        <canvas ref={canvas} className="m3d-canvas2" />
        <div>
          <Row label="ثابت النابض k"> <input type="range" min={2} max={80} value={k} onChange={e => setK(Number(e.target.value))} /><span>{k} نيوتن/م</span></Row>
          <Row label="الكتلة"> <input type="range" min={0.2} max={5} step={0.1} value={mass} onChange={e => setMass(Number(e.target.value))} /><span>{mass.toFixed(1)} كجم</span></Row>
          <Row label="التخميد c"> <input type="range" min={0} max={4} step={0.05} value={damping} onChange={e => setDamping(Number(e.target.value))} /><span>{damping.toFixed(2)}</span></Row>
        </div>
      </div>
    </div>
  );
}

// ----------------------------------------------------------------- collision
function Collision() {
  const [m1, setM1] = useState(2);
  const [m2, setM2] = useState(3);
  const [v1, setV1] = useState(4);
  const [v2, setV2] = useState(-1);
  const [restitution, setRestitution] = useState(0.6);

  const after = useMemo(() => {
    const totalMomentum = m1 * v1 + m2 * v2;
    const u1 = (totalMomentum + m2 * restitution * (v2 - v1)) / (m1 + m2);
    const u2 = (totalMomentum + m1 * restitution * (v1 - v2)) / (m1 + m2);
    return { u1, u2, before: totalMomentum, after: m1 * u1 + m2 * u2 };
  }, [m1, m2, v1, v2, restitution]);

  const canvas = useCanvas((ctx, width, height, time) => {
    grid(ctx, width, height);
    const y = height / 2;
    const cycle = time % 4;
    const collide = cycle > 2;
    const scale = 30;
    const start1 = 60;
    const start2 = width - 60;
    const pos1 = collide ? start1 + v1 * 2 * scale + after.u1 * (cycle - 2) * scale : start1 + v1 * cycle * scale;
    const pos2 = collide ? start2 + v2 * 2 * scale + after.u2 * (cycle - 2) * scale : start2 + v2 * cycle * scale;
    ctx.fillStyle = '#5ce1e6';
    ctx.beginPath();
    ctx.arc(pos1, y, 14 + m1 * 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#ff8a3d';
    ctx.beginPath();
    ctx.arc(pos2, y, 14 + m2 * 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#9fd0ff';
    ctx.font = '12px system-ui';
    ctx.fillText(`p قبل = ${after.before.toFixed(2)} كجم·م/ث · p بعد = ${after.after.toFixed(2)} كجم·م/ث`, 12, 18);
  }, [m1, m2, v1, v2, after]);

  return (
    <div>
      <h3 className="m3d-title">التصادم في بعد واحد</h3>
      <p className="m3d-fine">المعادلة: m₁v₁ + m₂v₂ = m₁u₁ + m₂u₂ مع معامل ارتداد e. الزخم قبل وبعد لازم يتساوى — الرقمين تحت من نفس الحساب.</p>
      <div className="m3d-two">
        <canvas ref={canvas} className="m3d-canvas2" />
        <div>
          <Row label="كتلة ١"> <input type="range" min={0.5} max={10} step={0.5} value={m1} onChange={e => setM1(Number(e.target.value))} /><span>{m1} كجم</span></Row>
          <Row label="سرعة ١"> <input type="range" min={-8} max={8} step={0.5} value={v1} onChange={e => setV1(Number(e.target.value))} /><span>{v1} م/ث</span></Row>
          <Row label="كتلة ٢"> <input type="range" min={0.5} max={10} step={0.5} value={m2} onChange={e => setM2(Number(e.target.value))} /><span>{m2} كجم</span></Row>
          <Row label="سرعة ٢"> <input type="range" min={-8} max={8} step={0.5} value={v2} onChange={e => setV2(Number(e.target.value))} /><span>{v2} م/ث</span></Row>
          <Row label="الارتداد e"> <input type="range" min={0} max={1} step={0.05} value={restitution} onChange={e => setRestitution(Number(e.target.value))} /><span>{restitution.toFixed(2)}</span></Row>
          <p className="m3d-fine">بعد التصادم: v₁′ = {after.u1.toFixed(2)} م/ث · v₂′ = {after.u2.toFixed(2)} م/ث · فرق الزخم {Math.abs(after.after - after.before).toFixed(6)}</p>
        </div>
      </div>
    </div>
  );
}
