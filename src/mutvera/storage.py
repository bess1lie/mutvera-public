"""SQLite persistence for the local Mutvera UI server.

Single local user, single process. The database lives in the user's data
directory — never inside a Python project being analyzed.

Environment overrides:
  MUTVERA_DB_PATH  — explicit path to the database file (used by tests).
  MUTVERA_DATA_DIR — explicit parent directory for ``mutvera/mutvera.db``.

Default: ``$XDG_DATA_HOME/mutvera/mutvera.db``, falling back to
``~/.local/share/mutvera/mutvera.db``.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mutvera.pack_adapter import failure_evidence_list_from_json, failure_evidence_list_to_json

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    project_id      TEXT PRIMARY KEY,
    project_path    TEXT NOT NULL,
    scope_path      TEXT NOT NULL,
    roles_json      TEXT NOT NULL,
    timeout_seconds INTEGER NOT NULL,
    max_copy_mb     INTEGER NOT NULL,
    project_ref     TEXT,
    added_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id              TEXT PRIMARY KEY,
    project_path        TEXT NOT NULL,
    scope_file          TEXT NOT NULL,
    tests_json          TEXT NOT NULL DEFAULT '[]',
    status              TEXT NOT NULL,
    progress            INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    baseline_status     TEXT,
    baseline_cases      INTEGER,
    total_candidates    INTEGER,
    real_applicable     INTEGER,
    real_killed         INTEGER,
    real_survived       INTEGER,
    invalid             INTEGER,
    ambiguous           INTEGER,
    timeout_count       INTEGER,
    error_count         INTEGER,
    mutation_score      TEXT,
    completeness        INTEGER,
    control_status      TEXT,
    original_unchanged  INTEGER,
    started_at          TEXT NOT NULL,
    finished_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_started_at ON runs(started_at);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);

CREATE TABLE IF NOT EXISTS outcomes (
    outcome_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id           TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    operator_id      TEXT NOT NULL,
    role             TEXT,
    file             TEXT,
    function         TEXT,
    line             INTEGER,
    kind             TEXT NOT NULL,
    failing_tests_json TEXT NOT NULL DEFAULT '[]',
    duration_seconds REAL NOT NULL DEFAULT 0,
    error_type       TEXT,
    note             TEXT NOT NULL DEFAULT '',
    unified_diff     TEXT NOT NULL DEFAULT '',
    failure_evidence_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_outcomes_run_id ON outcomes(run_id);
CREATE INDEX IF NOT EXISTS idx_outcomes_kind ON outcomes(kind);

CREATE TABLE IF NOT EXISTS triage (
    finding_key    TEXT PRIMARY KEY,
    triage_status  TEXT NOT NULL,
    comment        TEXT NOT NULL DEFAULT '',
    updated_at     TEXT NOT NULL
);
"""


class StorageError(Exception):
    """Unrecoverable persistence failure (corrupt DB, wrong schema, ...)."""


# ---------------------------------------------------------------------------
# Paths and connections
# ---------------------------------------------------------------------------


