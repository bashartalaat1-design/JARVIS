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
type ApprovedRoot = { root_id: string; path: string; label: string; is_builtin: boolean };
type FileSearchResult = { root_id: string; root_label: string; relative_path: string; name: string; match: string; excerpt: string };
type FileReadResult = { root_id: string; root_label: string; relative_path: string; name: string; content: string; truncated: boolean; metadata: { format: string; size_bytes: number; page_count?: number } };
type FileAnalysis = { analysis: string; root_label: string; relative_path: string; metadata: { format: string; size_bytes: number } };
type FileBrowseItem = { name: string; relative_path: string; kind: 'folder' | 'file'; extension: string; size_bytes: number };
type FileBrowseResult = { root_id: string; root_label: string; relative_path: string; items: FileBrowseItem[] };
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
  const [fileRoots, setFileRoots] = useState<ApprovedRoot[]>([]);
  const [selectedFileRoot, setSelectedFileRoot] = useState('');
  const [newFileRootPath, setNewFileRootPath] = useState('');
  const [fileRootBusy, setFileRootBusy] = useState(false);
  const [fileQuery, setFileQuery] = useState('');
  const [fileBusy, setFileBusy] = useState(false);
  const [fileResults, setFileResults] = useState<FileSearchResult[]>([]);
  const [fileDocument, setFileDocument] = useState<FileReadResult | null>(null);
  const [fileAnalysis, setFileAnalysis] = useState<FileAnalysis | null>(null);
  const [fileBrowseRootId, setFileBrowseRootId] = useState('');
  const [fileBrowsePath, setFileBrowsePath] = useState('');
  const [fileBrowse, setFileBrowse] = useState<FileBrowseResult | null>(null);
  const [fileBrowseBusy, setFileBrowseBusy] = useState(false);
  const [fileError, setFileError] = useState('');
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

    fetch(`${API}/api/files/roots`)
      .then(response => response.ok ? response.json() : Promise.reject(new Error('File roots unavailable')))
      .then(data => {
        if (active && Array.isArray(data.roots)) {
          setFileRoots(data.roots);
          setFileBrowseRootId(data.roots[0]?.root_id ?? '');
        }
      })
      .catch(() => undefined);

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

  async function addFileRoot(event: React.FormEvent) {
    event.preventDefault();
    const path = newFileRootPath.trim();
    if (!path || fileRootBusy) return;
    setFileRootBusy(true);
    setFileError('');
    try {
      const response = await fetch(`${API}/api/files/roots`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر اعتماد المجلد.');
      setFileRoots(items => items.some(item => item.root_id === data.root_id) ? items : [...items, data]);
      setSelectedFileRoot(data.root_id);
      setFileBrowseRootId(data.root_id);
      setFileBrowse(null);
      setFileBrowsePath('');
      setNewFileRootPath('');
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'تعذر اعتماد المجلد.');
    } finally {
      setFileRootBusy(false);
    }
  }

  async function removeFileRoot(rootId: string) {
    setFileRootBusy(true);
    setFileError('');
    try {
      const response = await fetch(`${API}/api/files/roots/${encodeURIComponent(rootId)}`, { method: 'DELETE' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر إزالة المجلد.');
      setFileRoots(items => items.filter(item => item.root_id !== rootId));
      if (selectedFileRoot === rootId) setSelectedFileRoot('');
      if (fileBrowseRootId === rootId) {
        setFileBrowseRootId(fileRoots.find(item => item.root_id !== rootId)?.root_id ?? '');
        setFileBrowse(null);
        setFileBrowsePath('');
      }
      setFileResults([]);
      setFileDocument(null);
      setFileAnalysis(null);
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'تعذر إزالة المجلد.');
    } finally {
      setFileRootBusy(false);
    }
  }

  async function browseLocalFolder(rootId = fileBrowseRootId, relativePath = '') {
    if (!rootId || fileBrowseBusy) return;
    setFileBrowseBusy(true);
    setFileError('');
    try {
      const response = await fetch(`${API}/api/files/intelligence/browse`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root_id: rootId, relative_path: relativePath }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر استعراض هذا المجلد.');
      setFileBrowse(data as FileBrowseResult);
      setFileBrowsePath(data.relative_path ?? '');
    } catch (error) {
      setFileBrowse(null);
      setFileError(error instanceof Error ? error.message : 'تعذر استعراض هذا المجلد.');
    } finally {
      setFileBrowseBusy(false);
    }
  }

  async function searchFiles(event: React.FormEvent) {
    event.preventDefault();
    const query = fileQuery.trim();
    if (query.length < 2 || fileBusy) return;
    setFileBusy(true);
    setFileError('');
    setFileDocument(null);
    setFileAnalysis(null);
    try {
      const response = await fetch(`${API}/api/files/intelligence/search`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, root_id: selectedFileRoot || null, limit: 40 }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر البحث في الملفات.');
      setFileResults(Array.isArray(data.results) ? data.results : []);
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'تعذر البحث في الملفات.');
    } finally {
      setFileBusy(false);
    }
  }

  async function readLocalFile(item: FileSearchResult) {
    if (fileBusy) return;
    setFileBusy(true);
    setFileError('');
    setFileAnalysis(null);
    try {
      const response = await fetch(`${API}/api/files/intelligence/read`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root_id: item.root_id, relative_path: item.relative_path }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذرت قراءة الملف.');
      setFileDocument(data as FileReadResult);
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'تعذرت قراءة الملف.');
    } finally {
      setFileBusy(false);
    }
  }

  async function analyzeLocalFile(item: FileSearchResult) {
    if (fileBusy) return;
    setFileBusy(true);
    setFileError('');
    setFileAnalysis(null);
    try {
      const response = await fetch(`${API}/api/files/intelligence/analyze`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root_id: item.root_id, relative_path: item.relative_path }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر تحليل الملف.');
      setFileAnalysis(data as FileAnalysis);
    } catch (error) {
      setFileError(error instanceof Error ? error.message : 'تعذر تحليل الملف.');
    } finally {
      setFileBusy(false);
    }
  }

  const browseSegments = fileBrowsePath.split(/[\\/]+/).filter(Boolean);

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
          <div className="module-row"><span className="module-icon">▤</span><div><b>File Intelligence</b><small>Approved folders · PDF, Word, Excel and code</small></div><i className="ready">Ready</i></div>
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
          <section className="file-panel">
            <div className="web-panel-heading"><div><span className="eyebrow">FILE INTELLIGENCE</span><h3>Search and understand your files</h3></div><span className="read-only-tag">READ ONLY</span></div>
            <p className="file-safety">JARVIS can only read folders you approve here. It skips Windows and app-data folders, credentials, private keys, databases, symbolic links and files larger than 8 MB. It never edits or deletes files.</p>
            <div className="approved-roots">
              <b>Approved folders</b>
              {fileRoots.map(root => <div className="approved-root" key={root.root_id}>
                <span><strong>{root.label}</strong><small>{root.path}</small></span>
                {!root.is_builtin && <button type="button" className="root-remove" disabled={fileRootBusy} onClick={() => void removeFileRoot(root.root_id)}>Remove</button>}
              </div>)}
            </div>
            <form className="file-root-form" onSubmit={addFileRoot}>
              <label htmlFor="file-root-path">Add a folder you want JARVIS to read</label>
              <input id="file-root-path" value={newFileRootPath} onChange={event => setNewFileRootPath(event.target.value)} placeholder="D:\Programming\MyProject" maxLength={500}/>
              <button type="submit" disabled={fileRootBusy || !newFileRootPath.trim()}>{fileRootBusy ? 'Adding…' : 'Approve folder'}</button>
            </form>
            <section className="file-browser">
              <div className="file-browser-toolbar">
                <div>
                  <label htmlFor="file-browse-root">Browse approved folder</label>
                  <select id="file-browse-root" value={fileBrowseRootId} onChange={event => { setFileBrowseRootId(event.target.value); setFileBrowse(null); setFileBrowsePath(''); }}>
                    {fileRoots.map(root => <option key={root.root_id} value={root.root_id}>{root.label}</option>)}
                  </select>
                </div>
                <button type="button" disabled={fileBrowseBusy || !fileBrowseRootId} onClick={() => void browseLocalFolder(fileBrowseRootId, '')}>{fileBrowseBusy ? 'Loading…' : 'Open folder'}</button>
              </div>
              {fileBrowse && <div className="file-browser-content">
                <div className="file-breadcrumbs">
                  <button type="button" onClick={() => void browseLocalFolder(fileBrowseRootId, '')}>Root</button>
                  {browseSegments.map((segment, index) => <span key={index}><span className="path-separator">/</span><button type="button" onClick={() => void browseLocalFolder(fileBrowseRootId, browseSegments.slice(0, index + 1).join('\\'))}>{segment}</button></span>)}
                </div>
                <div className="file-browser-list">
                  {fileBrowse.items.length === 0 ? <p className="file-browser-empty">This folder is empty or contains no supported items.</p> : fileBrowse.items.map(item => <div className="file-browser-item" key={item.relative_path}>
                    <span className={item.kind === 'folder' ? 'browser-item-icon folder' : 'browser-item-icon'}>{item.kind === 'folder' ? '▸' : '▤'}</span>
                    <span className="file-browser-item-meta"><strong>{item.name}</strong><small>{item.kind === 'folder' ? 'Folder' : (item.extension || 'File') + ' · ' + (item.size_bytes / 1024).toFixed(1) + ' KB'}</small></span>
                    {item.kind === 'folder'
                      ? <button type="button" className="browser-open" disabled={fileBrowseBusy} onClick={() => void browseLocalFolder(fileBrowseRootId, item.relative_path)}>Open</button>
                      : <button type="button" className="browser-open" disabled={fileBusy} onClick={() => void readLocalFile({ root_id: fileBrowseRootId, root_label: fileBrowse.root_label, relative_path: item.relative_path, name: item.name, match: 'browse', excerpt: '' })}>Read</button>}
                  </div>)}
                </div>
              </div>}
            </section>
            <form className="file-search-form" onSubmit={searchFiles}>
              <label htmlFor="file-root-select">Search scope</label>
              <select id="file-root-select" value={selectedFileRoot} onChange={event => setSelectedFileRoot(event.target.value)}>
                <option value="">All approved folders</option>
                {fileRoots.map(root => <option key={root.root_id} value={root.root_id}>{root.label} — {root.path}</option>)}
              </select>
              <label htmlFor="file-query">Filename or text inside a document</label>
              <input id="file-query" value={fileQuery} onChange={event => setFileQuery(event.target.value)} placeholder="Search files and their contents…" maxLength={200}/>
              <button type="submit" disabled={fileBusy || fileQuery.trim().length < 2}>{fileBusy ? 'Searching…' : 'Search files'}</button>
            </form>
            {fileError && <div className="plan-error" role="alert">{fileError}</div>}
            {fileResults.length > 0 && <div className="file-results"><b>{fileResults.length} matching files</b>
              {fileResults.map((item, index) => <article className="file-result" key={item.root_id + item.relative_path + index}>
                <strong>{item.name}</strong><small>{item.root_label} · {item.relative_path}</small>
                {item.excerpt && <p>{item.excerpt}</p>}
                <div className="file-actions">
                  <button type="button" disabled={fileBusy} onClick={() => void readLocalFile(item)}>Read</button>
                  <button type="button" className="secondary" disabled={fileBusy} onClick={() => void analyzeLocalFile(item)}>Analyze with JARVIS</button>
                </div>
              </article>)}
            </div>}
            {fileDocument && <div className="file-document">
              <b>{fileDocument.name}</b><small>{fileDocument.root_label} · {fileDocument.metadata.format.toUpperCase()} · {(fileDocument.metadata.size_bytes / 1024).toFixed(1)} KB{fileDocument.truncated ? ' · preview shortened' : ''}</small>
              <pre>{fileDocument.content}</pre>
            </div>}
            {fileAnalysis && <div className="file-analysis">
              <b>JARVIS file analysis</b><small>{fileAnalysis.relative_path} · {fileAnalysis.metadata.format.toUpperCase()}</small>
              <p>{fileAnalysis.analysis}</p>
            </div>}
          </section>
          <div className="note"><b>Safety boundary</b><p>File Intelligence is read-only and limited to explicitly approved folders and safe document types. Credentials and system folders are excluded. Terminal actions remain limited to approved diagnostics.</p></div>
        </article>
      </section>
      <footer>JARVIS v0.4.0 · Cognitive planning, web research, file intelligence and voice · Windows 11</footer>
    </section>
  </main>;
}
