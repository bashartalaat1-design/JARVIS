// The 3D workspace panel: build a scene, edit every part, then run it through
// Rapier. Everything JARVIS generates arrives here as ordinary parts, so nothing
// is read-only and nothing is a picture.
import { useEffect, useMemo, useRef, useState } from 'react';
import { downloadDataUrl } from './stage';
import { studioApi, type SceneSummary } from './api';
import { MATERIALS, MATERIAL_LABEL, PALETTE, PRIMITIVE_LABEL, newPart, type MaterialKind, type Part, type Primitive, type Scene } from './types';
import { ViewerEngine, type ViewerStatus } from './viewer';
import InputLayer from './InputLayer';
import { ACTION_LABEL_AR, type ActionSource, type ViewerAction } from './viewerActions';

type Props = { mode: 'scene' | 'build' };

const EMPTY: Scene = { version: 1, name: 'draft', title: 'مساحة جديدة', kind: 'custom', generated_by: 'hand', notes: '', created_at: '', parts: [] };

export default function SceneViewer({ mode }: Props) {
  const holder = useRef<HTMLDivElement | null>(null);
  const engine = useRef<ViewerEngine | null>(null);
  const [scene, setScene] = useState<Scene>(EMPTY);
  const [selected, setSelected] = useState<string | null>(null);
  const [status, setStatus] = useState<ViewerStatus>({ running: false, steps: 0, selected: null, bodies: 0, mode: 'orbit' });
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [list, setList] = useState<SceneSummary[]>([]);
  const [gravity, setGravity] = useState(9.81);
  const [blast, setBlast] = useState(6);
  const [snap, setSnap] = useState(0.5);
  const sceneRef = useRef<Scene>(scene);
  sceneRef.current = scene;
  const undoStack = useRef<Scene[]>([]);
  const [binArmed, setBinArmed] = useState(false);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [actionLine, setActionLine] = useState('');

  function remember() {
    undoStack.current = [...undoStack.current.slice(-19), JSON.parse(JSON.stringify(sceneRef.current)) as Scene];
  }

  function undo() {
    const previous = undoStack.current.pop();
    if (!previous) return;
    setScene(previous);
    setNotice('رجعت خطوة لورا.');
  }

  /** One door for hand, voice and mouse: every action lands here. */
  function runAction(action: ViewerAction, source: ActionSource) {
    const instance = engine.current;
    const label = ACTION_LABEL_AR[action.type];
    setActionLine(`${label} · ${source === 'hand' ? 'اليد' : source === 'voice' ? 'الصوت' : 'الفأرة'}`);
    window.dispatchEvent(new CustomEvent('jarvis:viewer-action', { detail: { label, source } }));
    if (!instance) return;
    switch (action.type) {
      case 'rotate': instance.orbitBy(action.dx, action.dy); break;
      case 'zoom': instance.zoomBy(action.factor); break;
      case 'select': instance.select(action.id); break;
      case 'grab': {
        const hit = instance.grabAtScreen(action.x, action.y);
        if (hit) { remember(); setBinArmed(true); setCursor({ x: action.x, y: action.y }); }
        break;
      }
      case 'move':
        instance.moveGrabbed(action.dx, action.dy);
        setCursor(current => (current ? { x: current.x + action.dx * 4, y: current.y + action.dy * 4 } : current));
        break;
      case 'release': instance.releaseGrabbed(); setBinArmed(false); setCursor(null); break;
      case 'delete':
        if (instance.selectedId) { remember(); instance.deleteSelected(); setSelected(null); }
        break;
      case 'explode': instance.explode(action.strength); break;
      case 'play': instance.play(); break;
      case 'pause': instance.pause(); break;
      case 'save': void save(false); break;
    }
  }

  // Mount the engine once; the document flows in through sync().
  useEffect(() => {
    if (!holder.current) return;
    const instance = new ViewerEngine(holder.current, sceneRef.current);
    engine.current = instance;
    instance.onSelect = id => setSelected(id);
    instance.onStatus = next => setStatus(next);
    instance.onJoint = (a, b) => {
      setScene(current => ({
        ...current,
        parts: current.parts.map(part => {
          if (part.id === a) return { ...part, joints: [...(part.joints ?? []), b] };
          if (part.id === b) return { ...part, joints: [...(part.joints ?? []), a] };
          return part;
        }),
      }));
    };
    void refreshList();
    return () => {
      instance.dispose();
      engine.current = null;
    };
  }, []);

  useEffect(() => {
    engine.current?.sync(scene);
  }, [scene]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
      const step = event.shiftKey ? 40 : 16;
      if (event.key === 'ArrowLeft') runAction({ type: 'rotate', dx: step, dy: 0 }, 'ui');
      else if (event.key === 'ArrowRight') runAction({ type: 'rotate', dx: -step, dy: 0 }, 'ui');
      else if (event.key === 'ArrowUp') runAction({ type: 'rotate', dx: 0, dy: step }, 'ui');
      else if (event.key === 'ArrowDown') runAction({ type: 'rotate', dx: 0, dy: -step }, 'ui');
      else if (event.key === '+' || event.key === '=') runAction({ type: 'zoom', factor: 0.9 }, 'ui');
      else if (event.key === '-') runAction({ type: 'zoom', factor: 1.1 }, 'ui');
      else if (event.key === 'Delete' || event.key === 'Backspace') runAction({ type: 'delete' }, 'ui');
      else if (event.key.toLowerCase() === 'e') runAction({ type: 'explode', strength: blast }, 'ui');
      else if (event.key === ' ') { event.preventDefault(); runAction({ type: status.running ? 'pause' : 'play' }, 'ui'); }
      else if (event.key.toLowerCase() === 's') runAction({ type: 'save' }, 'ui');
      else if (event.key.toLowerCase() === 'z' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); undo(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected, status.running, blast]);

  const part = useMemo(() => scene.parts.find(item => item.id === selected) ?? null, [scene, selected]);

  async function refreshList() {
    try {
      const result = await studioApi.scenes();
      setList(result.scenes);
    } catch {
      /* the panel still works without the list */
    }
  }

  async function create() {
    if (!prompt.trim()) return;
    setBusy('create');
    setError('');
    setNotice('');
    try {
      const result = await studioApi.create(prompt.trim(), true);
      if (result.scene) {
        setScene(result.scene as Scene);
        setNotice(`جاهز: ${result.title} · ${result.part_count} جزء · محفوظ في ${result.path}`);
        engine.current?.stage.fit(engine.current.stage.root);
        void refreshList();
      } else {
        setError(result.message || 'ما قدرتش أبني الموديل.');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  }

  async function load(name: string) {
    setBusy('load');
    setError('');
    try {
      const result = await studioApi.load(name);
      setScene(result.scene as Scene);
      setNotice(`فتحت ${result.scene.title || name}. كل جزء فيه قابل للتعديل.`);
      engine.current?.stage.fit(engine.current.stage.root);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  }

  async function save(asNew: boolean) {
    setBusy('save');
    setError('');
    try {
      const name = asNew ? window.prompt('اسم البناء الجديد؟', scene.title || 'بناء') || scene.name : scene.name;
      const result = await studioApi.save(name, scene, asNew);
      setScene(current => ({ ...current, name: result.name }));
      setNotice(`محفوظ: ${result.path} · ملف glb ${(result.glb_bytes / 1024).toFixed(1)} كيلوبايت`);
      void refreshList();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  }

  function update(patch: Partial<Part>) {
    if (!part) return;
    setScene(current => ({ ...current, parts: current.parts.map(item => (item.id === part.id ? { ...item, ...patch } : item)) }));
  }

  function add(primitive: Primitive) {
    setScene(current => {
      const offset = (current.parts.length % 5) * 1.4 - 2.8;
      const created = newPart({ primitive, position: [snapValue(offset, snap), 1.5, 0], color: PALETTE[current.parts.length % PALETTE.length] });
      setSelected(created.id);
      return { ...current, parts: [...current.parts, created] };
    });
  }

  function duplicate() {
    if (!part) return;
    const copy: Part = { ...newPart(), ...part, id: `part-${Math.random().toString(36).slice(2, 8)}`, position: [part.position[0] + 1, part.position[1], part.position[2]] };
    setScene(current => ({ ...current, parts: [...current.parts, copy] }));
    setSelected(copy.id);
  }

  function remove() {
    if (!part) return;
    setScene(current => ({ ...current, parts: current.parts.filter(item => item.id !== part.id) }));
    setSelected(null);
  }

  function settleAndKeep() {
    const instance = engine.current;
    if (!instance) return;
    const next = instance.settle();
    setScene(next);
    setNotice('اتحفظت مواضع المحاكاة في الموديل، فتقدر تعدّل بعدها عادي.');
  }

  return (
    <div className="m3d" dir="rtl">
      <div className="m3d-bar">
        <input className="m3d-input" value={prompt} onChange={event => setPrompt(event.target.value)} placeholder="اعمل موديل 3D للذرة / خلية / شبكة بلورية…" onKeyDown={event => event.key === 'Enter' && void create()} />
        <button className="btn" onClick={() => void create()} disabled={busy === 'create'}>{busy === 'create' ? 'بيبني…' : 'ابني'}</button>
        <select className="m3d-select" value={scene.name} onChange={event => void load(event.target.value)}>
          <option value={scene.name}>{scene.title || 'مساحة جديدة'}</option>
          {list.map(item => <option key={item.name} value={item.name}>{item.title || item.name} · {item.parts} جزء</option>)}
        </select>
        <button className="btn ghost tiny" onClick={() => void save(false)} disabled={busy === 'save'}>حفظ</button>
        <button className="btn ghost tiny" onClick={() => void save(true)} disabled={busy === 'save'}>حفظ باسم</button>
        <a className="btn ghost tiny" href={studioApi.glbUrl(scene.name)} download={`${scene.name}.glb`}>تنزيل glb</a>
      </div>

      <p className="m3d-hint">اسحب بالفأرة للدوران · عجلة الماوس للتقريب · كليك على أي جزء تختاره وتعدّله. الموديل اللي JARVIS يبنيه بيتفتح هنا كأجزاء عادية، تعدّل فيها زي أي حاجة عملتها بإيدك.</p>

      <div className="m3d-body">
        <div className="m3d-canvas" ref={holder}>
          <div className={`m3d-bin${binArmed ? ' armed' : ''}`}>🗑 حذف</div>
          {cursor && <span className="m3d-cursor" style={{ left: cursor.x, top: cursor.y }} />}
        </div>
        <aside className="m3d-side">
          <div className="m3d-block">
            <b>المحاكاة</b>
            <p className="m3d-fine">محاكاة أجسام صلبة (Rigid-body) بـRapier: كتل حقيقية، جاذبية، تصادم وارتداد. مش سوائل ولا كيمياء.</p>
            <label className="m3d-row">الجاذبية <input type="range" min={0} max={25} step={0.1} value={gravity} onChange={event => { const value = Number(event.target.value); setGravity(value); engine.current?.setGravity(value); }} /><span>{gravity.toFixed(1)} م/ث²</span></label>
            <label className="m3d-row">قوة الانفجار <input type="range" min={1} max={20} step={0.5} value={blast} onChange={event => setBlast(Number(event.target.value))} /><span>{blast.toFixed(1)}</span></label>
            <div className="m3d-buttons">
              <button className="btn tiny" onClick={() => (status.running ? engine.current?.pause() : engine.current?.play())}>{status.running ? 'إيقاف' : 'تشغيل'}</button>
              <button className="btn tiny" onClick={() => engine.current?.reset()}>إعادة</button>
              <button className="btn tiny" onClick={() => engine.current?.explode(blast)}>انفجار</button>
              <button className="btn tiny" onClick={() => engine.current?.drop()}>إسقاط</button>
              <button className="btn tiny" onClick={() => engine.current?.throwSelected()} disabled={!selected}>قذف المحدد</button>
            </div>
            <div className="m3d-buttons">
              <button className={`btn tiny${status.mode === 'push' ? ' on' : ''}`} onClick={() => engine.current?.setMode(status.mode === 'push' ? 'orbit' : 'push')}>دفع/سحب</button>
              {mode === 'build' && <button className={`btn tiny${status.mode === 'joint' ? ' on' : ''}`} onClick={() => engine.current?.setMode(status.mode === 'joint' ? 'orbit' : 'joint')}>وصلة</button>}
            </div>
            <p className="m3d-fine">خطوات المحاكاة: {status.steps} · أجسام: {status.bodies}{status.running ? ' · شغالة' : ' · واقفة'}</p>
            {engine.current?.physicsError && <div className="m3d-notice warn">{engine.current.physicsError}</div>}
            <button className="btn ghost tiny" onClick={settleAndKeep}>ثبّت المواضع في الموديل</button>
          </div>

          {mode === 'build' && (
            <div className="m3d-block">
              <b>مكتبة الأجزاء</b>
              <div className="m3d-buttons">
                {(['box', 'sphere', 'cylinder', 'cone', 'torus', 'polygon'] as Primitive[]).map(item => (
                  <button key={item} className="btn tiny" onClick={() => add(item)}>+ {PRIMITIVE_LABEL[item]}</button>
                ))}
              </div>
              <label className="m3d-row">الشبكة <input type="range" min={0} max={2} step={0.25} value={snap} onChange={event => setSnap(Number(event.target.value))} /><span>{snap} سم</span></label>
              <div className="m3d-buttons">
                <button className="btn tiny" onClick={() => part && update({ rotation: [part.rotation[0], part.rotation[1] + 15, part.rotation[2]] })} disabled={!part}>لف 15°</button>
                <button className="btn tiny" onClick={() => part && update({ position: [snapValue(part.position[0] + snap, snap), part.position[1], part.position[2]] })} disabled={!part}>حرّك</button>
                <button className="btn tiny" onClick={duplicate} disabled={!part}>نسخة</button>
                <button className="btn tiny" onClick={remove} disabled={!part}>حذف</button>
              </div>
              <p className="m3d-fine">اختار «وصلة» وبعدها اضغط جزءين — الوصلة بتظهر خط برتقالي وبتخلّي البناء متماسك في المحاكاة.</p>
            </div>
          )}

          <div className="m3d-block">
            <b>الجزء المحدد</b>
            {!part && <p className="m3d-fine">اضغط على جزء في المشهد.</p>}
            {part && (
              <div className="m3d-inspector">
                <div className="m3d-row"><span>الاسم</span><input className="m3d-input" value={part.label} onChange={event => update({ label: event.target.value })} /></div>
                <div className="m3d-row"><span>الشكل</span><span className="m3d-tag">{PRIMITIVE_LABEL[part.primitive]}</span></div>
                {(['x', 'y', 'z'] as const).map((axis, index) => (
                  <label className="m3d-row" key={`p${axis}`}>موضع {axis}
                    <input type="range" min={-12} max={12} step={0.1} value={part.position[index]} onChange={event => { const next = [...part.position] as [number, number, number]; next[index] = Number(event.target.value); update({ position: next }); }} />
                    <span>{part.position[index].toFixed(1)}</span>
                  </label>
                ))}
                {(['x', 'y', 'z'] as const).map((axis, index) => (
                  <label className="m3d-row" key={`r${axis}`}>دوران {axis}
                    <input type="range" min={-180} max={180} step={1} value={part.rotation[index]} onChange={event => { const next = [...part.rotation] as [number, number, number]; next[index] = Number(event.target.value); update({ rotation: next }); }} />
                    <span>{part.rotation[index].toFixed(0)}°</span>
                  </label>
                ))}
                {(['x', 'y', 'z'] as const).map((axis, index) => (
                  <label className="m3d-row" key={`s${axis}`}>مقاس {axis}
                    <input type="range" min={0.2} max={10} step={0.1} value={part.scale[index]} onChange={event => { const next = [...part.scale] as [number, number, number]; next[index] = Number(event.target.value); update({ scale: next }); }} />
                    <span>{part.scale[index].toFixed(1)} سم</span>
                  </label>
                ))}
                <label className="m3d-row">اللون <input type="color" value={part.color} onChange={event => update({ color: event.target.value })} /><span>{part.color}</span></label>
                <label className="m3d-row">المادة
                  <select className="m3d-select" value={part.material} onChange={event => update({ material: event.target.value as MaterialKind })}>
                    {(Object.keys(MATERIALS) as MaterialKind[]).map(item => <option key={item} value={item}>{MATERIAL_LABEL[item]} · {MATERIALS[item].density} جم/سم³</option>)}
                  </select>
                </label>
                <label className="m3d-row"><input type="checkbox" checked={part.visible} onChange={event => update({ visible: event.target.checked })} /> ظاهر</label>
                <div className="m3d-buttons">
                  <button className="btn tiny" onClick={duplicate}>نسخة</button>
                  <button className="btn tiny" onClick={remove}>حذف</button>
                </div>
              </div>
            )}
          </div>

          <InputLayer run={runAction} selectedId={selected} />
          {actionLine && <p className="m3d-fine">آخر إجراء: {actionLine}</p>}
          <div className="m3d-buttons">
            <button className="btn ghost tiny" onClick={undo}>تراجع</button>
            <button className="btn ghost tiny" onClick={() => { const url = engine.current?.screenshot(); if (url) downloadDataUrl(url, `${scene.name}.png`); }}>صورة</button>
            <button className="btn ghost tiny" onClick={() => engine.current?.stage.fit(engine.current.stage.root)}>توسيط الكاميرا</button>
          </div>
          {notice && <div className="m3d-notice">{notice}</div>}
          {error && <div className="alert" role="alert">{error}</div>}
        </aside>
      </div>
    </div>
  );
}

function snapValue(value: number, step: number) {
  if (!step) return value;
  return Math.round(value / step) * step;
}
