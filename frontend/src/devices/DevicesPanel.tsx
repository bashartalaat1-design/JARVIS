import { useCallback, useEffect, useState } from 'react';

/**
 * The television and the phone, in one panel.
 *
 * Two devices that need something the chat cannot show: the TV's accept prompt
 * (which is on the TV screen for about thirty seconds, so the page has to say
 * "press Allow now" while the request is open) and the phone's pairing code (which
 * expires in under a minute, so it is a form here, not a setting to edit later).
 *
 * Everything this panel does is also a sentence: «اربط التلفزيون», «صوت التلفزيون
 * 30», «صور الشاشة من الموبايل». The panel is the same service over HTTP, so the
 * two paths cannot disagree about what is paired or what ran.
 *
 * Self-contained on purpose: no stylesheet import, no component from the rest of
 * the app, so it cannot break the layout it is dropped into.
 */

type DeviceResult = {
  status: string;
  action?: string;
  reason?: string;
  reply?: string;
  detail?: Record<string, unknown>;
};

const card: React.CSSProperties = {
  border: '1px solid rgba(120, 200, 255, 0.25)',
  borderRadius: 10,
  padding: '10px 12px',
  marginTop: 10,
  background: 'rgba(6, 18, 30, 0.55)',
};
const row: React.CSSProperties = { display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 };
const button: React.CSSProperties = {
  padding: '5px 10px',
  borderRadius: 7,
  border: '1px solid rgba(120, 200, 255, 0.35)',
  background: 'rgba(20, 60, 90, 0.55)',
  color: 'inherit',
  cursor: 'pointer',
  font: 'inherit',
};
const input: React.CSSProperties = {
  padding: '5px 8px',
  borderRadius: 7,
  border: '1px solid rgba(120, 200, 255, 0.3)',
  background: 'rgba(0, 0, 0, 0.35)',
  color: 'inherit',
  font: 'inherit',
  minWidth: 90,
};
const line: React.CSSProperties = { margin: '6px 0 0', fontSize: 13, opacity: 0.9 };
const fine: React.CSSProperties = { margin: '4px 0 0', fontSize: 12, opacity: 0.65 };

