# JARVIS: أكتر من خطوة في الطلب الواحد

## إيه اللي اتغير

- الموديل بقى يقدر يرد بخطة من خطوتين لأربع خطوات (`steps`)، مش أداة واحدة بس.
- كل خطوة بتعدي على نفس المسار القديم بالظبط: نفس `decide()`، نفس تأكيد الرسالة بنفس التوكن، ونفس الـ audit، بس مع رقم الخطوة ونتيجتها.
- خطوات auto بتتنفذ ورا بعض من غير سؤال.
- خطوة محتاجة تأكيد (زي إرسال رسالة) بتوقف الخطة، بتوريك النص بالظبط، وبعد «أيوه» بتكمل باقي الخطوات.
- خطوة never بترفض الطلب كله قبل ما أي خطوة تتنفذ.
- خطوة فاشلة بتوقف الخطة، وبتقول أنهي خطوة فشلت وإيه اللي ما اتنفذش.
- الرد اللي بتشوفه مكتوب من نتيجة الخطوات نفسها، مش من الموديل.
- الكتابة بعد فتح برنامج بتروح للبرنامج اللي اتفتح (`_LAST_OPENED_APP`)، مش للمتصفح.
- `POST /api/chat` زي ما هو، وزيادة `steps` و`plan_status` في الرد.

## الملفات

- جديد: `backend/jarvis/intelligence/steps.py` — اللوب نفسه ودالة نضيفة بتاخد الـ turn و dispatcher.
- جديد: `tests/test_steps.py` — 38 اختبار.
- معدل: `backend/jarvis/intelligence/assistant.py` — `steps` في `AssistantTurn` وتنضيف الخطوات.
- معدل: `backend/jarvis/intelligence/prompts.py` — الموديل بقى يعرف يرد بخطة، وبقى مكتوب فيه إن فتح البرنامج مش محتاج تأكيد (كان مكتوب العكس).
- معدل: `backend/jarvis/main.py` — `dispatch_step`، `_plan_answer`، `_resume_plan`، واستئناف الخطة بعد «أيوه».
- معدل: `README.md` — سطر عن الرد الجديد.

## النسخ والاختبارات

```powershell
Expand-Archive -Path "D:\Downloads\JARVIS-steps-0.11.2.zip" -DestinationPath "D:\Downloads\jarvis-steps" -Force
Copy-Item "D:\Downloads\jarvis-steps\*" "D:\JARVIS\" -Recurse -Force
cd D:\JARVIS
$env:PYTHONPATH = "D:\JARVIS\backend"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## تشغيل الباك إند من جديد

```powershell
cd D:\JARVIS
.\scripts\start-backend.ps1
```

## بدل الزيب: الباتش

```powershell
cd D:\JARVIS
git apply --check "D:\Downloads\jarvis-steps.patch"
git apply "D:\Downloads\jarvis-steps.patch"
```

## الاختبارات

- 393 اختبار: 391 ناجح.
- الاتنين اللي مش ناجحين مش من الشغل ده: `test_screen_clicker` و`test_screen_controls` بيفشلوا على لينكس بس (`ctypes.windll`)، وبيعدّوا على ويندوز.
- 38 اختبار جديد: خطوتين auto بالترتيب، خطوة auto وبعدها تأكيد بيوقف، خطوة never بترفض الكل، خطوة في النص فاشلة، والطلب القديم بأداة واحدة زي ما هو.

## حدود معروفة

- الصياغة اللي هي أصلاً أمر جهاز زي «افتح شات سارة وقولها هتأخر»: `jarvis/desktop/intents.py` بيلقطها قبل الموديل وبياخد الباقي كاسم شات. ده سلوك قديم، ومحتاج تعديل صغير في `intents.py` لو عايزه يتحول لخطة.
- الواجهة لسه مش بتقرا `steps`؛ الرد نصه عربي عادي فبيظهر زي الأول.
- الخطة المستنية التأكيد محفوظة في ذاكرة الباك إند، زي تأكيد الرسالة بالظبط.
