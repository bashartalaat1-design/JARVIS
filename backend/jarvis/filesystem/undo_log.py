from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class UndoLog:
    """Durable record of file actions, with the details needed to reverse each one."""

    MAX_ENTRIES = 500

    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS file_actions (
                    entry_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reversible INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def record(
        self,
        operation: str,
        summary: str,
        details: dict[str, Any],
        *,
        reversible: bool = True,
        status: str = "applied",
        note: str = "",
    ) -> dict[str, Any]:
        entry = {
            "entry_id": secrets.token_hex(8),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "operation": operation,
            "status": status,
            "reversible": bool(reversible),
            "summary": summary,
            "details": details,
            "note": note,
        }
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO file_actions
                    (entry_id, created_at, operation, status, reversible, summary, details_json, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["entry_id"],
                    entry["created_at"],
                    entry["operation"],
                    entry["status"],
                    int(entry["reversible"]),
                    entry["summary"],
                    json.dumps(details, ensure_ascii=False),
                    note,
                ),
            )
        self.prune()
        return entry

    def get(self, entry_id: str) -> dict[str, Any] | None:
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM file_actions WHERE entry_id = ?", (entry_id,)
            ).fetchone()
        return self._to_entry(row) if row is not None else None

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, self.MAX_ENTRIES))
        with sqlite3.connect(self.database_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM file_actions ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [self._to_entry(row) for row in rows]

    def mark(
        self,
        entry_id: str,
        *,
        status: str | None = None,
        note: str | None = None,
        reversible: bool | None = None,
    ) -> None:
        updates: list[str] = []
        values: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            values.append(status)
        if note is not None:
            updates.append("note = ?")
            values.append(note)
        if reversible is not None:
            updates.append("reversible = ?")
            values.append(int(reversible))
        if not updates:
            return
        values.append(entry_id)
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                f"UPDATE file_actions SET {', '.join(updates)} WHERE entry_id = ?", values
            )

    def mark_backup_pruned(self, backup_name: str) -> None:
        """A pruned backup can no longer reverse the actions that pointed at it."""
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                UPDATE file_actions
                   SET reversible = 0,
                       note = 'The backup for this action was pruned to keep the backup folder bounded.'
                 WHERE status = 'applied' AND details_json LIKE ?
                """,
                (f"%{backup_name}%",),
            )

    def prune(self) -> None:
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                DELETE FROM file_actions
                 WHERE entry_id NOT IN (
                    SELECT entry_id FROM file_actions
                     ORDER BY created_at DESC, rowid DESC
                     LIMIT ?
                 )
                """,
                (self.MAX_ENTRIES,),
            )

    @staticmethod
    def _to_entry(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "entry_id": row["entry_id"],
            "created_at": row["created_at"],
            "operation": row["operation"],
            "status": row["status"],
            "reversible": bool(row["reversible"]),
            "summary": row["summary"],
            "details": json.loads(row["details_json"]),
            "note": row["note"],
        }
