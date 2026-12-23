# إصلاح التوجيه و adb — ٢٣ ديسمبر ٢٠٢٦

ملفين جديدين، صفر تعديل على أي ملف موجود. التركيب: فكّ الـzip في جذر الـtree.

```
backend/jarvis/devices/arabic.py      (جديد)
backend/jarvis/android/adb_server.py  (جديد)
backend/jarvis/android/app_index.py   (جديد)
backend/jarvis/android/app_catalog.py (جديد)
backend/jarvis/android/browse.py      (جديد)
tests/test_devices_arabic.py          (جديد)
tests/test_adb_server.py              (جديد)
tests/test_app_index.py               (جديد)
tests/test_phone_browse.py            (جديد)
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

## ٤.١ أوصاف الأدوات (تنزل زي ما هي في `tool_schema.py` والـprompt)

المشكلة التانية اللي حصلت — «غيّر إعدادات البطارية» ردّ بحالة البطارية — سببها إن الموديل
كان شايف أداة قراءة بس. الوصف لازم يقول صريح إنها **بتغيّر** إعداد، وإن حالة البطارية مش رد.

```
android_stay_awake
  CHANGES a phone setting. Keeps the phone's screen on while it is charging
  (svc power stayon). Call it when he asks that the screen stop turning off.
  This is not a status read: never answer a "change the settings" request with
  the battery level or temperature.

android_doze_whitelist
  CHANGES a phone setting. Takes a package out of Doze so it keeps running with
  the screen off (dumpsys deviceidle whitelist +package). Requires the package name.

android_screen_timeout
  CHANGES a phone setting. Sets how long the screen stays on before it locks,
  from 30 seconds to 30 minutes (settings put system screen_off_timeout).
```

وسطر واحد في الـsystem prompt يحكم العائلة كلها:

```
The device word decides which tool family you may use. If the sentence names the
phone (تلفون، موبايل، أندرويد، جوال، هاتف), no TV tool may be called, and the
error must name the phone. If it names the TV (تلفزيون، شاشة، ريموت، قناة، LG),
no phone tool may be called.
```

## ٤.٢ فتح التطبيقات بالاسم العربي

«افتح واتساب» كان بيطابق الكلمة العربية على package id — والـid إنجليزي وفيه نقط —
فمالقاش حاجة، وطبع في الرد قايمة packages النظام. اتبنى على قايمة `pm list packages -3`
بتاعته هو (١٦١ package من ريلمي، ٢٣/١٢)، مش على قايمة عامة:

- **`app_catalog.py`**: ١٥٨ صف (package، الاسم، الأسماء العربية اللي بيقولها). كل تطبيق
  على تلفونه ليه صف ما عدا الـwebapps (مالهاش اسم يتقال). الأسماء العربية زي «واتساب»،
  «وتساب»، «فيس»، «انستا»، «تليجرام»، «يوتيوب ميوزيك»، «شات جي بي تي»، «كلود»، «ديب سيك»،
  «جيميناي»، «جيت هب»، «دبليو بي اس»، «بيكس ارت»، «كام سكانر»، «كاب كات»، «سوفا سكور»،
  «بريمير ليج»، «دوري الابطال»، «ببجي»، «فري فاير»، «لودو»، «انستا باي»، «الاهلي موبايل»،
  «الملاحظات»، «المنبه»، «ابتايم روبوت»، «سبيس ديسك»، «قفل الشاشة»، «النسخ الاحتياطي»،
  «اومني»، «مسك»، «اضواء»، «قرآن»، «كاري»، «تعلم انجليزي»، «العاب جماعية»، «بلياردو»…
- **ترتيب الحسم**: الـpackage id بالحرف (فأي حاجة على تلفونه بتشتغل حتى لو مش في الجدول)
  → الاسم في الجدول (بعد فكّ «ال» و«بال») → fuzzy بحد 0.74 → ambiguous لو نتيجتين قريبين.
- **«مش متثبت» ≠ «مش موجود»**: «زووم» → «Zoom مش متثبت على التلفون (بيدور على
  us.zoom.videomeetings)».
- **مفيش مطابقة خالص** → بيعرض التطبيقات اللي هو مثبتها **بأسمائها** (من الجدول)، أول ٢٥،
  مش packages النظام.

الفتح:

```python
full = adb.shell(serial, "pm", "list", "packages")        # للبحث
mine = adb.shell(serial, "pm", "list", "packages", "-3")  # للعرض وقت الرفض

