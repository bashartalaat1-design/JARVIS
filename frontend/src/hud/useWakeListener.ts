import { useCallback, useEffect, useRef, useState } from 'react';

/* Server-owned microphone.
   The local listener in the backend holds the device, so this hook never calls
   getUserMedia. It starts and stops the listener, mirrors its SSE stream into
   refs the orb reads inside requestAnimationFrame, and reconnects with backoff
   when the backend goes away. Nothing here re-renders per audio frame: only the
   discrete `state` and `transcript` events touch React state. */

export type ListenerState = 'off' | 'starting' | 'idle' | 'listening' | 'thinking' | 'speaking' | 'error';

const API = 'http://127.0.0.1:8765';
const STORAGE_KEY = 'jarvis.wakeMic';
const BACKOFF_MS = [700, 1500, 3000, 6000, 10000];

const STATES: ListenerState[] = ['off', 'starting', 'idle', 'listening', 'thinking', 'speaking', 'error'];

function asState(value: unknown): ListenerState {
  return typeof value === 'string' && (STATES as string[]).includes(value) ? (value as ListenerState) : 'idle';
}

/** Read the remembered choice. Anything unreadable means "on": the mic is live on open. */
function storedMicOn(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) !== 'off';
  } catch {
    return true;
  }
}

type ListenStatus = { missing?: string[]; missing_optional?: string[]; last_error?: string; detail?: string };

function parseEvent<T>(event: Event): T | null {
  try {
    return JSON.parse((event as MessageEvent<string>).data) as T;
  } catch {
    return null;
  }
}

export function useWakeListener() {
  const [state, setState] = useState<ListenerState>('off');
  const [error, setError] = useState('');
  const [missing, setMissing] = useState<string[]>([]);
  const [lastTranscript, setLastTranscript] = useState('');
  const [connected, setConnected] = useState(false);
  const [micOn, setMicOn] = useState(storedMicOn);

  // Read inside the animation loop, so they must not trigger renders.
  const stateRef = useRef<ListenerState>('off');
  const levelRef = useRef(0);
  const burstAtRef = useRef(-1e9);

  const micOnRef = useRef(micOn);
  const sourceRef = useRef<EventSource | null>(null);
  const retryRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const closedRef = useRef(false);
  const openedBeforeRef = useRef(false);

  const applyState = useCallback((next: ListenerState, message: string) => {
    stateRef.current = next;
    setState(next);
    setError(message);
  }, []);

  /** POST start/stop. A 503 carries the status body, so the missing packages survive to the UI. */
  const post = useCallback(async (path: 'start' | 'stop') => {
    try {
      const response = await fetch(`${API}/api/voice/listen/${path}`, { method: 'POST' });
      if (!response.ok) {
        let body: { detail?: ListenStatus | string } | null = null;
        try {
          body = await response.json();
        } catch {
          body = null;
        }
        const detail = body && typeof body.detail === 'object' ? body.detail : null;
        const text = (detail && (detail.last_error || detail.detail)) || `The listener refused to ${path} (HTTP ${response.status}).`;
        setMissing(Array.isArray(detail?.missing) ? detail!.missing! : []);
        applyState('error', text);
        return false;
      }
      setMissing([]);
      if (path === 'start') setError('');
      return true;
    } catch {
      applyState('error', 'The JARVIS backend is not answering on 127.0.0.1:8765.');
      return false;
    }
  }, [applyState]);

  const connect = useCallback(() => {
    sourceRef.current?.close();
    sourceRef.current = null;
    if (closedRef.current) return;

    const source = new EventSource(`${API}/api/voice/listen/events`);
    sourceRef.current = source;

    source.onopen = () => {
      const reconnected = openedBeforeRef.current;
      openedBeforeRef.current = true;
      retryRef.current = 0;
      setConnected(true);
      // After a drop the listener may have gone down with the backend, so ask
      // for it again. The first connection is already handled by the mount.
      if (reconnected && micOnRef.current) void post('start');
    };

    source.addEventListener('state', event => {
      const data = parseEvent<ListenStatus & { state?: string; last_transcript?: string }>(event);
      if (!data) return;
      applyState(asState(data.state), data.last_error ?? '');
      if (Array.isArray(data.missing)) setMissing(data.missing);
      if (typeof data.last_transcript === 'string' && data.last_transcript) setLastTranscript(data.last_transcript);
    });

    // The moment the wake word matched, before any text exists.
    source.addEventListener('wake', () => {
      burstAtRef.current = performance.now();
    });

    source.addEventListener('level', event => {
      const data = parseEvent<{ level?: number }>(event);
      const value = Number(data?.level);
      levelRef.current = Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 0;
    });

    source.addEventListener('transcript', event => {
      const data = parseEvent<{ text?: string }>(event);
      if (typeof data?.text === 'string') setLastTranscript(data.text);
    });

    source.onerror = () => {
      // Close it ourselves: EventSource would retry on its own fixed schedule,
      // and the orb has to fall back to idle until the stream is really back.
      source.close();
      if (sourceRef.current === source) sourceRef.current = null;
      setConnected(false);
      levelRef.current = 0;
      if (closedRef.current) return;
      applyState('off', '');
      const wait = BACKOFF_MS[Math.min(retryRef.current, BACKOFF_MS.length - 1)];
      retryRef.current += 1;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => {
        timerRef.current = null;
        connect();
      }, wait);
    };
  }, [applyState, post]);

  useEffect(() => {
    closedRef.current = false;
    // The remembered choice is enforced on load, in both directions.
    if (micOnRef.current) void post('start');
    else void post('stop');
    connect();
    return () => {
      closedRef.current = true;
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      sourceRef.current?.close();
      sourceRef.current = null;
    };
  }, [connect, post]);

  const setMic = useCallback(async (on: boolean) => {
    micOnRef.current = on;
    setMicOn(on);
    try {
      window.localStorage.setItem(STORAGE_KEY, on ? 'on' : 'off');
    } catch {
      /* private mode: the choice just does not survive the reload */
    }
    if (on) {
      if (!sourceRef.current) connect();
      await post('start');
      return;
    }
    levelRef.current = 0;
    setLastTranscript('');
    await post('stop');
    applyState('off', '');
  }, [applyState, connect, post]);

  const toggleMic = useCallback(() => {
    void setMic(!micOnRef.current);
  }, [setMic]);

  return { state, error, missing, lastTranscript, connected, micOn, toggleMic, stateRef, levelRef, burstAtRef };
}
