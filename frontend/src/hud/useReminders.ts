import { useCallback, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';

const API = 'http://127.0.0.1:8765';
const BACKOFF_MS = [700, 1500, 3000, 6000, 10000];
const TOAST_MS = 9000;

type ReminderEvent = {
  text?: unknown;
  reminder?: unknown;
  reminder_text?: unknown;
  spoken?: unknown;
  spoken_text?: unknown;
  spoken_line?: unknown;
  voice?: { url?: unknown; text?: unknown };
};

type ReminderToast = { id: number; text: string };
type UseRemindersOptions = {
  voiceEnabledRef: MutableRefObject<boolean>;
  onReminder: (text: string) => void;
  speak: (text: string, endpoint: string) => void;
};

function parseEvent(event: Event): ReminderEvent | null {
  try {
    const value: unknown = JSON.parse((event as MessageEvent<string>).data);
    return value && typeof value === 'object' ? value as ReminderEvent : null;
  } catch {
    return null;
  }
}

function firstText(...values: unknown[]): string {
  return values.find((value): value is string => typeof value === 'string' && value.trim().length > 0)?.trim() ?? '';
}

/** Mirrors reminder SSE events into the chat, toast and the existing voice playback path. */
export function useReminders({ voiceEnabledRef, onReminder, speak }: UseRemindersOptions) {
  const [toast, setToast] = useState<ReminderToast | null>(null);
  const onReminderRef = useRef(onReminder);
  const speakRef = useRef(speak);
  const voiceEnabledRefRef = useRef(voiceEnabledRef);
  const sourceRef = useRef<EventSource | null>(null);
  const retryRef = useRef(0);
  const reconnectTimerRef = useRef<number | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const closedRef = useRef(false);
  const toastIdRef = useRef(0);

  useEffect(() => { onReminderRef.current = onReminder; }, [onReminder]);
  useEffect(() => { speakRef.current = speak; }, [speak]);
  useEffect(() => { voiceEnabledRefRef.current = voiceEnabledRef; }, [voiceEnabledRef]);

  const dismissToast = useCallback(() => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    setToast(null);
  }, []);

  useEffect(() => {
    closedRef.current = false;

    const receiveReminder = (event: Event) => {
      const data = parseEvent(event);
      if (!data) return;
      const nestedReminder = data.reminder && typeof data.reminder === 'object'
        ? data.reminder as { text?: unknown; spoken?: unknown }
        : null;
      const text = firstText(data.text, data.reminder_text, nestedReminder?.text, data.reminder);
      if (!text) return;
      const spoken = firstText(data.spoken, data.spoken_text, data.spoken_line, data.voice?.text, nestedReminder?.spoken, text);
      const endpoint = data.voice?.url === '/api/voice/speak' ? data.voice.url : '/api/voice/speak';

      onReminderRef.current(text);
      const id = ++toastIdRef.current;
      setToast({ id, text });
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = window.setTimeout(() => {
        toastTimerRef.current = null;
        setToast(current => current?.id === id ? null : current);
      }, TOAST_MS);

      if (voiceEnabledRefRef.current.current) speakRef.current(spoken, endpoint);
    };

    const connect = () => {
      if (closedRef.current) return;
      const source = new EventSource(`${API}/api/reminders/events`);
      sourceRef.current = source;
      source.onopen = () => { retryRef.current = 0; };
      source.addEventListener('reminder', receiveReminder);
      // Also support the default SSE message event used by simple event streams.
      source.onmessage = receiveReminder;
      source.onerror = () => {
        source.close();
        if (sourceRef.current === source) sourceRef.current = null;
        if (closedRef.current) return;
        const wait = BACKOFF_MS[Math.min(retryRef.current, BACKOFF_MS.length - 1)];
        retryRef.current += 1;
        if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = window.setTimeout(() => {
          reconnectTimerRef.current = null;
          connect();
        }, wait);
      };
    };

    connect();
    return () => {
      closedRef.current = true;
      sourceRef.current?.close();
      sourceRef.current = null;
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    };
  }, []);

  return { toast, dismissToast };
}