def db_path() -> Path:
    """Resolve the database path (honors MUTVERA_DB_PATH/MUTVERA_DATA_DIR)."""
    override = os.environ.get("MUTVERA_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    data_dir = os.environ.get("MUTVERA_DATA_DIR", "").strip()
    if data_dir:
        return (Path(data_dir).expanduser() / "mutvera" / "mutvera.db").resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return (base / "mutvera" / "mutvera.db").resolve()


def _chmod_private(path: Path, mode: int) -> None:
    if sys.platform.startswith("linux") or sys.platform in ("darwin", "freebsd"):
        with contextlib.suppress(OSError):
            os.chmod(path, mode)


class SingletonError(StorageError):
    """Another Mutvera instance already holds the database lock."""


# ---------------------------------------------------------------------------
# Paths and connections
# ---------------------------------------------------------------------------

# Per-process registry of databases whose schema has been verified already.
# Guarded by a single lock; empty means "nothing verified yet in this process".
_VERIFIED_KEYS: dict[tuple[int, int, int], None] = {}
_VERIFIED_LOCK = threading.Lock()


def _db_identity(target: Path) -> tuple[int, int, int]:
    """(st_dev, st_ino, st_mtime_ns) — used only for per-file verification caching.

    A replacement of the database file (rename over it, or any non-atomic rewrite)
    yields a different st_ino or different st_mtime_ns, which safely invalidates
    the cache without trusting the path string.
    """
    st = target.stat()
    return (st.st_dev, st.st_ino, st.st_mtime_ns)


def _resolve_target(path: Path | None) -> Path:
    return Path(path).expanduser().resolve() if path else db_path()


def _require_file(target: Path) -> None:
    if not target.exists():
        raise StorageError(
            f"mutvera database does not exist at {target}. "
            "It is created on first run by `mutvera ui`/the lifespan hook. "
            "Refusing to silently create a new empty database over a missing one."
        )
    if not target.is_file() or target.is_symlink():
        raise StorageError(f"mutvera database path {target} is not a regular file")


REQUIRED_TABLES = ("meta", "projects", "runs", "outcomes", "triage")


def _check_schema_version(conn: sqlite3.Connection, target: Path) -> None:
    """Unconditionally read meta.schema_version.

    This is intentionally not cached: a WAL commit can change the stored value
    without changing the main database file's mtime, so any cache keyed on
    the file identity would go stale. The query is a single indexed row lookup.
    """
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if row is None:
        raise StorageError(
            f"mutvera database at {target} is not initialized "
            "(missing meta.schema_version); delete it or run `mutvera ui` to initialize it"
        )
    try:
        version = int(row["value"])
    except (TypeError, ValueError):
        raise StorageError(
            f"mutvera database at {target} has a corrupt schema_version "
            f"({row['value']!r}); refusing to continue"
        ) from None
    if version > SCHEMA_VERSION:
        raise StorageError(
            f"database schema_version {version} is newer than this Mutvera "
            f"({SCHEMA_VERSION}); please upgrade Mutvera instead of downgrading"
        )
    if version < SCHEMA_VERSION:
        raise StorageError(
            f"database schema_version {version} is not supported by this Mutvera "
            f"(supported: {SCHEMA_VERSION}); run `mutvera ui` to initialize the database"
        )


def _check_table_structure(conn: sqlite3.Connection, target: Path) -> None:
    """Check that all required tables exist. This is the expensive part and is cached."""
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    existing = {row["name"] for row in rows}
    missing = [table for table in REQUIRED_TABLES if table not in existing]
    if missing:
        raise StorageError(
            f"mutvera database at {target} is missing required tables: "
            f"{', '.join(missing)}; delete it or run `mutvera ui` to initialize it"
        )


def _open_via_locked_fd() -> sqlite3.Connection | None:
    """Open the locked database via /proc/self/fd/* (Linux/macOS only).

    Python's sqlite3 module cannot be given an already-open fd for the
    database, but on Linux /proc/self/fd/N is a symlink to the same open file
    description (inode) — not to the path. This defeats the TOCTOU window
    where the path could be unlinked and recreated while the lock was held.
    """
    if _LOCK_HANDLE is None:
        return None
    handle = _LOCK_HANDLE
    fd = handle[1]
    try:
        os.fstat(fd)
    except OSError:
        return None
    uri = f"file:/proc/self/fd/{fd}?mode=rw"
    try:
        return sqlite3.connect(uri, uri=True, timeout=5.0)
    except (OSError, sqlite3.Error):
        return None


def _open_connection(target: Path) -> sqlite3.Connection:
    via_fd = _open_via_locked_fd()
    if via_fd is not None:
        via_fd.row_factory = sqlite3.Row
        return via_fd
    _require_file(target)
    try:
        conn = sqlite3.connect(target, timeout=5.0)
    except (OSError, sqlite3.Error) as exc:
        raise StorageError(f"cannot open the mutvera database at {target}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    return conn


def _verify_locked_identity(target: Path) -> None:
    """Ensure ``target`` is the same physical file that the flock was
    acquired on."""
    if _LOCK_HANDLE is None:
        return
    locked_path, locked_fd, (locked_dev, locked_ino) = _LOCK_HANDLE
    if locked_path != target:
        raise StorageError(
            f"the locked database is at {locked_path}, not {target}; "
            "using a different path while the instance owns the flock is not supported"
        )
    try:
        st = target.stat()
    except OSError as exc:
        raise StorageError(f"cannot stat the locked database at {target}: {exc}") from exc
    if (st.st_dev, st.st_ino) != (locked_dev, locked_ino):
        raise StorageError(
            f"the database at {target} has been replaced while the instance holds the lock; "
            "refusing to continue"
        ) from None
    try:
        fd_stat = os.fstat(locked_fd)
    except OSError as exc:
        raise StorageError(f"cannot fstat the locked database file descriptor: {exc}") from exc
    if (fd_stat.st_dev, fd_stat.st_ino) != (st.st_dev, st.st_ino):
        raise StorageError(
            f"the database at {target} has been replaced while the instance holds the lock"
        ) from None


# Set by lock_instance() once a per-database singleton is acquired.
# Shape: (target_path, fd, (st_dev, st_ino)) or None when not holding the lock.
_LOCK_HANDLE: Any = None


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open a connection to the database.

    Runtime operations require an existing, initialized database (C1).
    Schema version is always re-read (cheap). Table structure is verified
    once per (dev, inode, mtime) and cached.
    """
    target = _resolve_target(path)
    if _LOCK_HANDLE is not None:
        _verify_locked_identity(target)
    conn = _open_connection(target)

    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        identity = _db_identity(target)
        with _VERIFIED_LOCK:
            verified = identity in _VERIFIED_KEYS
        if not verified:
            _check_table_structure(conn, target)
            with _VERIFIED_LOCK:
                _VERIFIED_KEYS[identity] = None
        _check_schema_version(conn, target)
    except sqlite3.Error as exc:
        conn.close()
        raise StorageError(f"cannot open the mutvera database at {target}: {exc}") from exc
    return conn


def _ensure_outcomes_evidence_column(conn: sqlite3.Connection, target: Path) -> None:
    """Additive, idempotent schema touch-up for pre-evidence databases.

    Adds the nullable ``failure_evidence_json`` column to ``outcomes`` when it
    is missing. No data is rewritten and ``SCHEMA_VERSION`` stays 1; readers
    treat a missing column as empty evidence. Existing columns are never
    altered or dropped.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(outcomes)")}
    if "failure_evidence_json" in columns:
        return
    try:
        conn.execute("ALTER TABLE outcomes ADD COLUMN failure_evidence_json TEXT")
    except sqlite3.OperationalError as exc:
        raise StorageError(
            f"cannot add failure_evidence_json column to outcomes at {target}: {exc}; "
            "the column could not be created without rewriting the schema"
        ) from exc


def _initialize(path: Path | None = None) -> sqlite3.Connection:
    """Create the database if it does not exist, then verify it."""
    target = _resolve_target(path)
    if _LOCK_HANDLE is not None:
        _verify_locked_identity(target)
    fresh = not target.exists()
    if fresh:
        target.parent.mkdir(parents=True, exist_ok=True)
        _chmod_private(target.parent, 0o700)
    try:
        conn = sqlite3.connect(target, timeout=5.0)
    except (OSError, sqlite3.Error) as exc:
        raise StorageError(f"cannot open the mutvera database at {target}: {exc}") from exc

    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            if fresh:
                conn.executescript(_SCHEMA)
                row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                if row is None:
                    conn.execute(
                        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                        (str(SCHEMA_VERSION),),
                    )
            else:
                _check_table_structure(conn, target)
                _check_schema_version(conn, target)
            _ensure_outcomes_evidence_column(conn, target)
    except sqlite3.Error as exc:
        conn.close()
        raise StorageError(f"cannot initialize the mutvera database at {target}: {exc}") from exc
    if fresh:
        _chmod_private(target, 0o600)

    with _VERIFIED_LOCK:
        _VERIFIED_KEYS[_db_identity(target)] = None
    return conn


def init_db(path: Path | None = None) -> None:
    """Create the database and schema if absent, verify permissions."""
    conn = _initialize(path)
    conn.close()


def mark_interrupted_runs(path: Path | None = None) -> int:
    """Mark runs left in 'running' or 'cancelling' by a crashed process as interrupted.

    A run in 'cancelling' means a cancellation was requested but the engine
    never confirmed the actual stop of the subprocess, so it must not be
    reported as 'cancelled' either. Returns the number of runs marked.
    Called once at server startup.
    """
    now = _utcnow()
    conn = connect(path)
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE runs
                   SET status='interrupted',
                       error='server stopped before the run completed',
                       finished_at=?
                 WHERE status IN ('running', 'cancelling')
                """,
                (now,),
            )
            return cursor.rowcount
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Instance singleton lock (H1)
# ---------------------------------------------------------------------------

_LOCK_MUTEX = threading.Lock()

# Per-platform mechanism:
#   POSIX  — flock(LOCK_EX | LOCK_NB) on a dedicated fd of the .db file itself.
#             SQLite uses fcntl byte-range locking, which is an independent
#             lock table — flock does not interfere with it.
#   Windows — msvcrt.locking()(LK_NBLCK) on the first byte of a sidecar .lock
#             file. Byte 0 is not part of any SQLite-managed lock range on
#             Windows. The sidecar path is never truncated and holds no data.


def _acquire_lock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_lock(fd: int) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            return
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def lock_instance(path: Path | None = None) -> Path:
    """Acquire the per-database singleton lock.

    On POSIX the database file itself is the mutex. Another process trying
    the same database through any path — including hardlinks — fails.

    On Windows a dedicated sidecar .lock file is used instead (see above).
    Windows-specific behavior has NOT been tested on this machine.

    The lock is tied to the open file descriptor: it is released automatically
    when the process exits, so a crashed process never wedges the database.
    Raises SingletonError when another Mutvera instance already holds the lock.
    """
    global _LOCK_HANDLE
    with _LOCK_MUTEX:
        if _LOCK_HANDLE is not None:
            return _LOCK_HANDLE[0]

        target = _resolve_target(path)
        _require_file(target)  # lock requires an initialized database

        if sys.platform == "win32":
            lock_path = target.with_name(target.name + ".lock")
            try:
                if hasattr(os, "O_NOFOLLOW"):
                    lock_path.parent.touch(exist_ok=True)
                fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
            except OSError as exc:
                raise StorageError(
                    f"cannot create the mutvera lock file at {lock_path}: {exc}"
                ) from exc
            try:
                _acquire_lock(fd)
            except OSError as exc:
                os.close(fd)
                msg = (
                    f"another Mutvera instance is already running at {target}. "
                    "Set MUTVERA_DB_PATH to a different database to start another instance."
                )
                raise SingletonError(msg) from exc
            try:
                os.ftruncate(fd, 0)
                os.write(fd, f"pid {os.getpid()}\n".encode())
            except OSError:
                pass
            _chmod_private(lock_path, 0o600)
            st = os.fstat(fd)
            _LOCK_HANDLE = (target, fd, (st.st_dev, st.st_ino))
            return lock_path

        try:
            fd = os.open(target, os.O_RDWR, 0o600)
        except OSError as exc:
            raise StorageError(f"cannot open the mutvera database at {target}: {exc}") from exc

        try:
            _acquire_lock(fd)
        except OSError as exc:
            os.close(fd)
            raise SingletonError(
                f"another Mutvera instance is already running against the database at {target}. "
                "Start another instance only with MUTVERA_DB_PATH set to a separate database."
            ) from exc

        st = os.fstat(fd)
        _LOCK_HANDLE = (target, fd, (st.st_dev, st.st_ino))
        return target


def unlock_instance() -> None:
    """Release the singleton lock held by this process (idempotent)."""
    global _LOCK_HANDLE
    with _LOCK_MUTEX:
        handle = _LOCK_HANDLE
        _LOCK_HANDLE = None
    if handle is not None:
        _release_lock(handle[1])
        os.close(handle[1])


def _utcnow() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise StorageError(f"corrupt JSON in database: {exc}") from exc


def _loads_tolerant(text: object) -> Any:
    try:
        return json.loads(text) if isinstance(text, str) else None
    except json.JSONDecodeError:
        return None


def _failure_evidence_list(value: object) -> list[dict[str, Any]]:
    evidence = failure_evidence_list_from_json(value)
    return failure_evidence_list_to_json(evidence)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


def upsert_project(
    project_id: str,
    project_path: str,
    scope_path: str,
    roles: dict[str, str],
    timeout_seconds: int,
    max_copy_mb: int,
    project_ref: str | None = None,
) -> None:
    conn = connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO projects(project_id, project_path, scope_path, roles_json,
                                     timeout_seconds, max_copy_mb, project_ref, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    project_path=excluded.project_path,
                    scope_path=excluded.scope_path,
                    roles_json=excluded.roles_json,
                    timeout_seconds=excluded.timeout_seconds,
                    max_copy_mb=excluded.max_copy_mb,
                    project_ref=excluded.project_ref
                """,
                (
                    project_id,
                    project_path,
                    scope_path,
                    _dumps(roles),
                    timeout_seconds,
                    max_copy_mb,
                    project_ref,
                    _utcnow(),
                ),
            )
    finally:
        conn.close()


def list_projects() -> list[dict[str, Any]]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT project_id, project_path, scope_path, roles_json,
                   timeout_seconds, max_copy_mb, project_ref, added_at
              FROM projects
             ORDER BY rowid
            """
        ).fetchall()
        return [_project_row(r) for r in rows]
    finally:
        conn.close()


def get_project(project_id: str) -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(
            """
            SELECT project_id, project_path, scope_path, roles_json,
                   timeout_seconds, max_copy_mb, project_ref, added_at
              FROM projects
             WHERE project_id = ?
            """,
            (project_id,),
        ).fetchone()
        return _project_row(row) if row else None
    finally:
        conn.close()


def delete_project(project_id: str) -> bool:
    conn = connect()
    try:
        with conn:
            cursor = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cursor.rowcount > 0
    finally:
        conn.close()


def _project_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "name": row["project_id"],
        "path": row["project_path"],
        "scope_path": row["scope_path"],
        "roles": _loads(row["roles_json"]),
        "timeout_seconds": int(row["timeout_seconds"]),
        "max_copy_mb": int(row["max_copy_mb"]),
        "project_ref": row["project_ref"],
        "added_at": row["added_at"],
        "scope_valid": True,
    }


# ---------------------------------------------------------------------------
# Runs and outcomes
# ---------------------------------------------------------------------------


def create_run(
    run_id: str,
    project_path: str,
    scope_file: str,
    tests: list[str],
) -> None:
    conn = connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO runs(run_id, project_path, scope_file, tests_json,
                                 status, progress, started_at)
                VALUES (?, ?, ?, ?, 'running', 0, ?)
                """,
                (run_id, project_path, scope_file, _dumps(list(tests)), _utcnow()),
            )
    finally:
        conn.close()


