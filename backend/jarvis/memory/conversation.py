from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


class ConversationMemory:
    """Small, local SQLite conversation history with per-conversation isolation."""

    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conversation_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_conversation_messages "
                    "ON conversation_messages(conversation_id, id)"
                )

    def add(self, conversation_id: str, role: str, content: str) -> None:
        if role not in {"user", "assistant"}:
            raise ValueError("Unsupported conversation role.")
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                connection.execute(
                    "INSERT INTO conversation_messages "
                    "(conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                    (conversation_id, role, content[:4000], datetime.now(timezone.utc).isoformat()),
                )

    def recent(self, conversation_id: str, limit: int = 10) -> list[dict[str, str]]:
        bounded_limit = max(1, min(limit, 40))
        with closing(sqlite3.connect(self.database_path)) as connection:
            rows = connection.execute(
                "SELECT role, content FROM conversation_messages "
                "WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
                (conversation_id, bounded_limit),
            ).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]

    def search(self, text: str, limit: int = 8, *, conversation_id: str = "", days: int = 0) -> list[dict[str, str]]:
        """Past turns whose words match, newest first, with their role and time.

        This is what "reply to what I sent you yesterday" needs: the words, when they
        were said, and who said them - not only the last few turns of this chat.
        """
        needle = f"%{str(text or '').strip()}%"
        bounded = max(1, min(int(limit), 25))
        query = (
            "SELECT role, content, created_at, conversation_id FROM conversation_messages "
            "WHERE content LIKE ?"
        )
        params: list[object] = [needle]
        if conversation_id:
            query += " AND conversation_id = ?"
            params.append(conversation_id)
        if days and int(days) > 0:
            query += " AND created_at >= ?"
            params.append((datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat())
        query += " ORDER BY id DESC LIMIT ?"
        params.append(bounded)
        with closing(sqlite3.connect(self.database_path)) as connection:
            rows = connection.execute(query, params).fetchall()
        return [
            {"role": role, "content": content, "created_at": created_at, "conversation_id": conversation}
            for role, content, created_at, conversation in rows
        ]

    def clear(self, conversation_id: str) -> int:
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM conversation_messages WHERE conversation_id = ?",
                    (conversation_id,),
                )
                return cursor.rowcount
