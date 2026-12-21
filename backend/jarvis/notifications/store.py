"""Bounded local store of message notifications.

Only the sender, the body and the time are kept, in the same local SQLite file
the rest of JARVIS uses. The table is capped so a long-running laptop cannot
grow it without limit, and rows are de-duplicated on the Windows notification
id because the listener returns the whole notification centre on every poll.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class NotificationStore:
    MAX_ROWS = 500
    MAX_BODY_CHARS = 1000
    MAX_SENDER_CHARS = 120

    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS message_notifications (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        app TEXT NOT NULL,
                        notification_id TEXT NOT NULL,
                        sender TEXT NOT NULL,
                        body TEXT NOT NULL,
                        received_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE(app, notification_id)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_message_notifications_received "
                    "ON message_notifications(received_at)"
                )

    def add(
        self,
        *,
        app: str,
        notification_id: str,
        sender: str,
        body: str,
        received_at: str,
    ) -> bool:
        """Insert one notification. Returns False when it was already stored."""
        if not notification_id:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO message_notifications "
                    "(app, notification_id, sender, body, received_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        app[:60],
                        notification_id[:200],
                        sender[: self.MAX_SENDER_CHARS],
                        body[: self.MAX_BODY_CHARS],
                        received_at[:40] or now,
                        now,
                    ),
                )
                inserted = cursor.rowcount > 0
                if inserted:
                    connection.execute(
                        "DELETE FROM message_notifications WHERE id NOT IN "
                        "(SELECT id FROM message_notifications ORDER BY id DESC LIMIT ?)",
                        (self.MAX_ROWS,),
                    )
        return inserted

    def recent(self, limit: int = 10, app: str | None = None) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        query = (
            "SELECT app, notification_id, sender, body, received_at "
            "FROM message_notifications "
        )
        parameters: tuple[Any, ...]
        if app:
            query += "WHERE app = ? ORDER BY received_at DESC, id DESC LIMIT ?"
            parameters = (app, bounded)
        else:
            query += "ORDER BY received_at DESC, id DESC LIMIT ?"
            parameters = (bounded,)
        with closing(sqlite3.connect(self.database_path)) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            {
                "app": app_name,
                "notification_id": notification_id,
                "sender": sender,
                "body": body,
                "received_at": received_at,
            }
            for app_name, notification_id, sender, body, received_at in rows
        ]

    def count(self) -> int:
        with closing(sqlite3.connect(self.database_path)) as connection:
            return int(connection.execute("SELECT COUNT(*) FROM message_notifications").fetchone()[0])

    def clear(self) -> int:
        with closing(sqlite3.connect(self.database_path)) as connection:
            with connection:
                return connection.execute("DELETE FROM message_notifications").rowcount
