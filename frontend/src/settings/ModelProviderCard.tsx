import { useCallback, useEffect, useState } from 'react';

/**
 * The second model backend, set from here instead of a file.
 *
 * He pastes the key once. The server keeps it in data/secrets.env (mode 0600) and
 * answers with a masked form only - four characters, bullets, four characters - so
 * this page can never show the key again, and neither can a screenshot of it.
 *
 * Self-contained like the devices panel: no stylesheet import, no shared component,
 * so it can be dropped anywhere without touching the layout.
 */

type ProviderState = {
  configured?: boolean;
  masked?: string;
  keys?: string[];
  count?: number;
  active_index?: number;
  keys_usable?: number;
  base_url?: string;
  probe?: { ok?: boolean; models?: string[]; count?: number; model_in_use?: string; reason?: string };
  line?: string;
  saved?: boolean;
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
  minWidth: 220,
};
const line: React.CSSProperties = { margin: '6px 0 0', fontSize: 13, opacity: 0.9 };
const fine: React.CSSProperties = { margin: '4px 0 0', fontSize: 12, opacity: 0.65 };

async function call(api: string, path: string, method = 'GET', body?: unknown): Promise<ProviderState> {
  const response = await fetch(`${api}${path}`, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (await response.json()) as ProviderState;
}

export default function ModelProviderCard({ apiBase }: { apiBase: string }) {
  const [state, setState] = useState<ProviderState>({});
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');

  const load = useCallback(async () => {
    try {
      setState(await call(apiBase, '/api/ai/provider'));
    } catch (error) {
      setMessage(error instanceof Error ? `مش عارف أكلم الباك إند: ${error.message}` : 'مش عارف أكلم الباك إند.');
    }
  }, [apiBase]);

  useEffect(() => {
    void load();
  }, [load]);

  const save = async () => {
    if (!key.trim()) return;
    setBusy('save');
    setMessage('');
    try {
      const answer = await call(apiBase, '/api/ai/provider', 'POST', { api_key: key.trim() });
      // The field is cleared the moment the key is stored: it is never shown again.
      setKey('');
      setState(answer);
      setMessage(String(answer.line || 'اتحفظ.'));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'مش عارف أحفظ المفتاح.');
    } finally {
      setBusy('');
    }
  };

  const clear = async () => {
    setBusy('clear');
    try {
      setState(await call(apiBase, '/api/ai/provider', 'DELETE'));
      setMessage('المفتاح اتشال. جروك هو اللي بيرد.');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'مش عارف أشيل المفتاح.');
    } finally {
      setBusy('');
    }
  };

  const probe = state.probe || {};
  const models = probe.models || [];

  return (
    <div style={card}>
      <strong style={{ fontSize: 14 }}>موديل تاني (OpenAI-compatible)</strong>
      <p style={fine}>
        {state.base_url || 'https://freemodel.in/v1'} — بيتجرّب بعد Groq، مش بداله.
        {state.configured
          ? ` محفوظ ${state.count || (state.keys || []).length} مفتاح، والشغال دلوقتي رقم ${(state.active_index || 0) + 1} (فاضل ${state.keys_usable ?? state.count ?? 0} النهاردة).`
          : ' مفيش مفتاح محفوظ.'}
      </p>
      {(state.keys || []).length > 0 && (
        <p style={fine}>
          {(state.keys || []).map((item, index) => (
            <span key={item} style={{ marginInlineEnd: 10, fontWeight: index === (state.active_index || 0) ? 700 : 400 }}>
              {index + 1}. {item}{index === (state.active_index || 0) ? ' ←' : ''}
            </span>
          ))}
        </p>
      )}
      <div style={row}>
        <input
          style={input}
          type="password"
          value={key}
          placeholder="الصق المفاتيح هنا (fm_... ، واحد في كل سطر)"
          onChange={event => setKey(event.target.value)}
        />
        <button type="button" style={button} disabled={!!busy || !key.trim()} onClick={() => void save()}>
          {busy === 'save' ? 'بحفظ…' : 'احفظ المفتاح'}
        </button>
        <button type="button" style={button} disabled={!!busy} onClick={() => void load()}>
          {busy === 'load' ? 'بيسأل…' : 'اختبر'}
        </button>
        {state.configured && (
          <button type="button" style={button} disabled={!!busy} onClick={() => void clear()}>
            امسح المفتاح
          </button>
        )}
      </div>
      <p style={fine}>مفاتيح كتير؟ افصل بينهم بفاصلة أو سطر جديد. اللي بيخلص رصيده بينتقل للي بعده لوحده، ويرجع تاني بكرة.</p>
      <p style={line}>
        {probe.ok
          ? `بيرد. الموديل اللي هيستخدمه: ${probe.model_in_use || (models[0] || '؟')} (${probe.count || models.length} موديل متاح).`
          : state.configured
            ? `مش بيرد: ${String(probe.reason || 'مفيش رد').slice(0, 120)}`
            : 'لسه محتاج المفتاح.'}
      </p>
      {message && <p style={line}>{message}</p>}
    </div>
  );
}
