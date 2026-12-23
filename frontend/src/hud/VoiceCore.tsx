import { useCallback, useEffect, useRef } from 'react';
import type { RefObject } from 'react';

export type CoreState =
  | 'idle'
  | 'starting'
  | 'listening'
  | 'confirming'
  | 'thinking'
  | 'speaking'
  | 'offline'
  | 'off'
  | 'error';

const LABELS: Record<CoreState, string> = {
  idle: 'IDLE',
  starting: 'STARTING',
  listening: 'LISTENING',
  confirming: 'WAITING FOR YOUR ANSWER',
  thinking: 'THINKING',
  speaking: 'SPEAKING',
  offline: 'CORE OFFLINE',
  off: 'MIC OFF',
  error: 'MIC ERROR',
};

const TICKS = Array.from({ length: 96 }, (_, index) => index);
const BARS = Array.from({ length: 24 }, (_, index) => index);

/** Live numbers the SSE stream writes; the animation loop only ever reads them. */
export type CoreSignals = {
  /** Latest `level` event, 0..1. */
  level: RefObject<number>;
  /** performance.now() of the last `wake` event. */
  burstAt: RefObject<number>;
};

type VoiceCoreProps = {
  state: CoreState;
  /** Receives the root node so the browser meter (--level) can be written onto it. */
  levelRef?: RefObject<HTMLDivElement | null>;
  signals?: CoreSignals;
};

const BURST_MS = 200; // the scale flash
const RING_MS = 620; // the single expanding ring

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));
const easeOut = (t: number) => 1 - Math.pow(1 - t, 3);

/**
 * The core: an orb that answers the real listener state, inside three rings
 * turning at different speeds.
 *
 * Every moving number is a CSS custom property written by one requestAnimationFrame
 * loop; no state, no layout reads, transforms and opacity only. The wake burst
 * starts from a ref the SSE `wake` handler stamps, so it begins on the next frame
 * (~16 ms) instead of waiting for a render or a transition.
 */
