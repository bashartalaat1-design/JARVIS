import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

/**
 * The brain view: a picture of what JARVIS actually has stored.
 *
 * Nothing here is decorative. The graph comes from /api/brain/graph, which
 * reads the real stores; when a store is empty its cluster is simply absent,
 * and an empty memory renders as an empty state rather than a fake graph.
 */

type BrainNode = {
  id: string;
  label: string;
  kind: string;
  cluster: string;
  size: number;
  detail?: string;
  when?: string | null;
};
type BrainEdge = { from: string; to: string; weight: number };
type BrainCluster = { kind: string; label: string; count: number };
type BrainGraph = {
  generated_at: string;
  clusters: BrainCluster[];
  nodes: BrainNode[];
  edges: BrainEdge[];
  empty: boolean;
  memory_count: number;
};

/** One colour per cluster, fixed so a cluster looks the same every time. */
const PALETTE: Record<string, string> = {
  preference: '#6fe3ff',
  learned: '#5ce6b0',
  reminder: '#ffcf7a',
  action: '#ff8b96',
  conversation: '#b39dff',
  document: '#8fd0ff',
  model: '#ffa8e0',
  tool: '#9ff0ff',
};

const CAMERA = { yaw: 0.6, pitch: 0.28, distance: 300, fov: 620 };

type Sim = {
  nodes: BrainNode[];
  index: Map<string, number>;
  pos: Float32Array;
  vel: Float32Array;
  edges: BrainEdge[];
  byId: Map<string, BrainNode>;
  alpha: number;
};

function seed(graph: BrainGraph): Sim {
  const nodes = graph.nodes;
  const n = nodes.length;
  const pos = new Float32Array(n * 3);
  const vel = new Float32Array(n * 3);
  const index = new Map<string, number>();
  const byId = new Map<string, BrainNode>();
  const ring = new Map<string, number>();
  graph.clusters.forEach((cluster, i) => ring.set(cluster.kind, i));
  const ringCount = Math.max(1, graph.clusters.length);

  nodes.forEach((node, i) => {
    index.set(node.id, i);
    byId.set(node.id, node);
    const slot = ring.get(node.cluster) ?? 0;
    const angle = (slot / ringCount) * Math.PI * 2;
    const radius = node.kind === 'cluster' ? 70 : 120 + Math.random() * 60;
    pos[i * 3] = Math.cos(angle) * radius + (Math.random() - 0.5) * 40;
    pos[i * 3 + 1] = (Math.random() - 0.5) * 90;
    pos[i * 3 + 2] = Math.sin(angle) * radius + (Math.random() - 0.5) * 40;
  });

  return { nodes, index, pos, vel, edges: graph.edges, byId, alpha: 1 };
}

