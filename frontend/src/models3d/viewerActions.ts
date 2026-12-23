// One vocabulary for every input. Hand, voice and mouse each produce these, the
// engine performs them, and the UI can always say which input did what.
export type ActionSource = 'hand' | 'voice' | 'ui';

export type ViewerAction =
  | { type: 'rotate'; dx: number; dy: number }
  | { type: 'zoom'; factor: number }
  | { type: 'select'; id: string | null }
  | { type: 'grab'; x: number; y: number }
  | { type: 'move'; dx: number; dy: number; dz: number }
  | { type: 'release' }
  | { type: 'delete' }
  | { type: 'explode'; strength: number }
  | { type: 'play' }
  | { type: 'pause' }
  | { type: 'save' };

export type ActionRecord = { action: ViewerAction; source: ActionSource; at: number; label: string };

export const ACTION_LABEL_AR: Record<ViewerAction['type'], string> = {
  rotate: 'دوران',
  zoom: 'تقريب',
  select: 'اختيار',
  grab: 'مسك جزء',
  move: 'تحريك جزء',
  release: 'إفلات',
  delete: 'حذف',
  explode: 'انفجار',
  play: 'تشغيل',
  pause: 'إيقاف',
  save: 'حفظ',
};

export const SOURCE_LABEL_AR: Record<ActionSource, string> = {
  hand: 'اليد',
  voice: 'الصوت',
  ui: 'الفأرة',
};

/** The voice vocabulary: short fixed commands, Arabic and English. */
export const VOICE_COMMANDS: { phrases: string[]; action: ViewerAction['type'] }[] = [
  { phrases: ['دور', 'لف', 'rotate', 'spin'], action: 'rotate' },
  { phrases: ['قرّب', 'قرب', 'زوم', 'zoom', 'closer'], action: 'zoom' },
  { phrases: ['اختار', 'اختيار', 'select', 'pick'], action: 'select' },
  { phrases: ['امسك', 'مسك', 'grab'], action: 'grab' },
  { phrases: ['سيب', 'افلت', 'release', 'drop'], action: 'release' },
  { phrases: ['امسح', 'احذف', 'حذف', 'delete', 'remove'], action: 'delete' },
  { phrases: ['فرقع', 'انفجار', 'explode', 'blast'], action: 'explode' },
  { phrases: ['شغل', 'تشغيل', 'play', 'start'], action: 'play' },
  { phrases: ['وقف', 'ايقاف', 'pause', 'stop'], action: 'pause' },
  { phrases: ['احفظ', 'حفظ', 'save'], action: 'save' },
];

export function parseVoiceCommand(transcript: string): ViewerAction['type'] | null {
  const text = transcript
    .toLowerCase()
    .replace(/[\u064B-\u0652\u0670\u0640]/g, '')
    .replace(/[أإآٱ]/g, 'ا')
    .replace(/ى/g, 'ي')
    .replace(/ة/g, 'ه')
    .trim();
  if (!text) return null;
  for (const entry of VOICE_COMMANDS) {
    if (entry.phrases.some(phrase => text.includes(phrase))) return entry.action;
  }
  return null;
}
