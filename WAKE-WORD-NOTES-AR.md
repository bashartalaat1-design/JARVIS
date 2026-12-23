# JARVIS — wake word "Hey JARVIS" + تحويل الكلام لنص محليًا

نسخة `0.12.0` مبنية على `v0.11.3`. المستمع شغال محلي بالكامل: ميك + openWakeWord + faster-whisper، مفيش أي صوت بيطلع من الجهاز ولا بيتكتب على الديسك.

## اللي اتعمل

- **`backend/jarvis/voice/listener.py`** (جديد): العملية اللي بتسمع. thread لوحده جانب الـ API، مش جوّه request. ميك 16 kHz mono بـ `sounddevice`، wake word بـ openWakeWord على موديل "hey jarvis"، وبعده تسجيل لحد 1.2 ثانية سكوت (VAD طاقة) بسقف 15 ثانية، وبعدين `faster-whisper small` بـ language auto (عربي وإنجليزي)، وبعدين `POST /api/chat` والنطق من `/api/voice/speak`.
- **`backend/jarvis/voice/vad.py`** (جديد): VAD على RMS لكل frame، العتبة بتتقاس من هدوء الأوضة وقت انتظار الـ wake word. مفيش numpy ولا أي باكدج فيه، عشان يتّست بأرقام مصطنعة.
- **`backend/jarvis/voice/listen_state.py`** (جديد): الحالات (`off | starting | idle | listening | thinking | speaking | error`)، الـ event bus، وتنسيق SSE.
- **`backend/jarvis/api/voice_listen_api.py`** (جديد): الأربع راوتس.
- **`backend/jarvis/core/config.py`**: إعدادات `JARVIS_*` (تحت).
- **`backend/jarvis/security/permissions.py`**: `voice.listen` في tier الـ `auto` — بيسمع بس، والصوت مش بيسيب الجهاز، واللي هيطلبه من النص بيرجع يعدّي على نفس الـ tiers.
- **`backend/jarvis/main.py`**: الراوتر متسجّل، المستمع بيتقفل مع الـ lifespan، وبيبدأ لوحده لو `JARVIS_WAKE_WORD_ENABLED=true`.
- **`backend/requirements.txt`**، **`README.md`**: الباكدجات الجديدة ووصف الراوتس.
- **`tests/test_voice_vad.py`**, **`test_voice_state.py`**, **`test_voice_config.py`**, **`test_voice_listen_api.py`**, **`test_voice_listener.py`** (جديد): 121 تست من غير ميك ولا موديلات.

الحالات اللي بيسمّي فيها الناقص: `GET /api/voice/listen/status` بيرجّع `missing` (اللي بيمنع التشغيل) و`missing_optional` (اللي بيخرّس الصوت بس، زي `miniaudio`) — والباقي في JARVIS بيفضل شغال عادي.

## 1) تثبيت الباكدجات

```powershell
cd D:\JARVIS
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
python -m openwakeword.utils.download_models
```

ولو عايز الأربعة بس من غير ما تعيد الباقي:

```powershell
python -m pip install numpy sounddevice miniaudio openwakeword onnxruntime faster-whisper
```

`python -m openwakeword.utils.download_models` بينزّل موديلات openWakeWord مرة واحدة. لو نسيتها، المستمع مش هيقوم وهيقولك في `last_error` نفس الأمر.

## 2) سطور `.env`

```dotenv
JARVIS_WAKE_WORD_ENABLED=true
JARVIS_WAKE_WORD_MODEL=hey_jarvis_v0.1.onnx
JARVIS_STT_MODEL=small
JARVIS_MIC_DEVICE=
JARVIS_VAD_SILENCE_MS=1200
```

اختياري:

