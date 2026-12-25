"""What JARVIS says about the phone, written in code from what ADB answered.

The four connection states are said differently on purpose, because they need four
different things from him: a missing binary is a one-time setup step, "no device" is
a cable or a network, "unauthorized" is a tap on the phone, and "offline" is a
reconnect. A single "could not connect" would hide which one it is.
"""
from __future__ import annotations

from typing import Any

_STATE_AR = {
    "no_binary": (
        "مفيش adb على الجهاز. التطبيق بيشيل نسخته بنفسه في vendor/platform-tools، "
        "وشغل scripts\\fetch-platform-tools.ps1 مرة واحدة وهو بينزّلها."
    ),
    "no_device": (
        "adb موجود بس مش شايف أي موبايل. وصّل الكابل، أو لو بتشتغل واي فاي: "
        "Wireless debugging بيتقفل لما الموبايل يقفل شاشته، والبورت بيتغيّر لما يرجع. "
        "افتح الإعدادات ← خيارات المطورين وشغّل «Stay awake» (الشاشة تفضل صاحية أثناء "
        "الشحن)، وبعدها شوف سطر «IP address & Port» وقولي «وصل الموبايل <الرقم>»."
    ),
    "unauthorized": (
        "الموبايل متوصل بس لسه مش مسموح: هتلاقي على شاشته رسالة «Allow USB debugging?» - "
        "دوس Allow (وعلّم على Always allow) وبعدها قولي تاني."
    ),
    "offline": (
        "الموبايل ظاهر offline. افصل الكابل ووصّله تاني، أو لو واي فاي اعمل "
        "«اربط الموبايل» من جديد."
    ),
    "multiple_devices": "في أكتر من موبايل متوصل. سيب واحد بس.",
}

_STATE_EN = {
    "no_binary": (
        "There is no adb on this machine. JARVIS ships its own copy in vendor/platform-tools; "
        "run scripts\\fetch-platform-tools.ps1 once and it downloads it."
    ),
    "no_device": (
        "adb is there but sees no phone. Plug the cable in, or for wireless: wireless debugging "
        "drops when the phone locks its screen and the port changes when it comes back. Turn on "
        "Developer options - Stay awake (screen stays on while charging), then read the "
        "\"IP address & Port\" line and say \"connect the phone <number>\"."
    ),
    "unauthorized": (
        "The phone is connected but not allowed yet: it is showing \"Allow USB debugging?\" - "
        "tap Allow (and Always allow), then ask again."
    ),
    "offline": "The phone shows as offline. Replug the cable, or pair again over wireless.",
    "multiple_devices": "More than one phone is connected. Leave one.",
}


def _has_arabic(text: str) -> bool:
    """True when the text already speaks his language, so it can be shown as it is."""
    return any("\u0600" <= char <= "\u06FF" for char in str(text or ""))


def _detail(result: dict[str, Any]) -> dict[str, Any]:
    detail = result.get("detail")
    return dict(detail) if isinstance(detail, dict) else {}


