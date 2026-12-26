"""What the pretend ERP remembers. Kept in a file, so a restart doesn't make it forget."""

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4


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
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS order_responses ("
            " number INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,"
            " key TEXT NOT NULL UNIQUE REFERENCES documents (key), body TEXT NOT NULL,"
            " taken INTEGER NOT NULL DEFAULT 0)"
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS waiting ON order_responses (number) WHERE taken = 0"
        )

    def add(
        self, key: str, document: dict[str, Any], answer: dict[str, Any] | None = None
    ) -> Stored:
        """Store a document once per key, with our answer if it is an order. A repeated key
        returns the first result, and the first answer stays."""
        body = json.dumps(document, sort_keys=True, ensure_ascii=False)
        values = (key, str(document["document_type"]), str(document["number"]), body)
        with self._lock:
            self._db.execute("BEGIN")
            try:
                made = self._db.execute(
                    "INSERT INTO documents (key, type, number, body) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT (key) DO NOTHING",
                    values,
                )
                is_new = made.rowcount == 1
                if is_new and answer:
                    self._db.execute(
                        "INSERT INTO order_responses (id, key, body) VALUES (?, ?, ?)",
                        (str(uuid4()), key, json.dumps(answer, ensure_ascii=False)),
                    )
            finally:
                self._db.execute("COMMIT")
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

    def numbers(self, part: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT type, number, count(*) FROM documents WHERE instr(number, ?) > 0"
                " GROUP BY type, number ORDER BY number",
                (part,),
            ).fetchall()
        return [{"type": row[0], "number": row[1], "copies": row[2]} for row in rows]

    def waiting_answers(self, limit: int) -> list[dict[str, Any]]:
        """Answers that nobody has confirmed to have, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, key, body FROM order_responses WHERE taken = 0 ORDER BY number LIMIT ?",
                (limit,),
            ).fetchall()
        return [{"id": row[0], "order_key": row[1], "document": json.loads(row[2])} for row in rows]

    def mark_taken(self, ids: list[str]) -> None:
        with self._lock:
            self._db.executemany(
                "UPDATE order_responses SET taken = 1 WHERE id = ?", [(one,) for one in ids]
            )

    def count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT count(*) FROM documents").fetchone()[0])
