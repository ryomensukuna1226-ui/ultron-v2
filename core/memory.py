"""Persistent SQLite memory for ULTRON v2 (messages, notes, reminders)."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from config import DATA_DIR

_DEFAULT_DB = DATA_DIR / "ultron_memory.db"
_LOCK = threading.Lock()


class MemoryStore:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or _DEFAULT_DB)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with _LOCK, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )

    def save_message(self, sender: str, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        with _LOCK, self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (sender, text, created_at) VALUES (?, ?, ?)",
                (sender.strip() or "Unknown", clean, time.time()),
            )

    def get_recent_context(self, limit: int = 8) -> str:
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT sender, text FROM messages ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        if not rows:
            return ""
        return "\n".join(f"{r['sender']}: {r['text']}" for r in reversed(rows))

    def clear_messages(self) -> None:
        with _LOCK, self._connect() as conn:
            conn.execute("DELETE FROM messages")

    def add_note(self, text: str) -> int:
        with _LOCK, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO notes (text, created_at) VALUES (?, ?)",
                (text.strip(), time.time()),
            )
            return int(cur.lastrowid)

    def list_notes(self, limit: int = 10) -> List[Dict[str, object]]:
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, text, created_at FROM notes ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_reminder(self, text: str, due_at: float) -> int:
        with _LOCK, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (text, due_at, done, created_at) VALUES (?, ?, 0, ?)",
                (text.strip(), due_at, time.time()),
            )
            return int(cur.lastrowid)

    def list_pending_reminders(self) -> List[Dict[str, object]]:
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, text, due_at FROM reminders WHERE done = 0 ORDER BY due_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def pop_due_reminders(self, now: Optional[float] = None) -> List[Dict[str, object]]:
        ts = now if now is not None else time.time()
        with _LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, text, due_at FROM reminders WHERE done = 0 AND due_at <= ? ORDER BY due_at ASC",
                (ts,),
            ).fetchall()
            if rows:
                ids = [(r["id"],) for r in rows]
                conn.executemany("UPDATE reminders SET done = 1 WHERE id = ?", ids)
        return [dict(r) for r in rows]


_default_store: Optional[MemoryStore] = None


def get_store() -> MemoryStore:
    global _default_store
    if _default_store is None:
        _default_store = MemoryStore()
    return _default_store


def save_message(sender: str, text: str) -> None:
    get_store().save_message(sender, text)


def get_recent_context(limit: int = 8) -> str:
    return get_store().get_recent_context(limit)
