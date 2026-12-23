"""What JARVIS says about the television, written in code from what the TV answered.

The reply is not the model's: a small model mangles Arabic and, worse, would say
"done" when the TV said no. Every line here is built from the result the service
actually got, and the two pairing failures say the one thing he needs to know -
the prompt was on the screen, it lasts about thirty seconds, and the next attempt
is his to start.
"""
from __future__ import annotations

from typing import Any

# The TV's own state names, in his words.
_POWER_AR = {
    "active": "شغال",
    "screen off": "شغال والشاشة مقفولة",
    "active standby": "في وضع الاستعداد",
    "suspend": "في وضع الاستعداد",
    "off": "مقفول",
}


def _has_arabic(text: str) -> bool:
    """True when the text already speaks his language, so it can be shown as it is."""
    return any("\u0600" <= char <= "\u06FF" for char in str(text or ""))


def _detail(result: dict[str, Any]) -> dict[str, Any]:
    detail = result.get("detail")
    return dict(detail) if isinstance(detail, dict) else {}


def _reason_line(result: dict[str, Any], arabic: bool) -> str:
    """One line for a command that did not happen, saying which wall it hit."""
    reason = str(result.get("reason") or "")
    detail = _detail(result)
    message = str(result.get("message") or "").strip()

    if reason == "not_paired":
        if arabic:
            return (
                "التلفزيون لسه مش مربوط. قولي «اربط التلفزيون» وأنا أدوّر عليه، "
                "وهتظهرلك رسالة على شاشة التلفزيون لازم تدوس فيها Allow/Accept."
            )
        return (
            "The TV is not paired yet. Say \"pair the TV\" and I will find it; the TV will "
            "show an Allow/Accept prompt you need to press."
        )
    if reason == "unpaired":
        if arabic:
            return (
                "التلفزيون مش عارف المفتاح المحفوظ، يعني الصلاحية اتلغت. "
                "قولي «اربط التلفزيون» تاني وأنا أستنى موافقتك على الشاشة."
            )
        return (
            "The TV no longer recognises the saved key, so the permission was revoked. "
            "Say \"pair the TV\" again and I will wait for you to accept on the screen."
        )
    if reason == "register_rejected":
        error = str(detail.get("error") or "")
        if arabic:
            line = "التلفزيون رفض طلب الربط نفسه، وده نص اللي رجع منه"
            if error:
                line += f": {error[:200]}"
            line += (". لو النص فيه blacklisted certificate، فالفيرموير ده بيرفض الطلب الموقّع، "
                     "وJARVIS بيجرّب النسخة غير الموقّعة تلقائيًا قبل ما يقولك إنه فشل.")
            return line
        return ("The TV rejected the register itself" +
                (f": {error[:200]}" if error else "") +
                ". A \"blacklisted certificate\" answer means this firmware refuses the "
                "signed manifest; the unsigned one is tried automatically before this is said.")
    if reason == "pair_waiting":
        if arabic:
            return ("الطلب اتبعت والتلفزيون لسه ما ردش. استنى ثانية وقولي «اربط التلفزيون» تاني، "
                    "أو قولي «اتأكد من التلفزيون» وأنا أقولك إيه اللي رجع.")
        return ("The request went out and the TV has not answered yet. Wait a moment and ask "
                "again, or say \"check the TV\" and I will report what came back.")
    if reason == "pair_silent":
        waited = int(detail.get("waited_seconds") or 0)
        line = _trace_line(detail, arabic)
        if arabic:
            body = (
                f"التلفزيون قبل الاتصال المشفّر، وطلب الربط اتبعت فعلًا، وبعدها مردّش خالص في "
                f"{waited} ثانية: ولا frame واحد رجع. ده مش رفض، ده سكوت. "
                "قولي «اتأكد من التلفزيون» وأنا أوريك الـframes اللي اتسجلت بالكامل."
            )
            return body + ("\n" + line if line else "")
        body = (f"The TV accepted the secure connection and the register was sent, then it "
                f"answered nothing at all in {waited} seconds: not one frame came back. That "
                "is silence, not a refusal. Say \"check the TV\" and I will show the recorded "
                "frames in full.")
        return body + ("\n" + line if line else "")
    if reason == "pair_timeout":
        waited = int(detail.get("waited_seconds") or 0)
        trace_line = _trace_line(detail, arabic)
        if arabic:
            return (
                f"الرسالة ظهرت على شاشة التلفزيون ومحدش دوس Allow في {waited} ثانية، فالتلفزيون قفلها. "
                "قولي «اربط التلفزيون» تاني، وأول ما الرسالة تظهر دوس Allow على طول وأنا هستنى. "
                "ولو ظهر كود أربع أرقام على الشاشة، اكتبه بريموت التلفزيون قبل ما المهلة تخلص."
                + ("\n" + trace_line if trace_line else "")
            )
        return (
            f"The prompt was on the TV screen and Allow was not pressed within {waited} seconds, "
            "so the TV closed it. Say \"pair the TV\" again, and press Allow as soon as it appears - "
            "I will be waiting."
        )
    if reason == "pair_declined":
        if arabic:
            return (
                "التلفزيون رفض الطلب من الشاشة (أو الرسالة اتقفلت). مفيش حاجة اتربطت. "
                "لو ده غلط، قولي «اربط التلفزيون» تاني ودوس Allow."
            )
        return (
            "The TV refused the request on screen (or the prompt was dismissed), so nothing was paired. "
            "If that was a mistake, say \"pair the TV\" again and press Allow."
        )
    if reason == "command_failed" and str(result.get("action") or "") == "tv.browse":
        errors = detail.get("errors") or []
        if arabic:
            line = (
                "التلفزيون رفض يفتح الصفحة في المتصفح. لو المتصفح طلع «did not receive a valid "
                "HTTP response» يبقى متصفح التلفزيون مش قادر على الصفحة دي، ومش عيب في الربط. "
                "جرّب «افتح يوتيوب على التلفزيون» وابحث من جوه التطبيق نفسه."
            )
            if errors:
                line += " (اللي رجع من التلفزيون: " + " | ".join(str(e) for e in errors[:2]) + ")"
            return line
        line = ("The TV refused to open the page in its browser. If the browser said \"did not "
                "receive a valid HTTP response\", that browser cannot load this page and the pairing "
                "is not the problem. Try \"open YouTube on the TV\" and search inside the app.")
        if errors:
            line += " (TV said: " + " | ".join(str(e) for e in errors[:2]) + ")"
        return line
    if reason == "offline":
        probe = detail.get("probe") or {}
        found = detail.get("found") or []
        host = str(detail.get("host") or probe.get("host") or "")
        state = str(probe.get("state") or "")
        if arabic:
            why = {
                "refused": "رافض الاتصال",
                "timeout": "مش بيرد خالص (timeout)",
                "open": "البورت مفتوح بس الاتصال فشل",
            }.get(state, "مش متاح")
            line = "الطلب ما وصلش للتلفزيون أصلًا، فمفيش رسالة هتظهر على الشاشة. "
            if host:
                line += f"جرّبت أوصل على {host} بورت 3000 وطلع {why}. "
            if found:
                names = "، ".join(str(item.get("host") or "") for item in found[:3])
                line += f"البحث في الشبكة لقى: {names}. "
            else:
                line += "والبحث في الشبكة ملقاش أي تلفزيون. "
            line += (
                "يعني التلفزيون مقفول، أو على شبكة تانية (واي فاي مختلف)، أو الراوتر بيمنع "
                "الاتصال بين الأجهزة. اتأكد إنه شغال وعلى نفس الواي فاي، وقولي تاني."
            )
            return line
        why = {"refused": "it refused the connection", "timeout": "it did not answer (timeout)",
               "open": "the port is open but the connection failed"}.get(state, "it is unreachable")
        line = "Nothing reached the TV, so no prompt is on its screen. "
        if host:
            line += f"I tried {host} on port 3000 and {why}. "
        if found:
            line += "The network search found: " + ", ".join(str(item.get("host") or "") for item in found[:3]) + ". "
        else:
            line += "The network search found no TV at all. "
        line += ("So the TV is off, on another network, or the router blocks devices from reaching "
                 "each other. Check that it is on and on the same Wi-Fi, then ask again.")
        return line
    if reason == "not_found":
        if arabic:
            if detail.get("found") is not None:
                return "مفيش تلفزيون رد على البحث في الشبكة. شغّل التلفزيون وجرب تاني."
            close = detail.get("close") or detail.get("inputs") or []
            if close:
                return "مش لاقي الاسم ده. أقرب اللي عندي: " + "، ".join(str(item) for item in close[:6]) + "."
            return message or "مش لاقي الاسم ده على التلفزيون."
        if detail.get("found") is not None:
            return "No TV answered the search on the network. Switch the TV on and try again."
        close = detail.get("close") or detail.get("inputs") or []
        if close:
            return "I could not find that name. Closest I have: " + ", ".join(str(item) for item in close[:6]) + "."
        return message or "I could not find that name on the TV."
    if reason == "no_mac":
        if arabic:
            return (
                "معرفش عنوان الـMAC بتاع التلفزيون، فمش قادر أبعت له أمر التشغيل. "
                "شغّله بالريموت مرة واحدة، وبعد كده هقدر أشغله أنا."
            )
        return (
            "I do not know the TV's MAC address yet, so I cannot send the wake packet. "
            "Switch it on with the remote once and I will be able to do it after that."
        )
    if reason == "local_abort":
        code = detail.get("code") or ""
        if arabic:
            line = (
                "الاتصال فتح وبعدين اتقطع من اللابتوب نفسه، مش من التلفزيون "
                f"({code or 'WSAECONNABORTED'}). يعني في برنامج على اللابتوب بيمنع الاتصال: "
                "VPN، أو برنامج بروكسي، أو أنتي فيرس فيه فلتر ويب. اقفلهم أو استثني الشبكة "
                "المحلية (192.168.x.x) وجرب تاني. التلفزيون مش المشكلة في الحالة دي."
            )
            return line
        return ("The connection opened and was then cut by this laptop, not by the TV "
                f"({code or 'WSAECONNABORTED'}). A program on the machine is blocking it: a VPN, "
                "a proxy client or an antivirus web filter. Turn it off, or exclude the local "
                "network (192.168.x.x), then try again. The TV is not the problem here.")
    if reason == "remote_reset":
        if arabic:
            return (
                "جرّبت الاتصال المشفّر على بورت 3001 والعادي على 3000، والتلفزيون قطع الاتصال "
                "من ناحيته (connection reset). يعني التلفزيون موجود وشغال، بس بيرفض التحكم من "
                "الجهاز ده. اتأكد إن «التحكم في IP الخاص بالشبكة» في الإعدادات > عام على "
                "«تشغيل»، وبعدها قولي «اربط التلفزيون»."
            )
        return ("The TV opened the connection and then closed it from its side (connection "
                "reset). It is there and running, but it refuses control from this machine. Check "
                "that \"Network IP Control\" is On (Settings > General), then say \"pair the TV\".")
    if reason == "refused":
        if arabic:
            return (
                "مفيش أي حاجة بتسمع على البورت، يعني الاتصال اترفض. التلفزيون مقفول، أو على "
                "شبكة تانية، أو العنوان غلط. شغّله واتأكد إنه على نفس الواي فاي."
            )
        return ("Nothing is listening on that port, so the connection was refused. The TV is "
                "off, on another network, or the address is wrong.")
    if reason == "timeout":
        if arabic:
            return (
                "العنوان مردّش خالص في الوقت المتاح (timeout): لا رفض ولا قطع. غالبًا التلفزيون "
                "نايم أو الراوتر بيسقط الحزم بين الأجهزة. شغّله وجرب تاني."
            )
        return ("The address never answered in time: no refusal, no reset, just silence. Most "
                "likely the TV is asleep or the router drops traffic between devices.")
    if reason == "not_websocket":
        raw = str((detail.get("raw") or ""))
        first = str(detail.get("first_line") or "")
        if arabic:
            line = (
                "التلفزيون رد على البورت، بس رفض التحكم. أول حاجة تتأكد منها في التلفزيون: "
                "«التحكم في IP الخاص بالشبكة» (Network IP Control) في الإعدادات > عام، "
                "لازم يكون «تشغيل». لو «إيقاف»، البورت بيرد والتحكم بيترفض، وده بالظبط اللي "
                "بيحصل. بعده اتأكد إن مفيش بروكسي على اللابتوب (HTTP_PROXY/HTTPS_PROXY) "
                "أو جهاز تاني واخد نفس الـIP. وقولي «اتأكد من التلفزيون» وأنا أقولك كل بورت "
                "بيرد بإيه بالظبط وأول بايتات من الرد."
            )
            # Only the set's own status line is repeated, never a library's prose: a
            # reply he reads is always our sentence, plus the protocol's own words.
            if first.startswith("HTTP/"):
                line += f" (الرد اللي رجع: {first[:120]})"
            return line
        return ("The TV answered on the port but refused control. Check first that \"Network IP "
                "Control\" (التحكم في IP الخاص بالشبكة) is On: Settings > General. With it Off the "
                "port answers and control is refused, which matches what you saw. Second, make "
                "sure no proxy on the laptop (HTTP_PROXY/HTTPS_PROXY) or another device on the "
                "same IP is answering. Say \"check the TV\" and I will report exactly what each "
                "port answers and the first bytes of the reply.")
    if reason == "no_websocket_client":
        if arabic:
            return "محتاج مكتبة websockets على الجهاز: pip install websockets."
        return "The websockets package is missing on this machine: pip install websockets."
    if reason == "unknown_key":
        if arabic:
            return "الزرار ده مش موجود على الريموت اللي أعرفه."
        return "That is not a key on the remote I know."
    if reason == "unknown_value" or reason == "unknown_action":
        if arabic:
            return message or "مش فاهم القيمة دي."
        return message or "I do not understand that value."
    if reason == "invalid_argument":
        if arabic:
            return message or "ناقص حاجة في الطلب."
        return message or "Something is missing in that request."
    if reason == "discovery_failed":
        if arabic:
            return "البحث في الشبكة فشل. جرب تاني."
        return "The network search failed. Try again."
    # The last line never repeats a library's English sentence: a reply he reads is
    # always one of the sentences above, or this one.
    if message and _has_arabic(message):
        return message
    if arabic:
        return "التلفزيون مش راضي ينفذ الطلب ده. لو بتكرر، قولي «اتأكد من التلفزيون» وأنا أشوف السبب."
    return "The TV would not do that. If it repeats, say \"check the TV\" and I will look at why."


