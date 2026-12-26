"""What the pretend ERP remembers. Kept in a file, so a restart doesn't make it forget."""

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any


class KeyReused(Exception):
    """The same key came with another document, which is a mistake of the sender."""


@dataclass(frozen=True, slots=True)
class Stored:
    id: int
    is_new: bool


class Store:
    def __init__(self, path: Path | str) -> None:
        self._lock = Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS documents ("
            " id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, type TEXT NOT NULL,"
            " number TEXT NOT NULL, body TEXT NOT NULL,"
            " received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )

    def add(self, key: str, document: dict[str, Any]) -> Stored:
        """Store a document once per key. A repeated key returns the first result."""
        body = json.dumps(document, sort_keys=True, ensure_ascii=False)
        values = (key, str(document["document_type"]), str(document["number"]), body)
        with self._lock:
            made = self._db.execute(
                "INSERT INTO documents (key, type, number, body) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (key) DO NOTHING",
                values,
            )
            is_new = made.rowcount == 1
            row = self._db.execute(
                "SELECT id, body FROM documents WHERE key = ?", (key,)
            ).fetchone()
        if row[1] != body:
            raise KeyReused(key)
        return Stored(row[0], is_new)

    def find(self, number: str | None, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, key, type, number, received_at, body FROM documents"
                " WHERE :number IS NULL OR number = :number ORDER BY id DESC LIMIT :limit",
                {"number": number, "limit": limit},
            ).fetchall()
        names = ("id", "key", "type", "number", "received_at")
        return [
            {**dict(zip(names, row, strict=False)), "document": json.loads(row[5])} for row in rows
        ]

    def count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT count(*) FROM documents").fetchone()[0])