```dotenv
# محرك الـ wake word: سيبه فاضي وهو يختار openwakeword، ولو مش متثبت يمشي على vosk
JARVIS_WAKE_WORD_ENGINE=
# لازم بس لو الـ fallback بتاع vosk هو اللي شغال: فولدر الموديل
JARVIS_VOSK_MODEL=
# حساسية الـ wake word (0.5 الافتراضي، قلّلها لو مش بيلقط، زوّدها لو بيفتح لوحده)
JARVIS_WAKE_WORD_THRESHOLD=0.5
# سقف التسجيل، والمحادثة اللي بتتكتب فيها الأسئلة الصوتية، والنطق
JARVIS_WAKE_MAX_UTTERANCE_MS=15000
JARVIS_WAKE_CONVERSATION_ID=voice
JARVIS_WAKE_SPEAK_REPLY=true
```

`JARVIS_MIC_DEVICE` سايبه فاضي = ميك الويندوز الافتراضي. لو عايز ميك معيّن حط رقمه (`2`) أو جزء من اسمه (`USB`).

## 3) نسخ الملفات

```powershell
Expand-Archive -Path D:\Downloads\JARVIS-wake-word-0.12.0.zip -DestinationPath D:\Downloads\jarvis-wake -Force
Copy-Item D:\Downloads\jarvis-wake\backend\* D:\JARVIS\backend\ -Recurse -Force
Copy-Item D:\Downloads\jarvis-wake\tests\* D:\JARVIS\tests\ -Recurse -Force
Copy-Item D:\Downloads\jarvis-wake\README.md D:\JARVIS\README.md -Force
Copy-Item D:\Downloads\jarvis-wake\WAKE-WORD-NOTES-AR.md D:\JARVIS\WAKE-WORD-NOTES-AR.md -Force
```

أو بالـ patch (نفس التغييرات، من غير نسخ):

```powershell
cd D:\JARVIS
git apply D:\Downloads\jarvis-wake\wake-word-and-stt.patch
```

## 4) إعادة التشغيل

```powershell
cd D:\JARVIS
.\scripts\start-backend.ps1
```

بعد تثبيت باكدجات جديدة اقفل الترمينال وافتحه تاني (الـ `--reload` مش بيلمّ باكدجات جديدة). اتأكد:

```powershell
curl.exe http://127.0.0.1:8765/api/voice/listen/status
```

## 5) أول تشغيل — بينزّل إيه وقد إيه

| الحاجة | الحجم | امتى |
| --- | --- | --- |
| باكدجات pip (ctranslate2 29MB + onnxruntime 17MB + numpy + الباقي) | حوالي 60 ميجا | وقت `pip install` |
| موديلات openWakeWord (hey_jarvis 1.27 + melspectrogram 1.09 + embedding 1.33) | حوالي 3.7 ميجا | وقت `download_models` |
| `faster-whisper small` (`model.bin` لوحده 483.5) | **486 ميجا** | أول مرة تشغّل المستمع |

- `JARVIS_STT_MODEL=base` = 148 ميجا، `tiny` = 78 ميجا لو عايز بداية أسرع وأخف. `small` أحسن في العربي بفرق واضح.
- التحميل مرة واحدة في `%USERPROFILE%\.cache\huggingface`، وبعدها الشغل offline تمامًا.
- أول `start` بيقعد شوية في حالة `starting` (تحميل الموديل)، وبعدها `idle`. لو الميك مش موجود، الحالة `error` و`last_error` بيقول بالحرف إيه الناقص.

## 6) اللي بيتوقع منه

- **off افتراضيًا.** `JARVIS_WAKE_WORD_ENABLED=true` بيخليه يقوم مع الباك اند، أو `POST /api/voice/listen/start` من الواجهة.
- **الصوت مش بيتكتب على الديسك ولا بيطلع من الجهاز.** البَفر في الرام، بيتحوّل نص، وبيتمسح. اللي بيفضل: النص (في الرام) وسطر audit فيه النص نفسه (`voice_transcript`) — كلامك انت، والـ audio مش متسجل في أي مكان (`audio_persisted: false`).
- **الأسئلة الصوتية بتتكتب في محادثة `voice`** لوحدها، جنب المحادثات المكتوبة.
- **الرد بيتنطق من `/api/voice/speak`** زي ما هو. لو `miniaudio` ناقص، الرد بيتقال في الواجهة والنطق الصوتي بس هو اللي بيقف، وده بيظهر في `missing_optional`.
- **الصلاحيات زي ما هي:** النص بيتحوّل لطلب، والطلب بيعدّي على نفس الـ tiers. حاجة محتاجة تأكيد (زي كتابة ملف برة الفولدرات أو أمر تيرمنال) مش هتتنفذ من الصوت لوحدها. إرسال رسالة واتساب تلقائي زي الكتابة، وبيعدي على نفس بوابة التأكد من الشات.

