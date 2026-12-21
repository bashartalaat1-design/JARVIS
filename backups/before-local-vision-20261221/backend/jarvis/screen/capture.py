from io import BytesIO
import platform

from PIL import Image, ImageGrab


MAX_CAPTURE_WIDTH = 1600
MAX_CAPTURE_HEIGHT = 1000


class ScreenCaptureError(RuntimeError):
    pass


def capture_screen_png() -> tuple[bytes, dict[str, int]]:
    """Capture the visible desktop only when explicitly requested; never writes to disk."""
    if platform.system() != "Windows":
        raise ScreenCaptureError("Screen capture is currently supported on Windows only.")
    try:
        image = ImageGrab.grab(all_screens=True)
        image.thumbnail((MAX_CAPTURE_WIDTH, MAX_CAPTURE_HEIGHT), Image.Resampling.LANCZOS)
        image = image.convert("RGB")
        output = BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue(), {"width": image.width, "height": image.height}
    except OSError as exc:
        raise ScreenCaptureError("Windows could not capture the current desktop. Check desktop/session permissions.") from exc
