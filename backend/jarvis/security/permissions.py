from dataclasses import dataclass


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


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str


def is_terminal_action_allowed(action: str) -> bool:
    return action in SAFE_TERMINAL_ACTIONS


def authorize_terminal_action(action: str, approved: bool) -> PermissionDecision:
    if not is_terminal_action_allowed(action):
        return PermissionDecision(False, "This action is not in the fixed safe allowlist.")
    if not approved:
        return PermissionDecision(False, "A fresh preview and explicit user approval are required.")
    return PermissionDecision(True, "The preview was approved for one-time execution.")
