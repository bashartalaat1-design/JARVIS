"""On-demand, read-only inspection of the foreground Windows UI Automation tree."""
import platform
from ctypes import windll


class UIInspectionError(RuntimeError):
    pass


SAFE_CONTROL_TYPES = {
    "Button", "Text", "Hyperlink", "MenuItem", "TabItem",
    "CheckBox", "RadioButton", "ComboBox", "ListItem", "TreeItem",
    "Group", "Pane", "Window", "ToolBar", "MenuBar",
}


def inspect_foreground_window(limit: int = 80) -> dict[str, object]:
    """Return bounded UI metadata; never clicks, types, or reads edit-field values."""
    if platform.system() != "Windows":
        raise UIInspectionError("UI inspection is supported on Windows only.")
    import pythoncom

    pythoncom.CoInitialize()
    try:
        hwnd = int(windll.user32.GetForegroundWindow())
        if not hwnd:
            raise UIInspectionError("There is no active foreground window.")
        from pywinauto import Desktop

        window = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
        info = window.element_info
        title = str(info.name or "")[:200]
        process_id = int(info.process_id or 0)
        controls = []
        for item in window.descendants()[: max(1, min(limit, 80))]:
            try:
                element = item.element_info
                control_type = str(element.control_type or "Unknown")
                if control_type not in SAFE_CONTROL_TYPES:
                    continue
                rect = item.rectangle()
                controls.append({
                    "control_type": control_type,
                    "name": str(element.name or "")[:160],
                    "automation_id": str(element.automation_id or "")[:100],
                    "enabled": bool(element.enabled),
                    "visible": bool(element.visible),
                    "bounds": {
                        "left": int(rect.left), "top": int(rect.top),
                        "right": int(rect.right), "bottom": int(rect.bottom),
                    },
                })
            except Exception:
                continue
        return {
            "status": "ok",
            "window": {"title": title, "process_id": process_id, "window_handle": hwnd},
            "controls": controls,
            "count": len(controls),
            "read_only": True,
            "values_excluded": True,
            "on_demand": True,
        }
    except UIInspectionError:
        raise
    except Exception as exc:
        raise UIInspectionError(
            f"Windows UI Automation failed ({type(exc).__name__})."
        ) from exc
    finally:
        pythoncom.CoUninitialize()