def _trace_line(detail: dict[str, Any], arabic: bool) -> str:
    """The socket's own record, in one line: what we sent, what came back, how long.

    Full frames live in ``detail["trace"]``; this is the part worth reading in chat.
    """
    summary = detail.get("summary") or {}
    if not summary:
        return ""
    waited = int((summary.get("elapsed_ms") or 0) / 1000)
    sent = int(summary.get("sent_frames") or 0)
    got = int(summary.get("received_frames") or 0)
    kinds = [kind for kind in (summary.get("received_types") or []) if kind]
    if arabic:
        line = f"سجل الـsocket: بعتنا {sent} frame، ورجع {got} frame"
        if kinds:
            line += f" ({'، '.join(kinds[:5])})"
        line += f"، واستنينا {waited} ثانية."
        if summary.get("closed"):
            line += " والتلفزيون قفل الاتصال."
        return line
    line = f"Socket record: sent {sent} frame(s), received {got}"
    if kinds:
        line += f" ({', '.join(kinds[:5])})"
    line += f", waited {waited}s."
    if summary.get("closed"):
        line += " The TV closed the connection."
    return line


def _describe_check(detail: dict[str, Any], arabic: bool) -> str:
    """The diagnostic in a few short lines, or fewer when a step had nothing to say."""
    found = detail.get("found") or []
    probes = detail.get("probes") or []
    saved = str(detail.get("saved_host") or "")
    paired = bool(detail.get("paired"))
    readings = detail.get("readings") or {}
    lines: list[str] = []

    if arabic:
        lines.append(f"البحث في الشبكة: لقى {len(found)} تلفزيون." if found
                     else "البحث في الشبكة: ملقاش أي تلفزيون.")
        for item in probes[:4]:
            state = str(item.get("state") or "")
            host = str(item.get("host") or "")
            word = {"open": "بيرد على بورت 3000", "refused": "رافض الاتصال",
                    "timeout": "مش بيرد (timeout)"}.get(state, state)
            lines.append(f"- {host}: {word}")
        for item in (detail.get("handshake") or [])[:4]:
            port = item.get("port")
            state = str(item.get("state") or "")
            first = str(item.get("first_line") or "")
            if item.get("is_websocket"):
                lines.append(f"- بورت {port}: رد بـ {first}، يعني بورت WebSocket سليم.")
            elif state == "open" and first:
                lines.append(f"- بورت {port}: رد بـ {first}، وده مش WebSocket.")
            elif state == "open_no_answer":
                lines.append(f"- بورت {port}: مفتوح بس مردّش على طلب WebSocket.")
            elif state == "open_reset":
                lines.append(f"- بورت {port}: فتح وقطع الطلب فورًا (مش بيفتكلم WebSocket).")
            elif state == "tls_failed":
                lines.append(f"- بورت {port}: فتح بس شهادة TLS مرفوضة.")
            elif state == "local_abort":
                lines.append(f"- بورت {port}: الاتصال اتقطع من اللابتوب (فلتر محلي).")
            elif state == "remote_reset":
                lines.append(f"- بورت {port}: التلفزيون قطع الاتصال من ناحيته.")
            elif state == "refused":
                lines.append(f"- بورت {port}: مفيش حاجة عليه.")
            elif state == "timeout":
                lines.append(f"- بورت {port}: مردّش خالص.")
        library_info = detail.get("library") or {}
        if library_info.get("available"):
            params = "، ".join(library_info.get("client_params") or [])
            lines.append(f"المكتبة: pywebostv {library_info.get('pywebostv')} "
                         f"(باني الـclient بياخد: {params or '؟'})")
        trace_line = _trace_line(detail, arabic)
        if trace_line:
            lines.append(trace_line)
        for item in (detail.get("trace") or [])[:6]:
            kind = str(item.get("kind") or "")
            if kind == "recv":
                lines.append(f"- رجع: {str(item.get('frame') or '')[:300]}")
            elif kind == "register":
                lines.append(f"- بعتنا register: pairingType={item.get('pairing_type')}، "
                             f"client-key={'أيوه' if item.get('has_client_key') else 'لأ'}، "
                             f"manifest={item.get('manifest_app')}، {item.get('bytes')} بايت")
            elif kind == "upgrade":
                lines.append(f"- فتحنا {item.get('url')}")
            elif kind == "upgrade_failed":
                lines.append(f"- فشل {item.get('url')}: {item.get('reason')}")
        lines.append(f"المحفوظ عندي: {saved or 'مفيش'}، مربوط: {'أيوه' if paired else 'لأ'}.")
        if readings and not readings.get("error"):
            state = str(readings.get("power_state") or "")
            extra = ""
            if readings.get("channel"):
                extra += f"، القناة {readings.get('channel')}"
            if readings.get("volume") is not None:
                extra += f"، الصوت {readings.get('volume')}"
            lines.append(f"وقرأت منه: {_POWER_AR.get(state.lower(), state or 'شغال')}{extra}.")
        elif readings.get("error"):
            lines.append(f"وقراءته فشلت: {readings.get('error')}.")
        elif not paired:
            lines.append("مفيش مفتاح محفوظ، فمحتاج «اربط التلفزيون» الأول.")
        if not any(item.get("state") == "open" for item in probes):
            lines.append("مفيش أي بورت (3000 أو 3001) بيرد على التلفزيون، "
                         "فمفيش أمر هيوصله دلوقتي.")
        return "\n".join(lines)

    lines.append(f"Network search: {len(found)} TV(s) found." if found else "Network search: no TV found.")
    for item in probes[:4]:
        lines.append(f"- {item.get('host')}: {item.get('state')}")
    for item in (detail.get("handshake") or [])[:4]:
        port = item.get("port")
        first = str(item.get("first_line") or "")
        state = str(item.get("state") or "")
        if item.get("is_websocket"):
            lines.append(f"- port {port}: answered {first}, a working WebSocket port.")
        elif state == "open" and first:
            lines.append(f"- port {port}: answered {first}, which is not a WebSocket.")
        elif state == "open_no_answer":
            lines.append(f"- port {port}: open but silent to a WebSocket upgrade.")
        elif state == "open_reset":
            lines.append(f"- port {port}: opened and reset the request at once.")
        elif state == "tls_failed":
            lines.append(f"- port {port}: open but the TLS handshake was refused.")
        elif state == "local_abort":
            lines.append(f"- port {port}: cut by this laptop (a local filter).")
        elif state == "remote_reset":
            lines.append(f"- port {port}: the TV closed it from its side.")
        elif state in {"refused", "timeout"}:
            lines.append(f"- port {port}: nothing there.")
    lines.append(f"Saved: {saved or 'none'}, paired: {'yes' if paired else 'no'}.")
    if readings and not readings.get("error"):
        lines.append(f"Read: {readings.get('power_state') or 'on'}, channel {readings.get('channel') or '?'}.")
    elif readings.get("error"):
        lines.append(f"Reading it failed: {readings.get('error')}.")
    if not any(item.get("state") == "open" for item in probes):
        lines.append("No port answers on the TV, so nothing can reach it right now.")
    return "\n".join(lines)


