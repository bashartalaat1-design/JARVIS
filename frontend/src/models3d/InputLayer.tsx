// Hand and voice as two optional layers over the same viewer. Each one is a
// toggle, each one reports what it did, and the last input to act wins with its
// name shown, so a wrong move is diagnosable instead of mysterious.
import { useEffect, useRef, useState } from 'react';
import { GestureRecognizer } from './handGestures';
import { HandController, drawSkeleton } from './handControl';
import { VoiceController } from './voiceControl';
import { ACTION_LABEL_AR, SOURCE_LABEL_AR, parseVoiceCommand, type ActionSource, type ViewerAction } from './viewerActions';

type Props = {
  run: (action: ViewerAction, source: ActionSource) => void;
  selectedId: string | null;
};

export default function InputLayer({ run, selectedId }: Props) {
  const video = useRef<HTMLVideoElement | null>(null);
  const overlay = useRef<HTMLCanvasElement | null>(null);
  const hand = useRef<HandController | null>(null);
  const voice = useRef<VoiceController | null>(null);
  const recognizer = useRef(new GestureRecognizer());
  const [handOn, setHandOn] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false);
  const [handStatus, setHandStatus] = useState('الكاميرا مقفولة. افتحها لما تحب تتحكم بإيدك.');
  const [voiceStatus, setVoiceStatus] = useState('الصوت مقفول.');
  const [gestureLine, setGestureLine] = useState('—');
  const [heardLine, setHeardLine] = useState('—');
  const [last, setLast] = useState<{ label: string; source: ActionSource } | null>(null);
  const selected = useRef(selectedId);
  selected.current = selectedId;

  useEffect(() => {
    return () => {
      hand.current?.stop();
      voice.current?.stop();
    };
  }, []);

  async function toggleHand() {
    if (handOn) {
      hand.current?.stop();
      hand.current = null;
      setHandOn(false);
      setHandStatus('الكاميرا اتقفلت. الصورة مش بتتسجل ومش بتتبعت لحاجة.');
      return;
    }
    const controller = new HandController();
    hand.current = controller;
    try {
      await controller.start(
        video.current!,
        frame => {
          drawSkeleton(overlay.current!, frame.landmarks);
          const events = recognizer.current.update(frame.landmarks, frame.at);
          for (const event of events) {
            if (event.kind === 'rotate') {
              run({ type: 'rotate', dx: event.dx, dy: event.dy }, 'hand');
              setGestureLine(event.label);
            } else if (event.kind === 'swipe') {
              run({ type: 'rotate', dx: event.direction * 18, dy: 0 }, 'hand');
              setGestureLine(event.label);
            } else if (event.kind === 'grab') {
              const rect = video.current?.getBoundingClientRect();
              const x = rect ? rect.left + (1 - event.x) * rect.width : window.innerWidth / 2;
              const y = rect ? rect.top + event.y * rect.height : window.innerHeight / 2;
              run({ type: 'grab', x, y }, 'hand');
              setGestureLine(event.label);
            } else if (event.kind === 'move') {
              run({ type: 'move', dx: event.dx, dy: event.dy, dz: 0 }, 'hand');
              setGestureLine(event.label);
            } else if (event.kind === 'release') {
              run({ type: 'release' }, 'hand');
              setGestureLine(event.label);
            }
          }
        },
        line => setHandStatus(line),
      );
      setHandOn(true);
    } catch {
      setHandOn(false);
    }
  }

  function toggleVoice() {
    if (voiceOn) {
      voice.current?.stop();
      voice.current = null;
      setVoiceOn(false);
      setVoiceStatus('الصوت اتقفل.');
      return;
    }
    const controller = new VoiceController();
    if (!controller.supported) {
      setVoiceStatus('المتصفح ده مش فيه تعرّف كلام. الفأرة واليد شغالين.');
      return;
    }
    voice.current = controller;
    controller.start(
      transcript => {
        setHeardLine(transcript);
        const command = parseVoiceCommand(transcript);
        if (!command) {
          setVoiceStatus(`سمعت «${transcript}» — مش أمر معروف`);
          return;
        }
        const action = actionFor(command, selected.current);
        if (action) run(action, 'voice');
        setVoiceStatus(`نفّذت: ${ACTION_LABEL_AR[command]}`);
      },
      line => setVoiceStatus(line),
    );
    setVoiceOn(true);
  }

  useEffect(() => {
    // Every action the viewer runs is reported here, whichever input sent it.
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<{ label: string; source: ActionSource }>).detail;
      if (detail) setLast(detail);
    };
    window.addEventListener('jarvis:viewer-action', listener);
    return () => window.removeEventListener('jarvis:viewer-action', listener);
  }, []);

  return (
    <div className="m3d-block" dir="rtl">
      <b>التحكم</b>
      <div className="m3d-buttons">
        <button className={`btn tiny${handOn ? ' on' : ''}`} onClick={() => void toggleHand()}>{handOn ? 'اقفل الكاميرا' : 'شغّل اليد'}</button>
        <button className={`btn tiny${voiceOn ? ' on' : ''}`} onClick={toggleVoice}>{voiceOn ? 'اقفل الصوت' : 'شغّل الصوت'}</button>
      </div>
      {handOn && (
        <div className="m3d-cam">
          <video ref={video} muted playsInline className="m3d-video" />
          <canvas ref={overlay} width={240} height={180} className="m3d-overlay" />
        </div>
      )}
      <p className="m3d-fine">{handStatus}</p>
      <p className="m3d-fine">آخر حركة: {gestureLine}</p>
      <p className="m3d-fine">الصوت: {voiceStatus}</p>
      <p className="m3d-fine">سمعت: {heardLine}</p>
      <p className="m3d-fine">
        آخر أمر: {last ? `${last.label} · من ${SOURCE_LABEL_AR[last.source]}` : '—'}
      </p>
      <p className="m3d-fine">كف مفتوح = دوران · قبضة = مسك الجزء وتحريكه · فتح القبضة = إفلات · سحبة سريعة = لف ١٥° · قبضة لفوق/تحت = تقريب. وكل ده موجود بالفأرة والكيبورد كمان: الأسهم دوران، + و − تقريب، G مسك، Del حذف، E انفجار، مسافة تشغيل/إيقاف، S حفظ.</p>
    </div>
  );
}

function actionFor(command: ViewerAction['type'], selectedId: string | null): ViewerAction | null {
  switch (command) {
    case 'rotate':
      return { type: 'rotate', dx: 24, dy: 0 };
    case 'zoom':
      return { type: 'zoom', factor: 0.85 };
    case 'select':
      return { type: 'select', id: selectedId };
    case 'grab':
      return { type: 'grab', x: window.innerWidth / 2, y: window.innerHeight / 2 };
    case 'release':
      return { type: 'release' };
    case 'delete':
      return { type: 'delete' };
    case 'explode':
      return { type: 'explode', strength: 6 };
    case 'play':
      return { type: 'play' };
    case 'pause':
      return { type: 'pause' };
    case 'save':
      return { type: 'save' };
    default:
      return null;
  }
}
