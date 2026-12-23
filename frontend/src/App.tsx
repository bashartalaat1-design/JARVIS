import { useEffect, useRef, useState } from 'react';
import HudBackdrop from './hud/HudBackdrop';
import BrainView from './brain/BrainView';
import Panel from './hud/Panel';
import ResultDeck from './hud/ResultDeck';
import SignalCard from './hud/SignalCard';
import VoiceCore, { type CoreState } from './hud/VoiceCore';
import { useMicrophone } from './hud/useMicrophone';
import ModelStudio, { type StudioMode } from './models3d/ModelStudio';
import DevicesPanel from './devices/DevicesPanel';
import ModelProviderCard from './settings/ModelProviderCard';
import './models3d/models3d.css';

type Health = { status: string; app: string; version: string; model: string };
type AIStatus = { provider: string; connected: boolean; model: string; model_available: boolean; available_models: string[] };
type Message = { role: 'user' | 'assistant'; text: string };

/**
 * The screen as the backend holds it (jarvis/ui_state.py). A chat sentence sets a
 * view, this page applies it, and a click here posts the same view back, so there
 * is one truth rather than two.
 */
type UiScreen = {
  studio_open: boolean;
  studio_mode: string;
  hand_control: boolean;
  voice_on: boolean;
  theme: string;
  brain_open: boolean;
  show_cards: boolean;
  revision: number;
};

/** The backend names the workspaces; the panel names them its own way. */
const STUDIO_MODES: Record<string, StudioMode> = {
  chemistry: 'chem',
  physics: 'physics',
  geometry: 'geometry',
  build: 'build',
  scene: 'scene',
};

/** The view name to post when he clicks a workspace himself. */
const STUDIO_VIEWS: Record<StudioMode, string> = {
  scene: 'studio',
  chem: 'chemistry',
  physics: 'physics',
  geometry: 'geometry',
  build: 'build',
};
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
type TerminalActionDefinition = { action: string; title: string; description: string; category: 'diagnostic' | 'application'; command_preview: string; requires_approval: boolean };
// destructive/target are optional so a future backend can mark an action as
// irreversible and name the thing being changed; the UI already handles both.
type TerminalPreview = { preview_id: string; action: string; title: string; description: string; category: string; command_preview: string; requires_confirmation: boolean; expires_in_seconds: number; execution_mode: string; destructive?: boolean; target?: string };
type TerminalResult = { action: string; kind: string; exit_code: number; stdout: string; stderr: string; completed: boolean; launched?: boolean; process_id?: number };
type ScreenCapture = { url: string; width: number; height: number; capturedAt: string };
type VisionStatus = { provider: string; connected: boolean; model: string; model_available: boolean; supports_images: boolean };
type VisionAnalysis = { analysis: string; model: string; dimensions: { width: number; height: number; processed_width: number; processed_height: number }; local_only: boolean; read_only: boolean };
type ScreenControl = { control_type: string; name: string; automation_id: string; enabled: boolean; visible: boolean; bounds: { left: number; top: number; right: number; bottom: number } };
type ScreenElements = { window: { title: string; process_id: number; window_handle: number }; controls: ScreenControl[]; count: number; read_only: boolean; values_excluded: boolean; on_demand: boolean };
type ScreenClickPreview = { preview_id: string; window_title: string; process_id: number; control_type: string; name: string; automation_id: string; bounds: ScreenControl['bounds']; description: string; expires_in_seconds: number; requires_confirmation: boolean; destructive?: boolean; target?: string };
type ScreenClickResult = { status: string; window_title: string; process_id: number; name: string; automation_id: string; single_click: boolean; read_only_inspection_after_click_required: boolean };
const SAFE_UI_CLICK_NAMES = new Set(['back','forward','refresh','reload','previous','home','view','expand','collapse','help','details']);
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
type Confirmation = {
  id: string;
  question: string;
  detail: string;
  destructive: boolean;
  target: string;
  /** The exact sentence to say when the action is irreversible. */
  phrase: string;
  status: 'asking' | 'listening' | 'needs-name' | 'answered';
  heard: string;
  accepted: boolean | null;
  accept: () => void;
  reject: () => void;
};

const YES_WORDS = new Set(['ايوه', 'ايوة', 'ايوا', 'نعم', 'تمام', 'موافق', 'اكد', 'ماشي', 'yes', 'yeah', 'yep', 'ok', 'okay', 'confirm', 'sure']);
const NO_WORDS = new Set(['لا', 'مش', 'الغاء', 'بلاش', 'خلاص', 'no', 'nope', 'cancel', 'stop', 'abort']);

