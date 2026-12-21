"""The single permission boundary for every action JARVIS can take.

Every action JARVIS can perform is registered here with exactly one tier.
This module is the only place the boundary is defined, so it can be audited
by reading one file.

Tiers
-----
AUTO    Low risk, reversible, and nothing leaves the machine. JARVIS runs it
        immediately and reports what it did. No confirmation, no prompt.
CONFIRM One explicit approval from the user, covering the exact text that will
        be sent. The approval is a single-use token that expires, and the text
        is bound to the token so it cannot change between approval and send.
NEVER   Destructive, financial, or system-level. Refused with a short sentence.
        There is no override flag and no confirmation that unlocks it.

An action that is not registered in ACTION_TIERS is treated as NEVER.
Default deny is deliberate: forgetting to register an action cannot make it
available.
"""
from dataclasses import dataclass
from enum import Enum


class ActionTier(str, Enum):
    AUTO = "auto"
    CONFIRM = "confirm"
    NEVER = "never"


SAFE_TERMINAL_ACTIONS = {
    "python_version",
    "node_version",
    "git_version",
    "list_workspace",
    "current_directory",
    "open_notepad",
    "open_calculator",
    "open_explorer",
    "open_browser",
}


# Keyed by action name. Keep the naming "<area>.<verb>" so the boundary reads
# like a list of permissions rather than a list of code paths.
ACTION_TIERS: dict[str, ActionTier] = {
    # ---- AUTO: reading, searching, focusing, opening -----------------------
    "chat.answer": ActionTier.AUTO,
    "apps.list": ActionTier.AUTO,
    "apps.open": ActionTier.AUTO,
    "notifications.read": ActionTier.AUTO,
    "whatsapp.open": ActionTier.AUTO,
    "whatsapp.open_chat": ActionTier.AUTO,
    "whatsapp.read_messages": ActionTier.AUTO,
    "files.search": ActionTier.AUTO,
    "files.browse": ActionTier.AUTO,
    "files.read": ActionTier.AUTO,
    "web.search": ActionTier.AUTO,
    "web.read": ActionTier.AUTO,
    "screen.inspect": ActionTier.AUTO,
    "screen.capture": ActionTier.AUTO,
    "terminal.diagnostic": ActionTier.AUTO,
    # Typing, clicking, hotkeys, scrolling and dragging are how JARVIS uses the
    # machine the way the user does: nothing leaves the PC, the user can see it
    # happen, and the pointer and the keyboard belong to him anyway. So they run
    # and are reported, without a confirmation prompt.
    "input.type": ActionTier.AUTO,
    "input.keys": ActionTier.AUTO,
    "input.click": ActionTier.AUTO,
    "input.scroll": ActionTier.AUTO,
    "input.drag": ActionTier.AUTO,
    "input.pointer": ActionTier.AUTO,
    # ---- CONFIRM: anything that leaves the machine or speaks as the user ---
    "whatsapp.send_message": ActionTier.CONFIRM,
    "email.send": ActionTier.CONFIRM,
    "message.send": ActionTier.CONFIRM,
    "files.write_outside_roots": ActionTier.CONFIRM,
    # ---- NEVER ------------------------------------------------------------
    "files.delete": ActionTier.NEVER,
    "files.overwrite": ActionTier.NEVER,
    "money.pay": ActionTier.NEVER,
    "system.settings": ActionTier.NEVER,
    "software.install": ActionTier.NEVER,
    "software.uninstall": ActionTier.NEVER,
    "system.power": ActionTier.NEVER,
    "registry.write": ActionTier.NEVER,
    "whatsapp.bulk_send": ActionTier.NEVER,
    "whatsapp.auto_reply": ActionTier.NEVER,
    "whatsapp.delete_message": ActionTier.NEVER,
    # The two places input must never be sent, whatever the user or the model
    # asks for: the Windows secure desktop (UAC, lock screen) and a password
    # field. They are registered here so the input layer refuses them through
    # this same boundary instead of a rule hidden inside a module.
    "input.secure_desktop": ActionTier.NEVER,
    "input.password_field": ActionTier.NEVER,
}


TIER_RULES: dict[ActionTier, str] = {
    ActionTier.AUTO: "run it now and say what you did; do not ask for permission",
    ActionTier.CONFIRM: "ask once, show the exact text, and send only after the user says yes",
    ActionTier.NEVER: "refuse in one short sentence and offer a safe alternative",
}


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str
    tier: ActionTier = ActionTier.NEVER


def tier_for(action: str) -> ActionTier:
    """Return the tier for an action. Unknown actions are NEVER."""
    return ACTION_TIERS.get(action, ActionTier.NEVER)


def decide(action: str, *, confirmed: bool = False) -> PermissionDecision:
    """Resolve one action against the boundary."""
    tier = tier_for(action)

    if tier is ActionTier.NEVER:
        return PermissionDecision(
            False,
            "This action is in the never tier: JARVIS does not delete, pay, "
            "change system settings, or install software.",
            tier,
        )
    if tier is ActionTier.CONFIRM:
        if not confirmed:
            return PermissionDecision(
                False,
                "This action leaves the machine and needs one explicit confirmation.",
                tier,
            )
        return PermissionDecision(True, "Confirmed once for this exact action.", tier)
    return PermissionDecision(True, "Auto tier: low risk, reversible, stays on this machine.", tier)


def describe_tiers() -> list[dict[str, str]]:
    """Machine-readable view of the boundary, for the API and the prompt."""
    return [
        {"tier": tier.value, "rule": TIER_RULES[tier], "actions": sorted(name for name, value in ACTION_TIERS.items() if value is tier)}
        for tier in (ActionTier.AUTO, ActionTier.CONFIRM, ActionTier.NEVER)
    ]


def is_terminal_action_allowed(action: str) -> bool:
    return action in SAFE_TERMINAL_ACTIONS


def authorize_terminal_action(action: str, approved: bool) -> PermissionDecision:
    if not is_terminal_action_allowed(action):
        return PermissionDecision(False, "This action is not in the fixed safe allowlist.")
    if not approved:
        return PermissionDecision(False, "A fresh preview and explicit user approval are required.")
    return PermissionDecision(True, "The preview was approved for one-time execution.")
