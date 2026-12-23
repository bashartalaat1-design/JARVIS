# JARVIS 0.13.0 — توصيل الأدوات اللي كانت بترد «الأداة دي في البانل، ولسه مش موصولة بالشات»

## المشكلة اللي اتصلحت
الشات كان بيعلن عن أدوات في `ToolName` والبرومبت، والـdispatcher مش عنده فرع ليها، فأي واحدة فيهم كانت بترجع
`not_executed` والرد يطلع «الأداة دي موجودة في البانل تحت، ولسه مش موصولة بالشات».

الأدوات اللي كانت واقعة في المشكلة (اتأكدت من الكود نفسه مش من الوصف): `web_search`, `web_research`,
`file_search`, `file_read`, `screen_capture`, `screen_analyze`, `screen_elements`, و`terminal_action`
(دي كمان كانت معلنة وواقعة في نفس الفرع). `notifications_recent` كان متوصل بالفعل من مسار الديسكتوب.

## إيه اللي بقى بيحصل
- `web_search`: بيدور على النت بـ`WebSearchService`، والرد فيه عدد النتايج والعنوان والرابط لكل واحدة.
- `web_research`: بيدور ويقرا أول الصفحات ويجيب إجابة + المصادر مرقّمة. لو الموديل اللي بيلخص مش شغال،
  بيرجع النتايج والروابط ويقول إن الموديل مش متاح، مش يفشل الطلب كله.
- `file_search`: على الفولدرات المصرح بيها بس. بيدور بالاسم وباللي مكتوب جوه الملف، ولو ملقاش، بيدور بالاسم
  لوحده (عشان الملفات اللي مش بتتقرا زي الصور والزيب).
- `file_read`: بيقرا ملف واحد جوه الفولدرات المصرح بيها، وأي مسار برة الفولدرات بيترفض برسالة واضحة
  (وبيقول الفولدرات المصرح بيها إيه).
- `screen_capture`: بياخد سكرين شوت ويرجعها في `action.detail.image_base64` (مفيش كتابة على الديسك، زي ما
  `capture.py` متصمم).
- `screen_analyze`: بياخد سكرين شوت ويوصفها بموديل الرؤية المحلي.
- `screen_elements`: بيقرا عناصر النافذة اللي قدام، قراءة بس، من غير أي ضغط.
- `terminal_action`: بيعرض الأمر بالظبط ويستنى «أيوه»، وبعدين ينفّذ نفس `preview` token اللي البانل بيستخدمه.
  «لأ» بيلغي الـtoken من غير تنفيذ. الأمر برة القائمة المسموحة بيترفض.
- لو حاجة مش موجودة على الجهاز (موديل الرؤية، Tesseract، النت)، الرد بيقول القطعة الناقصة وإيه اللي لسه شغال،
  مش «مش موصولة».
- كل أداة بتكتب سطر audit بنفس اسم الحدث اللي مسار البانل بيكتبه، والرد بيتكتب بالكود من النتيجة (عربي/إنجليزي
  حسب لغتك)، بنفس شكل ردود الماوس والكيبورد.
- الأدوات دي شغالة كخطوات في البلان (`steps`) وكمان جوه الروتين، لأنها كلها بتعدي على نفس `dispatch_step`
  ونفس طبقة الصلاحيات (`TOOL_PERMISSION` في `steps.py`).

## الحماية من التكرار
`main.py` فيه دلوقتي `TOOL_HANDLERS`: صف واحد لكل أداة معلنة، بيودّي على الدالة اللي بتنفّذها.
`tests/test_tool_wiring.py` بيلف على `ToolName` من `assistant.py` ويفشل لو أي قيمة غير `none` مش عندها صف،
وكمان بينفّذ كل أداة عبر الـdispatcher الحقيقي ويتأكد إن ولا واحدة بترجع `not_executed` ولا رد «مش موصولة».
يعني أداة جديدة مش هتتعرف في البرومبت من غير handler تاني.

## التستات
- `tests/test_tool_wiring.py` جديد: 22 تست.
- الإجمالي: 712 تست (كان 690 قبل التغيير).
- على اللينكس اللي شغّلت عليه: 709 نجحوا، و3 مش ناجحين وكلهم حاجات ويندوز مش من التغيير ده:
  تستين في `test_app_launcher` محتاجين Start Menu فيه `Photos` و`Photos Legacy`،
  و`test_screen_clicker` مستورد `ctypes.windll` (مش موجود على لينكس). التلاتة كانوا فاشلين قبل التغيير برضه.
  على ويندوز المتوقع 712 من 712.

## الأوامر

```
cd /d D:\Downloads
powershell -NoProfile -Command "Expand-Archive -Force 'D:\Downloads\JARVIS-tools-wiring-0.13.0.zip' 'D:\Downloads\JARVIS-tools-wiring-0.13.0'"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\backend\jarvis\main.py" "D:\JARVIS\backend\jarvis\main.py"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\backend\jarvis\intelligence\steps.py" "D:\JARVIS\backend\jarvis\intelligence\steps.py"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\backend\jarvis\intelligence\prompts.py" "D:\JARVIS\backend\jarvis\intelligence\prompts.py"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\tests\test_tool_wiring.py" "D:\JARVIS\tests\test_tool_wiring.py"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\tests\test_assistant.py" "D:\JARVIS\tests\test_assistant.py"
copy /Y "D:\Downloads\JARVIS-tools-wiring-0.13.0\tests\test_steps.py" "D:\JARVIS\tests\test_steps.py"
set PYTHONPATH=D:\JARVIS\backend;D:\JARVIS\tests
cd /d D:\JARVIS
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -t tests
.\scripts\start-backend.ps1
```

اقفل الباك إند القديم بـ Ctrl+C قبل الريستارت (الملفات بتتقرا وقت التشغيل، و`--reload` بياخد التغيير لوحده
بس الريستارت أضمن). الفروت إند مش متغير، مش محتاج تعيد تشغيله.

## البديل لو حبيت تستخدم git
الملف `changed.patch` جوه نفس الـzip. من جوه `D:\JARVIS`:

```
git apply --check "D:\Downloads\JARVIS-tools-wiring-0.13.0\changed.patch"
git apply "D:\Downloads\JARVIS-tools-wiring-0.13.0\changed.patch"
```
