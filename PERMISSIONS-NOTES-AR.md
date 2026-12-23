# JARVIS 0.15.0 — مفيش «أأكد؟» غير في الحالات الخطيرة

## اللي طلبته واللي اتعمل

«مش عايز يطلب مني تأكيد غير في الحالات الخطيره خالص». فالإرسال والروتين بقوا auto،
واللي فاضل في التأكيد هو اللي نتيجته مش باينة قبل ما تحصل.

| الحاجة | قبل | بعد |
| --- | --- | --- |
| `ابعت لأحمد: أنا جاي` | «هبعت لـ أحمد: ... — أأكد؟» | يبعت على طول، وبعدها «اتبعتت لـ أحمد: «أنا جاي»» |
| `routine_add` (احفظ روتين) | وقفة وتأكيد | بيتحفظ على طول |
| `routine_delete` (امسح روتين) | وقفة وتأكيد | بيتمسح على طول |
| `terminal_action` | تأكيد واحد + معاينة الأمر | زي ما هو، متغيّرش |
| `files.write_outside_roots` | تأكيد | زي ما هو |
| حذف / دفع / إعدادات النظام / تثبيت / إرسال جماعي / رد تلقائي | ممنوع | ممنوع، متغيّرش |

## اللي فضل شغال حوالين الإرسال (ده اللي بيخلي الـauto آمن)

- **بوابة التأكد من الشات هي اللي بتحمي، مش سؤال تاني.** `send_message` بيفتح الشات، وبيرفض
  إلا لو الهيدر طابق الاسم اللي قلته، وبيرمي `ChatNotVerified` **قبل** ما أي حرف يتكتب.
- **لو الشات مش متأكد منه:** الرد «مبعتتش حاجة: مش عارف أتأكد إن شات … هو اللي فتح، والرسالة ما
  اتكتبتش أصلاً»، وحالته `refused`، ومفيش أي إرسال. ده اتضاف له تست مخصوص.
- **سطر audit لكل إرسال:** `whatsapp_message_sent` (أو `whatsapp_message_unverified`)،
  و`whatsapp_send_refused` / `whatsapp_send_failed` في الحالتين التانيين. الـpreview اللي كان
  بيتكتب قبل التأكيد مش بيتكتب في مسار الـauto.
- **الرد بيقول بعت إيه لمين بعد ما يحصل**، من الكود مش من الموديل.

## البرومبت

قائمة الأدوات بتتبني من التيرز، فعلامة `[confirm]` اتشالت لوحدها من `whatsapp_send_message`
و`routine_add` و`routine_delete`. واتضاف سطر صريح في القواعد:

> A message and a routine are auto: send it, or save/delete it, then say what went where.
> Never ask «أأكد؟» and never say you are waiting for a yes.

والرفض بتاع الـnever لسه سطر واحد زي ما هو، وميزانية البرومبت لسه محترمة (4,670 من 4,736 حرف).

## الكود

- `security/permissions.py`: `whatsapp.send_message` و`routines.add` و`routines.delete` بقوا
  AUTO. `TIER_RULES[CONFIRM]` بقت «ask once, show exactly what will happen…» لأن التأكيد مش بس نص رسالة.
- `desktop/router.py`: الإرسال بقى في دالة واحدة `_send()` بينده عليها مسار الـauto ومسار التوكن.
  آلية التوكن (`_prepare_send` / `_confirm` / `cancel_send`) **لسه موجودة ومتجرّبة**: الراوتر بيسأل
  الـtier، فلو رجّعت `whatsapp.send_message` لـconfirm التأكيد الواحد بيرجع معاه، من غير أي تعديل تاني.
- `main.py`: `CONFIRM_TIER_TOOLS` بقت مشتقة من الحدود (`tier_for(permission_action(...))`) مش
  مكتوبة بالإيد، وبقت فاضية دلوقتي. مسار «خطوة تأكيد» في البلان لسه موجود لأول أداة ترجع confirm.
- `whatsapp/desktop.py`: `ChatNotVerified(WhatsAppError)` عشان الرفض يتقال بجملته الحقيقية.
- `routines/service.py`: التوثيق بقى يقول إن اللي بيوقف التشغيل هو الخطوة اللي بتسأل (أمر التيرمنال)،
  مش الرسالة.

## التستات

**801 تست** (كانوا 789 قبل التعديل). نفس الـ4 فشل اللي كانوا موجودين قبل أي حاجة في الشجرة دي
(وكلهم خاصين بويندوز: استيراد screen clicker، اسمين متشابهين في app launcher، وصوت إنجليزي) —
يعني مفيش فشل جديد.

اللي اتغير في التستات:
- `test_permission_tiers.py`: الإرسال والروتين auto، والـconfirm فاضل لكتابة ملف برة الفولدرات والإيميل، والـnever زي ما هو.
- `test_whatsapp_router.py`: الإرسال بيخرج على طول، سطر الـaudit، **تست إن الشات غير المتأكد بيرفض ومبيبعتش**،
  وتستات آلية التوكن لسه شغالة عن طريق تثبيت الـtier على confirm.
- `test_steps.py`: خطوة إرسال جوه بلان مبقتش توقف، ووقفة التأكيد اتجرّبت بتثبيت الـtier.
- `test_routines.py`: الرسالة جوه روتين بتخرج من غير وقفة، والوقفة اتجرّبت بأمر التيرمنال.
- `test_wiring_main.py` و`test_tool_wiring.py`: التيرز الجديدة، و`CONFIRM_TIER_TOOLS` فاضية، وإرسال في الشات بيقول بعت إيه لمين.

## الأوامر

اقفل الباك إند القديم الأول بـ Ctrl+C. الزيب مفيهوش فولدر غلاف، فبيفك على `D:\JARVIS` مباشرة:

```
cd /d D:\Downloads
powershell -NoProfile -Command "Expand-Archive -Force 'D:\Downloads\JARVIS-permissions-0.15.0.zip' 'D:\JARVIS'"
cd /d D:\JARVIS
set PYTHONPATH=D:\JARVIS\backend;D:\JARVIS\tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -t tests
.\scripts\start-backend.ps1
```

الفرونت مش بيتغير. اعمل Refresh للصفحة بس لو مفتوحة.

## البديل لو حبيت تستخدم git

الملف `changed.patch` جوه نفس الـzip. من جوه `D:\JARVIS`:

```
git apply --check "D:\Downloads\JARVIS-permissions-0.15.0\changed.patch"
git apply "D:\Downloads\JARVIS-permissions-0.15.0\changed.patch"
```

(الملفين `changed.patch` و`PERMISSIONS-NOTES-AR.md` لوحدهم مش محتاجين يتطبقوا على الريبو.)

## ملاحظتين

- **لو الصفحة فيها زرار تأكيد للإرسال** (زرار بيبعت `/api/whatsapp/send/confirm`)، الرسالة بقت بتخرج
  قبل ما توصله، فالزرار هيلاقي «مفيش رسالة مستنية تأكيد». الإرسال نفسه شغال والرد بيقول بعت إيه لمين.
  الراوتس التلاتة (`/send/preview` و`/send/confirm` و`/send/cancel`) لسه موجودة زي ما هي.
- **الروتين لسه بيتكرر** زي ما هو؛ اللي اتغير إن حفظه ومسحه مش بيسألوا. والخطوات جواه لسه بتتراجع
  بتيرها: أمر تيرمنال جواه لسه بيوقف ويستأذن، وأي حذف أو دفع جواه لسه مرفوض.
