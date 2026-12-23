"""One tool: open a named site or an address in the browser profile he is signed into."""
from __future__ import annotations

from jarvis.browser import profile as browser_profile

SESSION_TOOL = "browser_session"


def open_site(text: str) -> dict[str, object]:
    """Open the site he named, in his own profile, and say what actually opened."""
    url, name = browser_profile.resolve_site(text)
    if not url:
        return {
            "status": "refused",
            "action": SESSION_TOOL,
            "reason": "no_site",
            "message": "Name the site: gmail, drive, github, calendar, classroom, youtube studio, or an address.",
            "detail": {"sites": sorted({key for key in browser_profile.SITES if key.isascii()})},
        }
    profiles = browser_profile.find_profiles()
    if not profiles:
        return {
            "status": "failed",
            "action": SESSION_TOOL,
            "reason": "no_browser",
            "message": "Chrome or Edge was not found on this machine.",
            "detail": {"url": url},
        }
    chosen = profiles[0]
    opened = browser_profile.launch(chosen, url)
    detail = dict(opened)
    detail["site"] = name or url
    detail["profiles_found"] = [item.name for item in profiles]
    if not opened.get("opened"):
        return {
            "status": "failed",
            "action": SESSION_TOOL,
            "reason": "launch_failed",
            "message": str(opened.get("reason") or "the browser did not start"),
            "detail": detail,
        }
    return {"status": "ok", "action": SESSION_TOOL, "reason": "", "message": "", "detail": detail}


def describe(result: dict[str, object], *, arabic: bool = True) -> str:
    status = str(result.get("status") or "")
    detail = dict(result.get("detail") or {})
    if status == "refused":
        if arabic:
            return "قولي الموقع: جيميل، درايف، جيت هاب، التقويم، كلاس روم، يوتيوب ستوديو، أو أي لينك."
        return "Name the site: gmail, drive, github, calendar, classroom, youtube studio, or a link."
    if status != "ok":
        message = str(result.get("message") or "")
        if arabic:
            return f"مش قادر أفتح المتصفح: {message}"
        return f"I could not open the browser: {message}"
    browser = str(detail.get("browser") or "")
    url = str(detail.get("url") or "")
    site = str(detail.get("site") or url)
    if detail.get("sign_in_page"):
        # One line, and stop: signing in is his step, never something typed here.
        if arabic:
            return f"فتحت {site} في {browser} بنفس البروفايل بتاعك، بس الصفحة طالبة تسجيل دخول — ده دورك."
        return f"Opened {site} in {browser} with your own profile, but the page is asking you to sign in - that is your step."
    if arabic:
        return f"فتحت {site} في {browser} بنفس البروفايل اللي انت مسجل دخول فيه: {url}"
    return f"Opened {site} in {browser} with the profile you are signed into: {url}"
