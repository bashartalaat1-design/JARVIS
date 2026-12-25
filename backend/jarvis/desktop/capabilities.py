"""The tool registry: what JARVIS can actually do, in one short list.

The registry is the contract between three things:
  * the system prompt (so the model knows the tools exist),
  * the structured tool request (so the model can only pick a registered name),
  * the permission boundary (every capability maps to a registered action).

Two lists live here. ``CAPABILITIES`` is the WhatsApp and notification set the
panels, the desktop router and the permission tests read, with the Arabic wording
for the UI. ``TOOL_SPECS`` is every tool the model may choose, one short line
each, and it is what the system prompt is built from: the name, the action that
gates it, one sentence of what it does, and where its argument goes. Keeping the
prompt's list here means a tool cannot reach the model without a registered
permission tier.

It is deliberately short. A small model chooses badly from a long catalogue, and
a short catalogue is also a short list of permissions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from jarvis.security.permissions import ActionTier, tier_for


@dataclass(frozen=True)
class Capability:
    tool: str
    action: str
    what_ar: str
    what_en: str
    example_ar: str
    arguments: tuple[str, ...] = field(default_factory=tuple)

    @property
    def tier(self) -> ActionTier:
        return tier_for(self.action)


CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        tool="notifications_recent",
        action="notifications.read",
        what_ar="يقرا إشعارات واتساب اللي وصلت على ويندوز ويقول مين بعت وإيه الرسالة",
        what_en="reads the WhatsApp notifications that arrived on Windows and reports who wrote and what",
        example_ar="مين بعتلي؟",
    ),
    Capability(
        tool="whatsapp_open",
        action="whatsapp.open",
        what_ar="يفتح تطبيق واتساب على الجهاز",
        what_en="opens the WhatsApp Desktop app",
        example_ar="افتح واتساب",
    ),
    Capability(
        tool="whatsapp_open_chat",
        action="whatsapp.open_chat",
        what_ar="يفتح محادثة باسم شخص في واتساب",
        what_en="opens a named chat in WhatsApp",
        example_ar="افتح شات أحمد",
        arguments=("chat",),
    ),
    Capability(
        tool="whatsapp_read_messages",
        action="whatsapp.read_messages",
        what_ar="يقرا آخر الرسايل في المحادثة المفتوحة",
        what_en="reads the last messages in the open chat",
        example_ar="اقرا آخر الرسايل",
    ),
    Capability(
        tool="whatsapp_send_message",
        action="whatsapp.send_message",
        what_ar="يبعت رسالة في واتساب، ويقوله بعت إيه لمين بعد ما تتبعت",
        what_en="sends a WhatsApp message, then says exactly what went to which chat",
        example_ar="ابعت لأحمد: أنا جاي",
        arguments=("chat", "text"),
    ),
)


TOOL_NAMES: tuple[str, ...] = tuple(item.tool for item in CAPABILITIES) + ("answer",)


def capability(tool: str) -> Capability | None:
    for item in CAPABILITIES:
        if item.tool == tool:
            return item
    return None


def registry_rows() -> list[dict[str, str]]:
    return [
        {
            "tool": item.tool,
            "action": item.action,
            "tier": item.tier.value,
            "what_ar": item.what_ar,
            "what_en": item.what_en,
            "example_ar": item.example_ar,
        }
        for item in CAPABILITIES
    ]


@dataclass(frozen=True)
class ToolSpec:
    """One line of the prompt's tool list.

    The name is the only thing the model can pick, the action is what the
    permission boundary gates it by, and ``purpose`` is the one sentence that says
    what it does. ``argument`` names the field the argument goes in, so the model
    does not have to guess between ``tool_argument``, ``chat`` and ``text``.
    """

    tool: str
    action: str
    purpose: str
    argument: str = ""

    @property
    def tier(self) -> ActionTier:
        return tier_for(self.action)


# Every tool the model may choose, in the order the prompt lists them: apps and
# the web, the screen, WhatsApp, then the keyboard and mouse, then the clipboard,
# files, routines and pages. The four WhatsApp tools repeat the rows in
# CAPABILITIES because the panels and the WhatsApp router read those; the prompt
# reads this list, which also carries the tools the chat route dispatches itself.
TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("open_app", "apps.open", "open an installed app by name", "app name"),
    ToolSpec("list_apps", "apps.list", "list the apps you can open"),
    ToolSpec("terminal_action", "terminal.diagnostic", "one allowlisted diagnostic or open a panel", "action"),
    ToolSpec("web_search", "web.search", "search the web, return the hits", "query"),
    ToolSpec("web_research", "web.search", "search, read pages, answer with sources", "question"),
    ToolSpec("file_search", "files.search", "approved folders, by name or text", "words"),
    ToolSpec("file_read", "files.read", "read one of those files", "path or name"),
    ToolSpec("screen_capture", "screen.capture", "screenshot the screen"),
    ToolSpec("screen_analyze", "screen.inspect", "screenshot and describe it", "question"),
    ToolSpec("screen_elements", "screen.inspect", "read the controls of the front window"),
    ToolSpec("notifications_recent", "notifications.read", "WhatsApp notifications from Windows"),
    ToolSpec("whatsapp_open", "whatsapp.open", "open WhatsApp Desktop"),
    ToolSpec("whatsapp_open_chat", "whatsapp.open_chat", "open a named chat", "chat"),
    ToolSpec("whatsapp_read_messages", "whatsapp.read_messages", "read the last messages in the open chat"),
    ToolSpec("whatsapp_send_message", "whatsapp.send_message", "send a WhatsApp message", "chat, text"),
    ToolSpec("type_text", "input.type", "type the words into the window in front", "text"),
    ToolSpec("press_keys", "input.keys", "one key combination", "ctrl+s"),
    ToolSpec("click_at", "input.click", "click a point", "x,y; right/double first"),
    ToolSpec("scroll", "input.scroll", "scroll the window in front", "-3 is down"),
    ToolSpec("drag", "input.drag", "drag one point to another", "x1,y1,x2,y2"),
    ToolSpec("cursor_position", "input.pointer", "pointer position and screen size"),
    ToolSpec("screen_find", "screen.find", "controls in front matching a name"),
    ToolSpec("screen_click", "screen.click", "click the control with that name", "name"),
    ToolSpec("clipboard_read", "clipboard.read", "read the clipboard text"),
    ToolSpec("clipboard_write", "clipboard.write", "put words on the clipboard", "text"),
    ToolSpec("file_find", "files.find", "files by NAME in approved folders", "fragment"),
    ToolSpec("routine_add", "routines.add", "save a command that repeats, so say so", "08:00 daily, text=command"),
    ToolSpec("routine_list", "routines.list", "list the saved routines"),
    ToolSpec("routine_delete", "routines.delete", "delete one routine", "name or id"),
    ToolSpec("remind_in", "reminders.add", "remind once after a delay", "5 minutes, 10m, نص ساعة; text"),
    ToolSpec("remind_at", "reminders.add", "remind once at a clock time", "18:30, 8:00 PM, بكرة 9; text"),
    ToolSpec("remind_list", "reminders.list", "list the reminders not fired yet"),
    ToolSpec("remind_cancel", "reminders.delete", "cancel one reminder", "id or its words"),
    # His own standing instruction, saved in his words and printed into every
    # prompt after this one. Auto tier: it writes one local line.
    ToolSpec("remember_preference", "preferences.remember",
             "save his standing instruction, in his own words", "sentence"),
    ToolSpec("web_open", "web.open", "open a URL", "address or text"),
    ToolSpec("web_page_read", "web.read", "fetch a public page as text", "address or text"),
    # The files he asks for, built from his own words. Three separate tools with
    # separate words in each line, because the one thing the model kept doing was
    # answering a PowerPoint request with "I cannot make Word".
    ToolSpec("create_presentation", "documents.create",
             "PowerPoint .pptx: باور بوينت, سلايدات, عرض تقديمي", "text"),
    ToolSpec("create_document", "documents.create",
             "Word .docx: وورد, مستند, تقرير", "text"),
    ToolSpec("create_spreadsheet", "documents.create",
             "Excel .xlsx: إكسل, شيت, جدول", "text"),
    # The machine itself. One tool per tier rather than one per reading, so the
    # prompt stays a list a small model can hold: the capability is named inside the
    # argument from a fixed list, and the module maps it. Nothing here is a shell
    # string the model writes.
    # These two lines are longer than the rest because they carry the vocabulary the
    # model chooses from: a name outside it is a refusal, so the names have to be in
    # front of it. Still one line each.
    ToolSpec("system_status", "system.status", "read the machine",
             "battery, wifi, bluetooth, volume, brightness, disks, processes, uptime, user, resolution, all"),
    ToolSpec("system_set", "system.set", "set a machine value",
             "volume, brightness, mute, wifi, bluetooth, airplane, night_light, lock, media, "
             "recycle_bin, screenshot"),
    ToolSpec("system_power", "system.power", "shutdown, restart, sign_out, hibernate", "action"),
    ToolSpec("system_kill", "system.kill", "stop a running process by name", "process name"),
    # His three Gmail accounts. Reading is auto tier; the two that send are confirm
    # tier, and their line says so, so the model asks rather than claims.
    ToolSpec("email_inbox", "mail.inbox", "newest mail: sender, subject, date, preview", "count, account"),
    ToolSpec("email_search", "mail.search", "search his mail: sender, subject or words", "account: words"),
    ToolSpec("email_read", "mail.read", "one message in full", "account number"),
    ToolSpec("email_status", "mail.status", "each account: connected, unread, last sync"),
    ToolSpec("email_send", "mail.send", "send a mail, after showing it", "chat=to, arg=subject, text=body"),
    ToolSpec("email_reply", "mail.reply", "reply to a message, after showing it", "account|number|body"),
    # His own browser profile, the one he is already signed into. Nothing of his
    # logins is stored or typed: this opens a page in the session he already has.
    ToolSpec("browser_session", "browser.session", "open gmail, drive, github or any site in his signed-in browser", "site or address"),
    # What was said before, by its words: "reply to what I sent you yesterday".
    ToolSpec("history_search", "memory.search", "earlier messages by their words, with time and who", "words"),
    # The 3D studio: a scene built from his own words, saved as a file he can open
    # in the studio. Auto tier - it writes a new file in the app's own models folder
    # and never overwrites one that exists.
    # The screen as a value: every panel is also a sentence. Auto tier - it changes
    # what the page shows, nothing on the machine.
    ToolSpec("ui_control", "ui.control", "open or switch a screen: studio, mode, hand, voice, theme, brain, cards",
             "view"),
    ToolSpec("create_3d_scene", "models.create", "a 3D model from his words: atom, solar system, cell, molecule",
             "topic"),
    # The television on his own network, and the phone on his cable. One tool per
    # thing he says, with the words each one accepts written in its own line, so a
    # name outside them is a refusal rather than a guess at a protocol call.
    ToolSpec("tv_status", "tv.status", "the TV: on or off, the app, channel, volume, input"),
    ToolSpec("tv_power", "tv.power", "turn the TV on (wake it) or off", "on, off"),
    ToolSpec("tv_volume", "tv.volume", "TV sound", "0-100, up, down, mute, unmute"),
    ToolSpec("tv_channel", "tv.channel", "TV channel by number or name, or up/down", "5, النهار, up"),
    ToolSpec("tv_app", "tv.app", "open an app on the TV by name", "youtube"),
    ToolSpec("tv_input", "tv.input", "switch the TV input", "HDMI1, HDMI2, TV"),
    ToolSpec("tv_key", "tv.key", "press a remote key on the TV", "ok, back, home, up, play, red, 5"),
    ToolSpec("tv_browse", "tv.browse", "the TV's own browser on a Google or YouTube search", "cats; youtube: cats"),
    ToolSpec("tv_pair", "tv.pair", "pair with the TV; it shows an Allow prompt on screen for ~30 seconds", "host or empty"),
    ToolSpec("tv_check", "tv.check", "why the TV does not answer: what the search found, which address replies"),
    ToolSpec("android_status", "android.status", "the phone over ADB: connected, no phone, unauthorized, no adb"),
    ToolSpec("android_pair", "android.pair", "pair the phone wirelessly", "ip pairing-port code"),
    ToolSpec("android_connect", "android.connect", "connect after pairing, with the connect port from 'IP address & Port'", "port"),
    ToolSpec("android_app", "android.app", "open an app on the phone by name", "whatsapp"),
    ToolSpec("android_input", "android.input", "on the phone: tap, swipe, type, a key, media",
             "tap 500 800, swipe 100 900 100 200, type words, key back, media play"),
    ToolSpec("android_screenshot", "android.screenshot", "screenshot the phone and save it"),
    ToolSpec("android_read", "android.read", "the phone's battery, notifications, storage or screen", "battery, notifications, storage"),
    ToolSpec("android_app_manage", "android.app_manage", "install, uninstall, force-stop, list apps", "install /a.apk, uninstall whatsapp, stop whatsapp, list"),
    ToolSpec("android_settings", "android.settings", "phone settings and radios", "brightness 120, volume music 8, ringer vibrate, wifi on, airplane on, open wifi"),
    ToolSpec("android_browser", "android.browser", "the phone's browser on a search or a link", "the weather"),
    ToolSpec("android_dial", "android.dial", "open the dialer with a number; it does not call", "01012345678"),
    ToolSpec("android_whatsapp", "android.whatsapp", "a WhatsApp chat with the words ready, not sent", "chat=name, text=message"),
    ToolSpec("android_files", "android.files", "files both ways", "push C:\a.pdf, pull /sdcard/DCIM/a.jpg, list"),
    ToolSpec("android_record", "android.record", "record the phone screen, then pull the video", "start 30, stop"),
    ToolSpec("android_clipboard", "android.clipboard", "the phone clipboard (Android 10+ blocks it: says so)", "read, write words"),
    # These change settings, so their line says so: the model answered a "change the
    # battery settings" request with the battery level while reading was all it had.
    ToolSpec("android_stay_awake", "android.stay_awake",
             "CHANGES phone settings: screen on while charging, app out of Doze, screen-off timeout",
             "keep, off"),
    ToolSpec("android_doze_whitelist", "android.doze_whitelist",
             "CHANGES a phone setting: one app out of Doze so it keeps running", "com.omniadb.host"),
    ToolSpec("android_screen_timeout", "android.screen_timeout",
             "CHANGES a phone setting: screen-off timeout in minutes", "10"),
    ToolSpec("android_search", "android.search",
             "search on the phone by opening the URL, then screenshot the page",
             "images بلانت سيل"),
    ToolSpec("android_open_url", "android.open_url", "open one link on the phone", "https://example.com"),
)


def catalog_names() -> tuple[str, ...]:
    """Every tool name the prompt may advertise, in prompt order."""
    return tuple(item.tool for item in TOOL_SPECS)


def prompt_lines() -> list[str]:
    """One short line per tool, short enough for a small model to keep in context."""
    lines = []
    for item in TOOL_SPECS:
        marker = "" if item.tier is ActionTier.AUTO else f" [{item.tier.value}]"
        argument = f" ({item.argument})" if item.argument else ""
        lines.append(f"- {item.tool}{marker}: {item.purpose}{argument}")
    return lines
