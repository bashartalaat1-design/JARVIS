"""Opening a page, and reading one, without a browser JARVIS drives.

Two tools, deliberately small:

* ``open`` puts a URL in the default browser (or Chrome, when the browser service
  finds it). That is all it does: it cannot click, fill, or confirm anything on the
  page, so nothing can pay on its own.
* ``read`` fetches a public page over HTTP and returns its readable text. No
  cookies, no logins, no JavaScript, a hard size cap, and an optional allowlist.

Both refuse a page that looks like a login or a bank page. That check is a
heuristic on the URL and the page text (documented in ``looks_like_login``); it is
not a promise, which is why the tool that could actually do damage, clicking, does
not exist here. Reading a bank page would only ever hand JARVIS text he can read
himself, so the cheap refusal is the right default.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from jarvis.browser.service import BrowserActionError, BrowserService
from jarvis.intelligence.web_research import (
    MAX_PAGE_TEXT,
    WebResearchError,
    WebSearchService,
    _validate_public_url,
)

ACTION_OPEN = "web.open"
ACTION_PAGE_READ = "web.read"

PAGE_ACTIONS = (ACTION_OPEN, ACTION_PAGE_READ)

TOOL_ACTIONS: dict[str, str] = {
    "web_open": ACTION_OPEN,
    "web_page_read": ACTION_PAGE_READ,
}

MAX_URL_CHARS = 2048

# A URL that carries one of these in the host or the path is treated as a login,
# an account page or a payment page: reading it would mean reading his credentials
# or his money, and opening it is something he can do himself in one click.
_LOGIN_TOKENS = (
    "login", "signin", "sign-in", "sign_in", "logon", "log-in", "auth/", "/auth",
    "password", "passwd", "otp", "2fa", "mfa", "verify", "verification",
    "checkout", "payment", "payments", "billing", "invoice-pay", "wallet",
    "transfer", "bank", "banking", "netbanking", "onlinebanking",
)
_BANK_HOSTS = (
    "paypal", "stripe.com", "wise.com", "payoneer", "westernunion", "visa.com",
    "mastercard", "americanexpress", "binance", "coinbase",
)
# The same idea in the page text, for a page that does not say it in the URL.
_LOGIN_TEXT = (
    "enter your password", "your password", "sign in to", "log in to",
    "forgot your password", "card number", "cvv", "one-time code",
    "تسجيل الدخول", "كلمة المرور", "كلمة السر", "ادخل كلمة", "رمز التحقق",
    "رقم البطاقة", "تحويل بنكي", "الرقم السري",
)


def _domain_allowed(host: str, allowed: list[str]) -> bool:
    """'' when any host is allowed, else the host must be one of the entries."""
    if not allowed:
        return True
    host = str(host or "").strip().casefold().rstrip(".")
    if not host:
        return False
    for entry in allowed:
        entry = str(entry or "").strip().casefold().rstrip(".")
        if not entry:
            continue
        if host == entry or host.endswith("." + entry):
            return True
    return False


def looks_like_login(url: str, text: str = "") -> str:
    """'' when the page looks ordinary, else a short reason it is refused.

    Two checks: the URL (host, path, query) and the readable text of the page. Both
    are keyword tests on purpose: a real classifier would need the page, and the
    cost of a false positive here is that he opens the page himself.
    """
    try:
        parsed = urlsplit(str(url or ""))
    except ValueError:
        return "invalid_url"
    host = (parsed.hostname or "").casefold()
    target = f"{host}{parsed.path or ''}{'?' + parsed.query if parsed.query else ''}".casefold()
    for token in _BANK_HOSTS:
        if token in host:
            return "bank_page"
    for token in _LOGIN_TOKENS:
        if token in target:
            return "bank_page" if token in {"bank", "banking", "netbanking", "onlinebanking"} else "login_page"
    lowered = str(text or "").casefold()
    if lowered:
        for phrase in _LOGIN_TEXT:
            if phrase in lowered:
                return "bank_page" if any(word in phrase for word in ("card", "بطاقة", "بنكي")) else "login_page"
    return ""


class PageReader:
    """Open a URL, or read it as text, inside a fixed set of limits."""

    def __init__(
        self,
        *,
        web: WebSearchService | None = None,
        browser: BrowserService | None = None,
        allowed_domains: str | list[str] | None = None,
        audit: Any = None,
    ):
        self.web = web or WebSearchService()
        self.browser = browser or BrowserService(web=self.web)
        if isinstance(allowed_domains, str):
            entries = [part.strip() for part in allowed_domains.split(",")]
        else:
            entries = [str(part).strip() for part in (allowed_domains or [])]
        self.allowed_domains = [entry for entry in entries if entry]
        self.audit = audit

    def open(self, url: str) -> dict[str, Any]:
        target = str(url or "").strip()
        if not target:
            return _refused(ACTION_OPEN, "invalid_argument", "There is no address to open.")
        if len(target) > MAX_URL_CHARS:
            return _refused(ACTION_OPEN, "invalid_argument", "That address is too long.")
        if "://" not in target:
            target = "https://" + target
        try:
            safe = _validate_public_url(target)
        except WebResearchError as exc:
            return self._finish(_refused(ACTION_OPEN, "invalid_url", str(exc)[:200]))
        reason = looks_like_login(safe)
        if reason:
            return self._finish(
                _refused(
                    ACTION_OPEN,
                    reason,
                    "That looks like a login or a payment page, so I will not open it for you.",
                    {"url": safe},
                )
            )
        try:
            opened = self.browser.open_url(safe)
        except (BrowserActionError, OSError) as exc:
            return self._finish(_refused(ACTION_OPEN, "browser_unavailable", str(exc)[:200]))
        except Exception as exc:  # webbrowser can raise whatever the platform handler raises
            return self._finish(
                _refused(ACTION_OPEN, "browser_unavailable", f"{type(exc).__name__}: {exc}"[:200])
            )
        return self._finish(
            _ok(
                ACTION_OPEN,
                {
                    "url": str(opened.get("url") or safe),
                    "browser": str(opened.get("browser") or ""),
                    "method": str(opened.get("method") or ""),
                },
            )
        )

    def read(self, url: str) -> dict[str, Any]:
        target = str(url or "").strip()
        if not target:
            return _refused(ACTION_PAGE_READ, "invalid_argument", "There is no address to read.")
        if len(target) > MAX_URL_CHARS:
            return _refused(ACTION_PAGE_READ, "invalid_argument", "That address is too long.")
        if "://" not in target:
            target = "https://" + target
        try:
            safe = _validate_public_url(target)
        except WebResearchError as exc:
            return self._finish(_refused(ACTION_PAGE_READ, "invalid_url", str(exc)[:200]))
        host = urlsplit(safe).hostname or ""
        if not _domain_allowed(host, self.allowed_domains):
            return self._finish(
                _refused(
                    ACTION_PAGE_READ,
                    "domain_not_allowed",
                    f"{host[:80]} is not on the list of sites this reader may open.",
                    {"host": host[:120], "allowed": self.allowed_domains[:20]},
                )
            )
        reason = looks_like_login(safe)
        if reason:
            return self._finish(
                _refused(
                    ACTION_PAGE_READ,
                    reason,
                    "That looks like a login or a payment page, so I will not read it.",
                    {"url": safe},
                )
            )
        try:
            page = self.web.read_page(safe)
        except WebResearchError as exc:
            return self._finish(_refused(ACTION_PAGE_READ, "unreadable", str(exc)[:200]))
        text = str(page.get("text") or "")
        reason = looks_like_login(str(page.get("url") or safe), text)
        if reason:
            return self._finish(
                _refused(
                    ACTION_PAGE_READ,
                    reason,
                    "That page asks for a login or a payment, so I stopped reading it.",
                    {"url": str(page.get("url") or safe)},
                )
            )
        detail = {
            "title": str(page.get("title") or "")[:300],
            "url": str(page.get("url") or safe),
            "domain": str(page.get("domain") or host),
            "text": text[:MAX_PAGE_TEXT],
            "chars": len(text),
            "truncated": bool(page.get("truncated")),
            "links": list(page.get("links") or [])[:20],
            "cookies_sent": False,
        }
        return self._finish(_ok(ACTION_PAGE_READ, detail))

    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """Run one chat tool by name; the URL is the argument."""
        action = TOOL_ACTIONS.get(str(tool or "").strip())
        if action is None:
            return self._finish(
                _refused(str(tool or "web"), "unknown_tool", "That browser tool does not exist.")
            )
        target = str(argument or "").strip() or str(text or "").strip()
        if not target:
            return self._finish(
                _refused(action, "invalid_argument", "Give me the address, like example.com.")
            )
        return self.open(target) if action == ACTION_OPEN else self.read(target)

    def _audit(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event, detail)
        except Exception:
            pass

    def _finish(self, result: dict[str, Any]) -> dict[str, Any]:
        detail = dict(result.get("detail") or {})
        self._audit(
            "web_page_opened" if result.get("action") == ACTION_OPEN and result.get("status") == "ok"
            else "web_page_read" if result.get("status") == "ok"
            else "web_page_refused",
            {
                "action": str(result.get("action") or ""),
                "status": str(result.get("status") or ""),
                "url": str(detail.get("url") or "")[:300],
                "domain": str(detail.get("domain") or "")[:120],
                "chars": int(detail.get("chars") or 0),
                "reason": str(result.get("reason") or ""),
            },
        )
        return result


def _ok(action: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {"status": "ok", "action": action, "reason": "", "message": "", "detail": detail}


def _refused(action: str, reason: str, message: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "refused",
        "action": action,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def describe_page_action(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after opening or reading a page."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    url = str(detail.get("url") or "")
    host = str(detail.get("domain") or "") or (urlsplit(url).hostname or "")

    if status == "ok":
        if action == ACTION_OPEN:
            return (
                f"فتحت {host} في المتصفح."
                if arabic
                else f"Opened {host} in the browser."
            )
        title = str(detail.get("title") or host)
        chars = int(detail.get("chars") or 0)
        text = str(detail.get("text") or "").strip()
        preview = text[:400]
        more = len(text) > 400 or bool(detail.get("truncated"))
        if arabic:
            line = f"قرأت «{title}»: {preview}"
            if more:
                line += "… وفيه باقي"
            return line + "."
        line = f'Read "{title}": {preview}'
        if more:
            line += "… and there is more"
        return line + "."

    if status == "refused":
        if reason in {"login_page", "bank_page"}:
            return (
                "الصفحة دي صفحة دخول أو دفع، فمش هفتحها ولا هقراها. افتحها انت."
                if arabic
                else "That is a login or payment page, so I will not open or read it. Open it yourself."
            )
        if reason == "domain_not_allowed":
            allowed = "، ".join(str(item) for item in (detail.get("allowed") or [])[:5])
            if arabic:
                return f"الموقع ده مش في القائمة المسموح بيها. المسموح: {allowed}."
            return f"That site is not on the allowed list. Allowed: {allowed}."
        if reason == "invalid_url":
            return (
                "العنوان ده مش عنوان ويب صحيح، أو إنه داخلي مش عام."
                if arabic
                else "That is not a valid public web address."
            )
        if reason == "invalid_argument":
            return (
                "قولي عنوان الصفحة، زي example.com."
                if arabic
                else "Give me the address, like example.com."
            )
        if reason == "browser_unavailable":
            return (
                "المتصفح ما فتحش."
                if arabic
                else "The browser did not open."
            )
        if reason == "unreadable":
            return (
                "الصفحة ما رجعتش نص أقراه."
                if arabic
                else "The page returned no readable text."
            )
        return ("مش هعمل ده." if arabic else "I will not do that.")

    return ("مش عارف أقول إيه حصل." if arabic else "I cannot say what happened.")
