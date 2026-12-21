import { useCallback, useEffect, useRef, useState } from 'react';

/* Browser speech input: microphone level for the core animation plus live
   transcription through the Web Speech API. Nothing leaves the page except the
   audio the browser's own recogniser handles; the local backend is untouched. */

type RecognitionResult = { isFinal: boolean; 0: { transcript: string } };
type RecognitionEvent = { resultIndex: number; results: { length: number; [index: number]: RecognitionResult } };
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: RecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
};
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  const scope = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

export function speechSupported() {
  return recognitionCtor() !== null;
}

export function useMicrophone(onFinal: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState('');
  const [error, setError] = useState('');
  const levelRef = useRef<HTMLDivElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const frameRef = useRef<number | null>(null);
  const recognitionRef = useRef<Recognition | null>(null);
  const languageRef = useRef('ar-EG');
  const finalRef = useRef(onFinal);

  useEffect(() => {
    finalRef.current = onFinal;
  }, [onFinal]);

  const stop = useCallback(() => {
    // Clear the ref first: abort() fires onend, which calls stop() again, and
    // aborting from inside that handler would recurse forever.
    const recognition = recognitionRef.current;
    recognitionRef.current = null;
    recognition?.abort();
    if (frameRef.current !== null) {
      window.cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    }
    streamRef.current?.getTracks().forEach(track => track.stop());
    streamRef.current = null;
    const context = contextRef.current;
    contextRef.current = null;
    if (context) void context.close().catch(() => undefined);
    levelRef.current?.style.setProperty('--level', '0');
    setListening(false);
    setInterim('');
  }, []);

  // Release the microphone if the component goes away mid-sentence.
  useEffect(() => stop, [stop]);

  const start = useCallback(async () => {
    setError('');
    const Ctor = recognitionCtor();
    if (!Ctor) {
      setError('Live transcription needs Chrome or Edge. The text box below still works.');
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('This browser cannot open the microphone. Use the text box below.');
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const context = new AudioContext();
      contextRef.current = context;
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser);
      const samples = new Uint8Array(analyser.fftSize);

      const tick = () => {
        analyser.getByteTimeDomainData(samples);
        let sum = 0;
        for (let index = 0; index < samples.length; index += 1) {
          const value = (samples[index] - 128) / 128;
          sum += value * value;
        }
        const target = levelRef.current;
        if (target) {
          const next = Math.min(1, Math.sqrt(sum / samples.length) * 3.4);
          const current = Number(target.style.getPropertyValue('--level')) || 0;
          // Smoothed so the core swells and settles instead of jittering.
          target.style.setProperty('--level', (current + (next - current) * 0.3).toFixed(3));
        }
        frameRef.current = window.requestAnimationFrame(tick);
      };
      tick();

      const recognition = new Ctor();
      recognition.lang = languageRef.current;
      recognition.continuous = false;
      recognition.interimResults = true;
      recognition.onresult = event => {
        let text = '';
        for (let index = event.resultIndex; index < event.results.length; index += 1) {
          const result = event.results[index];
          text += result[0].transcript;
          if (result.isFinal) {
            const spoken = text.trim();
            stop();
            if (spoken) finalRef.current(spoken);
            return;
          }
        }
        setInterim(text.trim());
      };
      recognition.onerror = event => {
        const reasons: Record<string, string> = {
          'not-allowed': 'Microphone permission was refused. Allow the microphone for this page and try again.',
          'service-not-allowed': 'The browser refused the speech service. Type below instead.',
          'no-speech': 'I did not catch any speech. Press Talk and try again.',
          network: 'The speech service could not be reached. Type below instead.',
        };
        const message = reasons[event.error];
        if (message) setError(message);
        stop();
      };
      recognition.onend = () => stop();
      recognition.start();
      recognitionRef.current = recognition;
      setListening(true);
    } catch (failure) {
      stop();
      setError(failure instanceof DOMException && failure.name === 'NotAllowedError'
        ? 'Microphone permission was refused. Allow the microphone for this page and try again.'
        : 'The microphone could not be opened.');
    }
  }, [stop]);

  const setLanguage = useCallback((language: string) => {
    languageRef.current = language;
  }, []);

  return { listening, interim, error, levelRef, start, stop, setLanguage, clearError: () => setError('') };
}