export default function VoiceCore({ state, levelRef, signals }: VoiceCoreProps) {
  const coreRef = useRef<HTMLDivElement | null>(null);
  const bloomRef = useRef<HTMLDivElement | null>(null);
  const ringRef = useRef<HTMLDivElement | null>(null);
  const waveRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<CoreState>(state);
  const signalsRef = useRef<CoreSignals | undefined>(signals);
  const reducedRef = useRef(false);
  const motionQueryRef = useRef<MediaQueryList | null>(null);

  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  useEffect(() => {
    signalsRef.current = signals;
  }, [signals]);

  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    motionQueryRef.current = query;
    reducedRef.current = query.matches;
    const onChange = (event: MediaQueryListEvent) => {
      reducedRef.current = event.matches;
    };
    query.addEventListener('change', onChange);
    return () => {
      query.removeEventListener('change', onChange);
      motionQueryRef.current = null;
    };
  }, []);

  // Belt and braces: some browsers (and the automation harness) update the
  // query without firing `change`. A slow poll keeps the flag honest, and it
  // runs when the state changes too, which is when motion matters.
  useEffect(() => {
    const sync = () => {
      if (motionQueryRef.current) reducedRef.current = motionQueryRef.current.matches;
    };
    sync();
    const timer = window.setInterval(sync, 500);
    return () => window.clearInterval(timer);
  }, [state]);

  // One ref, two owners: useMicrophone writes --level onto the root, we read it.
  const attach = useCallback((node: HTMLDivElement | null) => {
    coreRef.current = node;
    if (levelRef) levelRef.current = node;
  }, [levelRef]);

  useEffect(() => {
    const bars = Array.from(waveRef.current?.children ?? []) as HTMLElement[];
    let frame = 0;
    let smooth = 0;
    let breathePhase = 0;
    let speakPhase = 0;
    let waveWasLive = false;
    let previous = performance.now();

    const tick = (now: number) => {
      // Clamp the step so a backgrounded tab does not jump the animation on return.
      const step = clamp(now - previous, 0, 48) / 1000;
      previous = now;

      const core = coreRef.current;
      const current = stateRef.current;
      const reduced = reducedRef.current;
      const live = signalsRef.current;

      // 1) Amplitude. Real level events while listening; the browser's own meter
      //    while the TALK button holds its recogniser; nothing otherwise.
      let target = 0;
      if (current === 'listening' || current === 'confirming') {
        const fromServer = live ? live.level.current : 0;
        const fromBrowser = core ? Number(core.style.getPropertyValue('--level')) || 0 : 0;
        target = clamp(Math.max(fromServer, fromBrowser), 0, 1);
      }
      // Rise quickly, fall slowly: it reads as a voice, not a jitter.
      smooth += (target - smooth) * (target > smooth ? 0.24 : 0.085);

      // 2) The wake burst. Stamped by the SSE handler, so it starts immediately.
      const burstAt = live ? live.burstAt.current : -1e9;
      const since = now - burstAt;
      const flash = since >= 0 && since < BURST_MS ? Math.pow(1 - since / BURST_MS, 2) : 0;
      const ringProgress = since >= 0 && since < RING_MS ? since / RING_MS : 1;
      const ringAlpha = since >= 0 && since < RING_MS ? 1 - ringProgress : 0;

      // 3) Thinking: a slow 1.4 s breath. Speaking: a synthesised envelope, because
      //    the reply is spoken by the backend on the PC, not by this page.
      breathePhase += step / 1.4;
      speakPhase += step;
      const breathe = 0.5 + 0.5 * Math.sin(breathePhase * Math.PI * 2);
      const envelope = clamp(
        0.5 + 0.28 * Math.sin(speakPhase * Math.PI * 2 * 3.1) + 0.16 * Math.sin(speakPhase * Math.PI * 2 * 7.7 + 1.3),
        0.08,
        1,
      );

      let amp = 0.08 + 0.04 * Math.sin(now / 2100); // idle: barely there
      if (current === 'listening' || current === 'confirming') amp = 0.1 + smooth * 0.9;
      else if (current === 'thinking') amp = 0.16 + breathe * 0.2;
      else if (current === 'speaking') amp = 0.2 + envelope * 0.8;
      else if (current === 'starting') amp = 0.12 + 0.06 * Math.sin(now / 700);
      else if (current === 'off' || current === 'error' || current === 'offline') amp = 0;

      if (core) {
        core.style.setProperty('--amp', amp.toFixed(3));
        core.style.setProperty('--flash', (reduced ? 0 : flash).toFixed(3));
        core.style.setProperty('--breathe', (reduced || current !== 'thinking' ? 0 : breathe).toFixed(3));
        core.style.setProperty('--glow', clamp(amp * 0.85 + flash * 0.9, 0, 1).toFixed(3));
      }

      if (bloomRef.current) {
        bloomRef.current.style.opacity = (reduced ? 0 : flash * 0.8).toFixed(3);
        bloomRef.current.style.transform = `scale(${(1 + (reduced ? 0 : flash) * 0.22).toFixed(3)})`;
      }

      if (ringRef.current) {
        const spread = reduced ? 1 : easeOut(ringProgress);
        ringRef.current.style.transform = `scale(${(1 + spread * 1.6).toFixed(3)})`;
        ringRef.current.style.opacity = (reduced ? 0 : ringAlpha * 0.85).toFixed(3);
      }

      // 4) The waveform. Reduced motion freezes it at its resting height.
      if (bars.length) {
        const waveLive = !reduced && (current === 'listening' || current === 'confirming' || current === 'speaking');
        if (waveLive) {
          waveWasLive = true;
          const middle = (bars.length - 1) / 2;
          for (let index = 0; index < bars.length; index += 1) {
            const offCentre = Math.abs(index - middle) / middle;
            const shape = 1 - 0.62 * offCentre * offCentre;
            const sway = 0.5 + 0.5 * Math.sin(now / 165 + index * 0.85);
            const height = 0.12 + amp * shape * (0.42 + 0.58 * sway);
            bars[index].style.transform = `scaleY(${clamp(height, 0.12, 1).toFixed(3)})`;
          }
        } else if (waveWasLive) {
          waveWasLive = false;
          for (let index = 0; index < bars.length; index += 1) bars[index].style.transform = 'scaleY(0.12)';
        }
      }

      frame = requestAnimationFrame(tick);
    };

    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return (
    <div className={`core core-${state}`} ref={attach} role="img" aria-label={`JARVIS core: ${LABELS[state].toLowerCase()}`}>
      <div className="core-haze" aria-hidden="true" />
      <div className="core-bloom" ref={bloomRef} aria-hidden="true" />
      <div className="core-burst" ref={ringRef} aria-hidden="true" />

      <svg className="core-rings" viewBox="0 0 400 400" aria-hidden="true" focusable="false">
        <defs>
          <radialGradient id="coreFade" cx="50%" cy="50%" r="50%">
            <stop offset="60%" stopColor="#6fe3ff" stopOpacity="0" />
            <stop offset="100%" stopColor="#6fe3ff" stopOpacity="0.45" />
          </radialGradient>
        </defs>

        <g className="core-ring ring-outer">
          <circle cx="200" cy="200" r="190" fill="none" stroke="url(#coreFade)" strokeWidth="1" />
          {TICKS.map(index => {
            const angle = (index * 3.75 * Math.PI) / 180;
            const long = index % 8 === 0;
            const inner = long ? 174 : 181;
            return (
              <line
                key={index}
                x1={200 + Math.cos(angle) * inner}
                y1={200 + Math.sin(angle) * inner}
                x2={200 + Math.cos(angle) * 190}
                y2={200 + Math.sin(angle) * 190}
                stroke="#8fe9ff"
                strokeOpacity={long ? 0.55 : 0.22}
                strokeWidth={long ? 1.6 : 1}
              />
            );
          })}
        </g>

        <g className="core-ring ring-mid">
          <circle cx="200" cy="200" r="156" fill="none" stroke="#6fe3ff" strokeOpacity="0.18" strokeWidth="1" strokeDasharray="120 40 12 60" />
          <circle cx="200" cy="200" r="144" fill="none" stroke="#6fe3ff" strokeOpacity="0.14" strokeWidth="1" strokeDasharray="2 9" />
        </g>

        <g className="core-ring ring-inner">
          <circle cx="200" cy="200" r="120" fill="none" stroke="#9ff0ff" strokeOpacity="0.3" strokeWidth="1.2" />
          <path d="M200 80 A120 120 0 0 1 320 200" fill="none" stroke="#bff4ff" strokeOpacity="0.75" strokeWidth="2" strokeLinecap="round" />
        </g>
      </svg>

      <div className="core-orb" aria-hidden="true" />
      <div className="core-wave" ref={waveRef} aria-hidden="true">
        {BARS.map(index => <span key={index} />)}
      </div>
      <span className="core-state">{LABELS[state]}</span>
    </div>
  );
}
