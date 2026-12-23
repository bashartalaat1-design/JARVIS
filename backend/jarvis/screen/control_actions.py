"""Click a control by the name written on it, instead of by coordinates.

``input.py`` clicks a point. A point is a bad way to ask for something: the
dialog moves, the ribbon reflows, the window is not where it was yesterday. This
module turns "دوس على حفظ" into the point in the middle of the button that says
"حفظ", and then sends that click through the same input layer, so the secure
desktop check, the password-field check, the screen bounds and the audit row are
exactly the ones a coordinate click gets.

Three steps, in this order:

1. read the window in front with UI Automation and match the name
   (``controls.find_control``);
2. when the accessibility tree has no match, screenshot the window and read the
   words off it with Tesseract (``ocr.OcrFallback``);
3. refuse a disabled or invisible control, and refuse everything on the secure
   desktop; otherwise click the centre of the box that matched.

The audit row records the window title, the name that matched and how well it
matched. It never records the text of the screen: a screenshot's words are the
user's document, not a log line.
"""
from __future__ import annotations

from typing import Any, Callable

from jarvis.screen import controls as control_tree
from jarvis.screen.controls import QUALITY_RANK, UIInspectionError
from jarvis.screen.ocr import OcrFallback

ACTION_FIND = "screen.find"
ACTION_CLICK_CONTROL = "screen.click"

SCREEN_ACTIONS = (ACTION_FIND, ACTION_CLICK_CONTROL)

# Chat tool name -> the primitive it runs. One table for the tool list, the
# dispatch in ``main.py`` and this module, so the three cannot drift apart.
TOOL_ACTIONS: dict[str, str] = {
    "screen_find": ACTION_FIND,
    "screen_click": ACTION_CLICK_CONTROL,
}

MAX_QUERY_CHARS = 120
MATCH_LIMIT = 8
MAX_CLICKS = 3
BUTTONS = ("left", "right", "middle")

_BUTTON_AR = {"left": "شمال", "right": "يمين", "middle": "بالنص"}


def _ok(action: str, window_title: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ok",
        "action": action,
        "window_title": window_title,
        "reason": "",
        "message": "",
        "detail": detail,
    }