def _reason_line(result: dict[str, Any], arabic: bool) -> str:
    reason = str(result.get("reason") or "")
    detail = _detail(result)
    message = str(result.get("message") or "").strip()

    table = _STATE_AR if arabic else _STATE_EN
    if reason in table:
        return table[reason]
    if reason == "needs_code":
        return PAIR_HELP_AR if arabic else PAIR_HELP_EN
    if reason == "pair_ok_no_connect":
        tried = detail.get("tried") or []
        ports = [str(item.get("port")) for item in tried if item.get("port")]
        mdns = detail.get("mdns_ports") or []
        if arabic:
            line = "الربط نجح، بس الاتصال نفسه ما قامش. "
            line += (
                "بورت الربط مش هو بورت الاتصال: على شاشة Wireless debugging فيه سطر "
                "«IP address & Port» برقم مختلف. اقراه وقولي: «وصل الموبايل <الرقم>»."
            )
            if ports:
                line += f" (جرّبت: {'، '.join(ports)})"
            if mdns:
                line += f" والموبايل بيعلن بورت {mdns[0]}، جرّبه الأول."
            return line
        line = "Pairing worked, but the connection did not come up. "
        line += ("The pairing port is not the connect port: on the Wireless debugging screen "
                 "there is an \"IP address & Port\" line with a different number. Read it and say "
                 "\"connect the phone <number>\".")
        if ports:
            line += f" (tried: {', '.join(ports)})"
        if mdns:
            line += f" The phone advertises port {mdns[0]}; try that first."
        return line
    if reason == "not_paired":
        if arabic:
            return (
                "الموبايل لسه مش مربوط بالواي فاي. افتح على الموبايل خيارات المطورين ← "
                "Wireless debugging ← Pair device with pairing code، وهتلاقي IP وبورت وكود 6 أرقام، "
                "واكتبهم في بانل الموبايل تحت (الكود بيخلص بسرعة، فاكتبه على طول)."
            )
        return (
            "The phone is not paired over wireless yet. On the phone: Developer options - "
            "Wireless debugging - Pair device with pairing code. It shows an IP, a port and a "
            "six-digit code; type them into the phone panel below straight away, because the code expires."
        )
    if reason in {"pair_failed", "code_rejected"}:
        if arabic:
            if reason == "code_rejected":
                return (
                    "الكود غلط أو صلاحيته خلصت. الكود بيتغير بسرعة: افتح شاشة "
                    "«Pair device with pairing code» على الموبايل تاني واكتب الكود الجديد على طول."
                )
            return f"الربط ما نجحش: {message or 'مفيش تفاصيل'}."
        return (
            "The pairing code was wrong or expired. It changes quickly: open \"Pair device with "
            "pairing code\" on the phone again and type the new code straight away."
            if reason == "code_rejected"
            else f"Pairing did not go through: {message or 'no details'}."
        )
    if reason == "not_found":
        close = detail.get("close") or []
        if arabic:
            if close:
                return "مش لاقي التطبيق ده على الموبايل. أقرب اللي عنده: " + "، ".join(str(item) for item in close[:6]) + "."
            return "مش لاقي التطبيق ده على الموبايل."
        if close:
            return "I could not find that app on the phone. Closest installed: " + ", ".join(str(item) for item in close[:6]) + "."
        return "I could not find that app on the phone."
    if reason == "not_launchable":
        package = str(detail.get("package") or "")
        if arabic:
            return f"{package} متسطب بس ملوش شاشة تفتح."
        return f"{package} is installed but has no screen to open."
    if reason in {"ringer_blocked", "bluetooth_blocked", "airplane_blocked", "clipboard_blocked"}:
        # The capability module wrote the reason in both languages, because only it
        # knows which Android wall this was.
        if arabic:
            return str(detail.get("blocked_ar") or "الأندرويد مش بيسمح بالحاجة دي من الـshell.")
        return str(detail.get("blocked_en") or "This Android build does not allow that from a shell.")
    if reason in {"unknown_key", "unknown_reading", "invalid_argument"}:
        return message or ("مش فاهم الطلب ده." if arabic else "I do not understand that request.")
    # adb's own messages are English; they never become the reply. The sentence is
    # ours, and adb's text stays in the detail for the log.
    if message and _has_arabic(message):
        return message
    if arabic:
        return "الموبايل ما نفذش الطلب ده. جرّب تاني، ولو كرر قولي «حالة الموبايل» وأنا أشوف الاتصال."
    return "The phone would not do that. Try again, and if it repeats say \"phone status\" so I can check the connection."


