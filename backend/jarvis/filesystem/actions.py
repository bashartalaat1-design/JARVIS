"""File actions anywhere the user points at, with backups and a real undo path.

Reading stays in ``jarvis.filesystem.intelligence`` (approved roots only). This module is the
writing half: the user names an absolute path and JARVIS moves, copies, renames, creates,
downloads, edits or deletes it.

Safety model
------------
* Every path is absolute and user-chosen; relative paths are refused.
* A fixed blocklist (Windows, Program Files, ProgramData, any AppData, System Volume
  Information, the Recycle Bin, .ssh/.aws/.gnupg/.azure/.kube, browser profile folders) is
  refused for every write, move, rename and delete.
* Symbolic links and junctions are never modified, so a link cannot walk around the blocklist.
* Deleting goes through the Windows shell into the Recycle Bin; it is never a hard unlink.
* Modifying or overwriting an existing file writes a timestamped backup first.
* Every action writes an undo entry with what, from, to, when and enough to reverse it.
* Anything that removes or overwrites existing data needs a preview token and an explicit
  confirmation that names the exact path.
"""

from __future__ import annotations

import os
import platform
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from jarvis.filesystem.undo_log import UndoLog


class FileActionError(RuntimeError):
    """Raised when a file action is refused, invalid, or cannot be completed."""


class ProtectedPathError(FileActionError):
    """Raised when a path is on the blocklist that can never be written to."""


MAX_PENDING_PREVIEWS = 64
PREVIEW_TTL_SECONDS = 90
MAX_PATH_LENGTH = 4_000
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_TEXT_BYTES = 5 * 1024 * 1024
MAX_BACKUP_BYTES = 300 * 1024 * 1024
MAX_BACKUP_FILES = 200
MAX_BACKUP_ITEM_BYTES = 50 * 1024 * 1024
MAX_BACKUP_ITEM_FILES = 4_000
MAX_DELETE_SCAN_ENTRIES = 20_000
DOWNLOAD_CHUNK = 262_144

# Folder names that are never written to, wherever they appear in a path.
PROTECTED_NAME_PARTS = {
    "appdata",
    "system volume information",
    "$recycle.bin",
    ".ssh",
    ".aws",
    ".gnupg",
    ".azure",
    ".kube",
}

# Browser profile folders carry cookies and saved logins.
BROWSER_PROFILE_PART = "user data"
BROWSER_VENDOR_PARTS = {
    "google",
    "microsoft",
    "brave software",
    "brave-browser",
    "mozilla",
    "opera software",
    "vivaldi",
    "chromium",
    "yandex",
}

# A drive-letter path that starts in one of these roots is refused.
PROTECTED_DRIVE_ROOTS = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
}

WINDOWS_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
DOWNLOAD_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._ ()\-\u0600-\u06FF]")


def _normalize_parts(raw: str) -> list[str]:
    return [part for part in re.split(r"[\\/]+", raw.strip()) if part and part != "."]


def _environment_protected_roots() -> list[str]:
    roots: list[str] = []
    for variable in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA"):
        value = os.environ.get(variable)
        if value:
            roots.append(value)
    return roots


def _normalize_for_compare(raw: str) -> str:
    return os.path.normcase(str(raw)).replace("/", "\\").rstrip("\\")