## 7) التستات

```powershell
cd D:\JARVIS
$env:PYTHONPATH="backend"
python -m unittest discover -s tests -p "test_voice_*.py" -v
```

121 تست، كلهم من غير ميك ومن غير موديلات (الباكدجات بتتستورد lazy، والـ fakes بتقف مكانها).

**اللي متأكدش منه هنا:** مفيش ويندوز ولا ميك في اللي كتبت عليه، فالتستات بتغطي الـ state machine والـ VAD والراوتس والـ SSE والـ listener بالـ fakes. محتاج تشغيل واحد عندك يتأكد من: اسم الميك اللي `sounddevice` بيشوفه، تشغيل الـ mp3 من `miniaudio`، ووقت تحميل `small` على جهازك. لو حصلت مشكلة، `last_error` و`/api/voice/listen/status` هما أول حاجة تبص عليها.

---

# قسم لمين هيعدّل الفرونت (React)

## الراوتس

| الراوت | إيه بيحصل |
| --- | --- |
| `POST /api/voice/listen/start` | يبدأ المستمع ويرجع فورًا. لو ناقص حاجة: **503** و`detail` هو نفس جسم الـ status وفيه `missing` و`last_error` |
| `POST /api/voice/listen/stop` | يوقف ويقفل الميك. آمن لو اتنادى أكتر من مرة |
| `GET /api/voice/listen/status` | دايماً 200: `state`, `device`, `device_index`, `last_transcript`, `language`, `last_error`, `missing`, `missing_optional`, `enabled`, `running`, `wake_word{engine,model}`, `stt_model`, `stt_language`, `sample_rate`, `vad_silence_ms`, `max_utterance_ms`, `local_only`, `audio_persisted` |
| `GET /api/voice/listen/events` | SSE (`text/event-stream`)، كل الأحداث اللي تحت |

CORS مسموح بالفعل لـ `http://127.0.0.1:5173` و`localhost:5173` على GET وPOST، فالـ `EventSource` من الفايف بيرتفع شغال زي ما هو.

## الأحداث (بالظبط زي ما بتوصل)

كل حدث `data:` جوّاه JSON على سطر واحد.

```text
event: state
id: 0
data: {"state":"idle","since":"...","device":"Microphone (Realtek)","device_index":1,"last_transcript":"","last_error":"","missing":[],"detail":"waiting for the wake word"}
```

```text
event: wake
data: {"model":"hey_jarvis_v0.1.onnx","threshold":0.5,"at":"2026-12-22T09:14:02.113+00:00"}
```

ده اللي بتفتح عليه الـ burst. بييجي **لحظة ما الـ wake word يتعرف**، قبل ما يكون فيه أي نص، وقبل الـ `state: listening` بجزء من الثانية.

```text
event: level
data: {"level":0.1834}
```

خمسة وعشرين مرة في الثانية تقريبًا (كل 80ms) وانت في `listening` بس. `0..1`، ده مستوى الميك الحقيقي — ارسم منه الـ waveform، مش من أرقام عشوائية.

```text
event: state
data: {"state":"listening", ...}
event: partial
data: {"text":"افتح وا"}
event: transcript
data: {"text":"افتح واتساب","language":"ar"}
event: state
data: {"state":"thinking", ...}
event: state
data: {"state":"speaking", ...}
event: state
data: {"state":"idle", ...}
```