def describe(result: dict[str, Any], *, arabic: bool = True) -> str:
    """One answer for one TV command, from the result and nothing else."""
    status = str(result.get("status") or "")
    action = str(result.get("action") or "")
    detail = _detail(result)

    if status != "ok":
        return _reason_line(result, arabic)

    if action == "tv.status":
        pairing = str(detail.get("pairing_state") or "")
        if pairing == "waiting":
            if arabic:
                return (
                    "لسه مستني موافقتك على شاشة التلفزيون. دوس Allow دلوقتي - الرسالة بتقعد حوالي 30 ثانية "
                    "وبعدها بتختفي، وأنا مش هبعت الطلب تاني لوحدي."
                )
            return (
                "I am still waiting for you to press Allow on the TV. Press it now - the prompt stays "
                "for about 30 seconds, and I will not send the request again on my own."
            )
        state = str(detail.get("power_state") or "").lower()
        host = str(detail.get("host") or "")
        if state == "off" or (not state and detail.get("paired")):
            if arabic:
                return (
                    "التلفزيون مقفول (مش بيرد على الشبكة)."
                    + (" لو عايز أشغله قولي «شغّل التلفزيون»." if detail.get("mac") is not False else "")
                )
            return "The TV is off (not answering on the network). Say \"turn the TV on\" to wake it."
        parts: list[str] = []
        if arabic:
            parts.append(f"التلفزيون {_POWER_AR.get(state, state or 'شغال')}")
            if detail.get("app_id"):
                parts.append(f"البرنامج المفتوح: {detail['app_id']}")
            if detail.get("channel"):
                channel = str(detail["channel"])
                name = str(detail.get("channel_name") or "")
                parts.append(f"القناة {channel}" + (f" ({name})" if name else ""))
            if detail.get("volume") is not None:
                volume = detail["volume"]
                parts.append("الصوت مكتوم" if detail.get("muted") else f"الصوت {volume}")
            if detail.get("input_id"):
                parts.append(f"المدخل {detail['input_id']}")
            line = " · ".join(parts) + "."
            unread = detail.get("unread") or []
            if unread:
                line += " (مقدرتش أقرا: " + "، ".join(str(item) for item in unread) + ")"
            return line
        parts.append(f"Power: {state or 'on'}")
        if detail.get("app_id"):
            parts.append(f"app: {detail['app_id']}")
        if detail.get("channel"):
            parts.append(f"channel {detail['channel']}")
        if detail.get("volume") is not None:
            parts.append("muted" if detail.get("muted") else f"volume {detail['volume']}")
        if detail.get("input_id"):
            parts.append(f"input {detail['input_id']}")
        return " · ".join(parts) + "."

    if action == "tv.power":
        state = str(detail.get("power_state") or "")
        if state == "waking":
            if arabic:
                return "بعتت أمر التشغيل للتلفزيون. لو مقفول تمامًا بيفتح من الاستعداد في كام ثانية."
            return "Sent the wake packet. A TV in standby comes on within a few seconds."
        if arabic:
            return "قفلت التلفزيون."
        return "Turned the TV off."

    if action == "tv.volume":
        if "muted" in detail:
            muted = bool(detail.get("muted"))
            if arabic:
                return "كتمت صوت التلفزيون." if muted else "شلت الكتم عن التلفزيون."
            return "Muted the TV." if muted else "Unmuted the TV."
        if detail.get("step"):
            up = detail["step"] == "up"
            if arabic:
                return "علّيت الصوت درجة." if up else "وطّيت الصوت درجة."
            return "Volume up one step." if up else "Volume down one step."
        volume = detail.get("volume")
        if arabic:
            return f"صوت التلفزيون دلوقتي {volume}." if volume is not None else "مقدرتش أقرا الصوت."
        return f"TV volume is {volume}." if volume is not None else "I could not read the volume."

    if action == "tv.channel":
        if detail.get("step"):
            up = detail["step"] == "up"
            if arabic:
                return "غيّرت للقناة اللي بعدها." if up else "غيّرت للقناة اللي قبلها."
            return "Next channel." if up else "Previous channel."
        number = str(detail.get("channel") or "")
        name = str(detail.get("channel_name") or "")
        if arabic:
            if name:
                return f"فتحت القناة {number} ({name})."
            return f"القناة الحالية {number}." if number else "مقدرتش أقرا القناة."
        return f"Channel {number}" + (f" ({name})." if name else ".")

    if action == "tv.app":
        title = str(detail.get("title") or "")
        if arabic:
            return f"فتحت {title} على التلفزيون."
        return f"Opened {title} on the TV."

    if action == "tv.input":
        label = str(detail.get("label") or detail.get("input_id") or "")
        if arabic:
            return f"حوّلت التلفزيون على {label}."
        return f"Switched the TV to {label}."

    if action == "tv.key":
        if arabic:
            return "دست الزرار على التلفزيون."
        return "Pressed the key on the TV."

    if action == "tv.browse":
        engine = str(detail.get("engine") or "google")
        query = str(detail.get("query") or "")
        via = str(detail.get("via") or "")
        if arabic:
            where = "يوتيوب" if engine == "youtube" else "جوجل"
            line = f"فتحت متصفح التلفزيون على بحث {where} عن «{query}»."
            if via == "launcher_open":
                line += " (فتحته من اللانشر لأن تطبيق المتصفح ما قبلش الطلب من أول مرة.)"
            return line
        where = "YouTube" if engine == "youtube" else "Google"
        line = f"Opened the TV browser on a {where} search for \"{query}\"."
        if via == "launcher_open":
            line += " (Through the launcher: the browser app refused the first form.)"
        return line

    if action == "tv.check":
        return _describe_check(detail, arabic)

    if action == "tv.pair":
        if detail.get("waiting") and detail.get("prompt_shown", True):
            host = str(detail.get("host") or "")
            invite = PAIR_INVITE_AR if arabic else PAIR_INVITE_EN
            if host:
                invite = (f"بالتلفزيون {host}: " if arabic else f"On the TV at {host}: ") + invite
            tail = (
                "لما تخلص، قولي «التلفزيون اتوصل؟» وأنا أقولك النتيجة."
                if arabic
                else "When it is done, ask \"is the TV connected?\" and I will tell you how it went."
            )
            return f"{invite} {tail}"
        if detail.get("forgotten"):
            if arabic:
                return "مسحت بيانات التلفزيون. هحتاج تربطه تاني قبل أي أمر."
            return "Cleared the TV. It needs pairing again before any command."
        name = str(detail.get("name") or "")
        host = str(detail.get("host") or "")
        if arabic:
            return (
                f"اتربطت بالتلفزيون {name or ''} على {host}، والموافقة اتسجلت. "
                "من دلوقتي أقدر أتحكم فيه من الشات من غير ما تسألني تاني."
            ).replace("  ", " ")
        return (
            f"Paired with the TV {name or ''} at {host}; the permission is saved. "
            "I can control it from chat from now on without asking again."
        ).replace("  ", " ")

    if arabic:
        return "تم."
    return "Done."


PAIR_INVITE_AR = (
    "دلوقتي هبعت طلب للتلفزيون. هتظهرلك رسالة على الشاشة فيها Allow أو Accept - "
    "دوس عليها في أول 30 ثانية، وبعد كده الرسالة بتختفي ومحتاج أعيد المحاولة. "
    "أنا مستني، مش هبعت تاني لوحدي."
)
PAIR_INVITE_EN = (
    "I am sending the request now. The TV will show an Allow/Accept prompt - press it within "
    "about 30 seconds, or the prompt closes and the attempt has to start again. "
    "I am waiting once, and I will not retry on my own."
)


def pair_invite(*, arabic: bool = True, host: str = "") -> str:
    """The sentence before a pairing wait, so the prompt is expected, not a surprise."""
    line = PAIR_INVITE_AR if arabic else PAIR_INVITE_EN
    if host:
        line = (f"بالتلفزيون {host}: " if arabic else f"On the TV at {host}: ") + line
    return line