def _refused(action: str, reason: str, message: str, *, window_title: str = "", detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "refused",
        "action": action,
        "window_title": window_title,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def _failed(action: str, reason: str, message: str, *, window_title: str = "", detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "failed",
        "action": action,
        "window_title": window_title,
        "reason": reason,
        "message": message,
        "detail": detail or {},
    }


def _centre(bounds: dict[str, Any]) -> tuple[int, int]:
    left = int(bounds.get("left", 0))
    top = int(bounds.get("top", 0))
    right = int(bounds.get("right", 0))
    bottom = int(bounds.get("bottom", 0))
    return (left + right) // 2, (top + bottom) // 2


def _clickable(match: dict[str, Any]) -> str:
    """'' when the control can be clicked, else the reason it cannot."""
    if not bool(match.get("enabled", True)):
        return "control_disabled"
    if not bool(match.get("visible", True)):
        return "control_not_visible"
    bounds = match.get("bounds") or {}
    try:
        if int(bounds.get("right", 0)) - int(bounds.get("left", 0)) <= 0:
            return "control_has_no_size"
        if int(bounds.get("bottom", 0)) - int(bounds.get("top", 0)) <= 0:
            return "control_has_no_size"
    except (TypeError, ValueError):
        return "control_has_no_size"
    return ""


class ControlActions:
    """Find a control by name, and click it through the existing input layer."""

    def __init__(
        self,
        input_controller: Any,
        *,
        audit: Any = None,
        finder: Callable[..., dict[str, Any]] | None = None,
        ocr: OcrFallback | None = None,
    ):
        self.input = input_controller
        self.audit = audit
        self._finder = finder or control_tree.find_control
        self.ocr = ocr if ocr is not None else OcrFallback()

    # -- reading ----------------------------------------------------------
    def find(self, text: str, limit: int = MATCH_LIMIT) -> dict[str, Any]:
        """What on this window matches the name, best first. Read-only."""
        wanted = str(text or "").strip()[:MAX_QUERY_CHARS]
        if not wanted:
            return self._finish(
                _refused(ACTION_FIND, "invalid_argument", "There is no control name to look for.")
            )
        uia = self._uia_matches(wanted, limit)
        window_title = str(uia.get("window_title") or "")
        matches = list(uia.get("matches") or [])
        source = "uia"
        ocr_note: dict[str, Any] = {}
        if not matches:
            fallback = self._ocr_matches(wanted, uia.get("window_bounds"), limit)
            ocr_note = {key: value for key, value in fallback.items() if key != "matches"}
            if fallback.get("matches"):
                matches = list(fallback["matches"])
                source = "ocr"
        detail = {
            "query": wanted,
            "source": source,
            "matches": matches,
            "count": len(matches),
            "scanned": int(uia.get("scanned") or 0),
            "window_title": window_title,
        }
        if ocr_note:
            detail["ocr"] = ocr_note
        if uia.get("error"):
            detail["uia_error"] = uia["error"]
        result = _ok(ACTION_FIND, window_title, detail)
        self._audit(
            "screen_control_found",
            {
                "window_title": window_title,
                "query": wanted,
                "count": len(matches),
                "source": source,
                "match_quality": str(matches[0].get("quality") or "") if matches else "",
            },
        )
        return result

    # -- clicking ---------------------------------------------------------
    def click(self, text: str, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        """Click the middle of the control that matches ``text``."""
        wanted = str(text or "").strip()[:MAX_QUERY_CHARS]
        if not wanted:
            return self._finish(
                _refused(ACTION_CLICK_CONTROL, "invalid_argument", "There is no control name to click.")
            )
        button_name = str(button or "left").strip().casefold()
        if button_name not in BUTTONS:
            return self._finish(
                _refused(ACTION_CLICK_CONTROL, "invalid_argument", f"Unknown mouse button: {button_name[:20]}")
            )
        try:
            count = min(max(int(clicks), 1), MAX_CLICKS)
        except (TypeError, ValueError):
            return self._finish(
                _refused(ACTION_CLICK_CONTROL, "invalid_argument", "The click count must be a whole number.")
            )

        # The secure desktop has no window worth reading, and its tree is the
        # system's, not his: refuse before a single element is inspected.
        blocked = self._guard()
        if blocked is not None:
            return blocked

        uia = self._uia_matches(wanted, MATCH_LIMIT)
        window_title = str(uia.get("window_title") or "")
        source = "uia"
        match = self._best(uia.get("matches") or [])
        ocr_note: dict[str, Any] = {}
        if match is None:
            fallback = self._ocr_matches(wanted, uia.get("window_bounds"), MATCH_LIMIT)
            ocr_note = {key: value for key, value in fallback.items() if key != "matches"}
            source = "ocr"
            match = self._best(fallback.get("matches") or [])
        if match is None:
            detail: dict[str, Any] = {
                "query": wanted,
                "window_title": window_title,
                "scanned": int(uia.get("scanned") or 0),
                "ocr": ocr_note,
            }
            if uia.get("error"):
                detail["uia_error"] = uia["error"]
            status = str(ocr_note.get("status") or "")
            if status == "ocr_unavailable":
                # No accessibility match and no OCR engine: say exactly that.
                result = {
                    "status": "ocr_unavailable",
                    "action": ACTION_CLICK_CONTROL,
                    "window_title": window_title,
                    "reason": str(ocr_note.get("reason") or "ocr_unavailable"),
                    "message": "No control matched, and the OCR fallback is not available.",
                    "detail": detail,
                }
                return self._finish(result)
            return self._finish(
                _refused(
                    ACTION_CLICK_CONTROL,
                    "not_found",
                    f'Nothing on this window matches "{wanted[:60]}".',
                    window_title=window_title,
                    detail=detail,
                )
            )

        problem = _clickable(match)
        if problem:
            return self._finish(
                _refused(
                    ACTION_CLICK_CONTROL,
                    problem,
                    f'The control "{str(match.get("name") or "")[:60]}" cannot be clicked right now.',
                    window_title=window_title,
                    detail={
                        "query": wanted,
                        "matched_name": str(match.get("name") or ""),
                        "match_quality": str(match.get("quality") or ""),
                        "control_type": str(match.get("control_type") or ""),
                        "bounds": match.get("bounds") or {},
                        "source": source,
                        "window_title": window_title,
                    },
                )
            )

        x, y = _centre(match.get("bounds") or {})
        clicked = self.input.click(x, y, button_name, count)
        clicked_detail = dict(clicked.get("detail") or {})
        clicked_detail.update({
            "matched_name": str(match.get("name") or ""),
            "match_quality": str(match.get("quality") or ""),
            "control_type": str(match.get("control_type") or ""),
            "automation_id": str(match.get("automation_id") or ""),
            "bounds": match.get("bounds") or {},
            "source": source,
            "window_title": str(clicked.get("window_title") or window_title),
            "query": wanted,
        })
        if ocr_note:
            clicked_detail["ocr"] = ocr_note
        if "confidence" in match:
            clicked_detail["ocr_confidence"] = float(match.get("confidence") or 0.0)
        clicked["detail"] = clicked_detail
        if clicked.get("status") == "ok":
            clicked["action"] = ACTION_CLICK_CONTROL
        self._audit(
            "screen_control_clicked" if clicked.get("status") == "ok" else "screen_control_click_refused",
            {
                "window_title": clicked_detail.get("window_title") or "",
                "matched_name": clicked_detail["matched_name"][:160],
                "match_quality": clicked_detail["match_quality"],
                "source": source,
                "control_type": clicked_detail["control_type"],
                "x": x,
                "y": y,
                "status": str(clicked.get("status") or ""),
            },
        )
        return clicked

    # -- one entry point for chat ----------------------------------------
    def run_tool(self, tool: str, argument: str = "", text: str = "") -> dict[str, Any]:
        """Run one chat tool by name, with the model's argument as the name."""
        action = TOOL_ACTIONS.get(str(tool or "").strip())
        if action is None:
            return self._finish(
                _refused(str(tool or "screen"), "unknown_tool", "That screen tool does not exist.")
            )
        wanted = str(argument or "").strip() or str(text or "").strip()
        if not wanted:
            return self._finish(
                _refused(action, "invalid_argument", "Say the name of the control, like «حفظ».")
            )
        if action == ACTION_FIND:
            return self.find(wanted)
        spoken = f"{argument} {text}".casefold()
        button = "left"
        if "right" in spoken or "يمين" in spoken:
            button = "right"
        elif "middle" in spoken or "بالنص" in spoken or "وسط" in spoken:
            button = "middle"
        clicks = 2 if any(word in spoken for word in ("double", "دبل", "مرتين")) else 1
        return self.click(wanted, button, clicks)

    # -- internals --------------------------------------------------------
    def _guard(self) -> dict[str, Any] | None:
        """The input layer's own secure-desktop and password-field check."""
        guard = getattr(self.input, "guard", None)
        if not callable(guard):
            return None
        return guard(ACTION_CLICK_CONTROL, needs_focus=True)

    def _uia_matches(self, wanted: str, limit: int) -> dict[str, Any]:
        try:
            found = self._finder(wanted, limit=limit)
        except UIInspectionError as exc:
            return {"matches": [], "window_title": "", "scanned": 0, "error": str(exc)[:160]}
        except Exception as exc:  # a tree that will not open is not a crash
            return {"matches": [], "window_title": "", "scanned": 0, "error": f"{type(exc).__name__}: {exc}"[:160]}
        window = dict(found.get("window") or {})
        return {
            "matches": list(found.get("matches") or []),
            "window_title": str(found.get("window_title") or window.get("title") or ""),
            "window_bounds": window.get("bounds"),
            "scanned": int(found.get("scanned") or 0),
        }

    def _ocr_matches(self, wanted: str, window_bounds: Any, limit: int) -> dict[str, Any]:
        prepare = getattr(self.input, "prepare_for_capture", None)
        if callable(prepare):
            try:
                prepare()
            except Exception:
                pass
        screen_bounds = None
        bounds_reader = getattr(self.input, "screen_bounds", None)
        if callable(bounds_reader):
            try:
                screen_bounds = bounds_reader()
            except Exception:
                screen_bounds = None
        return self.ocr.find(
            wanted,
            screen_bounds=screen_bounds,
            window_bounds=window_bounds if isinstance(window_bounds, dict) else None,
            limit=limit,
        )

    @staticmethod
    def _best(matches: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The best match, whether or not it can be clicked.

        A disabled "حفظ" is still the button he meant. Picking a clickable prefix
        match instead would click a control he did not ask for, so the disabled one
        is returned and the refusal says it is disabled. Inside one quality an
        enabled, visible control still wins, which is what keeps a hidden copy of
        the same label out of the way.
        """
        if not matches:
            return None
        return min(
            matches,
            key=lambda item: (
                QUALITY_RANK.get(str(item.get("quality")), 9),
                0 if bool(item.get("enabled", True)) else 1,
                0 if bool(item.get("visible", True)) else 1,
            ),
        )

    def _audit(self, event: str, detail: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event, detail)
        except Exception:
            pass

    def _finish(self, result: dict[str, Any]) -> dict[str, Any]:
        """Log a refusal or failure the input layer never saw, and pass it back."""
        if result.get("status") != "ok":
            self._audit(
                "screen_control_refused",
                {
                    "action": str(result.get("action") or ""),
                    "status": str(result.get("status") or ""),
                    "reason": str(result.get("reason") or ""),
                    "window_title": str(result.get("window_title") or ""),
                },
            )
        return result


def describe_control_action(result: dict[str, Any], *, arabic: bool = True) -> str:
    """The one sentence JARVIS says after a find or a click. Written by code."""
    action = str(result.get("action") or "")
    status = str(result.get("status") or "")
    reason = str(result.get("reason") or "")
    detail = dict(result.get("detail") or {})
    title = str(result.get("window_title") or "").strip()
    where_ar = f" في {title}" if title else ""
    where_en = f' in "{title}"' if title else ""
    matched = str(detail.get("matched_name") or "").strip()

    if status == "ok":
        if action == ACTION_FIND:
            count = int(detail.get("count") or 0)
            names = [str(item.get("name") or "") for item in (detail.get("matches") or [])[:4]]
            names = [name for name in names if name]
            if not count:
                return (
                    f"مفيش حاجة على الشاشة اسمها «{detail.get('query', '')}»{where_ar}."
                    if arabic
                    else f'Nothing on this window matches "{detail.get("query", "")}"{where_en}.'
                )
            joined = "، ".join(f"«{name}»" for name in names)
            if arabic:
                return f"لقيت {count} عنصر مطابق: {joined}{where_ar}."
            return f"Found {count} matches: {joined}{where_en}."
        if action == ACTION_CLICK_CONTROL:
            button = str(detail.get("button") or "left")
            count = int(detail.get("clicks") or 1)
            source = str(detail.get("source") or "uia")
            if arabic:
                if button == "left" and count == 1:
                    line = f"دوست على «{matched}»{where_ar}."
                elif button == "left":
                    line = f"دوست مرتين على «{matched}»{where_ar}." if count == 2 else f"دوست {count} مرات على «{matched}»{where_ar}."
                else:
                    side = "كليك يمين" if button == "right" else "كليك بالنص"
                    line = f"دوست {side} على «{matched}»{where_ar}."
                if source == "ocr":
                    line += " (لقيتها بالقراءة من الشاشة)"
                return line
            times = "" if count == 1 else f" {count} times"
            line = f'Clicked "{matched}"{where_en}{times}.'
            if source == "ocr":
                line += " (found by reading the screen)"
            return line
        return "تم." if arabic else "Done."

    if status == "ocr_unavailable":
        code = str(detail.get("ocr", {}).get("reason") or reason)
        if arabic:
            if code == "tesseract_binary_missing":
                return "مفيش عنصر بالاسم ده في شجرة الويندوز، وقراءة الشاشة محتاجة Tesseract مش متثبت على الجهاز."
            if code == "pytesseract_missing":
                return "مفيش عنصر بالاسم ده، ومكتبة pytesseract مش متثبتة فمش أقدر أقرا الشاشة."
            return "مفيش عنصر بالاسم ده، وقراءة الشاشة مش شغالة دلوقتي."
        if code == "tesseract_binary_missing":
            return "No control matched, and reading the screen needs Tesseract, which is not installed."
        if code == "pytesseract_missing":
            return "No control matched, and the pytesseract package is not installed, so I cannot read the screen."
        return "No control matched, and screen reading is not available."

    if status == "refused":
        if reason == "secure_desktop":
            return (
                "مش هقدر أتحكم دلوقتي: اللي قدامي شاشة ويندوز الآمنة (UAC أو شاشة القفل)."
                if arabic
                else "I cannot act right now: the secure desktop (UAC or the lock screen) is in front."
            )
        if reason == "password_field":
            return (
                "مش هدوس في خانة كلمة سر. اكتبها انت وبعدها أكمل."
                if arabic
                else "I will not click in a password field. Type it yourself and I will continue."
            )
        if reason == "control_disabled":
            return (
                f"«{matched}» موجود{where_ar} بس معمول له تعطيل دلوقتي."
                if arabic
                else f'"{matched}" is there{where_en} but it is disabled right now.'
            )
        if reason == "control_not_visible":
            return (
                f"«{matched}» مش ظاهر على الشاشة دلوقتي."
                if arabic
                else f'"{matched}" is not visible right now.'
            )
        if reason == "control_has_no_size":
            return (
                f"«{matched}» مالوش مساحة على الشاشة، فمش عارف أدوس فين."
                if arabic
                else f'"{matched}" has no size on screen, so there is nowhere to click.'
            )
        if reason == "not_found":
            query = str(detail.get("query") or "")
            return (
                f"مفيش حاجة على الشاشة اسمها «{query}»{where_ar}."
                if arabic
                else f'Nothing on this window matches "{query}"{where_en}.'
            )
        if reason == "invalid_argument":
            return (
                "قولي اسم الزرار اللي عايز أدوس عليه، زي «حفظ»."
                if arabic
                else 'Tell me the name of the control, like "Save".'
            )
        if reason == "permission_denied":
            return ("الإجراء ده ممنوع عندي." if arabic else "That action is in my never tier.")
        if reason in {"not_windows", "unavailable"}:
            return (
                "قراءة الشاشة والضغط على عنصر بالاسم شغالين على ويندوز بس."
                if arabic
                else "Reading the screen and clicking a control by name only works on Windows."
            )
        return ("مش هعمل ده." if arabic else "I will not do that.")

    if status == "failed":
        error = str(detail.get("error") or detail.get("reason") or "")
        suffix = f" ({error})" if error else ""
        return (
            f"حاولت أدوس على «{matched}» بس ويندوز ما قبلش الضغطة{suffix}."
            if arabic
            else f'I tried to click "{matched}" but Windows did not accept the click{suffix}.'
        )

    return "مش عارف أقول إيه حصل." if arabic else "I cannot say what happened."