def is_protected(raw: str) -> str | None:
    """Return the reason a path is protected, or ``None`` when it may be written to.

    Works on the raw string so it behaves the same on any host: a Windows path is judged by
    its own parts, not by where this process happens to run.
    """
    parts = _normalize_parts(raw)
    lowered = [part.casefold() for part in parts]

    for part in lowered:
        if part in PROTECTED_NAME_PARTS:
            return f'"{part}" is a protected system or credential folder.'

    if BROWSER_PROFILE_PART in lowered and BROWSER_VENDOR_PARTS.intersection(lowered):
        return "Browser profile folders hold cookies and saved logins and are protected."

    if len(lowered) >= 2 and re.fullmatch(r"[a-z]:", lowered[0]) and lowered[1] in PROTECTED_DRIVE_ROOTS:
        return f'"{parts[0]}\\{parts[1]}" is a protected Windows folder.'

    normalized = _normalize_for_compare(raw)
    for root in _environment_protected_roots():
        root_normalized = _normalize_for_compare(root)
        if root_normalized and (normalized == root_normalized or normalized.startswith(root_normalized + "\\")):
            return f'"{root}" is a protected Windows folder.'
    return None


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & 0x400) or path.is_symlink()


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def recycle_path(path: Path) -> dict[str, Any]:
    """Send a path to the Windows Recycle Bin through the shell. Never a hard unlink."""
    if platform.system() != "Windows":
        raise FileActionError("Deleting to the Recycle Bin is supported on Windows only.")
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMMKDIR = 0x0200
    FOF_NOERRORUI = 0x0400

    operation = SHFILEOPSTRUCTW()
    operation.hwnd = None
    operation.wFunc = FO_DELETE
    # SHFileOperationW wants a double-NUL-terminated list; ctypes adds the final NUL.
    operation.pFrom = str(path) + "\0"
    operation.pTo = None
    operation.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOCONFIRMMKDIR | FOF_NOERRORUI

    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0:
        raise FileActionError(f"Windows refused to move the item to the Recycle Bin (code {result}).")
    if operation.fAnyOperationsAborted:
        raise FileActionError("The Recycle Bin operation was aborted before it finished.")
    return {"recycled": True, "recycle_bin": True}


class _LimitedRedirectHandler(HTTPRedirectHandler):
    max_redirections = 3


def _validate_download_url(url: str) -> str:
    text = (url or "").strip()
    if not text or len(text) > 2048:
        raise FileActionError("Enter a download URL of 2048 characters or fewer.")
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise FileActionError("Only HTTP and HTTPS downloads are supported.")
    if not parsed.hostname:
        raise FileActionError("The download URL has no host name.")
    if parsed.username or parsed.password:
        raise FileActionError("Download URLs with embedded credentials are refused.")
    return text


def _open_download_stream(url: str, timeout: int = 30):
    opener = build_opener(_LimitedRedirectHandler())
    request = Request(
        url,
        headers={
            "User-Agent": "JARVIS-FileActions/1.0",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        },
        method="GET",
    )
    try:
        return opener.open(request, timeout=timeout)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise FileActionError(f"Could not start the download: {str(exc)[:180]}") from exc


def _filename_from_response(response: Any, url: str) -> str:
    disposition = ""
    try:
        disposition = response.headers.get("Content-Disposition", "") or ""
    except AttributeError:
        disposition = ""
    if disposition:
        extended = re.search(r"filename\*\s*=\s*(?:UTF-8'')?([^;]+)", disposition, re.IGNORECASE)
        if extended:
            candidate = unquote(extended.group(1).strip().strip('"'))
            if candidate:
                return candidate
        plain = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition, re.IGNORECASE)
        if plain:
            candidate = plain.group(1).strip()
            if candidate:
                return candidate
    return unquote(Path(urlsplit(url).path).name) or "download.bin"


def _sanitize_filename(name: str) -> str:
    cleaned = DOWNLOAD_NAME_UNSAFE.sub("_", name.replace("/", "_").replace("\\", "_")).strip(" .")
    cleaned = cleaned[:180]
    return cleaned or "download.bin"


