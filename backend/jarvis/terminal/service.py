from __future__ import annotations

import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any


class SafeTerminal:
    """Two-step, single-use executor for fixed diagnostics and selected desktop apps.

    No shell is ever invoked. User-provided command strings or arguments are never accepted.
    """

    PREVIEW_TTL_SECONDS = 90
    MAX_PENDING_PREVIEWS = 64
    MAX_WORKSPACE_ENTRIES = 80
    MAX_OUTPUT_CHARS = 4_000

    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        self._pending: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

        self._actions: dict[str, dict[str, Any]] = {
            "python_version": {
                "title": "Check Python version",
                "description": "Run a fixed version check for the Python interpreter used by JARVIS.",
                "category": "diagnostic",
                "command_preview": f'"{sys.executable}" --version',
            },
            "node_version": {
                "title": "Check Node.js version",
                "description": "Run a fixed Node.js version check.",
                "category": "diagnostic",
                "command_preview": self._which_preview("node", "--version"),
            },
            "git_version": {
                "title": "Check Git version",
                "description": "Run a fixed Git version check.",
                "category": "diagnostic",
                "command_preview": self._which_preview("git", "--version"),
            },
            "current_directory": {
                "title": "Show JARVIS workspace path",
                "description": "Display the configured JARVIS workspace folder.",
                "category": "diagnostic",
                "command_preview": "Read configured workspace path (no process launched)",
            },
            "list_workspace": {
                "title": "List workspace entries",
                "description": "List up to 80 top-level names inside the JARVIS workspace; no file contents are read.",
                "category": "diagnostic",
                "command_preview": "List top-level entries in the configured JARVIS workspace",
            },
            "open_notepad": {
                "title": "Open Notepad",
                "description": "Launch the Windows Notepad application without opening or changing a file.",
                "category": "application",
                "command_preview": "notepad.exe (launch application; no shell)",
            },
            "open_calculator": {
                "title": "Open Calculator",
                "description": "Launch the Windows Calculator application.",
                "category": "application",
                "command_preview": "calc.exe (launch application; no shell)",
            },
            "open_explorer": {
                "title": "Open JARVIS workspace in File Explorer",
                "description": "Open Windows File Explorer at the configured JARVIS workspace.",
                "category": "application",
                "command_preview": f'explorer.exe "{self.workspace}" (launch application; no shell)',
            },
            "open_browser": {
                "title": "Open JARVIS in the default browser",
                "description": "Open the local JARVIS interface at http://127.0.0.1:5173/ in your default browser.",
                "category": "application",
                "command_preview": "Open http://127.0.0.1:5173/ in the default browser",
            },
        }

    @staticmethod
    def _which_preview(name: str, argument: str) -> str:
        resolved = shutil.which(name)
        executable = str(Path(resolved).resolve()) if resolved else f"{name} (not found)"
        return f'"{executable}" {argument}'

    def actions(self) -> list[dict[str, Any]]:
        return [
            {"action": key, **metadata, "requires_approval": True}
            for key, metadata in self._actions.items()
        ]

    def is_allowed(self, action: str) -> bool:
        return action in self._actions

    def preview(self, action: str) -> dict[str, Any]:
        metadata = self._actions.get(action)
        if metadata is None:
            raise ValueError("This action is not in the safe allowlist.")

        now = time.monotonic()
        with self._lock:
            expired = [key for key, (_, expiry) in self._pending.items() if expiry <= now]
            for key in expired:
                self._pending.pop(key, None)
            if len(self._pending) >= self.MAX_PENDING_PREVIEWS:
                raise RuntimeError("Too many pending previews. Wait for an earlier preview to expire.")

            preview_id = secrets.token_urlsafe(32)
            self._pending[preview_id] = (action, now + self.PREVIEW_TTL_SECONDS)

        return {
            "preview_id": preview_id,
            "action": action,
            "title": metadata["title"],
            "description": metadata["description"],
            "category": metadata["category"],
            "command_preview": metadata["command_preview"],
            "requires_confirmation": True,
            "expires_in_seconds": self.PREVIEW_TTL_SECONDS,
            "execution_mode": "fixed_allowlist_no_shell",
        }

    def cancel_preview(self, preview_id: str) -> bool:
        with self._lock:
            return self._pending.pop(preview_id, None) is not None

    def pending_action(self, preview_id: str) -> str:
        with self._lock:
            entry = self._pending.get(preview_id)
            if entry is None:
                raise PermissionError("This preview is invalid, already used, or expired.")
            action, expiry = entry
            if expiry <= time.monotonic():
                self._pending.pop(preview_id, None)
                raise PermissionError("This preview has expired. Create a new preview.")
            return action

    def execute_preview(self, preview_id: str, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("Explicit user confirmation is required.")

        # Consume the token while holding the lock. A preview can be executed only once.
        with self._lock:
            entry = self._pending.pop(preview_id, None)
        if entry is None:
            raise PermissionError("This preview is invalid, already used, or expired.")

        action, expiry = entry
        if expiry <= time.monotonic():
            raise PermissionError("This preview has expired. Create a new preview.")
        if action not in self._actions:
            raise PermissionError("The preview action is no longer allowed.")

        return self._run_fixed_action(action)

    def _run_fixed_action(self, action: str) -> dict[str, Any]:
        if action == "current_directory":
            return self._result(action, 0, str(self.workspace), "", kind="diagnostic")

        if action == "list_workspace":
            entries = []
            try:
                for item in sorted(self.workspace.iterdir(), key=lambda path: path.name.casefold()):
                    if item.name.startswith(".") or item.name.casefold() in {"__pycache__", "node_modules", ".venv", "venv"}:
                        continue
                    entries.append(item.name + ("/" if item.is_dir() else ""))
                    if len(entries) >= self.MAX_WORKSPACE_ENTRIES:
                        break
            except OSError as exc:
                raise RuntimeError(f"Could not list the JARVIS workspace: {exc}") from exc
            stdout = "\n".join(entries)
            if len(entries) >= self.MAX_WORKSPACE_ENTRIES:
                stdout += "\n[listing truncated]"
            return self._result(action, 0, stdout, "", kind="diagnostic")

        if action == "open_browser":
            opened = webbrowser.open("http://127.0.0.1:5173/", new=2, autoraise=True)
            return self._result(
                action,
                0 if opened else 1,
                "Requested the local JARVIS interface in the default browser." if opened else "",
                "" if opened else "Windows did not report a browser window launch.",
                kind="application",
                launched=bool(opened),
            )

        application_commands = {
            "open_notepad": ["notepad.exe"],
            "open_calculator": ["calc.exe"],
            "open_explorer": ["explorer.exe", str(self.workspace)],
        }
        if action in application_commands:
            command = application_commands[action]
            try:
                process = subprocess.Popen(
                    command,
                    cwd=str(self.workspace),
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            except OSError as exc:
                raise RuntimeError(f"Could not launch the selected Windows application: {exc}") from exc
            return self._result(
                action,
                0,
                f"Application launch requested. Process ID: {process.pid}",
                "",
                kind="application",
                launched=True,
                process_id=process.pid,
            )

        diagnostics = {
            "python_version": [sys.executable, "--version"],
            "node_version": self._resolve_command("node", "--version"),
            "git_version": self._resolve_command("git", "--version"),
        }
        command = diagnostics.get(action)
        if command is None:
            raise ValueError("Unsupported terminal action.")

        completed = subprocess.run(
            command,
            cwd=str(self.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            shell=False,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        return self._result(
            action,
            completed.returncode,
            completed.stdout[-self.MAX_OUTPUT_CHARS:],
            completed.stderr[-self.MAX_OUTPUT_CHARS:],
            kind="diagnostic",
        )

    @staticmethod
    def _resolve_command(name: str, argument: str) -> list[str]:
        resolved = shutil.which(name)
        if not resolved:
            raise FileNotFoundError(f"{name} is not installed or not available in PATH.")
        return [str(Path(resolved).resolve()), argument]

    @staticmethod
    def _result(
        action: str,
        exit_code: int,
        stdout: str,
        stderr: str,
        *,
        kind: str,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            "action": action,
            "kind": kind,
            "exit_code": exit_code,
            "stdout": stdout[-SafeTerminal.MAX_OUTPUT_CHARS:],
            "stderr": stderr[-SafeTerminal.MAX_OUTPUT_CHARS:],
            "completed": True,
            **extra,
        }
