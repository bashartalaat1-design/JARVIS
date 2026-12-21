from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str


READ_ONLY_TERMINAL_ACTIONS = {
    "python_version",
    "node_version",
    "npm_version",
    "git_version",
    "list_workspace",
    "current_directory",
}


def authorize_terminal_action(action: str, approved: bool) -> PermissionDecision:
    if action not in READ_ONLY_TERMINAL_ACTIONS:
        return PermissionDecision(False, "This action is not in the initial read-only allowlist.")
    if not approved:
        return PermissionDecision(False, "User approval is required for terminal actions.")
    return PermissionDecision(True, "Approved allowlisted read-only action.")
