"""IMAP and SMTP, in one place, with the errors he can act on.

Reading is headers and a preview first: a listing fetches ``BODY.PEEK[HEADER.FIELDS
(...)]`` plus a 600-byte slice of the text, so a mailbox with a large attachment in
it still lists in one round trip. The full body is downloaded only when he opens one
message. Nothing is ever marked read by a listing - ``PEEK`` is what makes that true.

Every failure is one of three exceptions, and each carries the sentence he should
see: a refused login (the app password, not the Google password), a mailbox that
cannot be reached, and everything else.
"""
from __future__ import annotations

import imaplib
import re
import smtplib
import ssl
from dataclasses import dataclass
from email import message_from_bytes
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr

from jarvis.mail.account import Account, SETUP_STEPS_EN

# Module level so a test can replace them and nothing leaves the machine.
IMAP = imaplib.IMAP4_SSL
SMTP = smtplib.SMTP_SSL

PREVIEW_BYTES = 600
MAX_LIMIT = 25
_HTML_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


class MailError(RuntimeError):
    """Anything the mail layer refuses, with a sentence for him."""

    reason = "mail_unavailable"

    def __init__(self, message: str, *, reason: str = "") -> None:
        super().__init__(message)
        if reason:
            self.reason = reason


class MailAuthError(MailError):
    """The password was refused. That is a setup step, not a bug."""

    reason = "mail_login_failed"

    def __init__(self, message: str = "", *, label: str = "") -> None:
        line = message or (
            f"{label}: " if label else ""
        ) + SETUP_STEPS_EN
        super().__init__(line, reason="mail_login_failed")


class MailUnavailable(MailError):
    """The mailbox could not be reached at all."""

    reason = "mail_unavailable"


@dataclass
class Summary:
    """One message as a listing shows it: no body beyond a preview."""

    uid: str
    sender: str
    subject: str
    date: str
    unread: bool
    preview: str
    account: str = ""

    def public(self) -> dict[str, object]:
        return {
            "id": self.uid,
            "account": self.account,
            "from": self.sender,
            "subject": self.subject,
            "date": self.date,
            "unread": self.unread,
            "preview": self.preview,
        }


def decode(value: object) -> str:
    """A header value with its encoded words decoded, never raising."""
    raw = str(value or "")
    if not raw:
        return ""
    try:
        return _SPACE.sub(" ", str(make_header(decode_header(raw)))).strip()
    except (UnicodeDecodeError, LookupError, ValueError):
        return _SPACE.sub(" ", raw).strip()


def _text_of(payload: bytes, charset: str = "") -> str:
    for encoding in (charset, "utf-8", "cp1256", "latin-1"):
        if not encoding:
            continue
        try:
            return payload.decode(encoding, "replace")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace")


def preview_of(raw: bytes, charset: str = "") -> str:
    """One line of the body: tags out, whitespace collapsed, quotes dropped."""
    text = _text_of(raw, charset)
    text = _HTML_TAG.sub(" ", text)
    text = text.replace("=20", " ").replace("=\r\n", " ")
    text = _SPACE.sub(" ", text).strip()
    return text[:160]


def body_text(message) -> str:
    """The readable body of a parsed message: plain text first, then stripped HTML."""
    plain: list[str] = []
    html: list[str] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        name = (part.get_filename() or "").strip()
        if name:
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        payload = part.get_payload(decode=True) or b""
        text = _text_of(payload, part.get_content_charset() or "")
        if content_type == "text/plain":
            plain.append(text)
        else:
            html.append(text)
    body = "\n".join(plain).strip()
    if not body and html:
        body = "\n".join(_HTML_TAG.sub(" ", item) for item in html)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return body


def attachments_of(message) -> list[dict[str, object]]:
    """Every attachment, by name and size. The bytes are not read here."""
    found: list[dict[str, object]] = []
    for part in message.walk():
        name = (part.get_filename() or "").strip()
        if not name:
            continue
        payload = part.get_payload(decode=True)
        size = len(payload) if isinstance(payload, (bytes, bytearray)) else 0
        found.append({"name": decode(name)[:120], "size": size})
    return found


def _uids(data) -> list[str]:
    out: list[str] = []
    for item in data or []:
        if isinstance(item, (bytes, bytearray)):
            out.extend(piece.decode("ascii", "ignore") for piece in bytes(item).split())
        elif isinstance(item, str):
            out.extend(item.split())
    return [uid for uid in out if uid.isdigit()]


def _literals(data) -> list[bytes]:
    """The literal payloads of a FETCH response, in the order the server sent them."""
    found: list[bytes] = []
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            found.append(bytes(item[1]))
    return found


def _flags(data) -> str:
    parts = [item.decode("utf-8", "replace") if isinstance(item, (bytes, bytearray)) else str(item) for item in data or []]
    return " ".join(parts)