/** One physics tick: repulsion between everything, springs on the edges. */
function tick(sim: Sim) {
  const { pos, vel, nodes } = sim;
  const n = nodes.length;
  for (let i = 0; i < n; i += 1) {
    for (let j = i + 1; j < n; j += 1) {
      const dx = pos[i * 3] - pos[j * 3];
      const dy = pos[i * 3 + 1] - pos[j * 3 + 1];
      const dz = pos[i * 3 + 2] - pos[j * 3 + 2];
      const d2 = dx * dx + dy * dy + dz * dz + 0.01;
      if (d2 > 90000) continue;
      const force = 2100 / d2;
      const d = Math.sqrt(d2);
      vel[i * 3] += (dx / d) * force;
      vel[i * 3 + 1] += (dy / d) * force;
      vel[i * 3 + 2] += (dz / d) * force;
      vel[j * 3] -= (dx / d) * force;
      vel[j * 3 + 1] -= (dy / d) * force;
      vel[j * 3 + 2] -= (dz / d) * force;
    }
  }
  for (const edge of sim.edges) {
    const a = sim.index.get(edge.from);
    const b = sim.index.get(edge.to);
    if (a === undefined || b === undefined) continue;
    const dx = pos[b * 3] - pos[a * 3];
    const dy = pos[b * 3 + 1] - pos[a * 3 + 1];
    const dz = pos[b * 3 + 2] - pos[a * 3 + 2];
    const d = Math.sqrt(dx * dx + dy * dy + dz * dz) + 0.01;
    const rest = edge.weight > 1 ? 26 : 38;
    const pull = (d - rest) * 0.012 * edge.weight;
    vel[a * 3] += (dx / d) * pull;
    vel[a * 3 + 1] += (dy / d) * pull;
    vel[a * 3 + 2] += (dz / d) * pull;
    vel[b * 3] -= (dx / d) * pull;
    vel[b * 3 + 1] -= (dy / d) * pull;
    vel[b * 3 + 2] -= (dz / d) * pull;
  }
  for (let i = 0; i < n; i += 1) {
    // Gentle pull to the middle keeps the cloud on screen.
    vel[i * 3] -= pos[i * 3] * 0.0016;
    vel[i * 3 + 1] -= pos[i * 3 + 1] * 0.0016;
    vel[i * 3 + 2] -= pos[i * 3 + 2] * 0.0016;
    // Soft boundary so the cloud, and its labels, stay inside the frame.
    const radius = Math.hypot(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]);
    if (radius > 165) {
      const pull = (radius - 165) * 0.02;
      vel[i * 3] -= (pos[i * 3] / radius) * pull;
      vel[i * 3 + 1] -= (pos[i * 3 + 1] / radius) * pull;
      vel[i * 3 + 2] -= (pos[i * 3 + 2] / radius) * pull;
    }
    pos[i * 3] += vel[i * 3] * 0.6;
    pos[i * 3 + 1] += vel[i * 3 + 1] * 0.6;
    pos[i * 3 + 2] += vel[i * 3 + 2] * 0.6;
    vel[i * 3] *= 0.86;
    vel[i * 3 + 1] *= 0.86;
    vel[i * 3 + 2] *= 0.86;
  }
  sim.alpha = Math.max(0.02, sim.alpha * 0.994);
}

type Camera = { yaw: number; pitch: number; distance: number; target: [number, number, number] };

function project(x: number, y: number, z: number, camera: Camera, width: number, height: number) {
  const [tx, ty, tz] = camera.target;
  const px = x - tx;
  const py = y - ty;
  const pz = z - tz;
  const cosY = Math.cos(camera.yaw);
  const sinY = Math.sin(camera.yaw);
  const rx = px * cosY - pz * sinY;
  const rz = px * sinY + pz * cosY;
  const cosP = Math.cos(camera.pitch);
  const sinP = Math.sin(camera.pitch);
  const ry = py * cosP - rz * sinP;
  const depth = py * sinP + rz * cosP + camera.distance;
  const scale = CAMERA.fov / Math.max(30, depth);
  return {
    x: width / 2 + rx * scale,
    y: height / 2 + ry * scale,
    depth,
    scale,
  };
}

