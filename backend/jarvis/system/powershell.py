"""One place that runs PowerShell, and the parsing the rest of this package needs.

Every script this package runs is a constant in the module that needs it. Nothing
the model says is ever pasted into a shell: the model names a capability and gives
it a typed value, and the capability table decides which fixed script runs with
which number. That is the whole safety property of this surface, and it is why the
runner is one small object that a test can replace with canned output.
"""
from __future__ import annotations

import json
import platform
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, Sequence

POWERSHELL = "powershell"
MAX_OUTPUT_CHARS = 20000
DEFAULT_TIMEOUT = 25.0


@dataclass(frozen=True)
class ShellResult:
    """What a script returned, in the three things callers actually look at."""

    code: int
    out: str = ""
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return (self.out or "").strip()

    def json(self) -> Any:
        """The script's output as JSON, or None when it did not return any."""
        raw = self.text
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None


def is_windows() -> bool:
    return platform.system() == "Windows"


def run_powershell(script: str, *, timeout: float = DEFAULT_TIMEOUT) -> ShellResult:
    """Run one fixed script. The only place a process is started in this package."""
    if not is_windows():
        return ShellResult(127, "", "PowerShell is only available on Windows.")
    try:
        completed = subprocess.run(
            [
                POWERSHELL,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            timeout=max(1.0, float(timeout)),
        )
    except FileNotFoundError:
        return ShellResult(127, "", "PowerShell was not found on this machine.")
    except subprocess.TimeoutExpired:
        return ShellResult(124, "", f"The command did not finish in {timeout:.0f}s.")
    except OSError as exc:  # noqa: BLE001 - the OS is the reason
        return ShellResult(126, "", str(exc)[:300])
    return ShellResult(
        completed.returncode,
        (completed.stdout or "")[:MAX_OUTPUT_CHARS],
        (completed.stderr or "")[:MAX_OUTPUT_CHARS],
    )


class Shell:
    """The runner, with the platform question answered in one place."""

    def __init__(self, run: Callable[..., ShellResult] | None = None, *, windows: bool | None = None):
        self._run = run or run_powershell
        self._windows = is_windows() if windows is None else bool(windows)

    @property
    def windows(self) -> bool:
        return self._windows

    def run(self, script: str, *, timeout: float = DEFAULT_TIMEOUT) -> ShellResult:
        try:
            return self._run(script, timeout=timeout)
        except TypeError:
            # A test double that only takes the script.
            return self._run(script)  # type: ignore[call-arg]
        except Exception as exc:  # noqa: BLE001 - a broken runner is a failed reading
            return ShellResult(1, "", str(exc)[:300])


def first_int(text: str, *, default: int | None = None) -> int | None:
    match = re.search(r"-?\d+", str(text or ""))
    if match is None:
        return default
    return int(match.group(0))


def first_number(text: str) -> float | None:
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(text or ""))
    if match is None:
        return None
    return float(match.group(0).replace(",", "."))


def percent_in(text: str) -> int | None:
    """The first "NN%" in a line, which survives an Arabic or English Windows."""
    match = re.search(r"(\d{1,3})\s*%", str(text or ""))
    if match is None:
        return None
    return max(0, min(100, int(match.group(1))))


def lines(text: str) -> list[str]:
    return [line.strip() for line in str(text or "").splitlines() if line.strip()]


def failure(result: ShellResult, *, what: str) -> str:
    """One line saying why a capability did not work, from the shell's own words."""
    detail = (result.err or result.out or "").strip().splitlines()
    reason = detail[-1] if detail else f"{what} did not answer"
    lowered = reason.lower()
    if "access is denied" in lowered or "requires elevation" in lowered or "administrator" in lowered:
        return f"{what} needs administrator rights: {reason[:160]}"
    if "not recognized" in lowered or "is not recognized" in lowered:
        return f"{what} is not available on this Windows build: {reason[:160]}"
    if result.code == 127:
        return f"{what} needs Windows: {reason[:160]}"
    if result.code == 124:
        return f"{what} did not finish in time: {reason[:160]}"
    return f"{what} failed: {reason[:200]}"


def quote_list(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)