def describe(result: dict[str, Any], *, arabic: bool = True) -> str:
    """One answer for one phone command, from the result and nothing else."""
    status = str(result.get("status") or "")
    action = str(result.get("action") or "")
    detail = _detail(result)

    if status != "ok":
        # Some results already carry the sentence that was built from what happened
        # (the three settings, the search that could not open). Use it, then the
        # generic reason line for everything else.
        own = str(detail.get("sentence") or "")
        if action in {"android.search", "android.open_url"} and own:
            return own
        if action == "android.stay_awake":
            steps = detail.get("steps") or []
            names = {
                "stayon": ("الشاشة تفضل شغالة وانت شاحن", "the screen stays on while charging"),
                "doze": ("التطبيق مش هيتوقف في الـDoze", "the app is out of Doze"),
                "screen_timeout": ("مهلة قفل الشاشة", "the screen-off timeout"),
            }
            minutes = detail.get("screen_timeout_minutes")
            failed = [step for step in steps if not step.get("ok")]
            if arabic:
                line = "، و".join(names[str(step.get("step"))][0] for step in steps if step.get("ok"))
                line = (f"اتظبط: {line}." if line else "")
                if minutes:
                    line += f" مهلة الشاشة على الموبايل دلوقتي {minutes} دقيقة (اتأكدت من الإعداد نفسه)."
                for step in failed:
                    name = names.get(str(step.get("step")), ("الخطوة", ""))[0]
                    line += f" {name} ماحصلش: {step.get('detail') or step.get('reason') or 'خطأ من adb'}."
                return line.strip() or _reason_line(result, arabic)
            line = ", ".join(names[str(step.get("step"))][1] for step in steps if step.get("ok"))
            line = (f"Done: {line}." if line else "")
            if minutes:
                line += f" The screen-off timeout is now {minutes} minutes (read back)."
            for step in failed:
                name = names.get(str(step.get("step")), ("", "step"))[1]
                line += f" {name} did not happen: {step.get('detail') or step.get('reason') or 'adb error'}."
            return line.strip() or _reason_line(result, arabic)
        line = _reason_line(result, arabic)
        if action == "android.status" and detail.get("needs_connect_port"):
            tried = detail.get("tried_ports") or []
            if arabic:
                line = (
                    "الموبايل مربوط، بس مش متوصل دلوقتي. بورت الاتصال بيتغيّر لما تقفل "
                    "الواي فاي ديباجينج وتفتحه تاني: بص على سطر «IP address & Port» في شاشة "
                    "Wireless debugging وقولي «وصل الموبايل <الرقم>»."
                )
                if tried:
                    line += f" (جرّبت: {'، '.join(str(p) for p in tried)})"
            else:
                line = (
                    "The phone is paired but not connected. The connect port changes when wireless "
                    "debugging is turned off and on: read the \"IP address & Port\" line and say "
                    "\"connect the phone <number>\"."
                )
        if action == "android.status":
            devices = detail.get("devices") or []
            if devices and arabic:
                states = "، ".join(f"{item.get('model') or item.get('serial')}: {item.get('state')}" for item in devices[:3])
                line += f" (اللي شايفه: {states})"
            elif devices:
                states = ", ".join(f"{item.get('model') or item.get('serial')}: {item.get('state')}" for item in devices[:3])
                line += f" (I see: {states})"
        return line

    if action == "android.status":
        device = detail.get("device") or {}
        model = str(device.get("model") or detail.get("device_name") or "الموبايل")
        serial = str(device.get("serial") or "")
        transport = "واي فاي" if device.get("transport") == "wireless" else "كابل USB"
        if arabic:
            return f"{model} متوصل ب{transport} ({serial})، وجاهز للأوامر."
        return f"{model} is connected over {transport} ({serial}) and ready."

    if action == "android.connect":
        address = str(detail.get("address") or "")
        port = detail.get("connect_port")
        model = str(detail.get("model") or "")
        if arabic:
            return f"اتوصلت بالموبايل {model or ''} على {address} (بورت {port})، وجاهز للأوامر.".replace("  ", " ")
        return f"Connected to {model or 'the phone'} at {address} (port {port})."

    if action == "android.pair":
        if detail.get("forgotten"):
            if arabic:
                return "مسحت بيانات الموبايل. هحتاج تربطه تاني قبل أي أمر."
            return "Cleared the phone details. It needs pairing again before any command."
        address = str(detail.get("address") or "")
        model = str(detail.get("model") or "")
        if detail.get("connected"):
            if arabic:
                return f"اتربط الموبايل {model or ''} على {address} واتوصل، وجاهز للأوامر.".replace("  ", " ")
            return f"Paired and connected to {model or 'the phone'} at {address}.".replace("  ", " ")
        if arabic:
            return (
                "الربط نجح، بس الاتصال نفسه لسه ما قامش. بورت الربط مش هو بورت الاتصال: "
                "على شاشة Wireless debugging فيه سطر «IP address & Port» برقم مختلف. "
                "اقراه وقولي «وصل الموبايل <الرقم>»."
            )
        return (
            "Pairing worked, but the connection did not come up. The pairing port is not the "
            "connect port: read the \"IP address & Port\" line on the Wireless debugging screen "
            "and say \"connect the phone <number>\"."
        )

    if action == "android.app":
        package = str(detail.get("package") or "")
        name = str(detail.get("name") or package)
        if arabic:
            return f"فتحت {name} على الموبايل ({package})."
        return f"Opened {name} on the phone ({package})."

    if action == "android.input":
        gesture = str(detail.get("gesture") or "")
        if gesture == "tap":
            if arabic:
                return f"دوست على ({detail.get('x')}, {detail.get('y')}) على شاشة الموبايل."
            return f"Tapped ({detail.get('x')}, {detail.get('y')}) on the phone."
        if gesture == "swipe":
            points = detail.get("points") or []
            joined = ", ".join(str(item) for item in points)
            if arabic:
                return f"سحبت على الموبايل من ({joined}) في {detail.get('duration_ms')} مللي ثانية."
            return f"Swiped on the phone through ({joined}) in {detail.get('duration_ms')} ms."
        if gesture == "type":
            if arabic:
                return f"كتبت {detail.get('chars')} حرف على الموبايل."
            return f"Typed {detail.get('chars')} characters on the phone."
        key = str(detail.get("key") or "")
        names_ar = {
            "back": "رجوع", "home": "الرئيسية", "recents": "التطبيقات المفتوحة",
            "lock": "قفل", "wake": "صحّيت الشاشة", "play": "تشغيل", "pause": "وقف مؤقت",
            "next": "التالي", "previous": "السابق", "stop": "وقف",
        }
        if arabic:
            return f"دست {names_ar.get(key, key)} على الموبايل."
        return f"Pressed {key} on the phone."

    if action == "android.screenshot":
        path = str(detail.get("path") or "")
        size = int(detail.get("bytes") or 0)
        if arabic:
            return f"خدت سكرين شوت من الموبايل وحفظته: {path} ({size // 1024} كيلوبايت)."
        return f"Took a screenshot from the phone: {path} ({size // 1024} KB)."

    if action == "android.app_manage":
        return _describe_app_manage(detail, arabic)

    if action == "android.settings":
        return _describe_setting(detail, arabic)

    if action == "android.stay_awake":
        steps = detail.get("steps") or []
        off = bool(detail.get("off"))
        minutes = detail.get("screen_timeout_minutes")
        names_ar = {
            "stayon": "الشاشة تفضل شغالة وانت شاحن",
            "doze": "التطبيق مش هيتوقف في الـDoze",
            "screen_timeout": "مهلة قفل الشاشة",
        }
        names_en = {
            "stayon": "the screen stays on while charging",
            "doze": "the app is out of Doze",
            "screen_timeout": "the screen-off timeout",
        }
        if off:
            return ("قفلت الإبقاء على الشاشة: الموبايل هيرجع يقفل شاشته عادي."
                    if arabic else "Turned stay-awake off; the phone locks its screen as usual.")
        names = names_ar if arabic else names_en
        done = [names.get(str(step.get("step")), "") for step in steps if step.get("ok")]
        done = [item for item in done if item]
        failed = [step for step in steps if not step.get("ok")]
        if arabic:
            line = ("اتظبط: " + "، و".join(done) + ".") if done else ""
            if minutes:
                line += f" مهلة الشاشة على الموبايل دلوقتي {minutes} دقيقة (اتأكدت من الإعداد نفسه)."
            for step in failed:
                name = names_ar.get(str(step.get("step")), str(step.get("step")))
                line += f" {name} ماحصلش: {step.get('detail') or step.get('reason') or 'خطأ من adb'}."
            return line.strip() or "مفيش أي تغيير اتنفذ."
        line = ("Done: " + ", ".join(done) + ".") if done else ""
        if minutes:
            line += f" The screen-off timeout on the phone is now {minutes} minutes (read back)."
        for step in failed:
            name = names_en.get(str(step.get("step")), str(step.get("step")))
            line += f" {name} did not happen: {step.get('detail') or step.get('reason') or 'adb error'}."
        return line.strip() or "Nothing changed."

    if action == "android.doze_whitelist":
        package = str(detail.get("package") or "")
        if detail.get("whitelisted"):
            return (f"خرجت {package} من Doze: هيفضل شغال والشاشة مقفولة."
                    if arabic else f"{package} is out of Doze and keeps running with the screen off.")
        return (f"رجّعت {package} لـDoze." if arabic else f"{package} is back in Doze.")

    if action == "android.screen_timeout":
        minutes = detail.get("minutes")
        return (f"مهلة قفل الشاشة بقت {minutes} دقيقة." if arabic
                else f"The screen-off timeout is now {minutes} minutes.")

    if action in {"android.search", "android.open_url"}:
        sentence = str(detail.get("sentence") or "")
        if sentence:
            return sentence
        url = str(detail.get("url") or "")
        handler = str(detail.get("handler") or "")
        where = f" في {handler}" if handler else ""
        return (f"فتحت {url}{where}." if arabic else f"Opened {url}{where}.")

    if action == "android.browser":
        query = str(detail.get("query") or "")
        url = str(detail.get("url") or "")
        if arabic:
            if query and url.startswith("https://www.google.com/search"):
                return f"فتحت متصفح الموبايل على بحث جوجل عن «{query}»."
            return f"فتحت متصفح الموبايل على {url}."
        return f"Opened the phone browser on {url}."

    if action == "android.dial":
        number = str(detail.get("number") or "")
        if arabic:
            return (
                f"فتحت لوحة الأرقام على {number}. الاتصال نفسه لسه ما اتعملش: "
                "دوس زرار الاتصال على شاشة الموبايل."
            )
        return (f"Opened the dialer with {number}. The call is not placed: press the call button "
                "on the phone.")

    if action == "android.whatsapp":
        who = str(detail.get("target") or "")
        words = str(detail.get("text") or "")
        if arabic:
            line = f"فتحت شات واتساب مع {who} على الموبايل"
            line += f"، والكلام مكتوب جوه: «{words}»." if words else "."
            line += " مش دُست إرسال: راجعه ودوس إرسال من الشاشة."
            return line
        line = f"Opened the WhatsApp chat with {who} on the phone"
        line += f", with the text ready: \"{words}\"." if words else "."
        return line + " I did not press send; check it and press send on the screen."

    if action == "android.files":
        return _describe_files(detail, arabic)

    if action == "android.record":
        return _describe_record(detail, arabic)

    if action == "android.clipboard":
        words = str(detail.get("text") or "")
        if detail.get("action") == "write":
            return (f"كتبت {detail.get('chars')} حرف في كليبورد الموبايل." if arabic
                    else f"Put {detail.get('chars')} characters on the phone clipboard.")
        if arabic:
            return f"كليبورد الموبايل فيه: {words[:400]}" if words else "كليبورد الموبايل فاضي."
        return f"The phone clipboard holds: {words[:400]}" if words else "The phone clipboard is empty."

    if action == "android.read":
        reading = str(detail.get("reading") or "")
        if reading == "battery":
            level = detail.get("level")
            status_text = str(detail.get("status") or "")
            status_ar = {"charging": "وبيشحن", "discharging": "وبيفرغ", "full": "ومشحون",
                         "not charging": "ومش بيشحن"}.get(status_text, status_text)
            temp = detail.get("temperature_c")
            if arabic:
                line = f"بطارية الموبايل {level}%" + (f" {status_ar}" if status_ar else "")
                if temp is not None:
                    line += f"، وحرارتها {temp}°"
                return line + "."
            line = f"Phone battery is {level}%" + (f" ({status_text})" if status_text else "")
            if temp is not None:
                line += f", {temp}C"
            return line + "."
        if reading == "notifications":
            items = detail.get("notifications") or []
            if not items:
                return "مفيش إشعارات على الموبايل دلوقتي." if arabic else "No notifications on the phone right now."
            lines = [f"إشعارات الموبايل ({len(items)}):" if arabic else f"Phone notifications ({len(items)}):"]
            for item in items:
                package = str(item.get("package") or "")
                title = str(item.get("title") or "")
                body = str(item.get("text") or "")
                piece = f"- {package}: {title}" + (f" - {body}" if body else "")
                lines.append(piece[:220])
            return "\n".join(lines)
        if reading == "screen":
            if arabic:
                return f"شاشة الموبايل {detail.get('width')}×{detail.get('height')} بكسل."
            return f"The phone screen is {detail.get('width')}x{detail.get('height')} pixels."

    if arabic:
        return "تم."
    return "Done."


