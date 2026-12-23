// Voice commands on the existing browser speech stack: a fixed vocabulary, and a
// line showing exactly what was heard so a misfire is diagnosable.
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>>; resultIndex: number }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

export class VoiceController {
  private recognition: Recognition | null = null;
  private running = false;

  get supported() {
    const scope = window as unknown as Record<string, unknown>;
    return Boolean(scope.SpeechRecognition || scope.webkitSpeechRecognition);
  }

  start(onHeard: (transcript: string) => void, onStatus: (line: string) => void) {
    if (this.running) return;
    const scope = window as unknown as Record<string, unknown>;
    const Factory = (scope.SpeechRecognition || scope.webkitSpeechRecognition) as (new () => Recognition) | undefined;
    if (!Factory) {
      onStatus('المتصفح ده مش فيه تعرّف كلام. استخدم الفأرة أو اليد.');
      return;
    }
    const recognition = new Factory();
    recognition.lang = 'ar-EG';
    recognition.continuous = true;
    recognition.interimResults = false;
    recognition.onresult = event => {
      const last = event.results[event.results.length - 1];
      const text = last?.[0]?.transcript ?? '';
      if (text.trim()) onHeard(text.trim());
    };
    recognition.onerror = event => onStatus(`الصوت وقف: ${event.error}`);
    recognition.onend = () => {
      if (this.running) {
        try {
          recognition.start();
        } catch {
          this.running = false;
          onStatus('الصوت وقف');
        }
      }
    };
    recognition.start();
    this.recognition = recognition;
    this.running = true;
    onStatus('الصوت شغال — قول: دور، قرّب، اختار، احذف، فرقع، شغل، وقف، احفظ');
  }

  stop() {
    this.running = false;
    this.recognition?.stop();
    this.recognition = null;
  }

  get active() {
    return this.running;
  }
}
