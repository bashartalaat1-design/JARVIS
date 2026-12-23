"""Preview-then-confirm launcher for installed applications.

Mirrors ``jarvis.terminal.service``: a preview hands back a token that expires and
can be spent once. Nothing outside the indexed Start Menu shortcuts, the built-in
app map's executables, and the built-in Store app identifiers can ever be launched.
No user-supplied arguments, no arbitrary paths, no shell.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from jarvis.apps.catalog import (
    BUILTIN_APPS,
    AppEntry,
    BuiltinApp,
    _expand,
    build_index,
    default_start_menu_dirs,
    installed_store_families,
    normalize,
    query_keys,
)


class AppLaunchError(RuntimeError):
    """Raised when an app cannot be matched, validated, or launched."""


class AppNotFoundError(AppLaunchError):
    """No installed app matches the requested name."""


class AmbiguousAppError(AppLaunchError):
    """Several installed apps match; the caller must choose."""

    def __init__(self, name: str, candidates: list[dict[str, str]]):
        super().__init__(f"More than one app matches {name!r}.")
        self.name = name
        self.candidates = candidates


@dataclass(frozen=True)
class ResolveResult:
    status: str  # matched | ambiguous | not_found
    query: str
    app: AppEntry | None = None
    candidates: tuple[dict[str, str], ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "app": self.app.public() if self.app else None,
            "candidates": list(self.candidates),
        }


def _open_target(target: str) -> None:
    """Hand a Start Menu shortcut or a Store app identifier to Windows."""
    opener = getattr(os, "startfile", None)
    if opener is None:
        raise AppLaunchError("Opening applications is only supported on Windows.")
    try:
        opener(target)
    except OSError as exc:
        raise AppLaunchError(f"Windows could not open {target}: {exc}") from exc


class AppLauncher:
    PREVIEW_TTL_SECONDS = 60
    MAX_PENDING_PREVIEWS = 64
    INDEX_TTL_SECONDS = 300
    MAX_CANDIDATES = 6

    def __init__(
        self,
        start_menu_dirs: Iterable[tuple[Path, str]] | None = None,
        builtins: Iterable[BuiltinApp] = BUILTIN_APPS,
        environ: Mapping[str, str] | None = None,
        store_families: Mapping[str, str] | None = None,
    ):
        self._start_menu_dirs = list(
            default_start_menu_dirs(environ) if start_menu_dirs is None else start_menu_dirs
        )
        self._builtins = tuple(builtins)
        self._environ = environ
        self._store_families = store_families
        self._pending: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self._index: list[AppEntry] = []
        self._index_built_at = 0.0

    # ------------------------------------------------------------------ index

    def index(self, force: bool = False) -> list[AppEntry]:
        now = time.monotonic()
        if not force and self._index and now - self._index_built_at < self.INDEX_TTL_SECONDS:
            return self._index
        families = self._store_families
        if families is None:
            families = installed_store_families()
        entries = build_index(self._start_menu_dirs, self._builtins, self._environ, families)
        self._index = entries
        self._index_built_at = now
        return entries

    def list_apps(self) -> list[dict[str, str]]:
        return [entry.public() for entry in self.index()]

    # ---------------------------------------------------------------- resolve

    def resolve(self, name: str) -> ResolveResult:
        query = str(name or "").strip()
        if not query:
            return ResolveResult("not_found", query)

        entries = self.index()
        for entry in entries:
            if entry.id == query:
                return ResolveResult("matched", query, app=entry)

        keys = query_keys(query)
        if not keys:
            return ResolveResult("not_found", query)

        exact = [entry for entry in entries if entry.match_keys.intersection(keys)]
        if len(exact) == 1:
            return ResolveResult("matched", query, app=exact[0])
        if len(exact) > 1:
            return ResolveResult("ambiguous", query, candidates=self._candidates(exact))

        partial = [
            entry
            for entry in entries
            if any(
                len(key) >= 3
                and (key in normalize(entry.name) or normalize(entry.name) in key)
                for key in keys
            )
        ]
        if len(partial) == 1:
            return ResolveResult("matched", query, app=partial[0])
        if partial:
            # A name that starts with what he said beats one that merely contains
            # it ("word" -> Word, not WordPad), and the shortest such name wins, so
            # a plan step does not stall on a list of look-alikes.
            best = min(partial, key=lambda entry: self._rank(entry, keys))
            rivals = [entry for entry in partial if self._rank(entry, keys) == self._rank(best, keys)]
            if len(rivals) == 1:
                return ResolveResult("matched", query, app=best)
            return ResolveResult("ambiguous", query, candidates=self._candidates(rivals))
        return ResolveResult("not_found", query)

    @staticmethod
    def _rank(entry: AppEntry, keys: set[str]) -> tuple[int, int]:
        name = normalize(entry.name)
        starts = 0 if any(name.startswith(key) for key in keys) else 1
        return (starts, len(name))

    @staticmethod
    def _candidates(entries: list[AppEntry]) -> tuple[dict[str, str], ...]:
        unique: dict[str, dict[str, str]] = {}
        for entry in entries:
            unique.setdefault(normalize(entry.name), entry.public())
        return tuple(list(unique.values())[: AppLauncher.MAX_CANDIDATES])

    # ---------------------------------------------------------------- preview

    def preview(self, name: str) -> dict[str, Any]:
        result = self.resolve(name)
        if result.status == "not_found":
            raise AppNotFoundError(f'No installed app matches "{result.query}".')
        if result.status == "ambiguous":
            raise AmbiguousAppError(result.query, list(result.candidates))
        assert result.app is not None

        now = time.monotonic()
        with self._lock:
            expired = [key for key, (_, expiry) in self._pending.items() if expiry <= now]
            for key in expired:
                self._pending.pop(key, None)
            if len(self._pending) >= self.MAX_PENDING_PREVIEWS:
                raise AppLaunchError("Too many pending previews. Wait for an earlier one to expire.")
            preview_id = secrets.token_urlsafe(32)
            self._pending[preview_id] = (result.app.id, now + self.PREVIEW_TTL_SECONDS)

        return {
            "preview_id": preview_id,
            "action": "open_app",
            "app": result.app.public(),
            "description": f"Open {result.app.name}.",
            "requires_confirmation": True,
            "expires_in_seconds": self.PREVIEW_TTL_SECONDS,
            "execution_mode": "start_menu_or_known_executable_no_shell",
        }

    def cancel(self, preview_id: str) -> bool:
        with self._lock:
            return self._pending.pop(preview_id, None) is not None

    def execute(self, preview_id: str, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("Explicit confirmation is required to open an application.")

        # Spend the token under the lock: one preview, one launch.
        with self._lock:
            entry = self._pending.pop(preview_id, None)
        if entry is None:
            raise PermissionError("This preview is invalid, already used, or expired.")

        app_id, expiry = entry
        if expiry <= time.monotonic():
            raise PermissionError("This preview has expired. Ask for a new one.")

        # Re-resolve against a fresh index so a deleted or swapped shortcut cannot be launched.
        current = next((item for item in self.index(force=True) if item.id == app_id), None)
        if current is None:
            raise AppLaunchError("That app is no longer available in the Start Menu.")

        self.validate(current)
        return self.launch(current)

    # -------------------------------------------------------------- execution

    def _builtin_executables(self) -> set[str]:
        allowed: set[str] = set()
        for app in self._builtins:
            for pattern in app.executables:
                allowed.add(str(_expand(pattern, self._environ or os.environ)).casefold())
        return allowed

    def _builtin_aumids(self) -> set[str]:
        return {entry.target for entry in self.index() if entry.kind == "aumid"}

    def validate(self, entry: AppEntry) -> None:
        if entry.kind == "shortcut":
            target = Path(entry.target)
            if target.suffix.casefold() != ".lnk":
                raise AppLaunchError("Only Start Menu shortcuts can be launched by name.")
            try:
                resolved = target.resolve()
            except OSError as exc:
                raise AppLaunchError(f"Could not resolve that shortcut: {exc}") from exc
            roots = []
            for directory, _ in self._start_menu_dirs:
                try:
                    roots.append(Path(directory).resolve())
                except OSError:
                    continue
            if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
                raise AppLaunchError("That shortcut is outside the Start Menu folders.")
            if not resolved.is_file():
                raise AppLaunchError("That shortcut no longer exists.")
            return

        if entry.kind == "executable":
            if entry.target.casefold() not in self._builtin_executables():
                raise AppLaunchError("That executable is not in the built-in app map.")
            if not Path(entry.target).is_file():
                raise AppLaunchError("That executable no longer exists.")
            return

        if entry.kind == "aumid":
            if entry.target not in self._builtin_aumids():
                raise AppLaunchError("That Store app identifier is not in the built-in app map.")
            return

        raise AppLaunchError("Unsupported launch target.")

    def launch(self, entry: AppEntry) -> dict[str, Any]:
        if entry.kind == "shortcut":
            _open_target(entry.target)
            return self._result(entry, message=f"Asked Windows to open {entry.name}.", process_id=None)

        if entry.kind == "aumid":
            _open_target(f"shell:AppsFolder\\{entry.target}")
            return self._result(entry, message=f"Asked Windows to open {entry.name}.", process_id=None)

        try:
            process = subprocess.Popen(
                [entry.target],
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError as exc:
            raise AppLaunchError(f"Could not launch {entry.name}: {exc}") from exc
        return self._result(entry, message=f"Application launch requested for {entry.name}.", process_id=process.pid)

    @staticmethod
    def _result(entry: AppEntry, *, message: str, process_id: int | None) -> dict[str, Any]:
        return {
            "action": "open_app",
            "status": "launched",
            "completed": True,
            "app": entry.public(),
            "message": message,
            "process_id": process_id,
        }


class PendingAppPreviews:
    """One unconfirmed app preview per conversation, so a spoken "yes" can finish it.

    The token still lives in the launcher; this only remembers which token belongs to
    which conversation, and forgets it when it is answered, replaced, or expired.
    """

    def __init__(self, ttl_seconds: int = AppLauncher.PREVIEW_TTL_SECONDS, max_entries: int = 32):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def remember(self, conversation_id: str, preview_id: str) -> None:
        now = time.monotonic()
        with self._lock:
            for key, (_, expiry) in list(self._entries.items()):
                if expiry <= now:
                    self._entries.pop(key, None)
            if len(self._entries) >= self.max_entries:
                oldest = min(self._entries, key=lambda key: self._entries[key][1])
                self._entries.pop(oldest, None)
            self._entries[conversation_id] = (preview_id, now + self.ttl_seconds)

    def take(self, conversation_id: str) -> str | None:
        with self._lock:
            entry = self._entries.pop(conversation_id, None)
        if entry is None:
            return None
        preview_id, expiry = entry
        if expiry <= time.monotonic():
            return None
        return preview_id

    def clear(self, conversation_id: str) -> None:
        with self._lock:
            self._entries.pop(conversation_id, None)
