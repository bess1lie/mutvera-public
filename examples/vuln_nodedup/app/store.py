"""DEMO FIXTURE, NEVER DEPLOY.

SQLite store for the synthetic mutvera-demo-v1 protocol.

Intended defect: the dedupe key is not unique, so duplicates are processed.

Event registration (processed_events) and the recorded side effect (effects)
are written atomically. The effects table records actual side effects and
does not suppress duplicates itself; only the UNIQUE constraint on
processed_events.dedupe_key gates re-processing.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from pathlib import Path

_SCHEMA_PROCESSED_EVENTS = """
CREATE TABLE IF NOT EXISTS processed_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT NOT NULL,
    provider_namespace TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    created_at REAL NOT NULL
)
"""

_SCHEMA_EFFECTS = """
CREATE TABLE IF NOT EXISTS effects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT NOT NULL,
    provider_namespace TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    created_at REAL NOT NULL
)
"""


def make_dedupe_key(provider_namespace: str, event_id: str) -> str:
    payload = json.dumps(
        [provider_namespace, event_id],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def claim_event(
    db_path: str,
    *,
    provider_namespace: str,
    event_id: str,
    event_type: str,
    created_at: float,
) -> bool:
    dedupe_key = make_dedupe_key(provider_namespace, event_id)
    conn = sqlite3.connect(db_path, timeout=5.0, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        # Another connection is switching journal modes right now; fall back to
        # the default journal. Transaction semantics are unchanged; WAL is a
        # performance hint, not a correctness requirement.
        with contextlib.suppress(sqlite3.OperationalError):
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_SCHEMA_PROCESSED_EVENTS)
        conn.execute(_SCHEMA_EFFECTS)
        try:
            cursor = conn.execute(
                """
                INSERT INTO processed_events
                    (dedupe_key, provider_namespace, event_id, event_type, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (dedupe_key, provider_namespace, event_id, event_type, created_at),
            )
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            return False

        conn.execute(
            """
            INSERT INTO effects
                (dedupe_key, provider_namespace, event_id, event_type, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (dedupe_key, provider_namespace, event_id, event_type, created_at),
        )
        conn.execute("COMMIT")
        return cursor.rowcount == 1
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def effects_count(db_path: str) -> int:
    path = Path(db_path)
    if not path.exists():
        return 0

    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        try:
            row = conn.execute("SELECT COUNT(*) FROM effects").fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0]) if row else 0
    finally:
        conn.close()


def processed_events_count(db_path: str) -> int:
    path = Path(db_path)
    if not path.exists():
        return 0

    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        try:
            row = conn.execute("SELECT COUNT(*) FROM processed_events").fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0]) if row else 0
    finally:
        conn.close()