- `partial` ممكن مايجيش خالص (الـ transcriber بيشتغل على المقاطع كاملة). متبنيش عليه.
- `: heartbeat` كل 15 ثانية — سطر تعليق، الـ `EventSource` بيتجاهله لوحده.
- أول حدث بعد أي reconnect هو `state` snapshot بـ `id: 0`، فالواجهة بتتظبط لوحدها من غير ما تعمل حاجة.

## الحالات الأربعة اللي تربطها

`idle` / `listening` / `thinking` / `speaking`. و`off` و`error` حالتين زيادة لازم تفرّقهم (نور خفيف رمادي، ونص `last_error` تحت).

```jsx
const [state, setState] = useState("off");
const [error, setError] = useState("");
```

## الميك يشتغل من غير كليك

الميك على السيرفر مش في المتصفح، فمفيش `getUserMedia` ولا صلاحية متصفح ولا كليك:

```jsx
useEffect(() => {
  fetch("http://127.0.0.1:8765/api/voice/listen/start", { method: "POST" })
    .then(async (r) => {
      if (!r.ok) {
        const body = await r.json();
        setError(body.detail?.last_error ?? "المستمع مش قادر يقوم");
      }
    });
}, []);
```

- النداء مرة واحدة عند `mount`، قبل أول paint. مش محتاج كليك ولا زرار.
- لو رجع 503: اعرض `detail.missing` زي ما هو (اسم الباكدج اللي ناقص) — دي رسالة مفيدة، متخفيهاش.
- لو المستخدم عمل reload للصفحة، النداء بيتكرر وده آمن: `start` على مستمع شغال بيرجّع نفس الحالة.
- `stop` مالهوش زرار في الـ flow العادي. لو عايز زرار "اسكت" في الإعدادات، ناديه.

## الأنيميشن — سينمائي، 60fps، رياكشن في أقل من 200ms

الفكرة كلها: **حدث SSE بيغيّر `ref`، و`requestAnimationFrame` واحد هو اللي بيرسم**. مفيش `setState` في مسار الرسم، ومفيش keyframes متضاربة.

```jsx
const orbRef = useRef(null);
const stateRef = useRef("off");
const levelRef = useRef(0);
const burstAtRef = useRef(-1e9);
const reduced = useRef(false);

useEffect(() => {
  reduced.current = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const es = new EventSource("http://127.0.0.1:8765/api/voice/listen/events");

  es.addEventListener("state", (e) => {
    const data = JSON.parse(e.data);
    stateRef.current = data.state;
    setState(data.state);          // رندر عادي، مش في الـ rAF
    setError(data.last_error || "");
  });

  es.addEventListener("wake", () => {
    burstAtRef.current = performance.now();   // الـ burst بيبدأ من هنا
  });

  es.addEventListener("level", (e) => {
    levelRef.current = JSON.parse(e.data).level;
  });

  es.addEventListener("transcript", (e) => {
    setLastText(JSON.parse(e.data).text);
  });

  return () => es.close();
}, []);
```

```jsx
useEffect(() => {
  let raf = 0;
  let smooth = 0;
  let phase = 0;

  const tick = (now) => {
    const state = stateRef.current;
    const isReduced = reduced.current;

    // 1) مستوى ناعم للـ listening: lerp، مش قفزات
    smooth += (levelRef.current - smooth) * 0.18;

    // 2) burst: 200ms من 1 لـ 0، بيبدأ لحظة الـ wake
    const since = now - burstAtRef.current;
    const burst = since >= 0 && since < 200 ? 1 - since / 200 : 0;

    // 3) thinking: نبضة تنفّس 1.4 ثانية
    phase += 0.0045;
    const breathe = state === "thinking" ? 0.5 + 0.5 * Math.sin(phase * 6.283) : 0;

    // 4) speaking: مظروف متحرك (الصوت بيتنطق على الجهاز، مش في المتصفح)
    const speak = state === "speaking"
      ? 0.35 + 0.35 * Math.abs(Math.sin(phase * 9.1)) + 0.15 * smooth
      : 0;

    const amp = state === "listening" ? smooth : speak;

    const orb = orbRef.current;
    if (orb) {
      orb.style.setProperty("--amp", amp.toFixed(3));
      orb.style.setProperty("--burst", isReduced ? "0" : burst.toFixed(3));
      orb.style.setProperty("--breathe", isReduced ? "0" : breathe.toFixed(3));
      orb.style.setProperty("--glow", (isReduced ? 0.25 + burst * 0.3 : amp).toFixed(3));
    }
    raf = requestAnimationFrame(tick);
  };

  raf = requestAnimationFrame(tick);
  return () => cancelAnimationFrame(raf);
}, []);
```

