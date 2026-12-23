# JARVIS — الواجهة بقت مربوطة بالمستمع الجديد (wake word)

نسخة الواجهة `0.12.0` على نفس اللي في الريبو. الواجهة مبقتش تفتح الميك من المتصفح خالص: الـ listener اللي في الباك اند هو اللي ماسك الميك، والواجهة بتشغّله وتسمع أحداثه.

## الملفات اللي اتغيرت

| الملف | إيه اللي فيه |
| --- | --- |
| `frontend/src/hud/useWakeListener.ts` | **جديد.** بيعمل `POST /api/voice/listen/start` أول ما الصفحة تفتح (من غير أي كليك)، بيفتح `EventSource` على `/api/voice/listen/events`، وبيحوّل `state` / `wake` / `level` / `transcript` لـ refs. لو الاتصال وقع بيقفل الـ socket بنفسه ويرجع بـ backoff (0.7 → 1.5 → 3 → 6 → 10 ثانية) وبيرجّع الحالة لـ `off` لحد ما يرجع، وبعد الرجوع بيبعت `start` تاني. الزرار بيفتح/يقفل المستمع وبيتخزن الاختيار في `localStorage` على مفتاح `jarvis.wakeMic`، والاختيار بيتطبّق في الاتجاهين عند التحميل. لو `start` رجّع 503 بيطلّع `detail.missing` و`last_error` زي ما هما في الشريط الأحمر. |
| `frontend/src/hud/VoiceCore.tsx` | الـ orb. بقى بياخد `signals` (مستوى الصوت ووقت الـ wake) وبيقود **loop واحد** بـ `requestAnimationFrame`: lerp على الـ level، بَرسِت 200ms، حلقة واحدة بتتوسّع 620ms، نبضة تنفّس للـ thinking، ومظروف للـ speaking. مفيش `setState` جوّه اللوب، ومفيش قراءة layout، كله CSS variables على `transform` و`opacity` و`box-shadow`. أضفت الـ waveform (24 عمود) وحالات `off` و`error` و`starting`. |
| `frontend/src/App.tsx` | ربط الهوك بالـ orb: الحالة بقت من الـ SSE، ولسه الـ TALK وطلب النص بياخدوا الأولوية لأنهم فعل مباشر منك. زرار `MIC ON / MIC OFF` جانب TALK، سطر «Heard: …» لآخر نص اتسمع، والشريط الأحمر بتاع الخطأ + أسماء الباكدجات الناقصة. |
| `frontend/src/styles.css` | الـ CSS الجديد: `--amp` / `--flash` / `--breathe` / `--glow`، الـ bloom والحلقة، الـ waveform، ألوان `off` و`error`، ستايل زرار الميك، وإضافة `prefers-reduced-motion` (البَرسِت والحركة بيتقفلوا، الحالة والنص بيفضلوا بيتغيروا). |

مفيش أي ملف تاني اتلمس. الـ `package.json` و`package-lock.json` و`useMicrophone.ts` و`Panel.tsx` زي ما هما بالحرف.

## التركيب

```powershell
Expand-Archive -Path D:\Downloads\JARVIS-wake-word-ui-0.12.0.zip -DestinationPath D:\Downloads\jarvis-wake-ui -Force
Copy-Item D:\Downloads\jarvis-wake-ui\frontend\* D:\JARVIS\frontend\ -Recurse -Force
```

وبعدين أعِد تشغيل الفايف (لو شغال: `Ctrl+C` الأول):

```powershell
cd D:\JARVIS\frontend
npm run dev
```

مش محتاج `npm install` ومش محتاج تعيد بناء الباك اند. لو الباك اند مش شغال، الصفحة هتقولك `The JARVIS backend is not answering on 127.0.0.1:8765.` والـ orb هيفضل `CORE OFFLINE`.

## الحالات على الـ orb

