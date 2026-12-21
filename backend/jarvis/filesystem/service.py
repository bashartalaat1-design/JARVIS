from pathlib import Path


class WorkspaceFileService:
    """Read/search files only inside the configured JARVIS workspace."""

    TEXT_EXTENSIONS = {
        ".txt", ".md", ".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".yaml", ".yml",
        ".toml", ".ini", ".cfg", ".html", ".css", ".xml", ".csv", ".log", ".ps1", ".bat",
    }

    def __init__(self, workspace: Path):
        self.workspace = workspace.resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)

    def resolve_inside_workspace(self, relative_path: str) -> Path:
        candidate = (self.workspace / relative_path).resolve()
        if candidate != self.workspace and self.workspace not in candidate.parents:
            raise PermissionError("Path is outside the JARVIS workspace.")
        return candidate

    def search(self, query: str, limit: int = 50) -> list[dict[str, str]]:
        query_lower = query.casefold()
        matches: list[dict[str, str]] = []
        for path in self.workspace.rglob("*"):
            if not path.is_file() or any(part in {".git", "node_modules", ".venv", "__pycache__"} for part in path.parts):
                continue
            try:
                if query_lower in path.name.casefold():
                    matches.append({"path": str(path.relative_to(self.workspace)), "match": "filename"})
                elif path.suffix.lower() in self.TEXT_EXTENSIONS and len(matches) < limit:
                    content = path.read_text(encoding="utf-8", errors="ignore")
                    if query_lower in content.casefold():
                        matches.append({"path": str(path.relative_to(self.workspace)), "match": "content"})
            except (OSError, PermissionError):
                continue
            if len(matches) >= limit:
                break
        return matches

    def read_text(self, relative_path: str, max_chars: int = 20000) -> dict[str, str | bool]:
        path = self.resolve_inside_workspace(relative_path)
        if not path.is_file():
            raise FileNotFoundError("File not found inside the JARVIS workspace.")
        if path.suffix.lower() not in self.TEXT_EXTENSIONS:
            raise ValueError("This starter version only reads approved text-based file formats.")
        content = path.read_text(encoding="utf-8", errors="replace")
        truncated = len(content) > max_chars
        return {"path": relative_path, "content": content[:max_chars], "truncated": truncated}
