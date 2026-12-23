"""
SQLite storage: which webhook messages were handled, and recent verdicts.

Phone numbers and message texts are never written. A cached verdict is stored under a hash of
the message, together with the one-line claim that the model extracted from it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import unicodedata

from fact_checker import Result

DAY = 86400


def fingerprint(text: str) -> str:
    """Same for copies that differ only in case, spacing, emoji or punctuation."""
    text = unicodedata.normalize("NFKC", text).casefold()
    kept = "".join(c for c in text if unicodedata.category(c)[0] in "LMN" or c.isspace())
    return hashlib.sha256(re.sub(r"\s+", " ", kept).strip().encode()).hexdigest()


class Store:
    def __init__(self, path: str = ":memory:"):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS checks (
                hash TEXT PRIMARY KEY, claim TEXT, verdict TEXT, result TEXT,
                at REAL NOT NULL, times INTEGER NOT NULL DEFAULT 1);
        """)

    def first_time(self, message_id: str) -> bool:
        """False if this message was handled before. Meta delivers some messages twice."""
        with self.lock, self.db:
            self.db.execute("DELETE FROM seen WHERE at < ?", (time.time() - 7 * DAY,))
            return self.db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (message_id, time.time())).rowcount == 1

    def cached(self, text: str) -> Result | None:
        with self.lock, self.db:
            key = fingerprint(text)
            row = self.db.execute("SELECT result, verdict, at FROM checks WHERE hash = ?", (key,)).fetchone()
            # News moves: look again sooner when nothing was found the first time.
            if not row or time.time() - row[2] > (DAY / 4 if row[1] == "UNVERIFIED" else 7 * DAY):
                return None
            self.db.execute("UPDATE checks SET times = times + 1 WHERE hash = ?", (key,))
            return Result.from_dict(json.loads(row[0]))

    def save(self, text: str, result: Result) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO checks VALUES (?, ?, ?, ?, ?, 1) ON CONFLICT(hash) DO UPDATE SET "
                "claim = excluded.claim, verdict = excluded.verdict, result = excluded.result, "
                "at = excluded.at, times = times + 1",
                (fingerprint(text), result.claim, result.verdict, json.dumps(result.to_dict()), time.time()))

    def stats(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT verdict, SUM(times) FROM checks GROUP BY verdict").fetchall()
        return {"checks": sum(n for _, n in rows), "by_verdict": dict(rows)}
