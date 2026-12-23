# إصلاح التوجيه و adb — ٢٣ ديسمبر ٢٠٢٦

ملفين جديدين، صفر تعديل على أي ملف موجود. التركيب: فكّ الـzip في جذر الـtree.

```
backend/jarvis/devices/arabic.py      (جديد)
backend/jarvis/android/adb_server.py  (جديد)
tests/test_devices_arabic.py          (جديد)
tests/test_adb_server.py              (جديد)
```

## ١. ليه «اربط بالتلفون» راح للتلفزيون

الكلمة اللي انت كتبتها هي **بالتلفون** = «بال» + «تلفون». قائمة الكلمات في `devices/words.py`
بتطابق الكلمة كاملة، فـ«بالتلفون» مش بتساوي «تلفون» ولا «التلفون». والدليل إن إصلاح 0.28.4
مضطر يضيف «اربط بالهاتف» **كجملة كاملة** بدل ما يصلّح المطابقة نفسها — يعني أي كلمة تانية
بعد «بال» هتقع في نفس المشكلة: «بالتلفون»، «للموبايل»، «والجوال».

والجملة اللي طلعتلك — «العنوان مردّش خالص في الوقت المتاح (timeout)... غالبًا التلفزيون نايم» —
دي جملة `tv_pair` نفسها من إصلاح 0.27.1. يعني `tv_pair` هو اللي اشتغل.

`devices/arabic.py` بيحل ده من الأصل: بيفكّ «ال» و«بال» و«وال» و«لل» من أول الكلمة، وبيوحّد
(أ إ آ → ا، ى → ي، ة → ه، ويشيل التشكيل والتطويل)، وبعدها يطابق. النتيجة:

| الجملة | الجهاز |
|---|---|
| اربط بالتلفون | التلفون |
| اربط بالهاتف | التلفون |
| اربط الموبايل على التلفزيون | التلفون (أقرب للفعل) |
| اربط التلفزيون بالموبايل | التلفزيون |
| التلفزيون نايم | التلفزيون |
| افتح يوتيوب | مفيش جهاز |

والدالة `nearest_to_verb` بتحسم لما الجهازين مذكورين: الجهاز الملزوق بالفعل هو اللي بيفوز.

## ٢. ليه adb بيقول failed to authenticate

عندك نسختين adb: واحدة في `C:\platform-tools` (اللي انت شغّال بيها في الـCMD) وواحدة في
`vendor/platform-tools` جوّه جارفيس. الاتنين بيتكلموا مع نفس السيرفر على البورت **5037**.
لو النسختين مختلفين في الإصدار، عميل adb بيقفل سيرفر النسخة التانية ويبدأ واحد جديد
(`adb server version (41) doesn't match this client (40); killing...`)، وكل اتصال كان على
السيرفر القديم بيموت معاه — ومنهم اتصال التلفون الوايرلس. بعدها أول `connect` بيطلع
`failed to authenticate`، أو `no devices` والتلفون شغال قدامك.

وفيه سبب تاني لنفس الرسالة: لو جارفيس بيشتغل بمستخدم ويندوز مختلف، بيقرا `adbkey` تاني،
والتلفون بيرفض المفتاح الجديد. الحالتين ليهم نفس الحل: مفتاح واحد، وسيرفر واحد.

وكمان `adb devices` عندك بيرجّع سطرين لنفس التلفون:

```
192.168.1.2:5555                              device
adb-dc5336ea-WVKmUr._adb-tls-connect._tcp     device
```

ده اتصالين لنفس الجهاز، وده اللي خلّى `adb shell` يقول `more than one device/emulator`.

`android/adb_server.py` بيعمل تلات حاجات:

1. **سيرفر لوحده على 5038** (`ANDROID_ADB_SERVER_PORT`)، فمش بيقفل سيرفرك على 5037 ومش بيتخانق معاه.
   ولو 5038 نفسه مشغول، بيقول جملة واحدة بدل ما يفشل بغموض.
