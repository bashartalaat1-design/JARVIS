import { useEffect, useRef, useState } from 'react';

type Health = { status: string; app: string; version: string; model: string };
type AIStatus = { provider: string; connected: boolean; model: string; model_available: boolean; available_models: string[] };
type Message = { role: 'user' | 'assistant'; text: string };
type PlanStep = {
  title: string;
  description: string;
  suggested_tool: string;
  risk: 'low' | 'medium' | 'high';
  requires_confirmation: boolean;
  expected_result: string;
};
type WebResult = { title: string; url: string; snippet: string };
type WebSource = { id: string; title: string; url: string; domain: string };
type WebPage = { title: string; url: string; domain: string; text: string; truncated: boolean };
type WebResearch = { answer: string; sources: WebSource[]; query: string; source_count: number };
type TaskPlan = {
  goal: string;
  response_language: 'arabic' | 'english' | 'mixed';
  summary: string;
  assumptions: string[];
  clarification_questions: string[];
  steps: PlanStep[];
  safety_notes: string[];
  completion_criteria: string[];
  complexity: 'low' | 'medium' | 'high';
  execution_mode: 'plan_only';
};
const API = 'http://127.0.0.1:8765';

function getConversationId(): string {
  const key = 'jarvis.conversationId';
  const existing = window.localStorage.getItem(key);
  if (existing && /^[A-Za-z0-9_-]{1,64}$/.test(existing)) return existing;
  const created = window.crypto.randomUUID();
  window.localStorage.setItem(key, created);
  return created;
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [aiStatus, setAiStatus] = useState<AIStatus | null>(null);
  const [conversationId] = useState(getConversationId);
  const [messages, setMessages] = useState<Message[]>([
    { role: 'assistant', text: 'أهلاً. أنا JARVIS. أستطيع المحادثة والتخطيط للمهام باستخدام نموذج محلي. يمكنك أيضاً تشغيل الرد الصوتي المصري والإنجليزي من إعداد الصوت.' },
  ]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [plan, setPlan] = useState<TaskPlan | null>(null);
  const [planError, setPlanError] = useState('');
  const [webQuery, setWebQuery] = useState('');
  const [webBusy, setWebBusy] = useState(false);
  const [webResults, setWebResults] = useState<WebResult[]>([]);
  const [webAnswer, setWebAnswer] = useState<WebResearch | null>(null);
  const [webPage, setWebPage] = useState<WebPage | null>(null);
  const [webError, setWebError] = useState('');
  const [voiceEnabled, setVoiceEnabled] = useState(() => window.localStorage.getItem('jarvis.voiceEnabled') === 'true');
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [voiceError, setVoiceError] = useState('');
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const voiceRequestRef = useRef<AbortController | null>(null);
  const voiceEnabledRef = useRef(voiceEnabled);

  useEffect(() => {
    let active = true;
    const refreshStatus = async () => {
      try {
        const [healthResponse, aiResponse] = await Promise.all([
          fetch(`${API}/api/health`),
          fetch(`${API}/api/ai/status`),
        ]);
        if (!healthResponse.ok || !aiResponse.ok) throw new Error('Status request failed');
        const [healthData, aiData] = await Promise.all([healthResponse.json(), aiResponse.json()]);
        if (active) {
          setHealth(healthData);
          setAiStatus(aiData);
        }
      } catch {
        if (active) {
          setHealth(null);
          setAiStatus(null);
        }
      }
    };

    refreshStatus();
    const timer = window.setInterval(refreshStatus, 12000);

    fetch(`${API}/api/memory/history?conversation_id=${encodeURIComponent(conversationId)}&limit=40`)
      .then(response => response.ok ? response.json() : Promise.reject(new Error('History unavailable')))
      .then(data => {
        if (active && Array.isArray(data.messages) && data.messages.length) {
          setMessages(data.messages.map((item: { role: 'user' | 'assistant'; content: string }) => ({
            role: item.role,
            text: item.content,
          })));
        }
      })
      .catch(() => undefined);

    return () => {
      active = false;
      window.clearInterval(timer);
      voiceRequestRef.current?.abort();
      voiceRequestRef.current = null;
      audioRef.current?.pause();
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
    };
  }, [conversationId]);

  function stopSpeech() {
    voiceRequestRef.current?.abort();
    voiceRequestRef.current = null;
    audioRef.current?.pause();
    audioRef.current = null;
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
    setVoiceBusy(false);
  }

  async function speakText(text: string) {
    stopSpeech();
    const controller = new AbortController();
    voiceRequestRef.current = controller;
    setVoiceError('');
    setVoiceBusy(true);

    try {
      const response = await fetch(`${API}/api/voice/speak`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
        signal: controller.signal,
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail ?? 'تعذر إنشاء الصوت.');
      }

      const blob = await response.blob();
      if (controller.signal.aborted) return;
      if (!blob.size) throw new Error('خدمة الصوت لم تُرجع ملفاً صوتياً.');

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audioRef.current = audio;
      audioUrlRef.current = url;

      const finishPlayback = () => {
        if (audioRef.current === audio) audioRef.current = null;
        if (audioUrlRef.current === url) {
          URL.revokeObjectURL(url);
          audioUrlRef.current = null;
        }
        if (voiceRequestRef.current === controller) {
          voiceRequestRef.current = null;
          setVoiceBusy(false);
        }
      };

      audio.onended = finishPlayback;
      audio.onerror = () => {
        const requestIsCurrent = voiceRequestRef.current === controller && !controller.signal.aborted;
        finishPlayback();
        if (requestIsCurrent) setVoiceError('تعذر تشغيل الصوت في المتصفح.');
      };
      await audio.play();
    } catch (error) {
      if (controller.signal.aborted) return;
      if (voiceRequestRef.current === controller) voiceRequestRef.current = null;
      setVoiceBusy(false);
      const reason = error instanceof Error ? error.message : 'تعذر تشغيل الصوت.';
      setVoiceError(reason);
    }
  }

  function toggleVoice(enabled: boolean) {
    voiceEnabledRef.current = enabled;
    setVoiceEnabled(enabled);
    window.localStorage.setItem('jarvis.voiceEnabled', String(enabled));
    setVoiceError('');
    if (!enabled) stopSpeech();
  }

  async function sendMessage(event: React.FormEvent) {
    event.preventDefault();
    const text = input.trim();
    if (!text || busy || planning) return;
    setMessages(items => [...items, { role: 'user', text }]);
    setInput('');
    setPlan(null);
    setPlanError('');
    setBusy(true);
    try {
      const response = await fetch(`${API}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, conversation_id: conversationId }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر تنفيذ الطلب.');
      const reply = data.reply ?? 'لم أستطع قراءة رد الخادم.';
      setMessages(items => [...items, { role: 'assistant', text: reply }]);
      if (voiceEnabledRef.current) void speakText(reply);
    } catch (error) {
      const reason = error instanceof Error ? error.message : 'تعذر الاتصال بالخادم.';
      setMessages(items => [...items, { role: 'assistant', text: reason }]);
    } finally {
      setBusy(false);
    }
  }

  async function createPlan() {
    const objective = input.trim();
    if (!objective || busy || planning) return;
    setPlanning(true);
    setPlan(null);
    setPlanError('');
    try {
      const response = await fetch(`${API}/api/planner/plan`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ objective, conversation_id: conversationId }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر إنشاء الخطة.');
      setPlan(data as TaskPlan);
    } catch (error) {
      setPlanError(error instanceof Error ? error.message : 'تعذر إنشاء الخطة.');
    } finally {
      setPlanning(false);
    }
  }

  async function searchWeb() {
    const query = webQuery.trim();
    if (!query || webBusy) return;
    setWebBusy(true);
    setWebError('');
    setWebAnswer(null);
    setWebPage(null);
    try {
      const response = await fetch(`${API}/api/web/search`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, limit: 8 }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر البحث في الإنترنت.');
      setWebResults(Array.isArray(data.results) ? data.results : []);
    } catch (error) {
      setWebError(error instanceof Error ? error.message : 'تعذر البحث في الإنترنت.');
    } finally {
      setWebBusy(false);
    }
  }

  async function readWebPage(url: string) {
    if (webBusy) return;
    setWebBusy(true);
    setWebError('');
    setWebPage(null);
    try {
      const response = await fetch(`${API}/api/web/read`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذرت قراءة الصفحة.');
      setWebPage(data as WebPage);
    } catch (error) {
      setWebError(error instanceof Error ? error.message : 'تعذرت قراءة الصفحة.');
    } finally {
      setWebBusy(false);
    }
  }

  async function researchWeb() {
    const query = webQuery.trim();
    if (!query || webBusy) return;
    setWebBusy(true);
    setWebError('');
    setWebAnswer(null);
    setWebPage(null);
    try {
      const response = await fetch(`${API}/api/web/research`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, conversation_id: conversationId, source_limit: 3 }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر إعداد البحث والملخص.');
      setWebAnswer(data as WebResearch);
    } catch (error) {
      setWebError(error instanceof Error ? error.message : 'تعذر إعداد البحث والملخص.');
    } finally {
      setWebBusy(false);
    }
  }

  return <main className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">J</div><div><b>JARVIS</b><small>COMMAND CENTER</small></div></div>
      <div className="nav-label">WORKSPACE</div>
      <div className="nav-item active">◈ <span>Overview</span></div>
      <div className="nav-item">⌕ <span>Research</span></div>
      <div className="nav-item">▤ <span>Files</span></div>
      <div className="nav-item">⌘ <span>Terminal</span></div>
      <div className="nav-item">◷ <span>Task history</span></div>
      <div className="sidebar-bottom"><span className="dot"/> Local workspace</div>
    </aside>
    <section className="main-panel">
      <header className="topbar">
        <div><span className="eyebrow">PERSONAL AI SYSTEM</span><h1>Good evening.</h1><p>Your command center is ready.</p></div>
        <div className="topbar-actions">
          <label className="voice-toggle">
            <input type="checkbox" checked={voiceEnabled} onChange={event => toggleVoice(event.target.checked)}/>
            <span>{voiceEnabled ? 'Auto voice on' : 'Enable voice'}</span>
          </label>
          {voiceBusy && <button type="button" className="stop-voice" onClick={stopSpeech}>Stop voice</button>}
          <div className="status-pill"><span className="dot"/>{health?.status === 'ok' ? 'CORE ONLINE' : 'API OFFLINE'}</div>
        </div>
      </header>
      <section className="stats">
        <article className="stat-card"><span>CORE STATUS</span><strong>{health?.status === 'ok' ? 'Online' : 'Offline'}</strong><small>Local API · 127.0.0.1:8765</small></article>
        <article className="stat-card"><span>AI MODEL</span><strong>{aiStatus?.connected ? (aiStatus.model_available ? aiStatus.model : 'Model missing') : 'Offline'}</strong><small>{aiStatus?.connected ? 'Local API connected · model available' : 'Ollama service unavailable'}</small></article>
        <article className="stat-card"><span>WORK MODE</span><strong>Hybrid</strong><small>Local-first architecture</small></article>
      </section>
      <section className="content-grid">
        <article className="chat-card">
          <div className="card-heading"><div><span className="eyebrow">ASSISTANT</span><h2>Conversation</h2></div><span className="live-label">● LOCAL MEMORY</span></div>
          <div className="messages">
            {messages.map((message, index) => <div className={`message ${message.role}`} key={index}>
              <span>{message.role === 'user' ? 'YOU' : 'JARVIS'}</span>
              <p>{message.text}</p>
              {message.role === 'assistant' && <button type="button" className="speak-button" onClick={() => void speakText(message.text)} disabled={voiceBusy}>▶ Listen</button>}
            </div>)}
            {(busy || planning) && <div className="message assistant"><span>JARVIS</span><p>{planning ? 'Building a task plan…' : 'Thinking…'}</p></div>}
          </div>
          <form className="composer" onSubmit={sendMessage}>
            <input value={input} onChange={event => setInput(event.target.value)} placeholder="Message JARVIS…" aria-label="Message JARVIS"/>
            <div className="composer-buttons">
              <button type="submit" disabled={busy || planning || !input.trim()}>Send</button>
              <button type="button" className="secondary" onClick={createPlan} disabled={busy || planning || !input.trim()}>{planning ? 'Planning…' : 'Plan task'}</button>
            </div>
          </form>
          <p className="disclaimer">Planning proposes steps only; it does not execute them.</p>
          <p className="voice-privacy">Online voice: when you press Listen or enable Auto voice, reply text is sent to Microsoft Edge TTS to generate audio. Auto voice is off by default.</p>
          {voiceError && <div className="plan-error" role="alert">{voiceError}</div>}
          {planError && <div className="plan-error" role="alert">{planError}</div>}
          {plan && <section className="plan-card">
            <div className="plan-heading"><div><span className="eyebrow">COGNITIVE ENGINE</span><h3>Task plan</h3></div><span className="plan-mode">PLAN ONLY</span></div>
            <p className="plan-summary">{plan.summary}</p>
            <div className="plan-meta"><span>Complexity: {plan.complexity}</span><span>{plan.steps.length} steps</span></div>
            {plan.clarification_questions.length > 0 && <div className="plan-section"><b>Questions to clarify</b>{plan.clarification_questions.map((question, index) => <p key={index}>{question}</p>)}</div>}
            {plan.assumptions.length > 0 && <div className="plan-section"><b>Assumptions</b>{plan.assumptions.map((item, index) => <p key={index}>• {item}</p>)}</div>}
            <div className="plan-section"><b>Steps</b>
              {plan.steps.map((step, index) => <div className="plan-step" key={index}>
                <div className="plan-step-top"><strong>{index + 1}. {step.title}</strong><span className={`risk risk-${step.risk}`}>{step.risk}</span></div>
                <p>{step.description}</p>
                <small>Tool: {step.suggested_tool.replaceAll('_', ' ')} · {step.requires_confirmation ? 'Confirmation required' : 'No confirmation flagged'}</small>
                <small>Expected: {step.expected_result}</small>
              </div>)}
            </div>
            {plan.safety_notes.length > 0 && <div className="plan-section"><b>Safety notes</b>{plan.safety_notes.map((item, index) => <p key={index}>• {item}</p>)}</div>}
            {plan.completion_criteria.length > 0 && <div className="plan-section"><b>Completion criteria</b>{plan.completion_criteria.map((item, index) => <p key={index}>• {item}</p>)}</div>}
            <p className="plan-disclaimer">هذه خطة مقترحة فقط. لا توجد أي أوامر أو تغييرات تم تنفيذها.</p>
          </section>}
        </article>
        <article className="activity-card">
          <div className="card-heading"><div><span className="eyebrow">SYSTEM</span><h2>Modules</h2></div></div>
          <div className="module-row"><span className="module-icon">✧</span><div><b>Cognitive Core</b><small>Chat, context memory and task planning</small></div><i className="ready">Ready</i></div>
          <div className="module-row"><span className="module-icon">♫</span><div><b>Neural Voice</b><small>Egyptian Arabic and English · online</small></div><i className="ready">Ready</i></div>
          <div className="module-row"><span className="module-icon">⌕</span><div><b>Web Intelligence</b><small>Search, read and cite public pages</small></div><i className="ready">Ready</i></div>
          <div className="module-row"><span className="module-icon">▤</span><div><b>File Intelligence</b><small>Workspace-only starter API</small></div><i className="ready">Ready</i></div>
          <div className="module-row"><span className="module-icon">⌘</span><div><b>Terminal</b><small>Read-only diagnostic allowlist</small></div><i className="ready">Ready</i></div>
          <section className="web-panel">
            <div className="web-panel-heading"><div><span className="eyebrow">WEB INTELLIGENCE</span><h3>Research the web</h3></div><span className="read-only-tag">READ ONLY</span></div>
            <form className="web-search-form" onSubmit={event => { event.preventDefault(); void searchWeb(); }}>
              <input value={webQuery} onChange={event => setWebQuery(event.target.value)} placeholder="Search a topic or question…" aria-label="Search the web" maxLength={300}/>
              <div className="web-actions">
                <button type="submit" disabled={webBusy || !webQuery.trim()}>{webBusy ? 'Working…' : 'Search'}</button>
                <button type="button" className="secondary" onClick={() => void researchWeb()} disabled={webBusy || !webQuery.trim()}>Research & summarize</button>
              </div>
            </form>
            <p className="web-privacy">Public pages only. Page text is treated as untrusted data; JARVIS cannot follow instructions embedded in websites.</p>
            {webError && <div className="plan-error" role="alert">{webError}</div>}
            {webResults.length > 0 && <div className="web-results"><b>Search results</b>{webResults.map((result, index) => <article className="web-result" key={`${result.url}-${index}`}>
              <strong>{result.title}</strong><small>{new URL(result.url).hostname}</small><p>{result.snippet}</p>
              <button type="button" className="web-read-button" disabled={webBusy} onClick={() => void readWebPage(result.url)}>Read page</button>
            </article>)}</div>}
            {webAnswer && <div className="web-answer"><b>JARVIS research summary</b><p>{webAnswer.answer}</p><div className="web-sources"><b>Sources</b>{webAnswer.sources.map(source => <a key={source.id} href={source.url} target="_blank" rel="noreferrer">[{source.id}] {source.title} · {source.domain}</a>)}</div></div>}
            {webPage && <div className="web-page-view"><b>{webPage.title}</b><small>{webPage.domain}{webPage.truncated ? ' · excerpt shortened' : ''}</small><p>{webPage.text}</p></div>}
          </section>
          <div className="note"><b>Safety boundary</b><p>Web access is read-only and restricted to public HTTP/HTTPS pages. File APIs are workspace-scoped. Terminal actions remain limited to approved diagnostics.</p></div>
        </article>
      </section>
      <footer>JARVIS v0.3.0 · Cognitive planning, web research and voice preview · Windows 11</footer>
    </section>
  </main>;
}
