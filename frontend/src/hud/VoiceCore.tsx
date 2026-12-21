import type { RefObject } from 'react';

export type CoreState = 'idle' | 'listening' | 'confirming' | 'thinking' | 'speaking' | 'offline';

const LABELS: Record<CoreState, string> = {
  idle: 'IDLE',
  listening: 'LISTENING',
  confirming: 'WAITING FOR YOUR ANSWER',
  thinking: 'THINKING',
  speaking: 'SPEAKING',
  offline: 'CORE OFFLINE',
};

const TICKS = Array.from({ length: 96 }, (_, index) => index);

/**
 * The core: an orb that breathes with the microphone level and sits inside
 * three rings turning at different speeds. Its class carries the state, so all
 * of the motion lives in styles.css (.core-idle, .core-listening, …).
 */
export default function VoiceCore({ state, levelRef }: { state: CoreState; levelRef: RefObject<HTMLDivElement | null> }) {
  return (
    <div className={`core core-${state}`} ref={levelRef} role="img" aria-label={`JARVIS core: ${LABELS[state].toLowerCase()}`}>
      <div className="core-haze" aria-hidden="true" />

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
      <span className="core-state">{LABELS[state]}</span>
    </div>
  );
}