2. **اختيار جهاز واحد بالـserial**: المحفوظ عند جارفيس الأول، وبعدين لو فيه IP واحد وسط
   تكرارات mDNS بياخده، وبعدين لو فيه جهازين حقيقيين بيسأل بدل ما يخمّن.
3. **ترجمة كل خطأ لجملة**: `failed to authenticate` → «التلفون رفض مفتاح adb... Revoke USB
   debugging authorizations»؛ `no devices` → «مفيش تلفون متوصل»؛ `offline` → «الاتصال اتقطع».

وفيه كمان: `connect` ما بيصدّقش كلمة adb إنه اتصل — بيتأكد من `adb devices` إن الحالة `device`
(نفس درس 0.27.2).

## ٣. أدوات البطارية والشاشة

| الدالة | أمر adb | يعني إيه |
|---|---|---|
| `set_stay_awake(serial)` | `svc power stayon true` | الشاشة تفضل شغالة وانت شاحن |
| `whitelist_doze(serial, pkg)` | `dumpsys deviceidle whitelist +pkg` | التطبيق يفضل شغال والشاشة مقفولة |
| `set_screen_timeout(serial, ms)` | `settings put system screen_off_timeout ms` | مهلة قفل الشاشة (٣٠ ثانية → ٣٠ دقيقة) |
| `keep_awake(serial, pkg)` | التلاتة مع بعض + قراءة الإعداد للتأكيد | تقرير: إيه اللي اتنفذ وإيه اللي فشل |

`describe_keep_awake` ما بتقولش «تم» لوحدها: بتقول إيه اللي اتظبط، وبتقرا مهلة الشاشة من
التلفون نفسه بعد التغيير، وبتسمّي الخطوة اللي فشلت وسببها.

## ٤. التوصيل (٣ تعديلات صغيرة)

**أ. في `devices/words.py`** — بدل مطابقة الكلمة كاملة:

```python
from jarvis.devices.arabic import device_of, nearest_to_verb

status, matches = device_of(sentence)          # phone | tv | both | None
if status == "both":
    status = nearest_to_verb(sentence)          # الجهاز الأقرب للفعل
```

**ب. في `android/adb.py`** — استخدم العميل بدل ما تبني الأمر بنفسك:

```python
from jarvis.android.adb_server import Adb, find_adb

adb = Adb(find_adb(ROOT))                       # vendor/platform-tools الأول
selection = adb.select(preferred=saved_serial)
if selection.status != "ok":
    return describe_selection(selection)        # جملة واحدة، مفيش exception
out = adb.shell(selection.serial, "getprop", "ro.product.model")
```

**ج. في تسجيل الأدوات** (`tool_groups.py` / `tool_schema.py`) — الأدوات الجديدة:

```
android_stay_awake      الشاشة تفضل شغالة (svc power stayon)
android_doze_whitelist  التطبيق يخرج من Doze
android_screen_timeout  مهلة قفل الشاشة
```

وأوصافها في الـprompt تقول إنها بتغيّر إعدادات، عشان الموديل ما يردّش بحالة البطارية بدل ما ينفّذ.

## ٥. التحقق

```
python -m pytest tests/test_adb_server.py tests/test_devices_arabic.py -q
80 passed
```

الـ80 تست بيغطّوا: قايمة الأجهزة الحقيقية بتاعتك (السطرين)، فكّ الـprefixes، الحسم بالجهاز
الأقرب للفعل، ترجمة أخطاء adb، إن مفيش `shell=True` في أي مكان، إن الـserial بيتحط قبل `shell`
دايماً، حدود مهلة الشاشة، وقراءة الإعداد بعد التغيير.

## ٦. اللي مااتجربش

مفيش حاجة اتجربت على تلفون حقيقي. الـ80 تست بتشتغل على runner مزيّف (زي باقي تستات المشروع).
اللي محتاج تجربة على جهازك: هل التلفون بيقبل اتصال من سيرفر تاني على 5038 في نفس الوقت، وهل
`svc power stayon true` بيفضل شغال بعد restart (بيتحفظ في settings فالمفروض آه).