def _describe_app_manage(detail: dict[str, Any], arabic: bool) -> str:
    what = str(detail.get("action") or "")
    package = str(detail.get("package") or "")
    if what == "list":
        count = detail.get("count")
        if arabic:
            return f"على الموبايل {count} تطبيق من اللي انت مسطبهم بنفسك."
        return f"The phone has {count} third-party apps."
    if what == "stop":
        return (f"قفلت {package} بالقوة على الموبايل." if arabic
                else f"Force-stopped {package} on the phone.")
    if what == "install":
        name = str(detail.get("name") or "")
        return (f"سطّبت {name} على الموبايل." if arabic else f"Installed {name} on the phone.")
    if what == "uninstall":
        return (f"شلت {package} من الموبايل." if arabic
                else f"Uninstalled {package} from the phone.")
    return "تم على الموبايل." if arabic else "Done on the phone."


def _describe_setting(detail: dict[str, Any], arabic: bool) -> str:
    what = str(detail.get("action") or "")
    if what == "brightness":
        value = detail.get("brightness")
        if arabic:
            return ("خليت السطوع تلقائي على الموبايل." if value == "auto"
                    else f"خليت سطوع الموبايل {value}.")
        return f"Phone brightness set to {value}."
    if what == "volume":
        stream = str(detail.get("stream") or "music")
        level = detail.get("level")
        names_ar = {"music": "الموسيقى", "ring": "الرنين", "notification": "الإشعارات", "alarm": "المنبه"}
        if arabic:
            return f"خليت صوت {names_ar.get(stream, stream)} على الموبايل {level}."
        return f"Phone {stream} volume set to {level}."
    if what == "ringer":
        mode = str(detail.get("ringer") or "")
        names_ar = {"normal": "عادي", "vibrate": "اهتزاز", "silent": "صامت"}
        if arabic:
            return f"خليت نمط الرنين على الموبايل {names_ar.get(mode, mode)}."
        return f"Phone ringer set to {mode}."
    if what in {"wifi", "bluetooth", "airplane"}:
        state = str(detail.get("state") or "")
        names_ar = {"wifi": "الواي فاي", "bluetooth": "البلوتوث", "airplane": "وضع الطيران"}
        if arabic:
            return f"{'شغلت' if state == 'on' else 'قفلت'} {names_ar.get(what, what)} على الموبايل."
        return f"{what} turned {state} on the phone."
    if what == "open":
        screen = str(detail.get("screen") or "settings")
        return (f"فتحت شاشة {screen} في إعدادات الموبايل." if arabic
                else f"Opened the {screen} settings screen on the phone.")
    return "تم على الموبايل." if arabic else "Done on the phone."


