"""Persistent short-term query-state store.

The memory rewriter consumes recent structured Text2SQL states, not raw chat
transcripts. This store keeps the existing small API while moving the backing
state from process-local dicts to SQLite so Feishu/API sessions survive restarts.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.core.config import settings
from app.memory.objects import ConversationState


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteConversationStore:
    """SQLite sliding-window store keyed by session_id."""

    def __init__(self, db_path: str | Path | None = None, max_turns: int | None = None):
        self.db_path = Path(db_path or settings.memory_db_path)
        self.max_turns = max_turns if max_turns is not None else settings.memory_max_turns
        if self.max_turns < 1:
            raise ValueError("memory max_turns must be greater than 0")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._schema_lock = threading.Lock()
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._schema_lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversation_states (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    turn_id INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(session_id, turn_id)
                );
                CREATE INDEX IF NOT EXISTS idx_conversation_states_session
                    ON conversation_states(session_id, turn_id DESC);
                """
            )

    def get(self, session_id: str) -> ConversationState | None:
        """Return the latest state for backward compatibility."""
        if not session_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT state_json FROM conversation_states
                WHERE session_id = ?
                ORDER BY turn_id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        return self._row_to_state(row) if row else None

    def get_window(self, session_id: str) -> list[ConversationState]:
        if not session_id:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT state_json FROM conversation_states
                WHERE session_id = ?
                ORDER BY turn_id DESC
                LIMIT ?
                """,
                (session_id, self.max_turns),
            ).fetchall()
        return [self._row_to_state(row) for row in reversed(rows)]

    def save(self, state: ConversationState) -> None:
        if not state.session_id:
            return
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if state.turn_id <= 0:
                row = conn.execute(
                    """
                    SELECT COALESCE(MAX(turn_id), 0) AS last_turn_id
                    FROM conversation_states
                    WHERE session_id = ?
                    """,
                    (state.session_id,),
                ).fetchone()
                state.turn_id = int(row["last_turn_id"]) + 1
            conn.execute(
                """
                INSERT OR REPLACE INTO conversation_states(
                    session_id, turn_id, state_json, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    state.session_id,
                    state.turn_id,
                    json.dumps(state.to_dict(), ensure_ascii=False, default=str),
                    _utc_now(),
                ),
            )
            conn.execute(
                """
                DELETE FROM conversation_states
                WHERE session_id = ?
                  AND turn_id NOT IN (
                    SELECT turn_id FROM conversation_states
                    WHERE session_id = ?
                    ORDER BY turn_id DESC
                    LIMIT ?
                  )
                """,
                (state.session_id, state.session_id, self.max_turns),
            )

    def clear(self, session_id: str) -> None:
        if not session_id:
            return
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM conversation_states WHERE session_id = ?",
                (session_id,),
            )

    @staticmethod
    def _row_to_state(row: sqlite3.Row) -> ConversationState:
        payload = json.loads(row["state_json"])
        return ConversationState(
            session_id=payload.get("session_id", ""),
            turn_id=int(payload.get("turn_id") or 0),
            last_question=payload.get("last_question", ""),
            last_resolved_question=payload.get("last_resolved_question", ""),
            time_range=payload.get("time_range", ""),
            metrics=list(payload.get("metrics") or []),
            dimensions=list(payload.get("dimensions") or []),
            filters=list(payload.get("filters") or []),
            top_n=payload.get("top_n"),
            template_id=payload.get("template_id", ""),
            last_sql=payload.get("last_sql", ""),
        )


# Backward-compatible export while callers migrate to SQLiteConversationStore.
InMemoryConversationStore = SQLiteConversationStore

_DEFAULT_STORE = SQLiteConversationStore()


def get_default_memory_store() -> SQLiteConversationStore:
    return _DEFAULT_STORE
