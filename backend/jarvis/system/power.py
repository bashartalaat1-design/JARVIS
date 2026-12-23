"""The things that lose work: power, sign out, and killing a process.

These are the only capabilities in this package that are not auto tier, and they are
here rather than in ``controls`` so the boundary can be read in one place: everything
in this file ends something. They are named actions with no argument beyond the name,
and a process name is checked before it reaches a command.
"""
from __future__ import annotations

import re
from typing import Any

from jarvis.system.powershell import Shell, failure
from jarvis.system.controls import Change

POWER_SCRIPTS = {
    "shutdown": "shutdown.exe /s /t 0",
    "restart": "shutdown.exe /r /t 0",
    "sign_out": "shutdown.exe /l",
    "hibernate": "shutdown.exe /h",
}
POWER_NAMES: tuple[str, ...] = tuple(POWER_SCRIPTS)

# What he calls each one, so a routed command can name it without the model.
POWER_WORDS: dict[str, tuple[str, ...]] = {
    "shutdown": ("اقفل الجهاز", "اقفل اللاب", "اطفي الجهاز", "اطفي اللاب", "shutdown", "power off"),
    "restart": ("اعمل ريستارت", "ريستارت", "اعد تشغيل", "restart", "reboot"),
    "sign_out": ("اخرج من الحساب", "سجل خروج", "sign out", "log out"),
    "hibernate": ("نام", "هيبرنيت", "hibernate", "sleep"),
}

# A process name reaches a command, so it is checked first: letters, digits, dot,
# dash and underscore, and nothing else. No path, no argument, no second command.
PROCESS_NAME = re.compile(r"^[A-Za-z0-9._-]{1,60}$")
KILL_SCRIPT = "Stop-Process -Name '{name}' -Force -ErrorAction Stop"
LIST_SCRIPT = "Get-Process -Name '{name}' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id"


def power_action(shell: Shell, action: str) -> Change:
    key = str(action or "").strip().lower()
    script = POWER_SCRIPTS.get(key)
    if script is None:
        return Change(capability="power", ok=False, requested=action,
                      reason=f"There is no power action called '{action}'.")
    result = shell.run(script)
    if not result.ok:
        return Change(capability="power", ok=False, requested=key,
                      reason=failure(result, what=f"Power action {key}"))
    return Change(
        capability="power",
        ok=True,
        requested=key,
        actual=key,
        detail={"note": "The machine is going down; this reply was sent first."},
    )


def kill_process(shell: Shell, name: str) -> Change:
    """Stop one process by name, after checking the name and that it is running."""
    candidate = str(name or "").strip()
    if candidate.lower().endswith(".exe"):
        candidate = candidate[:-4]
    if not PROCESS_NAME.match(candidate):
        return Change(
            capability="kill_process",
            ok=False,
            requested=name,
            reason="A process name is letters, digits, dot, dash or underscore, with nothing else in it.",
        )
    listed = shell.run(LIST_SCRIPT.format(name=candidate))
    if listed.ok and not listed.text.strip():
        return Change(capability="kill_process", ok=False, requested=candidate,
                      reason=f"No process called '{candidate}' is running.")
    result = shell.run(KILL_SCRIPT.format(name=candidate))
    if not result.ok:
        return Change(capability="kill_process", ok=False, requested=candidate,
                      reason=failure(result, what=f"Stopping {candidate}"))
    after = shell.run(LIST_SCRIPT.format(name=candidate))
    still_running = bool(after.ok and after.text.strip())
    if still_running:
        return Change(capability="kill_process", ok=False, requested=candidate,
                      reason=f"'{candidate}' is still running after the stop request.")
    return Change(capability="kill_process", ok=True, requested=candidate, actual="stopped")
