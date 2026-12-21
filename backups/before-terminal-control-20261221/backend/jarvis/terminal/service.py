import subprocess
from pathlib import Path


class SafeTerminal:
    """Runs a tiny, fixed allowlist of read-only diagnostics; never invokes a shell."""

    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()

    def run(self, action: str) -> dict[str, object]:
        commands: dict[str, list[str]] = {
            "python_version": ["python", "--version"],
            "node_version": ["node", "--version"],
            "npm_version": ["npm", "--version"],
            "git_version": ["git", "--version"],
        }
        if action == "current_directory":
            return {"action": action, "exit_code": 0, "stdout": str(self.workspace), "stderr": ""}
        if action == "list_workspace":
            entries = sorted(p.name + ("/" if p.is_dir() else "") for p in self.workspace.iterdir())
            return {"action": action, "exit_code": 0, "stdout": "\n".join(entries), "stderr": ""}
        command = commands.get(action)
        if command is None:
            raise ValueError("Unsupported terminal action.")
        completed = subprocess.run(
            command,
            cwd=self.workspace,
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
            check=False,
        )
        return {
            "action": action,
            "exit_code": completed.returncode,
            "stdout": completed.stdout[-5000:],
            "stderr": completed.stderr[-5000:],
        }