function BrainStage({ graph, apiBase, onSelect, selectedId, matches, activeCluster }: {
  graph: BrainGraph;
  apiBase: string;
  onSelect: (node: BrainNode | null) => void;
  selectedId: string | null;
  matches: string[];
  activeCluster: string | null;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const simRef = useRef<Sim | null>(null);
  const cameraRef = useRef<Camera>({ ...CAMERA, target: [0, 0, 0] });
  const hoverRef = useRef<string | null>(null);
  const dragRef = useRef<{ x: number; y: number; yaw: number; pitch: number; moved: boolean } | null>(null);
  const flyRef = useRef<{ to: [number, number, number]; distance: number } | null>(null);
  const stateRef = useRef({ selectedId, matches, activeCluster });
  stateRef.current = { selectedId, matches, activeCluster };

  useEffect(() => {
    simRef.current = seed(graph);
    cameraRef.current = { ...CAMERA, target: [0, 0, 0] };
  }, [graph]);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const sim = simRef.current;
    if (!canvas || !sim) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const camera = cameraRef.current;
    const { selectedId: sel, matches: hit, activeCluster: only } = stateRef.current;
    const now = performance.now();
    const visible = (node: BrainNode) => !only || node.cluster === only;

    const points = new Map<string, { x: number; y: number; depth: number; scale: number }>();
    sim.nodes.forEach((node, i) => {
      if (!visible(node)) return;
      points.set(node.id, project(sim.pos[i * 3], sim.pos[i * 3 + 1], sim.pos[i * 3 + 2], camera, width, height));
    });

    ctx.lineWidth = 1;
    for (const edge of sim.edges) {
      const a = points.get(edge.from);
      const b = points.get(edge.to);
      if (!a || !b) continue;
      const lit = hit.includes(edge.from) || hit.includes(edge.to) || sel === edge.from || sel === edge.to;
      ctx.strokeStyle = lit ? 'rgba(111, 227, 255, 0.42)' : 'rgba(111, 227, 255, 0.10)';
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    }

    const ordered = sim.nodes
      .filter(node => visible(node))
      .sort((left, right) => (points.get(right.id)?.depth ?? 0) - (points.get(left.id)?.depth ?? 0));

    for (const node of ordered) {
      const p = points.get(node.id);
      if (!p) continue;
      const colour = PALETTE[node.cluster] ?? '#6fe3ff';
      const isHit = hit.includes(node.id);
      const pulse = isHit ? 1 + Math.sin(now / 220) * 0.35 : 1;
      const radius = Math.min(11, Math.max(1.4, node.size * p.scale * 1.5)) * pulse;
      const glowRadius = Math.min(26, Math.max(6, radius * 4));
      const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, glowRadius);
      glow.addColorStop(0, `${colour}dd`);
      glow.addColorStop(0.35, `${colour}55`);
      glow.addColorStop(1, `${colour}00`);
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(p.x, p.y, glowRadius, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = sel === node.id ? '#ffffff' : colour;
      ctx.beginPath();
      ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
      ctx.fill();
      if (hoverRef.current === node.id || sel === node.id) {
        ctx.strokeStyle = '#ffffffcc';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(p.x, p.y, radius + 4, 0, Math.PI * 2);
        ctx.stroke();
      }
      const showLabel = isHit || sel === node.id || hoverRef.current === node.id || node.kind === 'cluster' || p.scale > 2.3;
      if (showLabel && radius > 1.6) {
        ctx.font = `${node.kind === 'cluster' ? 11 : 10}px 'DM Sans', system-ui, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        const text = node.label.length > 34 ? `${node.label.slice(0, 34)}…` : node.label;
        ctx.lineWidth = 3;
        ctx.strokeStyle = 'rgba(4, 8, 12, 0.85)';
        ctx.strokeText(text, p.x, p.y + radius + 4);
        ctx.fillStyle = node.kind === 'cluster' ? '#e2f8ff' : '#c4d9e4';
        ctx.fillText(text, p.x, p.y + radius + 4);
      }
    }
    void apiBase;
  }, [apiBase]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let frame = 0;
    let running = true;
    const loop = () => {
      if (!running) return;
      const sim = simRef.current;
      if (sim) {
        if (sim.alpha > 0.03) tick(sim);
        const fly = flyRef.current;
        if (fly) {
          const camera = cameraRef.current;
          camera.target = [
            camera.target[0] + (fly.to[0] - camera.target[0]) * 0.12,
            camera.target[1] + (fly.to[1] - camera.target[1]) * 0.12,
            camera.target[2] + (fly.to[2] - camera.target[2]) * 0.12,
          ];
          camera.distance += (fly.distance - camera.distance) * 0.12;
          const settled =
            Math.abs(fly.to[0] - camera.target[0]) < 0.4 &&
            Math.abs(fly.to[1] - camera.target[1]) < 0.4 &&
            Math.abs(fly.to[2] - camera.target[2]) < 0.4;
          if (settled) flyRef.current = null;
        }
        draw();
      }
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => {
      running = false;
      cancelAnimationFrame(frame);
    };
  }, [draw]);

  const hitTest = (clientX: number, clientY: number): BrainNode | null => {
    const canvas = canvasRef.current;
    const sim = simRef.current;
    if (!canvas || !sim) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const camera = cameraRef.current;
    const only = stateRef.current.activeCluster;
    let best: BrainNode | null = null;
    let bestDistance = Infinity;
    for (let i = 0; i < sim.nodes.length; i += 1) {
      const node = sim.nodes[i];
      if (only && node.cluster !== only) continue;
      const p = project(sim.pos[i * 3], sim.pos[i * 3 + 1], sim.pos[i * 3 + 2], camera, canvas.clientWidth, canvas.clientHeight);
      const d = Math.hypot(p.x - x, p.y - y);
      const radius = Math.max(9, node.size * p.scale * 1.5 + 7);
      if (d < radius && d < bestDistance) { best = node; bestDistance = d; }
    }
    return best;
  };

  const flyTo = (node: BrainNode) => {
    const sim = simRef.current;
    if (!sim) return;
    const i = sim.index.get(node.id);
    if (i === undefined) return;
    flyRef.current = { to: [sim.pos[i * 3], sim.pos[i * 3 + 1], sim.pos[i * 3 + 2]], distance: 130 };
  };

  const flyToId = useCallback((id: string) => {
    const sim = simRef.current;
    if (!sim) return;
    const i = sim.index.get(id);
    if (i === undefined) return;
    flyRef.current = { to: [sim.pos[i * 3], sim.pos[i * 3 + 1], sim.pos[i * 3 + 2]], distance: 130 };
  }, []);

  useEffect(() => {
    if (matches.length) flyToId(matches[0]);
  }, [matches, flyToId]);

  return (
    <canvas
      ref={canvasRef}
      className="brain-canvas"
      tabIndex={0}
      aria-label="Graph of what JARVIS remembers. Drag to rotate, scroll to zoom, click a node."
      onPointerDown={event => {
        (event.target as HTMLElement).setPointerCapture?.(event.pointerId);
        dragRef.current = { x: event.clientX, y: event.clientY, yaw: cameraRef.current.yaw, pitch: cameraRef.current.pitch, moved: false };
      }}
      onPointerMove={event => {
        const drag = dragRef.current;
        if (drag) {
          const dx = event.clientX - drag.x;
          const dy = event.clientY - drag.y;
          if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
          cameraRef.current.yaw = drag.yaw + dx * 0.006;
          cameraRef.current.pitch = Math.max(-1.2, Math.min(1.2, drag.pitch + dy * 0.006));
          return;
        }
        const node = hitTest(event.clientX, event.clientY);
        hoverRef.current = node?.id ?? null;
        canvasRef.current?.style.setProperty('cursor', node ? 'pointer' : 'grab');
      }}
      onPointerUp={event => {
        const drag = dragRef.current;
        dragRef.current = null;
        if (drag && !drag.moved) {
          const node = hitTest(event.clientX, event.clientY);
          onSelect(node);
          if (node) flyTo(node);
        }
      }}
      onPointerLeave={() => { dragRef.current = null; hoverRef.current = null; }}
      onWheel={event => {
        event.preventDefault();
        cameraRef.current.distance = Math.max(60, Math.min(700, cameraRef.current.distance * Math.exp(event.deltaY * 0.0012)));
      }}
    />
  );
}

export default function BrainView({ apiBase }: { apiBase: string }) {
  const [graph, setGraph] = useState<BrainGraph | null>(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState<string[]>([]);
  const [selected, setSelected] = useState<BrainNode | null>(null);
  const [activeCluster, setActiveCluster] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    let active = true;
    fetch(`${apiBase}/api/brain/graph`)
      .then(response => response.ok ? response.json() : Promise.reject(new Error(`graph ${response.status}`)))
      .then((data: BrainGraph) => { if (active) { setGraph(data); setError(''); } })
      .catch(() => { if (active) setError('The memory graph could not be read.'); });
    return () => { active = false; };
  }, [apiBase]);

  useEffect(() => {
    const term = query.trim();
    if (!term) { setMatches([]); return; }
    const timer = window.setTimeout(() => {
      fetch(`${apiBase}/api/brain/search?q=${encodeURIComponent(term)}`)
        .then(response => response.ok ? response.json() : Promise.reject(new Error('search failed')))
        .then((data: { ids: string[] }) => setMatches(Array.isArray(data.ids) ? data.ids : []))
        .catch(() => setMatches([]));
    }, 220);
    return () => window.clearTimeout(timer);
  }, [query, apiBase]);

  useEffect(() => {
    if (!matches.length || !graph) return;
    const node = graph.nodes.find(item => item.id === matches[0]);
    if (node) setSelected(node);
  }, [matches, graph]);

  const clusters = graph?.clusters ?? [];
  const total = graph?.memory_count ?? 0;
  const isEmpty = !!graph && graph.empty;

  const body = (
    <div className={`brain${expanded ? ' expanded' : ''}`}>
      <div className="brain-bar">
        <span className="brain-count">{graph ? (isEmpty ? 'nothing stored yet' : `${total} stored · ${clusters.length} clusters`) : 'reading…'}</span>
        <div className="brain-actions">
          {activeCluster && <button type="button" className="btn ghost tiny" onClick={() => setActiveCluster(null)}>All clusters</button>}
          <button type="button" className="btn ghost tiny" onClick={() => setExpanded(value => !value)}>{expanded ? 'Close' : 'Full screen'}</button>
        </div>
      </div>

      {isEmpty ? (
        <div className="brain-empty standalone">
          <b>Nothing has been saved yet.</b>
          <span>Preferences, reminders, documents and past conversations will appear here as JARVIS keeps them. An empty memory is drawn as an empty memory.</span>
        </div>
      ) : (
      <div className="brain-body">
        <aside className="brain-side" aria-label="Clusters">
          {clusters.length === 0 && <span className="brain-side-empty">No clusters yet</span>}
          {clusters.map(cluster => (
            <button
              type="button"
              key={cluster.kind}
              className={`brain-cluster${activeCluster === cluster.kind ? ' active' : ''}`}
              aria-pressed={activeCluster === cluster.kind}
              onClick={() => setActiveCluster(current => current === cluster.kind ? null : cluster.kind)}
            >
              <i style={{ background: PALETTE[cluster.kind] ?? '#6fe3ff' }} aria-hidden="true" />
              <span>{cluster.label}</span>
              <b>{cluster.count}</b>
            </button>
          ))}
        </aside>

        <div className="brain-stage">
          {error && <div className="alert" role="alert">{error}</div>}
          {graph && !isEmpty && (
            <BrainStage
              graph={graph}
              apiBase={apiBase}
              onSelect={setSelected}
              selectedId={selected?.id ?? null}
              matches={matches}
              activeCluster={activeCluster}
            />
          )}
          {selected && (
            <div className="brain-detail">
              <button type="button" className="brain-detail-x" aria-label="Close" onClick={() => setSelected(null)}>✕</button>
              <small style={{ color: PALETTE[selected.cluster] ?? 'var(--cyan)' }}>
                {clusters.find(cluster => cluster.kind === selected.cluster)?.label ?? selected.cluster}
              </small>
              <b dir="auto">{selected.label}</b>
              {selected.detail && <p dir="auto">{selected.detail}</p>}
              {selected.when && <span className="brain-when">{new Date(selected.when).toLocaleString('en-GB')}</span>}
            </div>
          )}
        </div>
      </div>
      )}

      <form className="brain-search" onSubmit={event => { event.preventDefault(); if (matches.length && graph) setSelected(graph.nodes.find(node => node.id === matches[0]) ?? null); }}>
        <input
          value={query}
          dir="auto"
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Escape') {
              event.stopPropagation();
              setQuery('');
              setMatches([]);
              setSelected(null);
            }
          }}
          placeholder="Search what JARVIS remembers…"
          aria-label="Search the memory graph"
          maxLength={120}
        />
        <span className="brain-hits">{query ? (matches.length ? `${matches.length} match${matches.length === 1 ? '' : 'es'}` : 'no match') : 'Esc clears'}</span>
      </form>
    </div>
  );

  if (!expanded) return body;
  return createPortal(
    <div className="brain-overlay" role="dialog" aria-modal="true" aria-label="Memory graph" onMouseDown={event => { if (event.target === event.currentTarget) setExpanded(false); }}>
      {body}
    </div>,
    document.body,
  );
}
