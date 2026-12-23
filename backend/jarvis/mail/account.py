"""His mail accounts, and where their passwords live.

Three addresses, one file, no password in the repo and no password in a log line.
The file is ``data/mail_accounts.json`` (the data folder is gitignored and is not
part of any package), and an entry either carries the password, names the
environment variable that carries it, or writes ``${VAR}`` in its place:

    {"accounts": [
      {"label": "personal", "address": "talaatbashar2010@gmail.com",
       "app_password_env": "MAIL_PERSONAL_APP_PASSWORD"},
      {"label": "school", "address": "talaatbashar16@gmail.com",
       "app_password": "abcdefghijklmnop"}
    ]}

A single account can also come from ``.env`` (``JARVIS_EMAIL_ADDRESS`` and
``JARVIS_EMAIL_APP_PASSWORD``), which is the one-account shortcut; the file wins
when it exists, because that is the one with the labels.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from jarvis.core.config import settings

ACCOUNTS_FILE_NAME = "mail_accounts.json"
DEFAULT_IMAP_HOST = "imap.gmail.com"
DEFAULT_IMAP_PORT = 993
DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 465

SETUP_STEPS_EN = (
    "Turn on 2-Step Verification for the Google account, then create an app password at "
    "myaccount.google.com/apppasswords and put its 16 characters in data/mail_accounts.json "
    "under that account's \"app_password\" (or in the environment variable it names). "
    "The normal Google password will not work, and it must never be typed here."
)
SETUP_STEPS_AR = (
    "شغّل التحقق بخطوتين على حساب جوجل، وبعدها اعمل «App password» من "
    "myaccount.google.com/apppasswords وحط الـ16 حرف في data/mail_accounts.json "
    "تحت \"app_password\" بتاع الحساب (أو في المتغير اللي بيشاور عليه). "
    "الباسورد العادي بتاع جوجل مش هينفع، وما ينفعش يتكتب هنا."
)


@dataclass(frozen=True)
class Account:
    """One mailbox. The password never appears in a repr, a log line or a reply."""

    label: str
    address: str
    app_password: str = field(default="", repr=False)
    imap_host: str = DEFAULT_IMAP_HOST
    imap_port: int = DEFAULT_IMAP_PORT
    smtp_host: str = DEFAULT_SMTP_HOST
    smtp_port: int = DEFAULT_SMTP_PORT

    @property
    def configured(self) -> bool:
        return bool(self.address.strip() and self.app_password.strip())

    @property
    def key(self) -> str:
        return self.label.strip().lower()

    def public(self) -> dict[str, object]:
        """Everything about the account except the password."""
        return {
            "label": self.label,
            "address": self.address,
            "configured": self.configured,
            "imap_host": self.imap_host,
        }


def accounts_path() -> Path:
    configured = str(getattr(settings, "mail_accounts_file", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(settings.data_dir) / ACCOUNTS_FILE_NAME


def _keyring_password(address: str) -> str:
    """The password the OS secret store holds for this address, if there is one."""
    try:
        import keyring  # type: ignore

        return str(keyring.get_password("jarvis-mail", address) or "").strip()
    except Exception:  # noqa: BLE001 - no store, or a locked one, is not an error
        return ""


def _password_from(entry: dict[str, object]) -> str:
    """The password, from the entry itself or from the variable it names."""
    if entry.get("app_password_keyring"):
        stored = _keyring_password(str(entry.get("address") or "").strip())
        if stored:
            return stored
    env_name = str(entry.get("app_password_env") or "").strip()
    if env_name:
        return str(os.environ.get(env_name, "") or "").strip()
    direct = str(entry.get("app_password") or "").strip()
    if direct.startswith("${") and direct.endswith("}"):
        return str(os.environ.get(direct[2:-1], "") or "").strip()
    if direct.lower().startswith("env:"):
        return str(os.environ.get(direct[4:].strip(), "") or "").strip()
    return direct


def _int(value: object, default: int) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _account(entry: dict[str, object], index: int) -> Account | None:
    address = str(entry.get("address") or "").strip()
    if "@" not in address:
        return None
    label = str(entry.get("label") or "").strip() or address.split("@")[0] or f"account{index + 1}"
    return Account(
        label=label[:40],
        address=address,
        app_password=_password_from(entry),
        imap_host=str(entry.get("imap_host") or DEFAULT_IMAP_HOST).strip(),
        imap_port=_int(entry.get("imap_port"), DEFAULT_IMAP_PORT),
        smtp_host=str(entry.get("smtp_host") or DEFAULT_SMTP_HOST).strip(),
        smtp_port=_int(entry.get("smtp_port"), DEFAULT_SMTP_PORT),
    )


def load_accounts() -> list[Account]:
    """Every account he configured, in the order the file lists them."""
    entries: list[dict[str, object]] = []
    path = accounts_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        raw = data.get("accounts") if isinstance(data, dict) else None
        if isinstance(raw, list):
            entries = [item for item in raw if isinstance(item, dict)]
    if not entries:
        env_address = str(getattr(settings, "email_address", "") or "").strip()
        if env_address:
            entries = [
                {
                    "label": "personal",
                    "address": env_address,
                    "app_password_env": "JARVIS_EMAIL_APP_PASSWORD",
                }
            ]
    accounts: list[Account] = []
    for index, entry in enumerate(entries):
        account = _account(entry, index)
        if account is not None:
            accounts.append(account)
    return accounts


def find_account(accounts: list[Account], wanted: str) -> Account | None:
    """The account a label or an address names, or None."""
    needle = str(wanted or "").strip().lower()
    if not needle:
        return None
    for account in accounts:
        if account.key == needle or account.address.lower() == needle:
            return account
    for account in accounts:
        if needle in account.key or needle in account.address.lower():
            return account
    return None


def example_file() -> str:
    """The file to create, with the real addresses he gave and no passwords in it."""
    return json.dumps(
        {
            "accounts": [
                {
                    "label": "personal",
                    "address": "talaatbashar2010@gmail.com",
                    "app_password_env": "MAIL_PERSONAL_APP_PASSWORD",
                },
                {
                    "label": "school",
                    "address": "talaatbashar16@gmail.com",
                    "app_password_env": "MAIL_SCHOOL_APP_PASSWORD",
                },
                {
                    "label": "work",
                    "address": "bashartalaat1@gmail.com",
                    "app_password_env": "MAIL_WORK_APP_PASSWORD",
                },
            ]
        },
        ensure_ascii=False,
        indent=2,
    )