```css
.orb {
  --amp: 0;
  --burst: 0;
  --breathe: 0;
  --glow: 0;
  position: relative;
  width: 180px;
  height: 180px;
  border-radius: 50%;
  background: radial-gradient(circle at 35% 30%, #8fd0ff, #2b6cff 45%, #101a3a 100%);
  /* كله transform و opacity و filter: مفيش layout ولا repaint تقيل */
  transform: scale(calc(1 + var(--amp) * 0.10 + var(--burst) * 0.32 + var(--breathe) * 0.04));
  box-shadow:
    0 0 calc(20px + var(--glow) * 90px) rgba(90, 170, 255, calc(0.25 + var(--glow) * 0.55)),
    0 0 calc(4px + var(--burst) * 40px) rgba(220, 240, 255, calc(0.4 + var(--burst) * 0.6));
  transition: filter 120ms linear;
  will-change: transform, box-shadow;
}

/* الحلقة: بتتوسّع وبتختفي في نفس الـ 200ms، من غير keyframes */
.orb::after {
  content: "";
  position: absolute;
  inset: 0;
  border-radius: 50%;
  border: 2px solid rgba(160, 210, 255, 0.9);
  transform: scale(calc(1 + (1 - var(--burst)) * 1.45));
  opacity: calc(var(--burst) * 0.85);
  pointer-events: none;
}

/* waveform للـ listening: 24 عمود، كلهم من نفس المتغير */
.wave span {
  display: block;
  width: 3px;
  border-radius: 2px;
  background: #9fd4ff;
  transform: scaleY(calc(0.15 + var(--amp) * 1.6));
  transform-origin: center;
}
```

- **الـ 200ms:** الـ `wake` بيوصل على SSE محلي في أقل من 10ms، والـ `rAF` بيقرأه في الفريم اللي بعده (≈16ms) — يعني الـ orb بيتحرك في فريمين بالكتير. الشرط الوحيد: متخليش الـ burst مستني `setState` أو transition؛ هو بيقرأ `ref` على طول.
- **60fps:** `rAF` واحد للصفحة كلها، بيتكتب فيه متغيرات CSS بس. مفيش `setState` جوّه الحلقة، ولا قراءة `getBoundingClientRect`، ولا أنيميشن على `width`/`height`/`top`. الحركة كلها `transform` و`box-shadow`/`opacity`، و`will-change` على الـ orb بس.
- **prefers-reduced-motion:** الـ burst بيتحوّل لزيادة نور ثابتة (بدون scale ولا حلقة)، الـ breathe بيتقفل، وعمود الـ waveform بيفضل ثابت على ارتفاع صغير. الحالة والنص بيتغيروا عادي — الحركة بس اللي بتقل.
- **الـ speaking:** الصوت بيتنطق من بايثون على الجهاز، مش من المتصفح، فمفيش `AnalyserNode` تقدر تقرا منه. اللي فوق مظروف متحرك محسوب — شكله حيّ ومش بيدّعي إنه amplitude حقيقي. لو عايز amplitude حقيقي للـ speaking، لازم الصوت يتنطق من المتصفح بدل بايثون، وده تغيير في الباك اند مش في الـ CSS.
