"""The mail tools: what the model can ask for, and what he hears back.

Reading is auto tier: his own mail, on his own machine, and nothing changes when he
reads it. Writing is confirm tier, and the confirmation shows the account, the
recipient, the subject and the body before anything leaves - the preview line is
built here, from the same three fields the send will use, so what he approves is
what goes.

Three accounts, and one of them failing is not the others failing: every read path
tries each account, keeps the ones that worked, and reports the one that did not in
a single line.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from jarvis.core.config import settings
from jarvis.mail import query as mail_query
from jarvis.mail.account import Account, find_account, load_accounts
from jarvis.mail.client import MailAuthError, Mailbox, MailError, MailUnavailable

MAIL_TOOLS: tuple[str, ...] = (
    "email_inbox",
    "email_search",
    "email_read",
    "email_status",
    "email_send",
    "email_reply",
)
# The two that leave the machine, and only after his yes.
MAIL_WRITE_TOOLS: tuple[str, ...] = ("email_send", "email_reply")

INBOX_LIMIT = 10
SEARCH_LIMIT = 10
BODY_PREVIEW_CHARS = 900
STATE_FILE_NAME = "mail_state.json"


def _ok(tool: str, detail: dict[str, object]) -> dict[str, object]:
    return {"status": "ok", "action": tool, "reason": "", "message": "", "detail": detail}


def _failed(tool: str, reason: str, message: str, detail: dict[str, object] | None = None) -> dict[str, object]:
    return {"status": "failed", "action": tool, "reason": reason, "message": message, "detail": detail or {}}


def _refused(tool: str, reason: str, message: str, detail: dict[str, object] | None = None) -> dict[str, object]:
    return {"status": "refused", "action": tool, "reason": reason, "message": message, "detail": detail or {}}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_parts(argument: str) -> list[str]:
    """The argument split on the separators a small model actually writes."""
    text = str(argument or "")
    for separator in ("|", ";", "｜"):
        if separator in text:
            return [piece.strip() for piece in text.split(separator)]
    return [piece.strip() for piece in text.split(",")] if text.count(",") >= 2 else [text.strip()]


def parse_uid_and_account(argument: str) -> tuple[str, str]:
    """("12", "school") out of "school 12", "school:12", "12" and "12 school"."""
    text = str(argument or "").strip()
    if not text:
        return "", ""
    parts = [piece for piece in text.replace(":", " ").replace("|", " ").split() if piece]
    uid = next((piece for piece in parts if mail_query.looks_like_uid(piece)), "")
    label = " ".join(piece for piece in parts if piece != uid).strip()
    return uid, label


class MailService:
    """Every mail tool in one object, with the accounts read fresh on each call."""

    def __init__(self, *, timeout: int | None = None) -> None:
        self.timeout = int(timeout or getattr(settings, "mail_timeout_seconds", 20) or 20)
        self._state_path = Path(settings.data_dir) / STATE_FILE_NAME

    # -- accounts and their state ----------------------------------------
    def accounts(self) -> list[Account]:
        return load_accounts()

    def _state(self) -> dict[str, dict[str, object]]:
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _remember(self, account: Account, *, unread: int | None = None) -> None:
        state = self._state()
        row = dict(state.get(account.label) or {})
        row["last_sync"] = _now()
        if unread is not None:
            row["unread"] = int(unread)
        state[account.label] = row
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            # A state file that cannot be written is not a reason to fail a read.
            pass

    def _mailbox(self, account: Account) -> Mailbox:
        return Mailbox(account, timeout=self.timeout)

    def _one(self, wanted: str) -> Account | None:
        return find_account(self.accounts(), wanted)

    # -- reading ----------------------------------------------------------
    def status(self, account_label: str = "") -> dict[str, object]:
        """Every account on its own line, so one bad password hides nothing."""
        accounts = self.accounts()
        if account_label:
            chosen = find_account(accounts, account_label)
            if chosen is None:
                return _refused(
                    "email_status",
                    "unknown_account",
                    f"There is no mail account called {account_label}.",
                    {"accounts": [account.public() for account in accounts]},
                )
            accounts = [chosen]
        if not accounts:
            return _failed(
                "email_status",
                "not_configured",
                "No mail account is set up yet: create data/mail_accounts.json with a label, "
                "an address and that account's app password.",
                {"accounts": [], "example": _example()},
            )
        state = self._state()
        rows: list[dict[str, object]] = []
        connected = 0
        for account in accounts:
            row = account.public()
            row["last_sync"] = str((state.get(account.label) or {}).get("last_sync") or "")
            row["unread"] = int((state.get(account.label) or {}).get("unread") or 0)
            row["connected"] = False
            row["error"] = ""
            if not account.configured:
                row["error"] = "no app password saved for this account"
            else:
                try:
                    unread = self._mailbox(account).unread()
                except MailError as exc:
                    row["error"] = str(exc)[:300]
                else:
                    row["connected"] = True
                    row["unread"] = unread
                    connected += 1
                    self._remember(account, unread=unread)
                    row["last_sync"] = str((self._state().get(account.label) or {}).get("last_sync") or _now())
            rows.append(row)
        return _ok(
            "email_status",
            {"accounts": rows, "count": len(rows), "connected": connected},
        )

    def inbox(self, limit: int = INBOX_LIMIT, account_label: str = "") -> dict[str, object]:
        return self._read_many("email_inbox", account_label, lambda box: box.recent(limit), limit)

    def search(self, text: str, limit: int = SEARCH_LIMIT, account_label: str = "") -> dict[str, object]:
        built = mail_query.build(text)
        result = self._read_many(
            "email_search", account_label, lambda box: box.search(built.criteria(), limit), limit
        )
        detail = dict(result.get("detail") or {})
        detail["query"] = built.public()
        detail["query_line"] = built.line()
        result["detail"] = detail
        return result

    def _read_many(self, tool: str, account_label: str, action, limit: int) -> dict[str, object]:
        accounts = self.accounts()
        if str(account_label or "").strip().lower() in {"all", "every", "كل", "الكل", "everyone"}:
            account_label = ""
        if not accounts:
            return _failed(
                tool,
                "not_configured",
                "No mail account is set up yet: create data/mail_accounts.json with a label, "
                "an address and that account's app password.",
                {"messages": [], "count": 0, "errors": [], "example": _example()},
            )
        if account_label:
            chosen = find_account(accounts, account_label)
            if chosen is None:
                return _refused(
                    tool,
                    "unknown_account",
                    f"There is no mail account called {account_label}.",
                    {"messages": [], "count": 0, "errors": [], "accounts": [a.public() for a in accounts]},
                )
            accounts = [chosen]
        messages: list[dict[str, object]] = []
        errors: list[dict[str, str]] = []
        used: list[str] = []
        for account in accounts:
            try:
                rows = action(self._mailbox(account))
            except MailError as exc:
                # One account failing does not stop the other two.
                errors.append({"account": account.label, "message": str(exc)[:300], "reason": exc.reason})
                continue
            used.append(account.label)
            for row in rows:
                row["account"] = account.label
                messages.append(row)
            self._remember(account)
        if not used and errors:
            return _failed(tool, "mail_unavailable", errors[0]["message"], {"messages": [], "errors": errors})
        detail = {
            "account": account_label or "all",
            "accounts_used": used,
            "count": len(messages),
            "messages": messages[: max(1, limit) * max(1, len(used))],
            "errors": errors,
        }
        if errors:
            detail["partial"] = True
        return _ok(tool, detail)

    def read(self, uid: str, account_label: str = "") -> dict[str, object]:
        if not mail_query.looks_like_uid(uid):
            return _refused("email_read", "invalid_argument", "I need the message number from the list.")
        accounts = self.accounts()
        if account_label:
            chosen = find_account(accounts, account_label)
            if chosen is None:
                return _refused("email_read", "unknown_account", f"There is no mail account called {account_label}.")
            accounts = [chosen]
        errors: list[dict[str, str]] = []
        for account in accounts:
            try:
                message = self._mailbox(account).read(uid)
            except MailAuthError as exc:
                errors.append({"account": account.label, "message": str(exc)[:300], "reason": exc.reason})
                continue
            except MailUnavailable as exc:
                # The number may simply not exist in this mailbox; try the next one.
                errors.append({"account": account.label, "message": str(exc)[:300], "reason": exc.reason})
                continue
            self._remember(account)
            return _ok("email_read", {"message": message, "account": account.label})
        if not accounts:
            return _failed("email_read", "not_configured", "No mail account is set up yet.")
        return _failed(
            "email_read",
            "not_found",
            f"No message number {uid} in {', '.join(account.label for account in accounts)}.",
            {"errors": errors},
        )

    # -- writing ----------------------------------------------------------
    def send(
        self,
        to: str,
        subject: str,
        body: str,
        *,
        account_label: str = "",
        confirmed: bool = False,
    ) -> dict[str, object]:
        plan = self._write_plan("email_send", to, subject, body, account_label)
        if plan.get("status") != "ok":
            return plan
        account = plan.pop("_account")
        if not confirmed:
            # Nothing is sent without his yes, even if a caller forgets the tier.
            return {
                "status": "confirmation_required",
                "action": "email_send",
                "reason": "needs_confirmation",
                "message": preview("email_send", "", "", "", to=to, subject=subject, body=body,
                                   account_label=account.label, arabic=False),
                "detail": {"account": account.label, "from": account.address, "to": to,
                           "subject": subject, "body": body, "confirmed": False},
            }
        try:
            sent = self._mailbox(account).send(to, subject, body)
        except MailError as exc:
            return _failed("email_send", exc.reason, str(exc)[:300], {"account": account.label, "to": to})
        self._remember(account)
        return _ok(
            "email_send",
            {"sent": True, "account": account.label, "from": sent["from"], "to": sent["to"],
             "subject": sent["subject"], "message_id": sent["message_id"]},
        )

    def reply(
        self,
        uid: str,
        body: str,
        *,
        account_label: str = "",
        confirmed: bool = False,
    ) -> dict[str, object]:
        if not mail_query.looks_like_uid(uid):
            return _refused("email_reply", "invalid_argument", "I need the message number from the list.")
        if not str(body or "").strip():
            return _refused("email_reply", "invalid_argument", "There is nothing to reply with.")
        found = self.read(uid, account_label)
        if found.get("status") != "ok":
            return _failed("email_reply", str(found.get("reason") or "not_found"), str(found.get("message") or ""),
                           dict(found.get("detail") or {}))
        original = dict(dict(found.get("detail") or {}).get("message") or {})
        account = self._one(str(original.get("account") or "")) or self._one(account_label)
        if account is None:
            return _failed("email_reply", "unknown_account", "That message's account is no longer set up.")
        sender = str(original.get("from") or "")
        subject = str(original.get("subject") or "")
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        if not confirmed:
            return {
                "status": "confirmation_required",
                "action": "email_reply",
                "reason": "needs_confirmation",
                "message": preview("email_reply", "", uid, body, to=sender, subject=subject, body=body,
                                   account_label=account.label, arabic=False),
                "detail": {"account": account.label, "from": account.address, "to": sender,
                           "subject": subject, "body": body, "confirmed": False, "id": uid},
            }
        try:
            sent = self._mailbox(account).send(
                sender, subject, body, in_reply_to=str(original.get("message_id") or "")
            )
        except MailError as exc:
            return _failed("email_reply", exc.reason, str(exc)[:300], {"account": account.label, "to": sender})
        self._remember(account)
        return _ok(
            "email_reply",
            {"sent": True, "account": account.label, "from": sent["from"], "to": sent["to"],
             "subject": sent["subject"], "message_id": sent["message_id"], "replied_to": uid},
        )

    def _write_plan(self, tool: str, to: str, subject: str, body: str, account_label: str) -> dict[str, object]:
        recipient = str(to or "").strip()
        if "@" not in recipient or " " in recipient:
            return _refused(tool, "invalid_argument", "I need the recipient's full email address.")
        if not str(body or "").strip():
            return _refused(tool, "invalid_argument", "There is nothing to send.")
        accounts = self.accounts()
        if not accounts:
            return _failed(
                tool,
                "not_configured",
                "No mail account is set up yet: create data/mail_accounts.json with a label, "
                "an address and that account's app password.",
                {"example": _example()},
            )
        if account_label:
            account = find_account(accounts, account_label)
            if account is None:
                return _refused(
                    tool,
                    "unknown_account",
                    f"There is no mail account called {account_label}. "
                    f"The accounts are: {', '.join(item.label for item in accounts)}.",
                    {"accounts": [item.public() for item in accounts]},
                )
        elif len(accounts) == 1:
            account = accounts[0]
        else:
            return _refused(
                tool,
                "account_required",
                f"Which account should send it? The accounts are: {', '.join(item.label for item in accounts)}.",
                {"accounts": [item.public() for item in accounts]},
            )
        if not account.configured:
            return _failed(tool, "not_configured", f"{account.label}: no app password saved for this account.")
        return {"status": "ok", "_account": account}

    # -- one entry point for the dispatcher -------------------------------
    def run_tool(
        self,
        tool: str,
        argument: str,
        text: str = "",
        *,
        chat: str = "",
        confirmed: bool = False,
    ) -> dict[str, object]:
        argument = str(argument or "").strip()
        body = str(text or "").strip()
        if tool == "email_status":
            return self.status(argument)
        if tool == "email_inbox":
            limit, label = _limit_and_label(argument)
            return self.inbox(limit, label)
        if tool == "email_search":
            label, words = _label_and_words(argument)
            if not words:
                return _refused("email_search", "invalid_argument", "What should I search the mail for?")
            return self.search(words, SEARCH_LIMIT, label)
        if tool == "email_read":
            uid, label = parse_uid_and_account(argument)
            return self.read(uid, label)
        if tool == "email_send":
            parts = parse_parts(argument)
            if len(parts) >= 3:
                label, recipient, subject = parts[0], parts[1], parts[2]
                body = body or " | ".join(parts[3:]).strip()
            else:
                # The chat field carries the recipient, the argument the subject,
                # and the body arrives in text - the three fields a model has.
                label, recipient = _label_and_address(chat)
                subject = argument
            return self.send(recipient, subject, body, account_label=label, confirmed=confirmed)
        if tool == "email_reply":
            parts = parse_parts(argument)
            if len(parts) >= 2 and mail_query.looks_like_uid(parts[1]):
                label, uid = parts[0], parts[1]
                body = body or " | ".join(parts[2:]).strip()
            else:
                uid, label = parse_uid_and_account(argument)
            return self.reply(uid, body, account_label=label, confirmed=confirmed)
        return _refused(tool, "unknown_tool", "That mail tool does not exist.")


def _example() -> dict[str, object]:
    from jarvis.mail.account import example_file

    return json.loads(example_file())


def _limit_and_label(argument: str) -> tuple[int, str]:
    words = str(argument or "").replace(":", " ").split()
    numbers = [word for word in words if word.isdigit()]
    label = " ".join(word for word in words if not word.isdigit()).strip()
    if label.lower() in {"all", "every", "الكل"}:
        label = ""
    limit = int(numbers[0]) if numbers else INBOX_LIMIT
    return max(1, min(limit, 25)), label


def _label_and_words(argument: str) -> tuple[str, str]:
    text = str(argument or "").strip()
    for separator in (":", "|", "｜"):
        if separator in text:
            head, _, tail = text.partition(separator)
            if head.strip() and tail.strip():
                return head.strip(), tail.strip()
    return "", text


def _label_and_address(chat: str) -> tuple[str, str]:
    text = str(chat or "").strip()
    for separator in ("|", ":", " "):
        if separator in text:
            head, _, tail = text.partition(separator)
            if "@" in tail:
                return head.strip(), tail.strip()
    return "", text


def preview(
    tool: str,
    chat: str,
    argument: str,
    text: str,
    *,
    to: str = "",
    subject: str = "",
    body: str = "",
    account_label: str = "",
    arabic: bool = True,
) -> str:
    """The exact mail he is being asked to approve: account, to, subject, body."""
    recipient = to or chat
    headline = subject or argument
    content = " ".join((body or text or "").split())
    if len(content) > 300:
        content = content[:299].rstrip() + "…"
    sender = f" ({account_label})" if account_label else ""
    if tool == "email_reply":
        if arabic:
            return f"هردّ{sender} على {recipient} — الموضوع: {headline} — الرد: «{content}»"
        return f'reply{sender} to {recipient} - subject: {headline} - body: "{content}"'
    if arabic:
        return f"هبعت{sender} لـ {recipient} — الموضوع: {headline} — النص: «{content}»"
    return f'send{sender} to {recipient} - subject: {headline} - body: "{content}"'


# -- what he hears ---------------------------------------------------------
def _short(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _size(value: object) -> str:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return ""
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1000:
        return f"{size / 1000:.0f} KB"
    return f"{size} B"


def describe(result: dict[str, object], *, arabic: bool = True) -> str:
    """One reply, written by code: what is in the mailbox, or what went out."""
    status = str(result.get("status") or "")
    tool = str(result.get("action") or "")
    detail = dict(result.get("detail") or {})
    if status == "confirmation_required":
        return str(result.get("message") or "")
    if status == "refused":
        return str(result.get("message") or ("مش قادر أعمل ده." if arabic else "I cannot do that."))
    if status == "failed":
        message = str(result.get("message") or "")
        if arabic:
            return f"حصلت مشكلة في الميل: {_short(message, 300)}"
        return f"Mail failed: {_short(message, 300)}"

    if tool in {"email_send", "email_reply"}:
        to = _short(detail.get("to"), 80)
        subject = _short(detail.get("subject"), 100)
        account = _short(detail.get("account"), 30)
        if arabic:
            return f"اتبعت من {account} لـ {to} — الموضوع: {subject}."
        return f"Sent from {account} to {to} - subject: {subject}."

    if tool == "email_status":
        rows = [row for row in (detail.get("accounts") or []) if isinstance(row, dict)]
        if not rows:
            return "مفيش حساب ميل متظبط." if arabic else "No mail account is set up."
        lines = []
        for row in rows:
            label = _short(row.get("label"), 30)
            address = _short(row.get("address"), 60)
            if row.get("connected"):
                unread = row.get("unread") or 0
                last = _short(row.get("last_sync"), 19)
                if arabic:
                    lines.append(f"- {label} ({address}): متوصل، {unread} غير مقروء، آخر تحديث {last}.")
                else:
                    lines.append(f"- {label} ({address}): connected, {unread} unread, last sync {last}.")
            else:
                reason = _short(row.get("error"), 160)
                if arabic:
                    lines.append(f"- {label} ({address}): مش متوصل — {reason}")
                else:
                    lines.append(f"- {label} ({address}): not connected - {reason}")
        head = "حسابات الميل:" if arabic else "Mail accounts:"
        return "\n".join([head, *lines])

    if tool == "email_read":
        message = dict(detail.get("message") or {})
        if not message:
            return "مفيش رسالة." if arabic else "No message."
        head = (
            f"من: {_short(message.get('from'), 90)}\n"
            f"الموضوع: {_short(message.get('subject'), 120)}\n"
            f"التاريخ: {_short(message.get('date'), 40)} — الحساب: {_short(message.get('account'), 30)}"
            if arabic
            else f"From: {_short(message.get('from'), 90)}\n"
            f"Subject: {_short(message.get('subject'), 120)}\n"
            f"Date: {_short(message.get('date'), 40)} - account: {_short(message.get('account'), 30)}"
        )
        body = str(message.get("body") or "")
        cut = _short(body, BODY_PREVIEW_CHARS)
        lines = [head, "", cut] if cut else [head]
        files = [item for item in (message.get("attachments") or []) if isinstance(item, dict)]
        if files:
            named = "، ".join(f"{_short(item.get('name'), 50)} ({_size(item.get('size'))})" for item in files)
            lines.append(("المرفقات: " if arabic else "Attachments: ") + named)
        return "\n".join(lines)

    messages = [row for row in (detail.get("messages") or []) if isinstance(row, dict)]
    errors = [row for row in (detail.get("errors") or []) if isinstance(row, dict)]
    if not messages:
        line = "مفيش رسايل مطابقة." if arabic else "No matching messages."
    else:
        label = detail.get("account") or "all"
        line = (
            f"لقيت {len(messages)} رسالة" + (f" في {label}" if label != "all" else "")
            if arabic
            else f"Found {len(messages)} messages" + (f" in {label}" if label != "all" else "")
        )
    lines = [line] if messages else [line]
    for index, row in enumerate(messages[:5], start=1):
        account = _short(row.get("account"), 20)
        sender = _short(row.get("from"), 60)
        subject = _short(row.get("subject"), 90)
        date = _short(row.get("date"), 30)
        flag = " •" if row.get("unread") else ""
        if arabic:
            lines.append(f"{index}) [{account}] {sender} — «{subject}»{flag} ({date})")
        else:
            lines.append(f"{index}) [{account}] {sender} - \"{subject}\"{flag} ({date})")
        preview_line = _short(row.get("preview"), 140)
        if preview_line:
            lines.append(f"   {preview_line}")
    for row in errors:
        account = _short(row.get("account"), 20)
        lines.append(
            (f"⚠ {account}: {_short(row.get('message'), 200)}")
            if not arabic
            else f"⚠ {account}: {_short(row.get('message'), 200)}"
        )
    query_line = str(detail.get("query_line") or "")
    if query_line:
        lines.append(query_line)
    return "\n".join(lines)