class Mailbox:
    """One account's mailbox. Open it, do one thing, close it."""

    def __init__(self, account: Account, *, timeout: int = 20) -> None:
        self.account = account
        self.timeout = max(5, int(timeout))
        self.connection = None

    # -- opening ---------------------------------------------------------
    def open(self):
        if not self.account.configured:
            raise MailAuthError(label=self.account.label)
        try:
            connection = IMAP(self.account.imap_host, self.account.imap_port, timeout=self.timeout)
        except (OSError, ssl.SSLError, imaplib.IMAP4.error) as exc:
            raise MailUnavailable(
                f"{self.account.label}: the mail server could not be reached ({str(exc)[:120]})"
            ) from exc
        try:
            connection.login(self.account.address, self.account.app_password)
        except imaplib.IMAP4.error as exc:
            try:
                connection.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
            raise MailAuthError(
                f"{self.account.label} ({self.account.address}): the app password was refused. "
                + SETUP_STEPS_EN
            ) from exc
        self.connection = connection
        try:
            connection.select("INBOX", readonly=True)
        except imaplib.IMAP4.error as exc:
            self.close()
            raise MailUnavailable(f"{self.account.label}: INBOX could not be opened ({str(exc)[:120]})") from exc
        return connection

    def close(self) -> None:
        connection, self.connection = self.connection, None
        if connection is None:
            return
        try:
            connection.close()
        except (imaplib.IMAP4.error, OSError):
            pass
        try:
            connection.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    def __enter__(self) -> "Mailbox":
        self.open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- reading ---------------------------------------------------------
    def _summaries(self, uids: list[str], limit: int) -> list[dict[str, object]]:
        connection = self.connection or self.open()
        chosen = uids[-max(1, min(int(limit), MAX_LIMIT)):]
        rows: list[dict[str, object]] = []
        for uid in reversed(chosen):
            try:
                _type, data = connection.uid(
                    "fetch",
                    uid,
                    "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] BODY.PEEK[TEXT]<0.%d>)" % PREVIEW_BYTES,
                )
            except imaplib.IMAP4.error as exc:
                raise MailUnavailable(f"{self.account.label}: the message list could not be read ({str(exc)[:120]})") from exc
            literals = _literals(data)
            header = message_from_bytes(literals[0]) if literals else None
            if header is None:
                continue
            rows.append(
                Summary(
                    uid=str(uid),
                    sender=decode(header.get("From")),
                    subject=decode(header.get("Subject")) or "(no subject)",
                    date=decode(header.get("Date")),
                    unread="\\Seen" not in _flags(data),
                    preview=preview_of(literals[1], "utf-8") if len(literals) > 1 else "",
                    account=self.account.label,
                ).public()
            )
        return rows

    def recent(self, limit: int = 10) -> list[dict[str, object]]:
        connection = self.open()
        try:
            _type, data = connection.uid("search", None, "ALL")
            return self._summaries(_uids(data), limit)
        finally:
            self.close()

    def search(self, criteria: str, limit: int = 10) -> list[dict[str, object]]:
        connection = self.open()
        try:
            charset = "UTF-8" if any(ord(char) > 127 for char in criteria) else None
            if charset:
                _type, data = connection.uid("search", charset, criteria)
            else:
                _type, data = connection.uid("search", None, criteria)
            return self._summaries(_uids(data), limit)
        except imaplib.IMAP4.error as exc:
            raise MailUnavailable(f"{self.account.label}: the search was refused ({str(exc)[:120]})") from exc
        finally:
            self.close()

    def unread(self) -> int:
        connection = self.open()
        try:
            _type, data = connection.uid("search", None, "UNSEEN")
            return len(_uids(data))
        except imaplib.IMAP4.error:
            return 0
        finally:
            self.close()

    def read(self, uid: str) -> dict[str, object]:
        connection = self.open()
        try:
            _type, data = connection.uid("fetch", str(uid), "(BODY.PEEK[])")
            literals = _literals(data)
            if not literals:
                raise MailUnavailable(f"{self.account.label}: message {uid} was not found")
            message = message_from_bytes(literals[0])
            return {
                "id": str(uid),
                "account": self.account.label,
                "address": self.account.address,
                "from": decode(message.get("From")),
                "to": decode(message.get("To")),
                "subject": decode(message.get("Subject")) or "(no subject)",
                "date": decode(message.get("Date")),
                "message_id": str(message.get("Message-ID") or "").strip(),
                "body": body_text(message)[:12000],
                "attachments": attachments_of(message),
            }
        except imaplib.IMAP4.error as exc:
            raise MailUnavailable(f"{self.account.label}: the message could not be read ({str(exc)[:120]})") from exc
        finally:
            self.close()

    # -- writing ---------------------------------------------------------
    def send(
        self,
        to: str,
        subject: str,
        body: str,
        *,
        in_reply_to: str = "",
        references: str = "",
    ) -> dict[str, object]:
        if not self.account.configured:
            raise MailAuthError(label=self.account.label)
        message = EmailMessage()
        name, address = parseaddr(self.account.address)
        message["From"] = formataddr((name or self.account.label, address))
        message["To"] = to
        message["Subject"] = subject
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain=address.split("@")[-1] or None)
        if in_reply_to:
            message["In-Reply-To"] = in_reply_to
            message["References"] = references or in_reply_to
        message.set_content(body)
        try:
            with SMTP(self.account.smtp_host, self.account.smtp_port, timeout=self.timeout) as server:
                server.login(self.account.address, self.account.app_password)
                server.send_message(message)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailAuthError(
                f"{self.account.label} ({self.account.address}): the app password was refused. "
                + SETUP_STEPS_EN
            ) from exc
        except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
            raise MailUnavailable(
                f"{self.account.label}: the mail could not be sent ({str(exc)[:120]})"
            ) from exc
        return {
            "from": self.account.address,
            "to": to,
            "subject": subject,
            "message_id": str(message.get("Message-ID") or ""),
            "account": self.account.label,
        }