def finish_run_completed(run_id: str, results: dict[str, Any]) -> bool:
    """Persist a completed campaign atomically (run row + outcomes).

    Only a run still in ``'running'`` may transition to ``'completed'``. If a
    previously issued cancellation request has already moved the run to
    ``'cancelling'`` (or it is terminal), the completion is rejected: no rows
    are updated, no outcomes are deleted or inserted, and ``False`` is
    returned so the caller can finalize the cancellation instead.
    """
    outcomes = results.get("outcomes", [])
    conn = connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE runs SET
                    status='completed', progress=100, error=NULL,
                    baseline_status=?, baseline_cases=?, total_candidates=?,
                    real_applicable=?, real_killed=?, real_survived=?,
                    invalid=?, ambiguous=?, timeout_count=?, error_count=?,
                    mutation_score=?, completeness=?, control_status=?,
                    original_unchanged=?, finished_at=?
                 WHERE run_id=? AND status='running'
                """,
                (
                    results.get("baseline_status"),
                    results.get("baseline_cases"),
                    results.get("total_candidates"),
                    results.get("real_applicable"),
                    results.get("real_killed"),
                    results.get("real_survived"),
                    results.get("invalid"),
                    results.get("ambiguous"),
                    results.get("timeout"),
                    results.get("error"),
                    results.get("mutation_score"),
                    int(bool(results.get("completeness"))),
                    results.get("control_status"),
                    int(bool(results.get("original_unchanged"))),
                    _utcnow(),
                    run_id,
                ),
            )
            if cursor.rowcount == 0:
                # Cancellation beat the completion (or the run is already in a
                # terminal state). Do not touch outcomes or any other field.
                return False
            conn.execute("DELETE FROM outcomes WHERE run_id = ?", (run_id,))
            for outcome in outcomes:
                conn.execute(
                    """
                    INSERT INTO outcomes(run_id, operator_id, role, file, function, line,
                                         kind, failing_tests_json, duration_seconds,
                                         error_type, note, unified_diff,
                                         failure_evidence_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        outcome.get("operator_id"),
                        outcome.get("role"),
                        outcome.get("file"),
                        outcome.get("function"),
                        int(outcome.get("line") or 0),
                        outcome.get("kind"),
                        _dumps(outcome.get("failing_tests", [])),
                        float(outcome.get("duration_seconds") or 0.0),
                        outcome.get("error_type"),
                        outcome.get("note") or "",
                        outcome.get("unified_diff") or "",
                        _dumps(outcome.get("failure_evidence") or []),
                    ),
                )
        return True
    finally:
        conn.close()