async function call(api: string, path: string, body?: unknown): Promise<DeviceResult> {
  const response = await fetch(`${api}${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as DeviceResult & { detail?: unknown };
  if (!response.ok) {
    // FastAPI puts the sentence in "detail" for our routes and a validation object
    // for a bad request; either way the page shows words, never a raw transport error.
    const detail = (data as { detail?: unknown }).detail;
    const line = typeof detail === 'string'
      ? detail
      : detail
        ? 'الطلب مش مظبوط: ' + JSON.stringify(detail)
        : `الباك إند رد بكود ${response.status}`;
    return { status: 'failed', reason: String(response.status), reply: line };
  }
  return data;
}

export default function DevicesPanel({ apiBase }: { apiBase: string }) {
  const [tvState, setTvState] = useState<DeviceResult | null>(null);
  // The address he types: with it the pairing skips the network search entirely,
  // which is what a flaky SSDP answer must not be able to block.
  const [tvAddress, setTvAddress] = useState('');
  const [tvBusy, setTvBusy] = useState('');
  const [tvLine, setTvLine] = useState('');
  const [tvInvite, setTvInvite] = useState('');
  const [search, setSearch] = useState('');
  const [volume, setVolume] = useState('20');

  const [phoneState, setPhoneState] = useState<DeviceResult | null>(null);
  const [phoneBusy, setPhoneBusy] = useState('');
  const [phoneLine, setPhoneLine] = useState('');
  const [pairHost, setPairHost] = useState('');
  const [pairPort, setPairPort] = useState('');
  const [pairCode, setPairCode] = useState('');
  const [connectPort, setConnectPort] = useState('');

  const loadTv = useCallback(async () => {
    try {
      setTvState(await call(apiBase, '/api/tv/status'));
    } catch {
      setTvState({ status: 'failed', reply: 'JARVIS backend is not answering on 127.0.0.1:8765.' });
    }
  }, [apiBase]);

  const loadPhone = useCallback(async () => {
    try {
      setPhoneState(await call(apiBase, '/api/android/status'));
    } catch {
      setPhoneState({ status: 'failed', reply: 'JARVIS backend is not answering on 127.0.0.1:8765.' });
    }
  }, [apiBase]);

  useEffect(() => {
    void loadTv();
    void loadPhone();
  }, [loadTv, loadPhone]);

  const tvCommand = async (tool: string, argument = '', label = tool) => {
    setTvBusy(label);
    setTvLine('');
    try {
      const result = await call(apiBase, '/api/tv/command', { tool, argument });
      setTvLine(result.reply || result.status);
      await loadTv();
    } finally {
      setTvBusy('');
    }
  };

  const pairTv = async () => {
    setTvBusy('pair');
    setTvInvite('ببعت الطلب للتلفزيون دلوقتي…');
    setTvLine('');
    try {
      // The route answers at once and the wait happens on the server, so the page
      // never holds a request open for thirty seconds. The outcome is polled.
      const result = await call(apiBase, '/api/tv/pair', { host: tvAddress.trim() });
      setTvInvite(String(result.invite || ''));
      setTvLine(String(result.reply || ''));
      if (result.status !== 'ok') {
        setTvInvite('');
        return;
      }
      for (let attempt = 0; attempt < 14; attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 2500));
        const state = await call(apiBase, '/api/tv/pairing');
        const phase = String((state.pairing as { state?: string } | undefined)?.state || '');
        if (phase && phase !== 'waiting') {
          setTvInvite('');
          setTvLine(String(state.reply || ''));
          break;
        }
      }
      await loadTv();
    } catch (error) {
      setTvInvite('');
      setTvLine(error instanceof Error ? `مش عارف أكلم الباك إند: ${error.message}` : 'مش عارف أكلم الباك إند.');
    } finally {
      setTvBusy('');
    }
  };

  const phoneCommand = async (tool: string, argument = '', label = tool) => {
    setPhoneBusy(label);
    setPhoneLine('');
    try {
      const result = await call(apiBase, '/api/android/command', { tool, argument });
      setPhoneLine(result.reply || result.status);
      await loadPhone();
    } finally {
      setPhoneBusy('');
    }
  };

  const connectPhone = async () => {
    setPhoneBusy('connect');
    setPhoneLine('');
    try {
      const result = await call(apiBase, '/api/android/connect', { port: connectPort.trim() });
      setPhoneLine(result.reply || result.status);
      await loadPhone();
    } finally {
      setPhoneBusy('');
    }
  };

  const pairPhone = async () => {
    setPhoneBusy('pair');
    setPhoneLine('');
    try {
      const result = await call(apiBase, '/api/android/pair', {
        host: pairHost.trim(),
        port: pairPort.trim(),
        code: pairCode.trim(),
        connect_port: connectPort.trim(),
      });
      setPhoneLine(result.reply || result.status);
      if (result.status === 'ok') {
        setPairCode('');
        setPairHost('');
        setPairPort('');
      }
      await loadPhone();
    } finally {
      setPhoneBusy('');
    }
  };

  const tvDetail = (tvState?.detail || {}) as Record<string, unknown>;
  const phoneDetail = (phoneState?.detail || {}) as Record<string, unknown>;
  const device = (phoneDetail.device || {}) as Record<string, unknown>;

  return (
    <div>
      <div style={card}>
        <strong>التلفزيون · LG webOS</strong>
        <p style={line}>
          {tvState?.reply || 'بسال التلفزيون…'}
        </p>
        {tvInvite && <p style={{ ...line, color: '#ffd479' }}>{tvInvite}</p>}
        <div style={row}>
          <input
            style={{ ...input, minWidth: 140 }}
            value={tvAddress}
            placeholder="عنوان التلفزيون (اختياري)"
            onChange={event => setTvAddress(event.target.value)}
          />
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void pairTv()}>
            {tvBusy === 'pair' ? 'مستني موافقتك على الشاشة…' : 'اربط التلفزيون'}
          </button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_power', 'on')}>شغّل</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_power', 'off')}>اقفل</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_volume', 'up')}>صوت +</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_volume', 'down')}>صوت −</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_volume', 'mute')}>كتم</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_channel', 'up')}>قناة +</button>
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_channel', 'down')}>قناة −</button>
        </div>
        <div style={row}>
          <input style={input} value={volume} onChange={event => setVolume(event.target.value)} placeholder="الصوت" />
          <button type="button" style={button} disabled={!!tvBusy} onClick={() => void tvCommand('tv_volume', volume)}>حدد الصوت</button>
          <input style={input} value={search} onChange={event => setSearch(event.target.value)} placeholder="ابحث على التلفزيون" />
          <button type="button" style={button} disabled={!!tvBusy || !search.trim()} onClick={() => void tvCommand('tv_browse', search, 'browse')}>بحث جوجل</button>
          <button type="button" style={button} disabled={!!tvBusy || !search.trim()} onClick={() => void tvCommand('tv_browse', `youtube: ${search}`, 'browse')}>بحث يوتيوب</button>
        </div>
        {tvLine && <p style={line}>{tvLine}</p>}
        <p style={fine}>
          {tvDetail.paired
            ? `مربوط على ${String(tvDetail.host || '')}`
            : 'لسه مش مربوط: دوس «اربط التلفزيون» ودوس Allow على الشاشة في أول 30 ثانية.'}
        </p>
      </div>

      <div style={card}>
        <strong>الموبايل · ADB</strong>
        <p style={line}>{phoneState?.reply || 'بسال الموبايل…'}</p>
        <div style={row}>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_screenshot', '', 'shot')}>سكرين شوت</button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_read', 'battery')}>البطارية</button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_read', 'notifications')}>الإشعارات</button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_input', 'key back')}>رجوع</button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_input', 'key home')}>الرئيسية</button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void phoneCommand('android_input', 'key lock')}>قفل</button>
        </div>
        <div style={row}>
          <input style={input} value={pairHost} onChange={event => setPairHost(event.target.value)} placeholder="IP من الموبايل" />
          <input style={input} value={pairPort} onChange={event => setPairPort(event.target.value)} placeholder="بورت الربط" />
          <input style={input} value={pairCode} onChange={event => setPairCode(event.target.value)} placeholder="الكود 6 أرقام" />
          <input style={input} value={connectPort} onChange={event => setConnectPort(event.target.value)} placeholder="بورت الاتصال" />
          <button
            type="button"
            style={button}
            disabled={!!phoneBusy || !pairHost.trim() || !pairCode.trim()}
            onClick={() => void pairPhone()}
          >
            {phoneBusy === 'pair' ? 'بيربط…' : 'اربط'}
          </button>
          <button type="button" style={button} disabled={!!phoneBusy} onClick={() => void connectPhone()}>
            {phoneBusy === 'connect' ? 'بيوصل…' : 'وصل'}
          </button>
        </div>
        {phoneLine && <p style={line}>{phoneLine}</p>}
        <p style={fine}>
          {String(phoneDetail.pair_help || 'الموبايل: خيارات المطورين ← Wireless debugging ← Pair device with pairing code. الكود بيخلص بسرعة.')}
        </p>
        {phoneDetail.state === 'connected' && (
          <p style={fine}>{String(device.model || '')} · {String(device.serial || '')}</p>
        )}
      </div>
    </div>
  );
}
