"""Connecting an account from inside the app, with no file for him to edit.

He says "اربط الإيميل ده", the app opens Google's app-password page in the profile he
is already signed into, and the only thing he types is the 16 characters in a masked
field. That password arrives in one POST body, is never logged, never echoed back and
never put in a prompt: it goes into the OS secret store when there is one, and
otherwise into the config file with owner-only permissions.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from jarvis.core.config import settings
from jarvis.mail.account import accounts_path, load_accounts
from jarvis.mail.client import MailAuthError, Mailbox, MailError

APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"
KEYRING_SERVICE = "jarvis-mail"

START_LINE_EN = (
    "Create an app password on the page that just opened, then type its 16 characters "
    "in the box here. Nothing needs to be edited by hand."
)
START_LINE_AR = (
    "اعمل App password في الصفحة اللي فتحت، وبعدها اكتب الـ16 حرف في الخانة هنا. "
    "مش محتاج تفتح أي ملف ولا تعدّل حاجة بإيدك."
)


def _keyring():
    try:
        import keyring  # type: ignore

        return keyring
    except Exception:  # noqa: BLE001 - no secret store is a normal case
        return None


def start() -> dict[str, object]:
    """Where he creates the password, and the one line that tells him what to do."""
    from jarvis.browser import profile as browser_profile
    from jarvis.browser import session as browser_session

    opened: dict[str, object] = {}
    profiles = browser_profile.find_profiles()
    if profiles:
        opened = browser_profile.launch(profiles[0], APP_PASSWORD_URL, settle_seconds=0.8)
    return {
        "url": APP_PASSWORD_URL,
        "opened": bool(opened.get("opened")),
        "browser": str(opened.get("browser") or ""),
        "line_ar": START_LINE_AR,
        "line_en": START_LINE_EN,
        "field": {"label": "app password", "masked": True, "length": 16},
        "accounts": [account.public() for account in load_accounts()],
        "needs_file": False,
    }


def _clean_password(raw: str) -> str:
    return "".join(str(raw or "").split())


def _write(entries: list[dict[str, object]]) -> Path:
    path = accounts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"accounts": entries}, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _entries() -> list[dict[str, object]]:
    path = accounts_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = data.get("accounts") if isinstance(data, dict) else None
    return [item for item in raw or [] if isinstance(item, dict)]


def connect(address: str, label: str, password: str, *, timeout: int = 20) -> dict[str, object]:
    """Save the account and prove the login in the same call."""
    address = str(address or "").strip()
    if "@" not in address:
        return {"connected": False, "reason": "invalid_address", "line_ar": "اكتب الإيميل كامل.",
                "line_en": "That is not a full email address."}
    secret = _clean_password(password)
    if len(secret) < 8:
        return {"connected": False, "reason": "invalid_password",
                "line_ar": "الـApp password 16 حرف — انسخه كامل من جوجل.",
                "line_en": "An app password is 16 characters; copy the whole thing from Google."}
    label = str(label or "").strip() or address.split("@")[0]

    entries = [entry for entry in _entries() if str(entry.get("address", "")).lower() != address.lower()]
    entry: dict[str, object] = {"label": label[:40], "address": address}
    store = _keyring()
    if store is not None:
        try:
            store.set_password(KEYRING_SERVICE, address, secret)
            entry["app_password_keyring"] = True
        except Exception:  # noqa: BLE001 - a locked store falls back to the file
            store = None
    if store is None:
        entry["app_password"] = secret
    entries.append(entry)
    path = _write(entries)

    # The login is the proof. Nothing is reported as connected until it worked.
    from jarvis.mail.account import Account

    account = Account(label=label, address=address, app_password=secret)
    try:
        unread = Mailbox(account, timeout=timeout).unread()
    except MailAuthError as exc:
        return {
            "connected": False,
            "reason": "login_refused",
            "line_ar": f"جوجل رفض الـApp password بتاع {label}. اتأكد إن التحقق بخطوتين شغال وإنك نسخت الـ16 حرف كاملين.",
            "line_en": str(exc),
            "stored": str(path),
            "secret_store": "keyring" if store is not None else "file",
        }
    except MailError as exc:
        return {"connected": False, "reason": "unreachable", "line_ar": f"مش قادر أوصل للسيرفر: {str(exc)[:160]}",
                "line_en": str(exc), "stored": str(path),
                "secret_store": "keyring" if store is not None else "file"}
    return {
        "connected": True,
        "account": account.public(),
        "unread": unread,
        "line_ar": f"اتوصل {label} ({address}). فيه {unread} رسالة مش مقروءة.",
        "line_en": f"{label} ({address}) is connected. {unread} unread.",
        "secret_store": "keyring" if store is not None else "file",
        "stored": str(path),
    }


def remove(label: str) -> dict[str, object]:
    """Take an account out, from the app, without editing anything by hand."""
    wanted = str(label or "").strip().lower()
    entries = _entries()
    kept = [entry for entry in entries
            if wanted not in {str(entry.get("label", "")).lower(), str(entry.get("address", "")).lower()}]
    if len(kept) == len(entries):
        return {"removed": False, "line_ar": f"مفيش حساب اسمه {label}.", "line_en": "No such account."}
    store = _keyring()
    if store is not None:
        for entry in entries:
            if entry not in kept:
                try:
                    store.delete_password(KEYRING_SERVICE, str(entry.get("address", "")))
                except Exception:  # noqa: BLE001
                    pass
    _write(kept)
    return {"removed": True, "accounts": [account.public() for account in load_accounts()],
            "line_ar": f"شلت {label}.", "line_en": f"Removed {label}."}