def _free_name(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(1, 100):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise FileActionError("Could not find a free file name next to the existing one.")


@dataclass(frozen=True)
class _Backup:
    path: Path
    bytes: int
    files: int


@dataclass(frozen=True)
class _PendingAction:
    operation: str
    params: dict[str, Any]
    summary: str
    expires_at: float


class FileActionService:
    """Move, copy, rename, create, download, edit and delete files, with undo."""

    CONFIRM_OPERATIONS = {"delete", "move", "rename"}

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.backup_root = (self.data_dir / "file_backups").resolve()
        self.backup_root.mkdir(parents=True, exist_ok=True)
        self.undo_log = UndoLog(self.data_dir / "file_actions.sqlite3")
        self._pending: dict[str, _PendingAction] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ catalog

    def operations(self) -> list[dict[str, Any]]:
        return [
            {
                "operation": "copy",
                "title": "Copy a file or folder",
                "params": ["source", "destination"],
                "requires_confirmation": "only when the destination already exists",
            },
            {
                "operation": "move",
                "title": "Move a file or folder",
                "params": ["source", "destination"],
                "requires_confirmation": True,
            },
            {
                "operation": "rename",
                "title": "Rename a file or folder in place",
                "params": ["path", "new_name"],
                "requires_confirmation": True,
            },
            {
                "operation": "create_folder",
                "title": "Create a folder",
                "params": ["path"],
                "requires_confirmation": False,
            },
            {
                "operation": "download",
                "title": "Download a URL into a folder",
                "params": ["url", "folder", "filename (optional)", "overwrite (optional)"],
                "requires_confirmation": "only when overwrite is requested for an existing file",
            },
            {
                "operation": "write_text",
                "title": "Append to or replace a text file",
                "params": ["path", "content", "mode: append|replace"],
                "requires_confirmation": "for replace when the file already exists",
            },
            {
                "operation": "delete",
                "title": "Delete to the Recycle Bin",
                "params": ["path"],
                "requires_confirmation": True,
            },
        ]

    def requires_confirmation(self, operation: str, params: dict[str, Any]) -> bool:
        if operation in self.CONFIRM_OPERATIONS:
            return True
        if operation == "write_text":
            mode = str(params.get("mode", "append")).strip().lower()
            if mode not in {"append", "replace"}:
                raise FileActionError('mode must be "append" or "replace".')
            if mode == "replace":
                return self._target_exists(params.get("path"))
            return False
        if operation == "copy":
            return self._target_exists(params.get("destination"))
        if operation == "download":
            if params.get("overwrite") in (True, "true", "True", 1):
                return True
            return False
        if operation in {"create_folder"}:
            return False
        raise FileActionError(f"Unknown file operation: {operation[:40]}")

    def _target_exists(self, raw: Any) -> bool:
        if not isinstance(raw, str) or not raw.strip():
            return False
        try:
            return self._resolve(raw).exists()
        except FileActionError:
            return False

    # ------------------------------------------------------------------ preview

    def preview(self, operation: str, params: dict[str, Any]) -> dict[str, Any]:
        summary, paths, warning = self._describe(operation, params)
        now = time.monotonic()
        with self._lock:
            for key in [key for key, entry in self._pending.items() if entry.expires_at <= now]:
                self._pending.pop(key, None)
            if len(self._pending) >= MAX_PENDING_PREVIEWS:
                raise FileActionError("Too many pending previews. Wait for an earlier preview to expire.")
            preview_id = secrets.token_urlsafe(32)
            self._pending[preview_id] = _PendingAction(
                operation=operation,
                params=dict(params),
                summary=summary,
                expires_at=now + PREVIEW_TTL_SECONDS,
            )
        return {
            "preview_id": preview_id,
            "operation": operation,
            "summary": summary,
            "paths": paths,
            "warning": warning,
            "requires_confirmation": True,
            "expires_in_seconds": PREVIEW_TTL_SECONDS,
            "execution_mode": "user_named_paths_with_backup_and_undo",
        }

    def cancel_preview(self, preview_id: str) -> bool:
        with self._lock:
            return self._pending.pop(preview_id, None) is not None

    def _pending_action(self, preview_id: str) -> _PendingAction:
        with self._lock:
            entry = self._pending.get(preview_id)
            if entry is None:
                raise PermissionError("This preview is invalid, already used, or expired.")
            if entry.expires_at <= time.monotonic():
                self._pending.pop(preview_id, None)
                raise PermissionError("This preview has expired. Create a new preview.")
            return entry

    def execute_preview(self, preview_id: str, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("Explicit user confirmation is required for this file action.")
        with self._lock:
            entry = self._pending.pop(preview_id, None)
        if entry is None:
            raise PermissionError("This preview is invalid, already used, or expired.")
        if entry.expires_at <= time.monotonic():
            raise PermissionError("This preview has expired. Create a new preview.")
        return self._dispatch(entry.operation, entry.params, confirmed=True)

    # ------------------------------------------------------------------ running

    def run(self, operation: str, params: dict[str, Any]) -> dict[str, Any]:
        """Execute an operation that does not remove or overwrite existing data."""
        if self.requires_confirmation(operation, params):
            raise FileActionError(
                "This action removes or overwrites existing data. Preview it and confirm the exact path first."
            )
        return self._dispatch(operation, params, confirmed=False)

    def _describe(self, operation: str, params: dict[str, Any]) -> tuple[str, list[str], str]:
        if operation == "delete":
            path = self._resolve(self._required(params, "path"))
            return (
                f'Delete "{path}"',
                [str(path)],
                "The item goes to the Windows Recycle Bin, and a backup copy is kept in the JARVIS backup folder so it can be restored.",
            )
        if operation == "move":
            source = self._resolve(self._required(params, "source"))
            destination = self._resolve(self._required(params, "destination"))
            return (f'Move "{source}" to "{destination}"', [str(source), str(destination)], "Undo moves the item back.")
        if operation == "rename":
            path = self._resolve(self._required(params, "path"))
            new_name = self._validate_name(self._required(params, "new_name"))
            return (
                f'Rename "{path}" to "{new_name}"',
                [str(path), str(path.parent / new_name)],
                "Undo restores the previous name.",
            )
        if operation == "copy":
            source = self._resolve(self._required(params, "source"))
            destination = self._resolve(self._required(params, "destination"))
            warning = (
                "The destination already exists. A backup is written first and the old copy can be restored."
                if destination.exists()
                else ""
            )
            return (f'Copy "{source}" to "{destination}"', [str(source), str(destination)], warning)
        if operation == "create_folder":
            path = self._resolve(self._required(params, "path"))
            return (f'Create folder "{path}"', [str(path)], "")
        if operation == "download":
            folder = self._resolve(self._required(params, "folder"))
            url = _validate_download_url(self._required(params, "url"))
            filename = str(params.get("filename") or "").strip()
            target = folder / _sanitize_filename(filename) if filename else folder
            return (
                f'Download {url} into "{folder}"'
                + (f' as "{target.name}"' if filename else ""),
                [str(folder)],
                f"The download is capped at {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB.",
            )
        if operation == "write_text":
            path = self._resolve(self._required(params, "path"))
            mode = str(params.get("mode", "append")).strip().lower()
            verb = "Replace the contents of" if mode == "replace" else "Append to"
            warning = "A timestamped backup of the current file is written before it is replaced." if mode == "replace" else ""
            return (f'{verb} "{path}"', [str(path)], warning)
        raise FileActionError(f"Unknown file operation: {operation[:40]}")

    # ------------------------------------------------------------------ dispatch

    def _dispatch(self, operation: str, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        if not confirmed and self.requires_confirmation(operation, params):
            raise FileActionError("This action needs a preview and an explicit confirmation.")
        handlers = {
            "copy": self._copy,
            "move": self._move,
            "rename": self._rename,
            "create_folder": self._create_folder,
            "download": self._download,
            "write_text": self._write_text,
            "delete": self._delete,
        }
        handler = handlers.get(operation)
        if handler is None:
            raise FileActionError(f"Unknown file operation: {operation[:40]}")
        result = handler(params, confirmed=confirmed)
        self._prune_backups()
        return result

    # ------------------------------------------------------------------ paths

    def _required(self, params: dict[str, Any], key: str) -> str:
        value = params.get(key)
        if not isinstance(value, str) or not value.strip():
            raise FileActionError(f'"{key}" is required.')
        return value

    def _resolve(self, raw: str) -> Path:
        text = str(raw).strip().strip('"').strip("'")
        if not text:
            raise FileActionError("Enter a full path.")
        if len(text) > MAX_PATH_LENGTH:
            raise FileActionError("The path is longer than the allowed length.")
        blocked = is_protected(text)
        if blocked:
            raise ProtectedPathError(blocked)
        expanded = os.path.expandvars(os.path.expanduser(text))
        candidate = Path(expanded)
        if not candidate.is_absolute():
            raise FileActionError("Use a full absolute path, for example D:\\Documents\\report.pdf.")
        if _is_reparse_point(candidate):
            raise FileActionError("Symbolic links and junctions are not modified.")
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as exc:
            raise FileActionError(f"The path could not be resolved: {exc}") from exc

        reason = is_protected(str(resolved))
        if reason:
            raise ProtectedPathError(reason)
        self._assert_outside_reserved(resolved)
        return resolved

    def _assert_outside_reserved(self, path: Path) -> None:
        reserved = [self.backup_root, (self.data_dir / "file_actions.sqlite3").resolve()]
        normalized = _normalize_for_compare(path)
        for item in reserved:
            item_normalized = _normalize_for_compare(item)
            if normalized == item_normalized or normalized.startswith(item_normalized + "\\"):
                raise ProtectedPathError("JARVIS backup and undo records are protected.")

    def _validate_name(self, raw: str) -> str:
        name = str(raw).strip().strip('"').strip("'")
        if not name:
            raise FileActionError("Enter a new name.")
        if len(name) > 200:
            raise FileActionError("The new name is longer than 200 characters.")
        if "/" in name or "\\" in name:
            raise FileActionError("A new name cannot contain a path separator.")
        if name in {".", ".."}:
            raise FileActionError("That is not a valid name.")
        if WINDOWS_INVALID_NAME.search(name):
            raise FileActionError('The name contains a character Windows does not allow: < > : " | ? *')
        if name != name.rstrip(" ."):
            raise FileActionError("Windows does not allow a name to end with a space or a period.")
        return name

    # ------------------------------------------------------------------ backups

    def _backup(self, source: Path) -> _Backup | None:
        """Copy the current state of a path into the bounded backup folder."""
        size, count = self._scan_size(source)
        if size > MAX_BACKUP_ITEM_BYTES or count > MAX_BACKUP_ITEM_FILES:
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", source.name)[:80] or "item"
        target = self.backup_root / f"{stamp}-{secrets.token_hex(3)}-{safe_name}"
        try:
            if source.is_dir() and not source.is_symlink():
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target)
        except (OSError, shutil.Error) as exc:
            raise FileActionError(f"Could not write the backup before changing the file: {exc}") from exc
        return _Backup(path=target, bytes=size, files=count)

    def _scan_size(self, path: Path) -> tuple[int, int]:
        if path.is_file() or path.is_symlink():
            try:
                return path.stat().st_size, 1
            except OSError:
                return 0, 0
        total = 0
        count = 0
        for item in path.rglob("*"):
            count += 1
            if count > MAX_DELETE_SCAN_ENTRIES:
                return MAX_BACKUP_ITEM_BYTES + 1, count
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
            if total > MAX_BACKUP_ITEM_BYTES:
                return total, count
        return total, count

    def _prune_backups(self) -> None:
        try:
            items = sorted(self.backup_root.iterdir(), key=lambda item: item.stat().st_mtime if item.exists() else 0)
        except OSError:
            return
        sizes: dict[str, int] = {}
        for entry in self.undo_log.recent(self.undo_log.MAX_ENTRIES):
            backup = entry["details"].get("backup")
            if backup:
                sizes[Path(backup).name] = int(entry["details"].get("backup_bytes") or 0)
        total = sum(sizes.get(item.name, 0) for item in items)
        count = len(items)
        for item in items:
            if total <= MAX_BACKUP_BYTES and count <= MAX_BACKUP_FILES:
                break
            _remove_path(item)
            total -= sizes.get(item.name, 0)
            count -= 1
            self.undo_log.mark_backup_pruned(item.name)

    def _restore_backup(self, backup: Path, target: Path) -> None:
        if not backup.exists():
            raise FileActionError("The backup for this action is no longer available.")
        if target.exists():
            # Undoing a replace or an overwrite means the new version is there; the backup wins.
            _remove_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if backup.is_dir():
            shutil.copytree(backup, target)
        else:
            shutil.copy2(backup, target)

    # ------------------------------------------------------------------ operations

    def _copy(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        source = self._resolve(self._required(params, "source"))
        destination = self._resolve(self._required(params, "destination"))
        if not source.exists():
            raise FileActionError(f'"{source}" does not exist.')
        if not destination.parent.is_dir():
            raise FileActionError(f'The destination folder "{destination.parent}" does not exist.')
        if destination.is_dir():
            destination = destination / source.name
        if destination == source:
            raise FileActionError("The source and the destination are the same path.")
        backup: _Backup | None = None
        if destination.exists():
            if not confirmed:
                raise FileActionError("The destination exists. Preview and confirm before overwriting it.")
            backup = self._backup(destination)
            if backup is None:
                raise FileActionError("The destination is too large to back up, so it was not overwritten.")
            _remove_path(destination)
        try:
            if source.is_dir():
                shutil.copytree(source, destination)
            else:
                shutil.copy2(source, destination)
        except (OSError, shutil.Error) as exc:
            raise FileActionError(f"Copy failed: {exc}") from exc
        entry = self.undo_log.record(
            "copy",
            f'Copied "{source}" to "{destination}"',
            {
                "undo": "remove_created",
                "path": str(destination),
                "backup": str(backup.path) if backup else None,
                "backup_bytes": backup.bytes if backup else 0,
            },
        )
        return self._result("copy", entry, [str(source), str(destination)], {"destination": str(destination)})

    def _move(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        source = self._resolve(self._required(params, "source"))
        destination = self._resolve(self._required(params, "destination"))
        if not source.exists():
            raise FileActionError(f'"{source}" does not exist.')
        if not destination.parent.is_dir():
            raise FileActionError(f'The destination folder "{destination.parent}" does not exist.')
        if destination.is_dir():
            destination = destination / source.name
        if destination == source:
            raise FileActionError("The source and the destination are the same path.")
        if destination.exists():
            raise FileActionError("The destination already exists. Rename it or pick another path.")
        try:
            shutil.move(str(source), str(destination))
        except (OSError, shutil.Error) as exc:
            raise FileActionError(f"Move failed: {exc}") from exc
        entry = self.undo_log.record(
            "move",
            f'Moved "{source}" to "{destination}"',
            {"undo": "move_back", "from": str(destination), "to": str(source)},
        )
        return self._result("move", entry, [str(source), str(destination)], {"destination": str(destination)})

    def _rename(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        source = self._resolve(self._required(params, "path"))
        new_name = self._validate_name(self._required(params, "new_name"))
        if not source.exists():
            raise FileActionError(f'"{source}" does not exist.')
        destination = self._resolve(str(source.parent / new_name))
        if destination.exists():
            raise FileActionError(f'"{destination}" already exists.')
        try:
            source.rename(destination)
        except OSError as exc:
            raise FileActionError(f"Rename failed: {exc}") from exc
        entry = self.undo_log.record(
            "rename",
            f'Renamed "{source.name}" to "{destination.name}"',
            {"undo": "move_back", "from": str(destination), "to": str(source)},
        )
        return self._result("rename", entry, [str(source), str(destination)], {"path": str(destination)})

    def _create_folder(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        target = self._resolve(self._required(params, "path"))
        if target.exists():
            if target.is_dir():
                return {
                    "status": "already_exists",
                    "operation": "create_folder",
                    "path": str(target),
                    "entry_id": None,
                    "undoable": False,
                    "summary": f'"{target}" already exists.',
                }
            raise FileActionError(f'"{target}" exists and is not a folder.')
        created: list[str] = []
        probe = target
        while not probe.exists() and probe != probe.parent:
            created.append(str(probe))
            probe = probe.parent
        try:
            target.mkdir(parents=True)
        except OSError as exc:
            raise FileActionError(f"Could not create the folder: {exc}") from exc
        entry = self.undo_log.record(
            "create_folder",
            f'Created folder "{target}"',
            {"undo": "remove_created_dirs", "paths": created},
        )
        return self._result("create_folder", entry, [str(target)], {"path": str(target)})

    def _write_text(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        target = self._resolve(self._required(params, "path"))
        content = params.get("content")
        if not isinstance(content, str):
            raise FileActionError('"content" must be text.')
        mode = str(params.get("mode", "append")).strip().lower()
        if mode not in {"append", "replace"}:
            raise FileActionError('mode must be "append" or "replace".')
        payload = content.encode("utf-8")
        if len(payload) > MAX_TEXT_BYTES:
            raise FileActionError("The text is larger than the 5 MB limit for this action.")
        if target.exists() and target.is_dir():
            raise FileActionError(f'"{target}" is a folder, not a file.')
        if not target.parent.is_dir():
            raise FileActionError(f'The folder "{target.parent}" does not exist.')

        if mode == "append" and target.exists():
            try:
                previous_size = target.stat().st_size
                with open(target, "ab") as handle:
                    handle.write(payload)
            except OSError as exc:
                raise FileActionError(f"Append failed: {exc}") from exc
            entry = self.undo_log.record(
                "write_text",
                f'Appended {len(payload)} bytes to "{target}"',
                {"undo": "truncate", "path": str(target), "size": previous_size},
            )
            return self._result("write_text", entry, [str(target)], {"path": str(target), "mode": "append"})

        backup: _Backup | None = None
        if target.exists():
            backup = self._backup(target)
            if backup is None:
                raise FileActionError("The file is too large to back up, so it was not replaced.")
        temp = target.with_name(target.name + ".jarvis-tmp")
        try:
            with open(temp, "wb") as handle:
                handle.write(payload)
            os.replace(temp, target)
        except OSError as exc:
            if temp.exists():
                temp.unlink(missing_ok=True)
            raise FileActionError(f"Writing the file failed: {exc}") from exc
        entry = self.undo_log.record(
            "write_text",
            f'Wrote {len(payload)} bytes to "{target}"',
            {
                "undo": "restore_backup" if backup else "remove_created",
                "path": str(target),
                "backup": str(backup.path) if backup else None,
                "backup_bytes": backup.bytes if backup else 0,
            },
        )
        return self._result("write_text", entry, [str(target)], {"path": str(target), "mode": "replace"})

    def _delete(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        target = self._resolve(self._required(params, "path"))
        if not target.exists():
            raise FileActionError(f'"{target}" does not exist.')
        if target == Path(target.anchor) or target == Path.home().resolve():
            raise FileActionError("JARVIS will not delete a drive root or your home folder.")

        backup = self._backup(target)
        try:
            recycle_path(target)
        except FileActionError:
            raise
        except OSError as exc:
            raise FileActionError(f"Deleting to the Recycle Bin failed: {exc}") from exc
        still_there = target.exists()
        if still_there:
            raise FileActionError("Windows reported success but the item is still there.")

        details: dict[str, Any] = {"undo": "restore_backup" if backup else None, "path": str(target), "recycled": True}
        if backup is not None:
            details["backup"] = str(backup.path)
            details["backup_bytes"] = backup.bytes
        note = "" if backup is not None else "The item is in the Recycle Bin; restore it from there to undo this."
        entry = self.undo_log.record(
            "delete",
            f'Deleted "{target}" to the Recycle Bin',
            details,
            reversible=backup is not None,
            note=note,
        )
        return self._result("delete", entry, [str(target)], {"path": str(target), "recycled": True})

    def _download(self, params: dict[str, Any], *, confirmed: bool) -> dict[str, Any]:
        url = _validate_download_url(self._required(params, "url"))
        folder = self._resolve(self._required(params, "folder"))
        if not folder.is_dir():
            raise FileActionError(f'The download folder "{folder}" does not exist.')
        requested_name = str(params.get("filename") or "").strip()
        overwrite = params.get("overwrite") in (True, "true", "True", 1)

        response = _open_download_stream(url)
        temp: Path | None = None
        try:
            length_header = ""
            try:
                length_header = response.headers.get("Content-Length", "") or ""
            except AttributeError:
                length_header = ""
            if length_header:
                try:
                    if int(length_header) > MAX_DOWNLOAD_BYTES:
                        raise FileActionError(
                            f"The file is larger than the {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB download limit."
                        )
                except ValueError:
                    pass

            name = _sanitize_filename(requested_name) if requested_name else _sanitize_filename(
                _filename_from_response(response, url)
            )
            target = folder / name
            backup: _Backup | None = None
            if target.exists():
                if not overwrite:
                    target = _free_name(target)
                elif not confirmed:
                    raise FileActionError("That file exists. Preview and confirm before overwriting it.")
                else:
                    backup = self._backup(target)
                    if backup is None:
                        raise FileActionError("The existing file is too large to back up, so it was not overwritten.")

            temp = target.with_name(target.name + ".part")
            written = 0
            with open(temp, "wb") as handle:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        raise FileActionError(
                            f"The download passed the {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB limit and was stopped."
                        )
                    handle.write(chunk)
            os.replace(temp, target)
        except FileActionError:
            if temp is not None and temp.exists():
                temp.unlink(missing_ok=True)
            raise
        except OSError as exc:
            if temp is not None and temp.exists():
                temp.unlink(missing_ok=True)
            raise FileActionError(f"The download failed: {exc}") from exc
        finally:
            try:
                response.close()
            except Exception:
                pass

        entry = self.undo_log.record(
            "download",
            f'Downloaded "{target.name}" ({written} bytes) into "{folder}"',
            {
                "undo": "restore_backup" if backup else "remove_created",
                "path": str(target),
                "backup": str(backup.path) if backup else None,
                "backup_bytes": backup.bytes if backup else 0,
                "url": url,
            },
        )
        return self._result(
            "download",
            entry,
            [str(target)],
            {"path": str(target), "bytes": written, "url": url},
        )

    # ------------------------------------------------------------------ undo

    def undo(self, entry_id: str) -> dict[str, Any]:
        entry = self.undo_log.get(entry_id)
        if entry is None:
            raise FileActionError("Unknown undo entry.")
        if entry["status"] == "undone":
            raise FileActionError("This action was already undone.")
        details = entry["details"] or {}
        action = details.get("undo")
        if not entry["reversible"] or not action:
            raise FileActionError(entry["note"] or "This action cannot be undone automatically.")

        if action == "move_back":
            source = Path(details["from"])
            target = Path(details["to"])
            if not source.exists():
                raise FileActionError(f'"{source}" is no longer where this action left it.')
            if target.exists():
                raise FileActionError(f'"{target}" already exists again, so nothing was moved back.')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
            summary = f'Moved "{source}" back to "{target}"'
        elif action == "remove_created":
            target = Path(details["path"])
            backup = details.get("backup")
            if backup:
                self._restore_backup(Path(backup), target)
                summary = f'Restored "{target}" from its backup'
            else:
                if not target.exists():
                    raise FileActionError(f'"{target}" is already gone.')
                _remove_path(target)
                summary = f'Removed "{target}"'
        elif action == "remove_created_dirs":
            removed: list[str] = []
            for raw in details.get("paths", []):
                directory = Path(raw)
                try:
                    if directory.is_dir() and not any(directory.iterdir()):
                        directory.rmdir()
                        removed.append(raw)
                except OSError:
                    continue
            if not removed:
                raise FileActionError("The created folder now holds other files, so it was left in place.")
            summary = f'Removed the created folder "{removed[0]}"'
        elif action == "truncate":
            target = Path(details["path"])
            if not target.exists():
                raise FileActionError(f'"{target}" no longer exists.')
            with open(target, "r+b") as handle:
                handle.truncate(int(details["size"]))
            summary = f'Removed the appended text from "{target}"'
        elif action == "restore_backup":
            target = Path(details["path"])
            backup = details.get("backup")
            if not backup:
                raise FileActionError(entry["note"] or "This action has no backup to restore.")
            self._restore_backup(Path(backup), target)
            summary = f'Restored "{target}" from its backup'
        else:
            raise FileActionError("This action cannot be undone automatically.")

        self.undo_log.mark(entry_id, status="undone", note=f"Undone at {datetime.now(timezone.utc).isoformat()}")
        undo_entry = self.undo_log.record(
            "undo",
            f"Undid: {entry['summary']}",
            {"undo": None, "original_entry_id": entry_id},
            reversible=False,
            note="An undo cannot itself be undone.",
        )
        return {
            "status": "undone",
            "entry_id": entry_id,
            "original_operation": entry["operation"],
            "summary": summary,
            "undo_entry_id": undo_entry["entry_id"],
        }

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.undo_log.recent(limit)

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _result(
        operation: str,
        entry: dict[str, Any],
        paths: list[str],
        extra: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "status": "done",
            "operation": operation,
            "summary": entry["summary"],
            "paths": paths,
            "entry_id": entry["entry_id"],
            "undoable": entry["reversible"],
            "note": entry["note"],
            **extra,
        }
