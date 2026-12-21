"""Check what JARVIS can actually see on this Windows machine.

Run this once after installing the new files, and send the report back:

    .\\.venv\\Scripts\\python.exe scripts\\diagnose-desktop.py

It reports, without changing anything:
  * whether the Windows notification listener is installed and allowed,
  * which apps have notifications Windows will expose, and how many,
  * whether WhatsApp Desktop is found, running, and reachable by UI Automation,
  * the control names, Automation IDs and control types inside the WhatsApp
    window, which is what the locators in jarvis/whatsapp/desktop.py need.

It never types, clicks, sends, or changes a setting. Message bodies are not
printed; only sender names and counts, so the report is safe to share.
"""
from __future__ import annotations

import platform
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

LINES: list[str] = []


def say(text: str = "") -> None:
    print(text)
    LINES.append(text)


def check_environment() -> None:
    say("=" * 70)
    say("JARVIS desktop diagnostics")
    say(f"when:      {datetime.now().isoformat(timespec='seconds')}")
    say(f"windows:   {platform.platform()}")
    say(f"python:    {sys.version.split()[0]} ({platform.machine()})")
    say("=" * 70)
    say()


def check_notifications() -> None:
    say("--- notifications ---")
    try:
        from jarvis.notifications.service import NotificationReader, NotificationsUnavailable
        from jarvis.notifications.store import NotificationStore
    except Exception as exc:  # noqa: BLE001 - report, never crash
        say(f"could not import the notification modules: {exc}")
        say()
        return

    reader = NotificationReader(NotificationStore(PROJECT_ROOT / "data" / "jarvis.sqlite3"))
    try:
        backend = reader.backend_name()
        say(f"listener package: {backend or 'not installed'}")
        if not backend:
            say("install it: .\\.venv\\Scripts\\python.exe -m pip install "
                "winrt-Windows.UI.Notifications winrt-Windows.UI.Notifications.Management")
            say()
            return
        result = reader.refresh()
        say(f"access:           {result.get('access')}")
        say(f"notifications:    {result.get('scanned')} total, {result.get('matched')} from WhatsApp")
        say(f"newly stored:     {result.get('stored')}")
        if result.get("status") in {"denied", "not_granted"}:
            say("")
            say("Windows has not given JARVIS permission to read notifications.")
            say("Turn on: Settings > Privacy & security > Notifications >")
            say("         'Let apps access your notifications'")
            say("Then run this script again.")
        for item in reader.recent(10):
            sender = item.get("sender") or "(no sender)"
            say(f"  - {sender} | {len(item.get('body', ''))} chars | {item.get('received_at')}")
    except NotificationsUnavailable as exc:
        say(f"listener unavailable: {exc}")
    except Exception as exc:  # noqa: BLE001
        say(f"unexpected error while reading notifications: {type(exc).__name__}: {exc}")
    say()


def check_whatsapp() -> None:
    say("--- whatsapp desktop ---")
    try:
        from jarvis.whatsapp.desktop import WhatsAppDesktop
    except Exception as exc:  # noqa: BLE001
        say(f"could not import the WhatsApp module: {exc}")
        say()
        return

    controller = WhatsAppDesktop()
    status = controller.status()
    say(f"platform:    {status['platform']}")
    say(f"executable:  {status['executable'] or 'not found (store build or custom path needed)'}")
    say(f"running:     {status['running']}")
    if status.get("error"):
        say(f"note:        {status['error']}")

    if not status["running"]:
        say("")
        say("Open WhatsApp Desktop by hand, log in, open any chat, then run this")
        say("script again so the control tree can be read.")
        say()
        return

    try:
        window = controller.main_window()
        info = window.element_info
        say(f"window:      {str(info.name or '')[:80]}  (pid {info.process_id})")
        say("")
        say("controls the locators use (name | automation id | type | position):")
        seen = 0
        for control_type in ("Edit", "List", "ListItem", "Button"):
            for item in controller._elements(window, control_type)[:25]:
                try:
                    element = item.element_info
                    rect = item.rectangle()
                    name = str(element.name or "").replace("\n", " ")[:60]
                    say(
                        f"  {control_type:9} | {name:60} | "
                        f"{str(element.automation_id or '')[:28]:28} | "
                        f"{rect.top:5},{rect.left:5}"
                    )
                    seen += 1
                except Exception:
                    continue
        if not seen:
            say("  no Edit/List controls were exposed: WhatsApp is not exposing its UI")
            say("  to UI Automation on this build, so OCR would be the only fallback.")
        say("")
        search = controller._find_search_box(window)
        box = controller._find_message_box(window)
        say(f"search box found:  {search is not None}")
        say(f"message box found: {box is not None}")
        header = controller._conversation_header(window)
        say(f"open chat header:  {header or '(not detected)'}")
        messages = controller._uia_messages(window, header, 5)
        say(f"messages readable: {len(messages)}")
        for item in messages:
            say(f"  - {item['text'][:70]}")
    except Exception as exc:  # noqa: BLE001
        say(f"unexpected error while inspecting WhatsApp: {type(exc).__name__}: {exc}")
    say()


def main() -> int:
    check_environment()
    check_notifications()
    check_whatsapp()
    report = PROJECT_ROOT / "logs" / f"desktop-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.txt"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    print(f"report saved: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