/** Lowercase, strip Arabic diacritics and unify alef/ya/ta-marbuta so spoken answers match reliably. */
function normalizeSpeech(text: string) {
  return text
    .toLowerCase()
    .replace(/[\u064B-\u0652\u0670\u0640]/g, '')
    .replace(/[أإآٱ]/g, 'ا')
    .replace(/ى/g, 'ي')
    .replace(/ة/g, 'ه')
    .replace(/[^\p{L}\p{N}\s.]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

const saysYes = (normalized: string) => normalized.split(' ').some(word => YES_WORDS.has(word)) || normalized.includes('do it') || normalized.includes('go ahead');
const saysNo = (normalized: string) => normalized.split(' ').some(word => NO_WORDS.has(word));

const API = 'http://127.0.0.1:8765';

const NAV_ITEMS = [
  { glyph: '◈', label: 'Overview', drawer: 'conversation' },
  { glyph: '⌕', label: 'Research', drawer: 'web' },
  { glyph: '▤', label: 'Files', drawer: 'files' },
  { glyph: '⌘', label: 'Terminal', drawer: 'terminal' },
  { glyph: '⬢', label: '3D / كيمياء / فيزياء', drawer: 'studio' },
  { glyph: '◷', label: 'Task history', drawer: 'conversation' },
];

const MODULES = [
  { glyph: '✧', title: 'Cognitive Core', detail: 'Chat, context memory and task planning' },
  { glyph: '♫', title: 'Neural Voice', detail: 'Egyptian Arabic and English · online' },
  { glyph: '⌕', title: 'Web Intelligence', detail: 'Search, read and cite public pages' },
  { glyph: '▤', title: 'File Intelligence', detail: 'Approved folders · PDF, Word, Excel and code' },
  { glyph: '⌘', title: 'Terminal & App Control', detail: 'Preview-first · fixed allowlist · no shell' },
];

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
  const [terminalActions, setTerminalActions] = useState<TerminalActionDefinition[]>([]);
  const [terminalSelectedAction, setTerminalSelectedAction] = useState('python_version');
  const [terminalPreview, setTerminalPreview] = useState<TerminalPreview | null>(null);
  const [terminalApproved, setTerminalApproved] = useState(false);
  const [terminalBusy, setTerminalBusy] = useState(false);
  const [terminalResult, setTerminalResult] = useState<TerminalResult | null>(null);
  const [terminalError, setTerminalError] = useState('');
  const [screenCapture, setScreenCapture] = useState<ScreenCapture | null>(null);
  const [screenBusy, setScreenBusy] = useState(false);
  const [screenError, setScreenError] = useState('');
  const [screenElements, setScreenElements] = useState<ScreenElements | null>(null);
  const [elementsBusy, setElementsBusy] = useState(false);
  const [uiClickPreview, setUiClickPreview] = useState<ScreenClickPreview | null>(null);
  const [uiClickApproved, setUiClickApproved] = useState(false);
  const [uiClickBusy, setUiClickBusy] = useState(false);
  const [uiClickError, setUiClickError] = useState('');
  const [uiClickResult, setUiClickResult] = useState<ScreenClickResult | null>(null);
  const [visionStatus, setVisionStatus] = useState<VisionStatus | null>(null);
  const [visionQuestion, setVisionQuestion] = useState('Describe the visible desktop. Identify the main application and important interface elements.');
  const [visionBusy, setVisionBusy] = useState(false);
  const [visionAnalysis, setVisionAnalysis] = useState<VisionAnalysis | null>(null);
  const [visionError, setVisionError] = useState('');
  const [voiceEnabled, setVoiceEnabled] = useState(() => window.localStorage.getItem('jarvis.voiceEnabled') === 'true');
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [voiceError, setVoiceError] = useState('');
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const voiceRequestRef = useRef<AbortController | null>(null);
  const voiceEnabledRef = useRef(voiceEnabled);
  const [studioMode, setStudioMode] = useState<StudioMode>('scene');
  /** The revision last applied or written, so a poll never undoes a click. */
  const uiRevisionRef = useRef(-1);


  useEffect(() => {
    let active = true;
    const refreshStatus = async () => {
      try {
        const [healthResponse, aiResponse, visionResponse] = await Promise.all([
          fetch(`${API}/api/health`),
          fetch(`${API}/api/ai/status`),
          fetch(`${API}/api/vision/status`),
        ]);
        if (!healthResponse.ok || !aiResponse.ok) throw new Error('Status request failed');
        const [healthData, aiData, visionData] = await Promise.all([
          healthResponse.json(), aiResponse.json(),
          visionResponse.ok ? visionResponse.json() : Promise.resolve(null),
        ]);
        if (active) {
          setHealth(healthData);
          setAiStatus(aiData);
          setVisionStatus(visionData as VisionStatus | null);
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

    fetch(`${API}/api/terminal/actions`)
      .then(response => response.ok ? response.json() : Promise.reject(new Error('Terminal actions unavailable')))
      .then(data => {
        if (active && Array.isArray(data.actions)) setTerminalActions(data.actions);
      })
      .catch(() => undefined);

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

  useEffect(() => {
    const url = screenCapture?.url;
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [screenCapture?.url]);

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

  async function speakText(text: string, onDone?: () => void) {
    stopSpeech();
    speechDoneRef.current = onDone ?? null;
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
        fireSpeechDone();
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
      fireSpeechDone();
    }
  }

  function toggleVoice(enabled: boolean) {
    voiceEnabledRef.current = enabled;
    setVoiceEnabled(enabled);
    window.localStorage.setItem('jarvis.voiceEnabled', String(enabled));
    setVoiceError('');
    if (!enabled) stopSpeech();
  }

  /** Apply one screen state that came from the chat, without posting it back. */
  function applyScreen(data: UiScreen) {
    const wanted = STUDIO_MODES[data.studio_mode];
    if (wanted) setStudioMode(wanted);
    setOpenDrawers(drawers => {
      const next = { ...drawers };
      next.studio = data.studio_open || Boolean(wanted);
      next.brain = data.brain_open;
      if (data.show_cards) next.web = true;
      return next;
    });
    if (data.voice_on !== voiceEnabledRef.current) toggleVoice(data.voice_on);
    // hand_control and theme are the studio's own switches; the studio reads them
    // from this same state, so the page does not apply them a second time here.
  }

  /** Tell the backend what the page just did, so the next poll agrees with it. */
  async function postUiView(view: string) {
    try {
      const response = await fetch(`${API}/api/ui/state`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ view }),
      });
      if (!response.ok) return;
      const body = await response.json();
      // This endpoint answers with the whole state, or with {ok, view, state}:
      // both shapes carry the revision the next poll has to skip.
      const next = (body?.state ?? body) as UiScreen;
      if (typeof next?.revision === 'number') uiRevisionRef.current = next.revision;
    } catch {
      // The page works without it; clicking still does everything.
    }
  }

  useEffect(() => {
    let alive = true;
    async function pull() {
      try {
        const response = await fetch(`${API}/api/ui/state`);
        if (!response.ok) return;
        const data = await response.json() as UiScreen;
        if (!alive || typeof data?.revision !== 'number') return;
        // Older or equal: a poll that left before his click must not undo it.
        if (data.revision <= uiRevisionRef.current) return;
        uiRevisionRef.current = data.revision;
        applyScreen(data);
      } catch {
        // No state endpoint: the page keeps its own state.
      }
    }
    void pull();
    const timer = window.setInterval(() => void pull(), 1000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  async function sendMessage(event: React.FormEvent) {
    event.preventDefault();
    await submitMessage(input);
  }

  /** Shared send path for the text box and for a recognised spoken sentence. */
  async function submitMessage(raw: string) {
    const text = raw.trim();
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
      // A search asked for here lands in the same deck the panel fills: the reply
      // is the summary, the cards are the results. The backend sends them at the
      // top of the answer, and inside the tool detail as well.
      const detail = data.action?.detail;
      const chatResults = Array.isArray(data.results)
        ? data.results
        : Array.isArray(detail?.results) ? detail.results : [];
      if (chatResults.length > 0) {
        setWebResults(chatResults);
        setWebAnswer(null);
        setWebPage(null);
        const query = data.web?.query ?? detail?.query;
        if (typeof query === 'string' && query) setWebQuery(query);
        setOpenDrawers(drawers => (drawers.web ? drawers : { ...drawers, web: true }));
      }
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

  async function captureDesktopScreen() {
    if (screenBusy) return;
    setScreenBusy(true);
    setScreenError('');
    try {
      const response = await fetch(`${API}/api/screen/capture`, { method: 'POST', cache: 'no-store' });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail ?? 'تعذر التقاط الشاشة.');
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      setScreenCapture({ url, width: Number(response.headers.get('X-JARVIS-Screen-Width') || 0), height: Number(response.headers.get('X-JARVIS-Screen-Height') || 0), capturedAt: new Date().toLocaleTimeString() });
      setVisionAnalysis(null);
      setVisionError('');
    } catch (error) {
      setScreenError(error instanceof Error ? error.message : 'تعذر التقاط الشاشة.');
    } finally {
      setScreenBusy(false);
    }
  }

  async function inspectScreenElements() {
    if (elementsBusy) return;
    setElementsBusy(true);
    setScreenError('');
    setScreenElements(null);
    try {
      const response = await fetch(`${API}/api/screen/elements`, { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Could not inspect the active window.');
      setScreenElements(data as ScreenElements);
      setUiClickPreview(null);
      setUiClickApproved(false);
      setUiClickResult(null);
      setUiClickError('');
    } catch (error) {
      setScreenError(error instanceof Error ? error.message : 'Could not inspect the active window.');
    } finally {
      setElementsBusy(false);
    }
  }

  async function previewScreenClick(control: ScreenControl) {
    if (!screenElements || uiClickBusy) return;
    setUiClickBusy(true);
    setUiClickError('');
    setUiClickPreview(null);
    setUiClickApproved(false);
    setUiClickResult(null);
    try {
      const response = await fetch(`${API}/api/screen/click/preview`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          window_handle: screenElements.window.window_handle,
          process_id: screenElements.window.process_id,
          control_type: control.control_type,
          name: control.name,
          automation_id: control.automation_id,
          bounds: control.bounds,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'This control cannot be clicked safely.');
      const preview = data as ScreenClickPreview;
      setUiClickPreview(preview);
      // Ask out loud before a single click lands on the real desktop.
      askConfirmation({
        question: `Click ${preview.name} in ${preview.window_title}?`,
        detail: preview.description,
        destructive: preview.destructive === true,
        target: preview.target ?? preview.name,
        phrase: preview.destructive ? `أيوه، ${preview.target ?? preview.name}` : 'أيوه',
        accept: () => void runScreenClick(preview),
        reject: () => void cancelScreenClick(preview),
      });
    } catch (error) {
      setUiClickError(error instanceof Error ? error.message : 'Could not prepare the click preview.');
    } finally {
      setUiClickBusy(false);
    }
  }

  async function executeScreenClick() {
    if (!uiClickPreview || !uiClickApproved || uiClickBusy) return;
    await runScreenClick(uiClickPreview);
  }

  async function runScreenClick(preview: ScreenClickPreview) {
    if (uiClickBusy) return;
    setUiClickBusy(true);
    setUiClickError('');
    try {
      const response = await fetch(`${API}/api/screen/click/execute`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ preview_id: preview.preview_id, confirmed: true }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'The approved click was blocked.');
      setUiClickPreview(null);
      setUiClickApproved(false);
      await inspectScreenElements();
      setUiClickResult(data as ScreenClickResult);
    } catch (error) {
      setUiClickError(error instanceof Error ? error.message : 'The click could not be completed.');
    } finally {
      setUiClickBusy(false);
    }
  }

  async function cancelScreenClick(target?: ScreenClickPreview | null) {
    const previewId = (target ?? uiClickPreview)?.preview_id;
    setUiClickPreview(null);
    setUiClickApproved(false);
    setUiClickError('');
    if (previewId) {
      try {
        await fetch(`${API}/api/screen/click/cancel`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ preview_id: previewId }),
        });
      } catch { /* The token expires automatically if cancellation cannot reach the backend. */ }
    }
  }

  function clearDesktopScreen() {
    void cancelScreenClick();
    setScreenElements(null);
    setScreenCapture(null);
    setVisionAnalysis(null);
    setVisionError('');
    setScreenError('');
  }

  async function analyzeDesktopScreen() {
    if (!screenCapture || visionBusy || !visionStatus?.model_available) return;
    setVisionBusy(true);
    setVisionError('');
    setVisionAnalysis(null);
    try {
      const imageResponse = await fetch(screenCapture.url, { cache: 'no-store' });
      if (!imageResponse.ok) throw new Error('The screenshot preview is no longer available. Capture the screen again.');
      const blob = await imageResponse.blob();
      if (blob.size > 5_000_000) throw new Error('The screenshot is larger than the 5 MB analysis limit.');
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => typeof reader.result === 'string' ? resolve(reader.result) : reject(new Error('Could not read screenshot data.'));
        reader.onerror = () => reject(new Error('Could not read screenshot data.'));
        reader.readAsDataURL(blob);
      });
      const imageBase64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
      const response = await fetch(`${API}/api/screen/analyze`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ image_base64: imageBase64, question: visionQuestion.trim() }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'Local vision analysis failed.');
      setVisionAnalysis(data as VisionAnalysis);
    } catch (error) {
      setVisionError(error instanceof Error ? error.message : 'Local vision analysis failed.');
    } finally {
      setVisionBusy(false);
    }
  }

  async function previewTerminalAction() {
    if (!terminalSelectedAction || terminalBusy) return;
    setTerminalBusy(true);
    setTerminalError('');
    setTerminalPreview(null);
    setTerminalApproved(false);
    setTerminalResult(null);
    try {
      const response = await fetch(`${API}/api/terminal/preview`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: terminalSelectedAction }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر تجهيز معاينة الأمر.');
      const preview = data as TerminalPreview;
      setTerminalPreview(preview);
      // The spoken loop: JARVIS asks, he answers, and only then does it run.
      askConfirmation({
        question: preview.destructive
          ? `${preview.title}. This one cannot be undone.`
          : `${preview.title} — shall I run it?`,
        detail: preview.command_preview,
        destructive: preview.destructive === true,
        target: preview.target ?? preview.title,
        phrase: preview.destructive ? `أيوه، ${preview.target ?? preview.title}` : 'أيوه',
        accept: () => { setTerminalApproved(true); void runTerminalPreview(preview); },
        reject: () => cancelTerminalPreview(preview),
      });
    } catch (error) {
      setTerminalError(error instanceof Error ? error.message : 'تعذر تجهيز معاينة الأمر.');
    } finally {
      setTerminalBusy(false);
    }
  }

  async function executeTerminalPreview() {
    if (!terminalPreview || !terminalApproved || terminalBusy) return;
    await runTerminalPreview(terminalPreview);
  }

  async function runTerminalPreview(preview: TerminalPreview) {
    if (terminalBusy) return;
    setTerminalBusy(true);
    setTerminalError('');
    try {
      const response = await fetch(`${API}/api/terminal/execute`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ preview_id: preview.preview_id, confirmed: true }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? 'تعذر تنفيذ الإجراء الموافق عليه.');
      setTerminalResult(data as TerminalResult);
      setTerminalPreview(null);
      setTerminalApproved(false);
    } catch (error) {
      setTerminalError(error instanceof Error ? error.message : 'تعذر تنفيذ الإجراء.');
    } finally {
      setTerminalBusy(false);
    }
  }

  function cancelTerminalPreview(target?: TerminalPreview | null) {
    const previewId = (target ?? terminalPreview)?.preview_id;
    setTerminalPreview(null);
    setTerminalApproved(false);
    setTerminalError('');
    if (previewId) {
      void fetch(`${API}/api/terminal/cancel`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ preview_id: previewId }),
      }).catch(() => undefined);
    }
  }

  /* ---------------------------------------------------------------- voice ---
     Voice-first layer: the microphone, the spoken confirmation loop, and the
     drawer state for the panels that are now secondary. */

  const [openDrawers, setOpenDrawers] = useState<Record<string, boolean>>({});
  const [speechLang, setSpeechLang] = useState('ar-EG');
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const confirmRef = useRef<Confirmation | null>(null);
  const speechDoneRef = useRef<(() => void) | null>(null);
  const microphone = useMicrophone(handleVoiceInput);

  function fireSpeechDone() {
    const done = speechDoneRef.current;
    speechDoneRef.current = null;
    done?.();
  }

  /** Every recognised sentence lands here: answer a pending question, or send it as a message. */
  function handleVoiceInput(text: string) {
    const pending = confirmRef.current;
    if (pending) {
      resolveConfirmation(pending, text);
      return;
    }
    void submitMessage(text);
  }

  function resolveConfirmation(pending: Confirmation, text: string) {
    const normalized = normalizeSpeech(text);
    const yes = saysYes(normalized);
    const no = saysNo(normalized);
    const namesTarget = !pending.destructive || normalized.includes(normalizeSpeech(pending.target));

    if (yes && !no && !namesTarget) {
      // Destructive actions need the object named, not just "yes".
      setConfirmation(current => current && current.id === pending.id ? { ...current, status: 'needs-name', heard: text } : current);
      window.setTimeout(() => {
        if (confirmRef.current?.id === pending.id) void microphone.start();
      }, 700);
      return;
    }

    const accepted = yes && !no && namesTarget;
    confirmRef.current = null;
    setConfirmation(current => current && current.id === pending.id ? { ...current, status: 'answered', heard: text, accepted } : current);
    microphone.stop();
    if (accepted) pending.accept();
    else pending.reject();
    window.setTimeout(() => setConfirmation(current => current?.id === pending.id ? null : current), 2800);
  }

  function askConfirmation(init: Omit<Confirmation, 'id' | 'status' | 'heard' | 'accepted'>) {
    const pending: Confirmation = { ...init, id: `cfm-${Date.now()}`, status: 'asking', heard: '', accepted: null };
    confirmRef.current = pending;
    setConfirmation(pending);
    // Ask out loud, then open the microphone once the question has finished.
    speakText(init.question, () => {
      setConfirmation(current => current && current.id === pending.id ? { ...current, status: 'listening' } : current);
      void microphone.start();
    });
  }

  function dismissConfirmation() {
    confirmRef.current = null;
    setConfirmation(null);
    microphone.stop();
  }

  function toggleMicrophone() {
    if (microphone.listening) microphone.stop();
    else void microphone.start();
  }

  function toggleDrawer(id: string) {
    setOpenDrawers(current => ({ ...current, [id]: !current[id] }));
  }

  const browseSegments = fileBrowsePath.split(/[\\/]+/).filter(Boolean);
  const coreOnline = health?.status === 'ok';
  const selectedTerminalAction = terminalActions.find(action => action.action === terminalSelectedAction);
  const lastUser = [...messages].reverse().find(item => item.role === 'user');
  const lastAssistant = [...messages].reverse().find(item => item.role === 'assistant');
  const confirming = confirmation !== null && confirmation.status !== 'answered';
  const coreState: CoreState = confirming
    ? (microphone.listening ? 'confirming' : 'speaking')
    : microphone.listening ? 'listening'
      : (busy || planning) ? 'thinking'
        : voiceBusy ? 'speaking'
          : coreOnline ? 'idle' : 'offline';

  return <div className="hud">
    <HudBackdrop />


    <main className="stage">
      <div className="stage-head">
        <span className="eyebrow">PERSONAL AI SYSTEM</span>
        <h1>Good evening.</h1>
        <p>Your command center is ready.</p>
      </div>

      <div className="transcript" aria-live="polite">
        {confirmation && confirmation.status !== 'answered' && <p className="utterance question" dir="auto">{confirmation.question}</p>}
        {!confirmation && microphone.listening && <p className="utterance live" dir="auto">{microphone.interim || 'Listening…'}</p>}
        {!confirmation && !microphone.listening && <p className="utterance" dir="auto">{lastUser?.text ?? 'Press Talk and speak. What you say appears here.'}</p>}
        {!confirmation && lastAssistant && !microphone.listening && !busy && !planning && <p className="reply" dir="auto">{lastAssistant.text}</p>}
        {!confirmation && (busy || planning) && <p className="reply pending">{planning ? 'Building a task plan…' : 'Thinking…'}</p>}
      </div>

      <VoiceCore state={coreState} levelRef={microphone.levelRef} />

      <div className="stage-controls">
        <button
          type="button"
          className={`mic${microphone.listening ? ' live' : ''}`}
          onClick={toggleMicrophone}
          disabled={busy || planning}
          aria-pressed={microphone.listening}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M12 4a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3Z" fill="none" stroke="currentColor" strokeWidth="1.6" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
          <span>{microphone.listening ? 'Stop' : 'Talk'}</span>
        </button>
        <select
          className="lang-select"
          value={speechLang}
          onChange={event => { setSpeechLang(event.target.value); microphone.setLanguage(event.target.value); }}
          aria-label="Speech language"
        >
          <option value="ar-EG">العربية</option>
          <option value="en-US">English</option>
        </select>
        <span className={`mic-hint${microphone.listening ? ' live' : ''}`}>
          {microphone.listening ? 'Listening — speak now' : 'Press Talk, or type below'}
        </span>
      </div>

      {microphone.error && <div className="alert" role="alert">{microphone.error}</div>}
      {voiceError && <div className="alert" role="alert">{voiceError}</div>}

      <form className="composer fallback" onSubmit={sendMessage}>
        <input value={input} dir="auto" onChange={event => setInput(event.target.value)} placeholder="Type instead…" aria-label="Message JARVIS"/>
        <div className="composer-buttons">
          <button type="submit" className="btn" disabled={busy || planning || !input.trim()}>Send</button>
          <button type="button" className="btn secondary" onClick={createPlan} disabled={busy || planning || !input.trim()}>{planning ? 'Planning…' : 'Plan task'}</button>
          <label className="voice-toggle">
            <input type="checkbox" checked={voiceEnabled} onChange={event => {
              const on = event.target.checked;
              toggleVoice(on);
              void postUiView(on ? 'voice_on' : 'voice_off');
            }}/>
            <span>{voiceEnabled ? 'Auto voice on' : 'Enable voice'}</span>
          </label>
          {voiceBusy && <button type="button" className="btn ghost small" onClick={stopSpeech}>Stop voice</button>}
        </div>
      </form>
      <p className="fine">Spoken replies use Microsoft Edge TTS when Auto voice is on. Planning proposes steps only; it does not execute them.</p>
    </main>

    <section className="signals" aria-label="What JARVIS is doing">
      {confirmation && <SignalCard kind={confirmation.destructive ? 'danger' : 'confirm'} title={confirmation.status === 'answered' ? (confirmation.accepted ? 'Approved by voice' : 'Cancelled by voice') : confirmation.question} index={0}>
        <p className="signal-line" dir="auto">{confirmation.detail}</p>
        {confirmation.destructive && confirmation.status !== 'answered' && <p className="signal-warning" dir="auto">
          Irreversible. Say the name of the thing, not just yes: «{confirmation.phrase}»
        </p>}
        {confirmation.status === 'needs-name' && <p className="signal-warning" dir="auto">
          I heard «{confirmation.heard}» — that is not enough for this one. Say «{confirmation.phrase}».
        </p>}
        {confirmation.status === 'listening' && <p className="signal-listen"><span className="pulse-dot" aria-hidden="true" /> Listening for your answer…</p>}
        {confirmation.status === 'asking' && <p className="signal-listen"><span className="pulse-dot" aria-hidden="true" /> Asking out loud…</p>}
        {confirmation.heard && confirmation.status === 'answered' && <p className="signal-heard" dir="auto">Heard: «{confirmation.heard}»</p>}
        {confirmation.status !== 'answered' && <div className="row-actions">
          <button type="button" className="btn" onClick={() => { const pending = confirmation; dismissConfirmation(); pending.accept(); }}>Approve</button>
          <button type="button" className="btn secondary" onClick={() => { dismissConfirmation(); confirmation.reject(); }}>Cancel</button>
        </div>}
      </SignalCard>}

      {!confirmation && plan && <SignalCard kind="plan" title="Task plan ready" index={0}>
        <p className="signal-line">{plan.summary}</p>
        <p className="signal-meta">Complexity: {plan.complexity} · {plan.steps.length} steps · plan only</p>
        <div className="row-actions">
          <button type="button" className="btn ghost tiny" onClick={() => setOpenDrawers(current => ({ ...current, conversation: true }))}>Open the plan</button>
        </div>
      </SignalCard>}

      {!confirmation && terminalResult && <SignalCard kind="result" title={terminalResult.kind === 'application' ? 'Application launched' : 'Diagnostic finished'} index={1}>
        <p className="signal-meta">{terminalResult.exit_code === 0 ? 'Exit 0 · completed' : `Exit ${terminalResult.exit_code}`}</p>
        {terminalResult.stdout && <pre className="signal-pre">{terminalResult.stdout}</pre>}
        {terminalResult.stderr && <pre className="signal-pre stderr">{terminalResult.stderr}</pre>}
      </SignalCard>}

      {visionAnalysis && <SignalCard kind="result" title={`Screen read by ${visionAnalysis.model}`} index={2}>
        <p className="signal-line" dir="auto">{visionAnalysis.analysis}</p>
        <p className="signal-meta">{visionAnalysis.dimensions.width} × {visionAnalysis.dimensions.height} · local only</p>
      </SignalCard>}

      {webAnswer && <SignalCard kind="result" title="Research summary" index={3}>
        <p className="signal-line" dir="auto">{webAnswer.answer}</p>
        <p className="signal-meta">{webAnswer.sources.length} sources · {webAnswer.query}</p>
      </SignalCard>}

      {fileAnalysis && <SignalCard kind="result" title="File analysis" index={4}>
        <p className="signal-line" dir="auto">{fileAnalysis.analysis}</p>
        <p className="signal-meta">{fileAnalysis.relative_path}</p>
      </SignalCard>}

      {uiClickResult && !confirmation && <SignalCard kind="result" title="Click sent" index={5}>
        <p className="signal-line">{uiClickResult.name} · {uiClickResult.window_title}</p>
        <p className="signal-meta">Single click · window re-inspected afterwards</p>
      </SignalCard>}

      {!confirmation && !plan && !terminalResult && !visionAnalysis && !webAnswer && !fileAnalysis && !uiClickResult && (
        <p className="signals-empty">Nothing is running. Speak, and what JARVIS does will appear here.</p>
      )}
    </section>

    <nav className="quick-nav" aria-label="Open a detail panel">
      <span className="eyebrow">DETAIL</span>
      {NAV_ITEMS.map(item => <button
        type="button"
        key={item.label}
        className={`quick-link${openDrawers[item.drawer] ? ' active' : ''}`}
        onClick={() => setOpenDrawers(current => ({ ...current, [item.drawer]: true }))}
      >
        <span aria-hidden="true">{item.glyph}</span>{item.label}
      </button>)}
    </nav>

    <section className="drawers" aria-label="Detail panels">
      <Panel
        eyebrow="ASSISTANT" title="Conversation" tag="LOCAL MEMORY" index={0}
        collapsible open={!!openDrawers.conversation} onToggle={() => toggleDrawer('conversation')}
        summary={`${messages.length} messages${plan ? ' · plan ready' : ''}`}
      >
        <div className="thread">
          {messages.map((message, index) => <div className={`msg ${message.role}`} key={index}>
            <span className="msg-node" aria-hidden="true" />
            <div className="msg-body">
              <span className="msg-label">{message.role === 'user' ? 'YOU' : 'JARVIS'}</span>
              <p>{message.text}</p>
              {message.role === 'assistant' && <button type="button" className="btn ghost tiny" onClick={() => void speakText(message.text)} disabled={voiceBusy}>▶ Listen</button>}
            </div>
          </div>)}
        </div>
        {planError && <div className="alert" role="alert">{planError}</div>}
        {plan && <section className="subcard plan">
          <div className="subcard-head">
            <div>
              <span className="eyebrow">COGNITIVE ENGINE</span>
              <h3>Task plan</h3>
            </div>
            <span className="panel-tag tag-warn">PLAN ONLY</span>
          </div>
          <p className="plan-summary">{plan.summary}</p>
          <div className="plan-meta">
            <span>Complexity: {plan.complexity}</span>
            <span>{plan.steps.length} steps</span>
          </div>
          {plan.clarification_questions.length > 0 && <div className="plan-section">
            <b>Questions to clarify</b>
            {plan.clarification_questions.map((question, index) => <p key={index}>{question}</p>)}
          </div>}
          {plan.assumptions.length > 0 && <div className="plan-section">
            <b>Assumptions</b>
            {plan.assumptions.map((item, index) => <p key={index}>• {item}</p>)}
          </div>}
          <div className="plan-section">
            <b>Steps</b>
            {plan.steps.map((step, index) => <div className="plan-step" key={index}>
              <div className="plan-step-top">
                <strong>{index + 1}. {step.title}</strong>
                <span className={`risk risk-${step.risk}`}>{step.risk}</span>
              </div>
              <p>{step.description}</p>
              <small>Tool: {step.suggested_tool.replaceAll('_', ' ')} · {step.requires_confirmation ? 'Confirmation required' : 'No confirmation flagged'}</small>
              <small>Expected: {step.expected_result}</small>
            </div>)}
          </div>
          {plan.safety_notes.length > 0 && <div className="plan-section">
            <b>Safety notes</b>
            {plan.safety_notes.map((item, index) => <p key={index}>• {item}</p>)}
          </div>}
          {plan.completion_criteria.length > 0 && <div className="plan-section">
            <b>Completion criteria</b>
            {plan.completion_criteria.map((item, index) => <p key={index}>• {item}</p>)}
          </div>}
          <p className="plan-disclaimer">هذه خطة مقترحة فقط. لا توجد أي أوامر أو تغييرات تم تنفيذها.</p>
        </section>}
      </Panel>

      <Panel
        eyebrow="SCREEN AWARENESS" title="Understand the current desktop" tag="ON DEMAND · LOCAL" index={1}
        collapsible open={!!openDrawers.screen} onToggle={() => toggleDrawer('screen')}
        summary={`${screenCapture ? 'capture ready' : 'no capture'} · ${screenElements ? screenElements.count + ' controls' : 'window not inspected'}`}
      >
        <p className="fine">Capture only when you press the button. The image stays in this tab until cleared. When you analyze it, the screenshot is sent only to Ollama on this computer, never to a cloud service, and is not saved to disk. Close sensitive windows before capturing.</p>
        <div className="screen-model-status">
          <span className={visionStatus?.model_available ? 'vision-dot ready' : 'vision-dot'} />
          <span>{visionStatus?.model_available ? `Vision model ready · ${visionStatus.model}` : visionStatus?.connected ? `Vision model not installed · ${visionStatus.model}` : 'Connecting to local vision model…'}</span>
        </div>
        <div className="row-actions">
          <button type="button" className="btn" disabled={screenBusy} onClick={() => void captureDesktopScreen()}>{screenBusy ? 'Capturing…' : screenCapture ? 'Capture again' : 'Capture screen'}</button>
          <button type="button" className="btn secondary" disabled={elementsBusy} onClick={() => void inspectScreenElements()}>{elementsBusy ? 'Inspecting…' : 'Inspect active window'}</button>
          {(screenCapture || screenElements) && <button type="button" className="btn secondary" onClick={clearDesktopScreen}>Clear</button>}
        </div>
        {screenError && <div className="alert" role="alert">{screenError}</div>}

        {screenElements && <div className="subcard">
          <div className="subcard-head">
            <strong>Windows UI Automation</strong>
            <span className="mono-tag">{screenElements.count} controls</span>
          </div>
          <p className="subcard-line"><b>{screenElements.window.title || 'Active window'}</b> · PID {screenElements.window.process_id}</p>
          <div className="elements">
            {screenElements.controls.map((control, index) => <div className="element" key={`${control.automation_id}-${index}`}>
              <span className="element-id">
                <b>{control.name || control.control_type}</b>
                <small>{control.control_type} · {control.automation_id || 'No Automation ID'}</small>
              </span>
              <span className="element-actions">
                <small>{control.enabled ? 'Enabled' : 'Disabled'} · {control.bounds.left},{control.bounds.top}</small>
                {control.control_type === 'Button' && control.visible && control.enabled && SAFE_UI_CLICK_NAMES.has(control.name.trim().toLowerCase()) && <button type="button" className="btn ghost tiny" disabled={uiClickBusy} onClick={() => void previewScreenClick(control)}>Preview click</button>}
              </span>
            </div>)}
          </div>
          <p className="fine">Only named navigation buttons are eligible. Sensitive actions, typing and arbitrary coordinates remain blocked.</p>
          {uiClickError && <div className="alert" role="alert">{uiClickError}</div>}
          {uiClickPreview && <div className="subcard inner">
            <div className="subcard-head">
              <strong>Confirm one UI click</strong>
              <span className="mono-tag">{uiClickPreview.expires_in_seconds}s expiry</span>
            </div>
            <p>{uiClickPreview.description}</p>
            <small>Window: {uiClickPreview.window_title} · {uiClickPreview.control_type} · Automation ID: {uiClickPreview.automation_id}</small>
            <small>Position: {uiClickPreview.bounds.left},{uiClickPreview.bounds.top} — {uiClickPreview.bounds.right},{uiClickPreview.bounds.bottom}</small>
            <label className="check">
              <input type="checkbox" checked={uiClickApproved} onChange={event => setUiClickApproved(event.target.checked)}/>
              <span>I approve this exact single click.</span>
            </label>
            <div className="row-actions">
              <button type="button" className="btn" disabled={uiClickBusy || !uiClickApproved} onClick={() => void executeScreenClick()}>{uiClickBusy ? 'Clicking…' : 'Approve & click once'}</button>
              <button type="button" className="btn secondary" disabled={uiClickBusy} onClick={() => void cancelScreenClick()}>Cancel</button>
            </div>
          </div>}
          {uiClickResult && <div className="subcard inner">
            <b className="ok-text">Click sent</b>
            <p>{uiClickResult.name} · {uiClickResult.window_title}</p>
            <small>JARVIS re-inspected the active window after the click.</small>
          </div>}
        </div>}

        {screenCapture && <>
          <div className="screen-preview">
            <div className="screen-meta">
              <span>{screenCapture.width} × {screenCapture.height}</span>
              <span>{screenCapture.capturedAt}</span>
            </div>
            <img src={screenCapture.url} alt="User-requested screenshot of the current Windows desktop"/>
          </div>
          <div className="vision-controls">
            <label htmlFor="vision-question">What should JARVIS look for?</label>
            <textarea id="vision-question" dir="auto" rows={2} maxLength={500} value={visionQuestion} onChange={event => setVisionQuestion(event.target.value)} placeholder="Ask about the visible application, buttons, messages or layout…"/>
            <button type="button" className="btn" disabled={visionBusy || !visionStatus?.model_available} onClick={() => void analyzeDesktopScreen()}>{visionBusy ? 'Analyzing locally…' : 'Analyze screenshot'}</button>
            {visionError && <div className="alert" role="alert">{visionError}</div>}
            {visionAnalysis && <div className="subcard inner">
              <div className="subcard-head">
                <strong>JARVIS Vision · {visionAnalysis.model}</strong>
                <span className="mono-tag">{visionAnalysis.dimensions.width} × {visionAnalysis.dimensions.height}</span>
              </div>
              <p>{visionAnalysis.analysis}</p>
              <small>Processed locally · screenshot not stored · read-only analysis</small>
            </div>}
          </div>
        </>}
      </Panel>

      <Panel
        eyebrow="TERMINAL CONTROL" title="Approved actions" tag="PREVIEW FIRST" tagTone="warn" index={2}
        collapsible open={!!openDrawers.terminal} onToggle={() => toggleDrawer('terminal')}
        summary={`${terminalActions.length} actions${terminalResult ? ' · last exit ' + terminalResult.exit_code : ''}`}
      >
        <p className="fine">JARVIS only offers fixed diagnostics and selected Windows apps. It never accepts free-form CMD or PowerShell commands. Each preview expires after 90 seconds and can be used once.</p>
        <label className="field" htmlFor="terminal-action">Choose an action</label>
        <select id="terminal-action" className="select" value={terminalSelectedAction} onChange={event => { setTerminalSelectedAction(event.target.value); cancelTerminalPreview(); setTerminalResult(null); }}>
          {terminalActions.map(action => <option key={action.action} value={action.action}>{action.category === 'application' ? 'Open app · ' : 'Diagnostic · '}{action.title}</option>)}
        </select>
        {selectedTerminalAction && <p className="fine">{selectedTerminalAction.description}</p>}
        <button type="button" className="btn" disabled={terminalBusy || !terminalSelectedAction} onClick={() => void previewTerminalAction()}>{terminalBusy ? 'Working…' : 'Preview action'}</button>
        {terminalPreview && <div className="subcard">
          <div className="subcard-head">
            <strong>{terminalPreview.title}</strong>
            <span className="mono-tag">{terminalPreview.expires_in_seconds}s expiry</span>
          </div>
          <p>{terminalPreview.description}</p>
          <span className="field">Exact action preview</span>
          <pre>{terminalPreview.command_preview}</pre>
          <label className="check">
            <input type="checkbox" checked={terminalApproved} onChange={event => setTerminalApproved(event.target.checked)}/>
            <span>I reviewed this exact action and approve it once.</span>
          </label>
          <div className="row-actions">
            <button type="button" className="btn" disabled={terminalBusy || !terminalApproved} onClick={() => void executeTerminalPreview()}>{terminalBusy ? 'Executing…' : 'Approve & execute'}</button>
            <button type="button" className="btn secondary" disabled={terminalBusy} onClick={() => cancelTerminalPreview()}>Cancel</button>
          </div>
        </div>}
        {terminalError && <div className="alert" role="alert">{terminalError}</div>}
        {terminalResult && <div className="subcard">
          <div className="subcard-head">
            <strong>{terminalResult.kind === 'application' ? 'Application launch result' : 'Diagnostic result'}</strong>
            <span className={terminalResult.exit_code === 0 ? 'ok-text' : 'bad-text'}>{terminalResult.exit_code === 0 ? 'Completed' : 'Exit ' + terminalResult.exit_code}</span>
          </div>
          {terminalResult.stdout && <pre>{terminalResult.stdout}</pre>}
          {terminalResult.stderr && <pre className="stderr">{terminalResult.stderr}</pre>}
          {terminalResult.process_id && <small>Process ID: {terminalResult.process_id}</small>}
          <button type="button" className="btn secondary small" onClick={() => setTerminalResult(null)}>Clear result</button>
        </div>}
      </Panel>

      <Panel
        eyebrow="WEB INTELLIGENCE" title="Research the web" tag="READ ONLY" index={3}
        collapsible open={!!openDrawers.web} onToggle={() => toggleDrawer('web')}
        summary={`${webResults.length} results${webAnswer ? ' · summary ready' : ''}`}
      >
        <form className="stack" onSubmit={event => { event.preventDefault(); void searchWeb(); }}>
          <input className="input" value={webQuery} dir="auto" onChange={event => setWebQuery(event.target.value)} placeholder="Search a topic or question…" aria-label="Search the web" maxLength={300}/>
          <div className="row-actions">
            <button type="submit" className="btn" disabled={webBusy || !webQuery.trim()}>{webBusy ? 'Working…' : 'Search'}</button>
            <button type="button" className="btn secondary" onClick={() => void researchWeb()} disabled={webBusy || !webQuery.trim()}>Research & summarize</button>
          </div>
        </form>
        <p className="fine">Public pages only. Page text is treated as untrusted data; JARVIS cannot follow instructions embedded in websites.</p>
        {webError && <div className="alert" role="alert">{webError}</div>}
        {webResults.length > 0 && <ResultDeck results={webResults} busy={webBusy} onReadPage={url => void readWebPage(url)} />}
        {webAnswer && <div className="subcard">
          <b className="subcard-title">JARVIS research summary</b>
          <p>{webAnswer.answer}</p>
          <div className="sources">
            <b className="results-title">Sources</b>
            {webAnswer.sources.map(source => <a key={source.id} href={source.url} target="_blank" rel="noreferrer">[{source.id}] {source.title} · {source.domain}</a>)}
          </div>
        </div>}
        {webPage && <div className="subcard">
          <b className="subcard-title">{webPage.title}</b>
          <small>{webPage.domain}{webPage.truncated ? ' · excerpt shortened' : ''}</small>
          <p>{webPage.text}</p>
        </div>}
      </Panel>

      <Panel
        eyebrow="FILE INTELLIGENCE" title="Search and understand your files" tag="READ ONLY" index={4}
        collapsible open={!!openDrawers.files} onToggle={() => toggleDrawer('files')}
        summary={`${fileRoots.length} approved folders${fileResults.length ? ' · ' + fileResults.length + ' hits' : ''}`}
      >
        <p className="fine">JARVIS can only read folders you approve here. It skips Windows and app-data folders, credentials, private keys, databases, symbolic links and files larger than 8 MB. It never edits or deletes files.</p>

        <div className="roots">
          <b className="results-title">Approved folders</b>
          {fileRoots.map(root => <div className="root" key={root.root_id}>
            <span>
              <strong>{root.label}</strong>
              <small>{root.path}</small>
            </span>
            {!root.is_builtin && <button type="button" className="btn danger tiny" disabled={fileRootBusy} onClick={() => void removeFileRoot(root.root_id)}>Remove</button>}
          </div>)}
        </div>

        <form className="stack" onSubmit={addFileRoot}>
          <label className="field" htmlFor="file-root-path">Add a folder you want JARVIS to read</label>
          <input id="file-root-path" className="input" value={newFileRootPath} onChange={event => setNewFileRootPath(event.target.value)} placeholder="D:\Programming\MyProject" maxLength={500}/>
          <button type="submit" className="btn" disabled={fileRootBusy || !newFileRootPath.trim()}>{fileRootBusy ? 'Adding…' : 'Approve folder'}</button>
        </form>

        <section className="browser">
          <div className="browser-toolbar">
            <div>
              <label className="field" htmlFor="file-browse-root">Browse approved folder</label>
              <select id="file-browse-root" className="select" value={fileBrowseRootId} onChange={event => { setFileBrowseRootId(event.target.value); setFileBrowse(null); setFileBrowsePath(''); }}>
                {fileRoots.map(root => <option key={root.root_id} value={root.root_id}>{root.label}</option>)}
              </select>
            </div>
            <button type="button" className="btn secondary" disabled={fileBrowseBusy || !fileBrowseRootId} onClick={() => void browseLocalFolder(fileBrowseRootId, '')}>{fileBrowseBusy ? 'Loading…' : 'Open folder'}</button>
          </div>
          {fileBrowse && <div className="browser-content">
            <div className="breadcrumbs">
              <button type="button" onClick={() => void browseLocalFolder(fileBrowseRootId, '')}>Root</button>
              {browseSegments.map((segment, index) => <span key={index}>
                <span className="path-sep">/</span>
                <button type="button" onClick={() => void browseLocalFolder(fileBrowseRootId, browseSegments.slice(0, index + 1).join('\\'))}>{segment}</button>
              </span>)}
            </div>
            <div className="browser-list">
              {fileBrowse.items.length === 0
                ? <p className="fine">This folder is empty or contains no supported items.</p>
                : fileBrowse.items.map(item => <div className="browser-item" key={item.relative_path}>
                  <span className={item.kind === 'folder' ? 'browser-icon folder' : 'browser-icon'} aria-hidden="true">{item.kind === 'folder' ? '▸' : '▤'}</span>
                  <span className="browser-meta">
                    <strong>{item.name}</strong>
                    <small>{item.kind === 'folder' ? 'Folder' : (item.extension || 'File') + ' · ' + (item.size_bytes / 1024).toFixed(1) + ' KB'}</small>
                  </span>
                  {item.kind === 'folder'
                    ? <button type="button" className="btn ghost tiny" disabled={fileBrowseBusy} onClick={() => void browseLocalFolder(fileBrowseRootId, item.relative_path)}>Open</button>
                    : <button type="button" className="btn ghost tiny" disabled={fileBusy} onClick={() => void readLocalFile({ root_id: fileBrowseRootId, root_label: fileBrowse.root_label, relative_path: item.relative_path, name: item.name, match: 'browse', excerpt: '' })}>Read</button>}
                </div>)}
            </div>
          </div>}
        </section>

        <form className="stack" onSubmit={searchFiles}>
          <label className="field" htmlFor="file-root-select">Search scope</label>
          <select id="file-root-select" className="select" value={selectedFileRoot} onChange={event => setSelectedFileRoot(event.target.value)}>
            <option value="">All approved folders</option>
            {fileRoots.map(root => <option key={root.root_id} value={root.root_id}>{root.label} — {root.path}</option>)}
          </select>
          <label className="field" htmlFor="file-query">Filename or text inside a document</label>
          <input id="file-query" className="input" value={fileQuery} onChange={event => setFileQuery(event.target.value)} placeholder="Search files and their contents…" maxLength={200}/>
          <button type="submit" className="btn" disabled={fileBusy || fileQuery.trim().length < 2}>{fileBusy ? 'Searching…' : 'Search files'}</button>
        </form>

        {fileError && <div className="alert" role="alert">{fileError}</div>}
        {fileResults.length > 0 && <div className="results">
          <b className="results-title">{fileResults.length} matching files</b>
          {fileResults.map((item, index) => <article className="result" key={item.root_id + item.relative_path + index}>
            <strong>{item.name}</strong>
            <small>{item.root_label} · {item.relative_path}</small>
            {item.excerpt && <p>{item.excerpt}</p>}
            <div className="row-actions">
              <button type="button" className="btn ghost tiny" disabled={fileBusy} onClick={() => void readLocalFile(item)}>Read</button>
              <button type="button" className="btn ghost tiny" disabled={fileBusy} onClick={() => void analyzeLocalFile(item)}>Analyze with JARVIS</button>
            </div>
          </article>)}
        </div>}
        {fileDocument && <div className="subcard">
          <b className="subcard-title">{fileDocument.name}</b>
          <small>{fileDocument.root_label} · {fileDocument.metadata.format.toUpperCase()} · {(fileDocument.metadata.size_bytes / 1024).toFixed(1)} KB{fileDocument.truncated ? ' · preview shortened' : ''}</small>
          <pre>{fileDocument.content}</pre>
        </div>}
        {fileAnalysis && <div className="subcard">
          <b className="subcard-title">JARVIS file analysis</b>
          <small>{fileAnalysis.relative_path} · {fileAnalysis.metadata.format.toUpperCase()}</small>
          <p>{fileAnalysis.analysis}</p>
        </div>}
      </Panel>

      <Panel
        eyebrow="STUDIO" title="3D · كيمياء · فيزياء · هندسة · بناء" tag="محلي · Rapier" index={6} className="panel-wide"
        collapsible open={!!openDrawers.studio} onToggle={() => {
          const open = !openDrawers.studio;
          toggleDrawer('studio');
          void postUiView(open ? 'studio' : 'studio_close');
        }}
        summary="موديلات 3D، جزيئات، تفاعلات، فيزياء، هندسة، وبناء حر"
      >
        <ModelStudio
          mode={studioMode}
          onModeChange={next => {
            setStudioMode(next);
            void postUiView(STUDIO_VIEWS[next]);
          }}
        />
      </Panel>

      <Panel
        eyebrow="SYSTEM" title="Modules" index={5}
        collapsible open={!!openDrawers.modules} onToggle={() => toggleDrawer('modules')}
        summary={`${MODULES.length} modules · ${coreOnline ? 'core online' : 'core offline'}${aiStatus?.model ? ' · ' + aiStatus.model : ''}`}
      >
        <div className="modules">
          {MODULES.map(module => <div className="module" key={module.title}>
            <span className="module-icon" aria-hidden="true">{module.glyph}</span>
            <div>
              <b>{module.title}</b>
              <small>{module.detail}</small>
            </div>
            <i className="ready">Ready</i>
          </div>)}
        </div>
        <p className="fine">File Intelligence is read-only and limited to explicitly approved folders and safe document types. Credentials and system folders are excluded. Terminal actions remain limited to approved diagnostics.</p>
      </Panel>

      <Panel
        eyebrow="DEVICES" title="التلفزيون · الموبايل" tag="LOCAL NETWORK · ADB" index={8}
        collapsible open={!!openDrawers.devices} onToggle={() => toggleDrawer('devices')}
        summary="LG webOS TV on this network, and the Android phone over ADB"
      >
        <p className="fine">Both devices are also reachable by a sentence: «شغل التلفزيون»، «صوت التلفزيون 30»، «افتح واتساب على الموبايل»، «صور الشاشة من الموبايل». The TV asks for its own permission on its screen the first time, and the phone's pairing code expires in under a minute, so it is typed here.</p>
        <DevicesPanel apiBase={API} />
        <ModelProviderCard apiBase={API} />
      </Panel>

      <Panel
        eyebrow="MEMORY" title="The brain" tag="READ ONLY" index={7}
        collapsible open={!!openDrawers.brain} onToggle={() => {
          const open = !openDrawers.brain;
          toggleDrawer('brain');
          void postUiView(open ? 'brain' : 'brain_close');
        }}
        summary="what JARVIS has stored about you"
      >
        <p className="fine">A map of the local stores: preferences, reminders, documents, past conversations and the tools JARVIS can use. Nothing here is invented - a store that is empty is simply absent.</p>
        <BrainView apiBase={API} />
      </Panel>
    </section>

    <footer className="hud-foot">Local vision, approved UI control, web research, file intelligence, terminal approval and voice · Windows 11</footer>
  </div>;
}
