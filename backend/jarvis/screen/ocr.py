"""Reading words off the screen when UI Automation cannot see the control.

Some windows have no usable accessibility tree: a game, a canvas, a remote
desktop, an old app that draws its own buttons. The fallback is optical: take the
screenshot the capture module already takes, read the words off it with
Tesseract, and turn the word he asked for back into screen coordinates.

Two rules shape this module:

* it never raises for a missing engine. A machine without the Tesseract binary is
  a normal machine; the caller gets ``status: "ocr_unavailable"`` with the reason,
  and JARVIS says which piece is missing instead of pretending nothing happened.
* the engine and the capture are injected. Tests pass a fake engine, so no test
  reads the real screen or needs Tesseract installed.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

from jarvis.screen.capture import ScreenCaptureError, capture_screen_png
from jarvis.screen.controls import QUALITY_RANK, match_quality

# Arabic first: an Egyptian Windows UI has Arabic labels and English ones side by
# side, and Tesseract needs both language packs loaded to read either.
DEFAULT_LANG = "ara+eng"
MIN_WORD_CONFIDENCE = 35.0
MAX_WORDS = 4000
MAX_JOIN_WORDS = 3
MAX_MATCHES = 6
# Two words are "on one line" when their boxes overlap vertically this much.
LINE_TOLERANCE = 6


class OcrUnavailable(RuntimeError):
    """Tesseract or pytesseract is not usable here; ``reason`` says which."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def ocr_engine_status(lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """Whether the OCR fallback can run at all, and why not when it cannot."""
    try:
        import pytesseract
    except Exception as exc:  # ImportError, or a broken install
        return {
            "available": False,
            "reason": "pytesseract_missing",
            "detail": f"{type(exc).__name__}: {exc}"[:200],
            "lang": lang,
        }
    try:
        version = str(pytesseract.get_tesseract_version())
    except Exception as exc:
        return {
            "available": False,
            "reason": "tesseract_binary_missing",
            "detail": f"{type(exc).__name__}: {exc}"[:200],
            "lang": lang,
            "hint": "Install Tesseract and add its folder to PATH.",
        }
    languages: list[str] = []
    try:
        languages = sorted(str(item) for item in pytesseract.get_languages(config=""))
    except Exception:
        languages = []
    wanted = [part for part in str(lang).split("+") if part]
    return {
        "available": True,
        "reason": "",
        "version": version,
        "lang": lang,
        "languages": languages,
        "language_ready": all(part in languages for part in wanted) if languages else None,
    }


class TesseractEngine:
    """Words on one image, through pytesseract. Injected so tests never run OCR."""

    def __init__(self, lang: str = DEFAULT_LANG, min_confidence: float = MIN_WORD_CONFIDENCE):
        self.lang = lang
        self.min_confidence = float(min_confidence)

    def words(self, image_bytes: bytes) -> list[dict[str, Any]]:
        status = ocr_engine_status(self.lang)
        if not status["available"]:
            raise OcrUnavailable(status["reason"], str(status.get("detail") or ""))
        import io

        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as image:
            data = pytesseract.image_to_data(
                image, lang=self.lang, output_type=pytesseract.Output.DICT
            )
        words: list[dict[str, Any]] = []
        texts = data.get("text") or []
        for index, raw in enumerate(texts):
            text = " ".join(str(raw or "").split())
            if not text:
                continue
            try:
                confidence = float(data["conf"][index])
            except (KeyError, IndexError, TypeError, ValueError):
                confidence = -1.0
            if confidence < self.min_confidence:
                continue
            try:
                words.append({
                    "text": text[:80],
                    "left": int(data["left"][index]),
                    "top": int(data["top"][index]),
                    "width": int(data["width"][index]),
                    "height": int(data["height"][index]),
                    "confidence": round(confidence, 1),
                })
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if len(words) >= MAX_WORDS:
                break
        return words


def _joined(words: list[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    """Each word alone, then runs of two and three words that sit on one line.

    A button that reads "حفظ باسم" comes back from Tesseract as two words, and the
    box he means is the two of them together.
    """
    for index, word in enumerate(words):
        yield {**word, "parts": 1}
        run = [word]
        for following in words[index + 1: index + MAX_JOIN_WORDS]:
            previous = run[-1]
            if abs(int(following.get("top", 0)) - int(previous.get("top", 0))) > LINE_TOLERANCE:
                break
            if int(following.get("left", 0)) < int(previous.get("left", 0)):
                break
            run.append(following)
            left = min(int(item.get("left", 0)) for item in run)
            top = min(int(item.get("top", 0)) for item in run)
            right = max(int(item.get("left", 0)) + int(item.get("width", 0)) for item in run)
            bottom = max(int(item.get("top", 0)) + int(item.get("height", 0)) for item in run)
            yield {
                "text": " ".join(str(item.get("text") or "") for item in run),
                "left": left,
                "top": top,
                "width": right - left,
                "height": bottom - top,
                "confidence": round(min(float(item.get("confidence", 0)) for item in run), 1),
                "parts": len(run),
            }


def match_words(
    words: Iterable[dict[str, Any]],
    text: str,
    *,
    scale: float = 1.0,
    offset: tuple[int, int] = (0, 0),
    window_bounds: dict[str, int] | None = None,
    limit: int = MAX_MATCHES,
) -> list[dict[str, Any]]:
    """Rank the OCR words against the requested text, in screen coordinates.

    ``scale`` and ``offset`` map an image pixel back to a screen pixel: the capture
    module shrinks the picture before returning it, so a box read off the picture
    is not the box on the screen. ``window_bounds`` keeps only the words inside the
    window in front, which is what makes this a read of that window rather than of
    the whole desktop.
    """
    offset_x, offset_y = int(offset[0]), int(offset[1])
    wanted = str(text or "").strip()
    if not wanted:
        return []
    matches: list[dict[str, Any]] = []
    for item in _joined([dict(word) for word in words]):
        quality = match_quality(wanted, str(item.get("text") or ""))
        if quality is None:
            continue
        left = int(round(offset_x + int(item["left"]) * scale))
        top = int(round(offset_y + int(item["top"]) * scale))
        right = int(round(offset_x + (int(item["left"]) + int(item["width"])) * scale))
        bottom = int(round(offset_y + (int(item["top"]) + int(item["height"])) * scale))
        bounds = {"left": left, "top": top, "right": right, "bottom": bottom}
        if window_bounds and not _inside_window(bounds, window_bounds):
            continue
        matches.append({
            "name": str(item.get("text") or "")[:160],
            "control_type": "OcrWord",
            "automation_id": "",
            "enabled": True,
            "visible": True,
            "bounds": bounds,
            "quality": quality,
            "confidence": float(item.get("confidence") or 0.0),
            "parts": int(item.get("parts") or 1),
            "source": "ocr",
        })
    # Same order as the UI Automation ranking: the better name match first, then
    # the higher confidence, then the tighter box (one word beats the paragraph).
    matches.sort(
        key=lambda item: (
            QUALITY_RANK[item["quality"]],
            -item["confidence"],
            item["parts"],
            (item["bounds"]["right"] - item["bounds"]["left"])
            * (item["bounds"]["bottom"] - item["bounds"]["top"]),
        )
    )
    return matches[: max(1, min(int(limit or MAX_MATCHES), MAX_MATCHES))]


def _inside_window(bounds: dict[str, int], window: dict[str, int]) -> bool:
    centre_x = (bounds["left"] + bounds["right"]) // 2
    centre_y = (bounds["top"] + bounds["bottom"]) // 2
    try:
        return (
            int(window["left"]) <= centre_x <= int(window["right"])
            and int(window["top"]) <= centre_y <= int(window["bottom"])
        )
    except (KeyError, TypeError, ValueError):
        return True


class OcrFallback:
    """The screenshot → words → screen box path, with the engine injectable."""

    def __init__(
        self,
        *,
        capture: Callable[[], tuple[bytes, dict[str, int]]] | None = None,
        engine: Any = None,
        lang: str = DEFAULT_LANG,
    ):
        self.lang = lang
        self.capture = capture or capture_screen_png
        self.engine = engine or TesseractEngine(lang)

    def status(self) -> dict[str, Any]:
        return ocr_engine_status(self.lang)

    def find(
        self,
        text: str,
        *,
        screen_bounds: dict[str, int] | None = None,
        window_bounds: dict[str, int] | None = None,
        limit: int = MAX_MATCHES,
    ) -> dict[str, Any]:
        """The best OCR boxes for ``text``, or ``status: "ocr_unavailable"``."""
        status = self.status()
        if not status.get("available"):
            return {
                "status": "ocr_unavailable",
                "reason": str(status.get("reason") or "ocr_unavailable"),
                "detail": status,
                "matches": [],
                "count": 0,
            }
        try:
            image, dimensions = self.capture()
        except ScreenCaptureError as exc:
            return {
                "status": "failed",
                "reason": "capture_failed",
                "detail": {"error": str(exc)[:200]},
                "matches": [],
                "count": 0,
            }
        try:
            words = self.engine.words(image)
        except OcrUnavailable as exc:
            return {
                "status": "ocr_unavailable",
                "reason": exc.reason,
                "detail": {"error": exc.detail[:200]},
                "matches": [],
                "count": 0,
            }
        except Exception as exc:  # a broken Tesseract install, a bad image
            return {
                "status": "failed",
                "reason": "ocr_failed",
                "detail": {"error": f"{type(exc).__name__}: {exc}"[:200]},
                "matches": [],
                "count": 0,
            }
        image_width = int((dimensions or {}).get("width") or 0)
        image_height = int((dimensions or {}).get("height") or 0)
        screen = dict(screen_bounds or {})
        scale = 1.0
        offset = (0, 0)
        if image_width > 0 and int(screen.get("width") or 0) > 0:
            scale = int(screen["width"]) / image_width
            offset = (int(screen.get("left") or 0), int(screen.get("top") or 0))
        elif image_height > 0 and int(screen.get("height") or 0) > 0:
            scale = int(screen["height"]) / image_height
            offset = (int(screen.get("left") or 0), int(screen.get("top") or 0))
        matches = match_words(
            words,
            text,
            scale=scale,
            offset=offset,
            window_bounds=window_bounds,
            limit=limit,
        )
        return {
            "status": "ok",
            "source": "ocr",
            "lang": self.lang,
            "words": len(words),
            "scale": round(scale, 4),
            "matches": matches,
            "count": len(matches),
        }