def finish_run_failed(run_id: str, error: str | None) -> bool:
    """Mark a running campaign as failed.

    Only a run still in ``'running'`` may transition to ``'failed'``. If a
    cancellation already moved it to ``'cancelling'`` (or it is terminal),
    the record is left untouched and ``False`` is returned so the caller can
    finalize the cancellation instead.
    """
    conn = connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE runs SET status='failed', progress=0, error=?, finished_at=?
                 WHERE run_id=? AND status='running'
                """,
                (error, _utcnow(), run_id),
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def request_cancel(run_id: str) -> tuple[str | None, bool]:
    """Atomically request cancellation: ``running`` -> ``cancelling``.

    Returns ``(status, transitioned)`` where ``status`` is the run's status
    after the operation (``None`` when the run does not exist) and
    ``transitioned`` is ``True`` only when this call performed the
    ``running -> cancelling`` transition. A run that is not ``'running'``
    keeps its current status.
    """
    conn = connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE runs SET status='cancelling'
                 WHERE run_id=? AND status='running'
                """,
                (run_id,),
            )
            if cursor.rowcount == 1:
                return "cancelling", True
            row = conn.execute(
                "SELECT status FROM runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            return (row["status"] if row else None), False
    finally:
        conn.close()


def finish_run_cancelled(run_id: str) -> bool:
    """Confirm cancellation: ``cancelling`` -> ``cancelled``.

    Only a run in ``'cancelling'`` may transition to ``'cancelled'``. Every
    other status (including ``'running'`` and all terminal states) is left
    untouched and ``False`` is returned.
    """
    conn = connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE runs SET status='cancelled', progress=0,
                                 error='cancelled by user', finished_at=?
                 WHERE run_id=? AND status='cancelling'
                """,
                (_utcnow(), run_id),
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


_DURATION_TOTAL = (
    "(SELECT COALESCE(SUM(o.duration_seconds), 0.0) FROM outcomes o WHERE o.run_id = runs.run_id)"
)

_RUN_SELECT = f"""
    SELECT run_id, project_path, scope_file, tests_json, status, progress, error,
           baseline_status, baseline_cases, total_candidates,
           real_applicable, real_killed, real_survived,
           invalid, ambiguous, timeout_count, error_count,
           mutation_score, completeness, control_status, original_unchanged,
           started_at, finished_at,
           {_DURATION_TOTAL} AS duration_total
      FROM runs
"""


def list_runs() -> list[dict[str, Any]]:
    """List runs with summary results only (no outcomes, no unified_diff).

    Full outcome detail is available via ``get_run`` / ``get_outcomes``.
    """
    conn = connect()
    try:
        rows = conn.execute(_RUN_SELECT + " ORDER BY rowid").fetchall()
        return [_run_row(row, conn, with_outcomes=False) for row in rows]
    finally:
        conn.close()


def get_run(run_id: str) -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(_RUN_SELECT + " WHERE run_id = ?", (run_id,)).fetchone()
        return _run_row(row, conn) if row else None
    finally:
        conn.close()


def get_outcomes(run_id: str) -> list[dict[str, Any]] | None:
    conn = connect()
    try:
        row = conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return _outcome_rows(conn, run_id)
    finally:
        conn.close()


def _run_row(
    row: sqlite3.Row | None,
    conn: sqlite3.Connection,
    with_outcomes: bool = True,
) -> dict[str, Any] | None:
    if row is None:
        return None
    results = _results_from_row(row, conn, with_outcomes=with_outcomes)
    return {
        "id": row["run_id"],
        "project_path": row["project_path"],
        "scope": row["scope_file"],
        "tests": _loads(row["tests_json"]),
        "status": row["status"],
        "progress": int(row["progress"]),
        "error": row["error"],
        "results": results,
        "created_at": row["started_at"],
        "finished_at": row["finished_at"],
        "duration_seconds_total": float(row["duration_total"] or 0.0),
    }


def _results_from_row(
    row: sqlite3.Row,
    conn: sqlite3.Connection,
    with_outcomes: bool = True,
) -> dict[str, Any] | None:
    if row["status"] != "completed":
        return None
    results = {
        "baseline_status": row["baseline_status"],
        "baseline_cases": row["baseline_cases"],
        "total_candidates": row["total_candidates"],
        "real_applicable": row["real_applicable"],
        "real_killed": row["real_killed"],
        "real_survived": row["real_survived"],
        "invalid": row["invalid"],
        "ambiguous": row["ambiguous"],
        "timeout": row["timeout_count"],
        "error": row["error_count"],
        "mutation_score": row["mutation_score"],
        "completeness": bool(row["completeness"]),
        "control_status": row["control_status"],
        "original_unchanged": bool(row["original_unchanged"]),
    }
    if with_outcomes:
        results["outcomes"] = _outcome_rows(conn, row["run_id"])
    return results


def _outcome_rows(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    # Tolerate databases initialized before the evidence column existed:
    # read what is available instead of failing the whole query.
    try:
        rows = conn.execute(
            """
            SELECT operator_id, role, file, function, line, kind,
                   failing_tests_json, duration_seconds, error_type, note, unified_diff,
                   failure_evidence_json
              FROM outcomes
             WHERE run_id = ?
             ORDER BY outcome_id
            """,
            (run_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = conn.execute(
            """
            SELECT operator_id, role, file, function, line, kind,
                   failing_tests_json, duration_seconds, error_type, note, unified_diff,
                   NULL AS failure_evidence_json
              FROM outcomes
             WHERE run_id = ?
             ORDER BY outcome_id
            """,
            (run_id,),
        ).fetchall()
    outcomes: list[dict[str, Any]] = []
    for r in rows:
        outcome = {
            "operator_id": r["operator_id"],
            "role": r["role"],
            "file": r["file"],
            "function": r["function"],
            "line": r["line"],
            "kind": r["kind"],
            "failing_tests": _loads(r["failing_tests_json"]),
            "duration_seconds": r["duration_seconds"],
            "error_type": r["error_type"],
            "note": r["note"],
            "unified_diff": r["unified_diff"],
            "failure_evidence": _failure_evidence_list(_loads_tolerant(r["failure_evidence_json"])),
        }
        outcomes.append(outcome)
    return outcomes


# ---------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------


def set_triage(finding_key: str, status: str, comment: str) -> None:
    conn = connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO triage(finding_key, triage_status, comment, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(finding_key) DO UPDATE SET
                    triage_status=excluded.triage_status,
                    comment=excluded.comment,
                    updated_at=excluded.updated_at
                """,
                (finding_key, status, comment, _utcnow()),
            )
    finally:
        conn.close()


def get_triage(finding_key: str) -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT triage_status, comment, updated_at FROM triage WHERE finding_key = ?",
            (finding_key,),
        ).fetchone()
        if row is None:
            return None
        return {
            "finding_id": finding_key,
            "status": row["triage_status"],
            "comment": row["comment"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


__all__ = [
    "StorageError",
    "connect",
    "create_run",
    "db_path",
    "delete_project",
    "finish_run_completed",
    "finish_run_failed",
    "finish_run_cancelled",
    "get_outcomes",
    "get_project",
    "get_run",
    "get_triage",
    "init_db",
    "list_projects",
    "list_runs",
    "lock_instance",
    "mark_interrupted_runs",
    "request_cancel",
    "set_triage",
    "SingletonError",
    "unlock_instance",
    "upsert_project",
]