| الحالة | الشكل |
| --- | --- |
| `idle` | نور خفيف بيتنفّس بالراحة، من غير waveform. |
| `listening` | الـ waveform بيتحرك من `level` الحقيقي (0..1، ~12 في الثانية)، متظبّط بـ lerp. |
| `wake` | لحظة «hey jarvis»: bloom + scale flash في 200ms + حلقة واحدة بتتوسّع، وبعدها يستقر على الـ listening. |
| `thinking` | نبضة تنفّس 1.4 ثانية، من غير waveform. |
| `speaking` | مظروف متحرك مركّب من شلال موجات + الـ waveform شغال. |
| `off` | المستمع مقفول من الزرار: نور رمادي ساكن. |
| `error` | رمادي مايل للأحمر + `last_error` و`missing` في شريط أحمر تحت. |

## اللي اتأكدت منه فعلاً

شغّلت الواجهة في Chrome حقيقي (headless، Linux) على باك اند وهمي بيتكلم نفس عقد الـ SSE بالظبط، وقِست الآتي:

- الميك بيبدأ من غير كليك: `POST /start` اتبعت مرة واحدة عند التحميل.
- الـ burst: من لحظة ما حدث `wake` يوصل لأول فريم فيه `--flash` كان **22–36 مللي** (الشرط 200).
- الـ SSE وقع والمستمع شغال → الـ orb رجع `MIC OFF` في أقل من ثانية ونص، مش فضل معلّق في thinking. ولما الاتصال رجع، الـ `start` اتبعت تاني والحالة رجعت `IDLE`.
- الاختيار متخزّن: بعد ما قفلت الميك وعملت reload، مفيش `start` اتبعت والزرار فضل `Mic off`.
- `prefers-reduced-motion`: البَرسِت `display: none`، الـ waveform واقف، والحالة والنص بيتغيروا عادي.
- TALK، اللغة، Auto voice، مربع النص، Send، Plan task — كلهم موجودين وزي ما هم، ومفيش errors في الـ console غير اللي جبتها أنا عمدًا (قطعت الـ SSE).

## اللي متأكدش منه (محتاج تشغيل عندك)

- ميك حقيقي ولا openWakeWord ولا faster-whisper — كل اللي فوق بمستمع وهمي. أول تشغيل حقيقي هو اللي هيقول الميك اللي `sounddevice` شايفه.
- الـ SSE من `http://127.0.0.1:5173` (الـ dev server) للباك اند: أنا اختبرت same-origin. الملاحظات بتقول CORS مسموح لـ 5173 على GET وPOST، فالمفروض يشتغل، بس ده أول حاجة تبص عليها لو الـ orb فضل `MIC OFF` والـ console فيه CORS.
- الـ 60fps على جهازك بالظبط. اللوب مكتوب بحيث ميكونش فيه layout ولا setState، بس مش مقيس على كارتك.
- صوت الـ speaking: **الصوت بيتنطق من بايثون على الجهاز، مش من المتصفح**، فمفيش `AnalyserNode` تقرأ منه. اللي في الـ orb مظروف محسوب بشكل مقنع، مش amplitude حقيقي. لو عايزه حقيقي، لازم الصوت يتنطق من المتصفح.

## حاجتين صغيرين لازم تعرفهم

1. **زرار TALK لسه بيفتح ميك المتصفح** (Web Speech) زي ما كان بالظبط، لأنك قلت متبوّظش اللي شغال. يعني لو المستمع شغال وضغطت TALK، الاتنين هيحاولوا ياخدوا نفس الميك. ويندوز عادةً بيشارك، بس لو طلعت مشكلة اقفل زرار `MIC ON` الأول وبعدين اضغط TALK.
2. **صلّحت باج قديم في الطريق:** `.core-haze` (الهالة حوالين الـ orb) كانت بتطلع بره الصندوق بتاعها وبتبلع الكليك على صف الأزرار اللي تحتها — يعني حتى زرار TALK كان ممكن ميتضغطش من نصه العلوي. ضفت `pointer-events: none` على `.core`. الشكل زي ما هو بالحرف، بس الكليك بقى يوصل.

## الصور

`jarvis-state-idle.png` / `-listening` / `-wake-burst` / `-thinking` / `-speaking` / `-mic-off` / `-mic-error` — كلها من نفس التشغيل اللي فوق (1440×900).