resolution = resolve("واتساب", parse_package_list(full.stdout))
if resolution.status != "ok":
    return describe(resolution, parse_package_list(mine.stdout))

result = launch(adb, serial, resolution.package)
return describe(resolution)      # «فتحت WhatsApp (com.whatsapp).»
```

`launch` بيجرّب `monkey -p <pkg> -c android.intent.category.LAUNCHER 1` الأول، ولو
monkey قال «No activities found» أو abort، بيجيب الـactivity بـ
`cmd package resolve-activity --brief <pkg>` ويفتح بـ`am start -n <component>`.
والرد بيقول اسم الـpackage اللي اتفتح فعلاً.

**حد معروف:** الاسم المعروض جاي من الجدول مش من الـAPK. قراءة label من الجهاز محتاجة aapt
وسحب الـAPK، فالتطبيق اللي مش في الجدول بيتعرض بالـpackage id.

## ٤.٣ البحث وفتح صفحة على التلفون

«افتح البحث واكتب بلانت سيل وهات صوره» كان بينتهي بسكرين شوت: مفيش كتابة، فمفيش حاجة تتصور.
الكتابة العربية بـ`input text` هشّة من ناحيتين: كيبورد الجهاز، وترتيب RTL، والـcaret في
التطبيق. البحث أصلاً URL، فـ`browse.py` بيبني الرابط ويفتحه — مفيش كيبورد خالص.

| النوع | الرابط |
|---|---|
| web | `https://www.google.com/search?q=<query>` |
| images | نفس الرابط + `&tbm=isch` |
| youtube | `https://www.youtube.com/results?search_query=<query>` |
| maps | `https://www.google.com/maps/search/?api=1&query=<query>` |
| play | `https://play.google.com/store/search?q=<query>&c=apps` |

الفتح: `am start -a android.intent.action.VIEW -d '<url>'`، والرابط بيتلفّ في كوت واحد
للشل بتاع التلفون — `&` في رابط البحث لازم ما يشتغلش كـbackground على الجهاز.

```python
report = search_and_show(adb, serial, "بلانت سيل", kind="images", folder=SHOTS)
return describe(report)
# «فتحت صور عن «بلانت سيل» في com.android.chrome: https://www.google.com/search?q=...&tbm=isch.
#  والصورة 1080×2400 على /shots/phone-search-....png»
```

- بيستنى الصفحة (افتراضي ٢.٥ ثانية)، بعدها `exec-out screencap -p` (binary، مش نص).
- الصورة بتتحقق قبل ما تتسلّم: توقيع PNG + أبعاد من IHDR. لو رجع HTML أو رد فاضي،
  بيقول «الصورة ماجتش» ومش بيقدمها كصورة.
- الرابط لازم http/https — `file://` و`intent://` بيترفضوا قبل ما يوصلوا للتلفون.
- الرد بيقول الـURL والـapp اللي فتحه (`cmp=` من مخرجات am) — مش «تم».

**أدوات جديدة للتسجيل:** `phone_open_url`, `phone_search` (بـ`kind` = web/images/youtube/
maps/play).

## ٥. التحقق

```
python -m pytest tests/test_adb_server.py tests/test_devices_arabic.py tests/test_app_index.py -q
219 passed
```

الـ80 تست بيغطّوا: قايمة الأجهزة الحقيقية بتاعتك (السطرين)، فكّ الـprefixes، الحسم بالجهاز
الأقرب للفعل، ترجمة أخطاء adb، إن مفيش `shell=True` في أي مكان، إن الـserial بيتحط قبل `shell`
دايماً، حدود مهلة الشاشة، وقراءة الإعداد بعد التغيير.

## ٦. اللي مااتجربش

مفيش حاجة اتجربت على تلفون حقيقي. الـ80 تست بتشتغل على runner مزيّف (زي باقي تستات المشروع).
اللي محتاج تجربة على جهازك: هل التلفون بيقبل اتصال من سيرفر تاني على 5038 في نفس الوقت، وهل
`svc power stayon true` بيفضل شغال بعد restart (بيتحفظ في settings فالمفروض آه).