def _describe_files(detail: dict[str, Any], arabic: bool) -> str:
    what = str(detail.get("action") or "")
    if what == "push":
        name = str(detail.get("name") or "")
        to = str(detail.get("to") or "")
        return (f"نقلت {name} للموبايل في {to}." if arabic
                else f"Pushed {name} to the phone at {to}.")
    if what == "pull":
        name = str(detail.get("name") or "")
        to = str(detail.get("to") or "")
        return (f"نزّلت {name} من الموبايل وحفظته: {to}." if arabic
                else f"Pulled {name} from the phone to {to}.")
    if what == "list":
        entries = detail.get("entries") or []
        path = str(detail.get("path") or "")
        if not entries:
            return f"مفيش ملفات في {path}." if arabic else f"No files in {path}."
        lines = [f"في {path} ({len(entries)}):" if arabic else f"In {path} ({len(entries)}):"]
        for item in entries[:15]:
            lines.append(f"- {item.get('name')} ({item.get('size')})")
        return "\n".join(lines)
    return "تم على الموبايل." if arabic else "Done on the phone."


def _describe_record(detail: dict[str, Any], arabic: bool) -> str:
    if detail.get("action") == "stop":
        local = str(detail.get("local") or "")
        return (f"وقفت التسجيل ونزّلت الفيديو: {local}." if arabic
                else f"Stopped recording and pulled the video to {local}.")
    seconds = detail.get("seconds")
    if arabic:
        return (f"بدأت أسجل شاشة الموبايل (لحد {seconds} ثانية). قولي «وقف تسجيل الموبايل» "
                "وأنا أوقف وأنزّل الفيديو.")
    return (f"Recording the phone screen (up to {seconds} seconds). Say \"stop recording\" and I "
            "will stop and pull the video.")


PAIR_HELP_AR = (
    "على الموبايل: الإعدادات ← خيارات المطورين ← Wireless debugging ← «Pair device with pairing code». "
    "هتلاقي IP وبورت وكود 6 أرقام. اكتبهم هنا على طول، لأن الكود بيخلص في أقل من دقيقة. "
    "بعد الربط محتاج بورت تاني: سطر «IP address & Port» في شاشة Wireless debugging نفسها، "
    "وهو غير بورت الربط. اكتبه في خانة «بورت الاتصال» ودوس «وصل»."
)
PAIR_HELP_EN = (
    "On the phone: Settings - Developer options - Wireless debugging - \"Pair device with pairing code\". "
    "It shows an IP, a port and a six-digit code. Type them here straight away: the code expires in under "
    "a minute. Then the connection needs a second port, the \"IP address & Port\" line on the Wireless "
    "debugging screen itself, which is not the pairing port: type it in the connect-port box and press connect."
)


def pair_help(*, arabic: bool = True) -> str:
    return PAIR_HELP_AR if arabic else PAIR_HELP_EN
