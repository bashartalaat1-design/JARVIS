const TICKS = Array.from({ length: 72 }, (_, i) => i);

/** 72 radial ticks around the outer ring: longer every 6th (i.e. every 30 degrees). */
function tickGeometry(i: number) {
  const angle = i * 5;
  const long = i % 6 === 0;
  const outer = 468;
  const inner = long ? 444 : 456;
  const rad = (angle * Math.PI) / 180;
  return {
    x1: 500 + Math.cos(rad) * inner,
    y1: 500 + Math.sin(rad) * inner,
    x2: 500 + Math.cos(rad) * outer,
    y2: 500 + Math.sin(rad) * outer,
    angle,
    long,
  };
}

/**
 * The static instrument layer behind the UI: concentric rings on different
 * rotation speeds, an arc segment, radial ticks and a polar grid, plus a slow
 * radar sweep and a vignette. Purely decorative, so it is aria-hidden and sits
 * behind everything with pointer-events: none.
 */
export default function HudBackdrop() {
  return (
    <div className="backdrop" aria-hidden="true">
      <div className="backdrop-haze" />
      <svg className="backdrop-rings" viewBox="0 0 1000 1000" preserveAspectRatio="xMidYMid meet" focusable="false">
        <defs>
          <radialGradient id="ringFade" cx="50%" cy="50%" r="50%">
            <stop offset="55%" stopColor="#6fe3ff" stopOpacity="0" />
            <stop offset="100%" stopColor="#6fe3ff" stopOpacity="0.5" />
          </radialGradient>
          <linearGradient id="arcFade" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#6fe3ff" stopOpacity="0.1" />
            <stop offset="50%" stopColor="#9ff0ff" stopOpacity="0.85" />
            <stop offset="100%" stopColor="#6fe3ff" stopOpacity="0.1" />
          </linearGradient>
        </defs>

        {/* Polar grid: spokes + faint rings */}
        <g className="ring-layer spokes">
          {TICKS.filter(i => i % 3 === 0).map(i => {
            const rad = (i * 5 * Math.PI) / 180;
            return (
              <line
                key={i}
                x1={500 + Math.cos(rad) * 120}
                y1={500 + Math.sin(rad) * 120}
                x2={500 + Math.cos(rad) * 468}
                y2={500 + Math.sin(rad) * 468}
                stroke="#6fe3ff"
                strokeOpacity={0.07}
                strokeWidth={1}
              />
            );
          })}
          {[180, 260, 340, 420].map(r => (
            <circle key={r} cx="500" cy="500" r={r} fill="none" stroke="#6fe3ff" strokeOpacity={0.07} strokeWidth={1} />
          ))}
        </g>

        {/* Outer tick ring, rotating slowly clockwise */}
        <g className="ring-layer spin-a">
          <circle cx="500" cy="500" r="478" fill="none" stroke="url(#ringFade)" strokeWidth={1.4} />
          {TICKS.map(i => {
            const t = tickGeometry(i);
            return (
              <line
                key={i}
                x1={t.x1}
                y1={t.y1}
                x2={t.x2}
                y2={t.y2}
                stroke="#8fe9ff"
                strokeOpacity={t.long ? 0.5 : 0.22}
                strokeWidth={t.long ? 1.6 : 1}
              />
            );
          })}
        </g>

        {/* Mid ring with sweeping arc segments, rotating counter-clockwise */}
        <g className="ring-layer spin-b">
          <circle cx="500" cy="500" r="392" fill="none" stroke="#6fe3ff" strokeOpacity={0.2} strokeWidth={1} />
          <circle
            cx="500"
            cy="500"
            r="392"
            fill="none"
            stroke="url(#arcFade)"
            strokeWidth={2.4}
            strokeLinecap="round"
            strokeDasharray="150 320 40 700"
          />
          <circle
            cx="500"
            cy="500"
            r="372"
            fill="none"
            stroke="#6fe3ff"
            strokeOpacity={0.16}
            strokeWidth={1}
            strokeDasharray="2 10"
          />
        </g>

        {/* Inner rings, faster, opposite directions */}
        <g className="ring-layer spin-c">
          <circle cx="500" cy="500" r="300" fill="none" stroke="#6fe3ff" strokeOpacity={0.22} strokeWidth={1} strokeDasharray="60 14" />
        </g>
        <g className="ring-layer spin-d">
          <circle cx="500" cy="500" r="240" fill="none" stroke="#9ff0ff" strokeOpacity={0.18} strokeWidth={1} strokeDasharray="1 7" />
        </g>

        {/* Central reticle */}
        <g className="ring-layer reticle">
          <circle cx="500" cy="500" r="86" fill="none" stroke="#8fe9ff" strokeOpacity={0.35} strokeWidth={1.2} />
          <circle cx="500" cy="500" r="54" fill="none" stroke="#8fe9ff" strokeOpacity={0.2} strokeWidth={1} />
          <line x1="500" y1="400" x2="500" y2="440" stroke="#8fe9ff" strokeOpacity={0.5} strokeWidth={1.2} />
          <line x1="500" y1="560" x2="500" y2="600" stroke="#8fe9ff" strokeOpacity={0.5} strokeWidth={1.2} />
          <line x1="400" y1="500" x2="440" y2="500" stroke="#8fe9ff" strokeOpacity={0.5} strokeWidth={1.2} />
          <line x1="560" y1="500" x2="600" y2="500" stroke="#8fe9ff" strokeOpacity={0.5} strokeWidth={1.2} />
          <circle cx="500" cy="500" r="3" fill="#bff4ff" />
        </g>
      </svg>

      <div className="backdrop-sweep" />
      <div className="backdrop-grid" />
      <div className="backdrop-scan" />
      <div className="backdrop-vignette" />
    </div>
  );
}
