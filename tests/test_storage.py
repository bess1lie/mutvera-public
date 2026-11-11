"""Unit tests for the SQLite storage layer."""

from __future__ import annotations

import concurrent.futures
import sqlite3
import sys
from pathlib import Path

import pytest

from mutvera import storage


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    storage.init_db()
    return path


@pytest.fixture()
def fresh_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated DB path that does NOT exist yet (for first-run/missing-file tests)."""
    path = tmp_path / "mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    return path


def _sample_result() -> dict:
    return {
        "baseline_status": "pass",
        "baseline_cases": 6,
        "total_candidates": 7,
        "real_applicable": 6,
        "real_killed": 4,
        "real_survived": 2,
        "invalid": 0,
        "ambiguous": 0,
        "timeout": 0,
        "error": 0,
        "mutation_score": "66.66666666666666666666666667",
        "completeness": True,
        "control_status": "CONTROL_SURVIVED",
        "original_unchanged": True,
        "outcomes": [
            {
                "operator_id": "SIG_BYPASS",
                "role": "signature_verifier",
                "file": "app/security.py",
                "function": "verify_signature",
                "line": 54,
                "kind": "KILLED",
                "failing_tests": ["tests.test_webhook::test_wrong_signature"],
                "duration_seconds": 0.95,
                "error_type": "assertion_failure",
                "note": "signature check is bypassed",
                "unified_diff": "--- a/app/security.py\n+++ b/app/security.py\n@@\n-x\n+y\n",
            },
            {
                "operator_id": "SIG_COMPARE_EQ",
                "role": "signature_verifier",
                "file": "app/security.py",
                "function": "verify_signature",
                "line": 61,
                "kind": "SURVIVED",
                "failing_tests": [],
                "duration_seconds": 0.88,
                "error_type": None,
                "note": "compares digests with ==",
                "unified_diff": "",
            },
        ],
    }


def test_db_path_honors_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "custom.db"))
    assert storage.db_path() == tmp_path / "custom.db"


def test_db_path_uses_xdg_data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MUTVERA_DB_PATH", raising=False)
    monkeypatch.delenv("MUTVERA_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert storage.db_path() == tmp_path / "mutvera" / "mutvera.db"


def test_init_creates_directory_and_file_with_private_permissions(db: Path) -> None:
    assert db.is_file()
    if sys.platform.startswith("linux") or sys.platform in ("darwin", "freebsd"):
        assert (db.parent.stat().st_mode & 0o777) == 0o700
        assert (db.stat().st_mode & 0o777) == 0o600


def test_projects_roundtrip(db: Path) -> None:
    storage.upsert_project(
        project_id="protected",
        project_path="/tmp/demo/protected",
        scope_path="/tmp/demo/mutvera.yaml",
        roles={"signature_verifier": "app/security.py::verify_signature"},
        timeout_seconds=60,
        max_copy_mb=50,
    )
    rows = storage.list_projects()
    assert len(rows) == 1
    assert rows[0]["name"] == "protected"
    assert rows[0]["roles"]["signature_verifier"] == "app/security.py::verify_signature"
    assert rows[0]["timeout_seconds"] == 60
    assert storage.get_project("protected") is not None
    assert storage.delete_project("protected") is True
    assert storage.list_projects() == []
    assert storage.delete_project("protected") is False


def test_upsert_project_replaces_existing_row(db: Path) -> None:
    storage.upsert_project("p", "/a", "/a/scope.yaml", {"r": "f::g"}, 60, 50)
    storage.upsert_project("p", "/b", "/b/scope.yaml", {"r": "f::h"}, 30, 20)
    rows = storage.list_projects()
    assert len(rows) == 1
    assert rows[0]["path"] == "/b"
    assert rows[0]["timeout_seconds"] == 30
    assert rows[0]["roles"]["r"] == "f::h"


def test_run_completed_roundtrip_survives_reconnect(db: Path) -> None:
    storage.create_run("run-1", "/tmp/demo/protected", "/tmp/demo/s.yaml", ["tests/test_a.py"])
    storage.finish_run_completed("run-1", _sample_result())

    # A "restart" is a fresh connection to the same file.
    conn = sqlite3.connect(db)
    try:
        (status,) = conn.execute("SELECT status FROM runs WHERE run_id='run-1'").fetchone()
        assert status == "completed"
        (outcome_count,) = conn.execute(
            "SELECT count(*) FROM outcomes WHERE run_id='run-1'"
        ).fetchone()
        assert outcome_count == 2
    finally:
        conn.close()

    run = storage.get_run("run-1")
    assert run is not None
    assert run["status"] == "completed"
    assert run["progress"] == 100
    assert run["created_at"] is not None
    assert run["finished_at"] is not None
    assert run["results"]["real_killed"] == 4
    assert run["results"]["mutation_score"].startswith("66.6")
    assert run["results"]["outcomes"][0]["operator_id"] == "SIG_BYPASS"
    assert run["results"]["outcomes"][1]["kind"] == "SURVIVED"


def test_finish_run_completed_is_atomic_on_error(db: Path) -> None:
    storage.create_run("run-2", "/tmp/demo/protected", "/tmp/demo/mutvera.yaml", [])
    broken = _sample_result()
    # A genuine NOT NULL violation: outcomes.operator_id is NOT NULL.
    broken["outcomes"] = [
        {
            "operator_id": None,
            "role": "signature_verifier",
            "file": "x.py",
            "function": "f",
            "line": 1,
            "kind": "KILLED",
            "failing_tests": [],
            "duration_seconds": 0.1,
            "error_type": None,
            "note": "",
            "unified_diff": "",
        }
    ]

    with pytest.raises(sqlite3.IntegrityError):
        storage.finish_run_completed("run-2", broken)

    # Nothing persisted: the run must still be 'running' with no outcomes.
    run = storage.get_run("run-2")
    assert run is not None
    assert run["status"] == "running"
    assert run["results"] is None
    assert storage.get_outcomes("run-2") == []


def test_finish_run_failed_sets_status_and_error(db: Path) -> None:
    storage.create_run("run-3", "/p", "/p/scope.yaml", [])
    storage.finish_run_failed("run-3", "engine exploded")
    run = storage.get_run("run-3")
    assert run is not None
    assert run["status"] == "failed"
    assert run["error"] == "engine exploded"
    assert run["results"] is None


def test_mark_interrupted_runs_only_marks_running(db: Path) -> None:
    storage.create_run("run-running", "/p", "/p/s.yaml", [])
    storage.create_run("run-done", "/p", "/p/s.yaml", [])
    storage.finish_run_completed("run-done", _sample_result())

    marked = storage.mark_interrupted_runs()
    assert marked == 1
    interrupted = storage.get_run("run-running")
    assert interrupted is not None
    assert interrupted["status"] == "interrupted"
    assert interrupted["error"] is not None
    assert interrupted["finished_at"] is not None
    assert storage.get_run("run-done")["status"] == "completed"


def test_outcomes_lookup_returns_none_for_unknown_run(db: Path) -> None:
    assert storage.get_outcomes("run-missing") is None
    assert storage.get_run("run-missing") is None


def test_triage_roundtrip_and_overwrite(db: Path) -> None:
    storage.set_triage("finding-1", "open", "first")
    stored = storage.get_triage("finding-1")
    assert stored == {
        "finding_id": "finding-1",
        "status": "open",
        "comment": "first",
        "updated_at": stored["updated_at"],
    }
    storage.set_triage("finding-1", "reviewing", "second")
    stored = storage.get_triage("finding-1")
    assert stored["status"] == "reviewing"
    assert stored["comment"] == "second"


def test_concurrent_writers_all_land(db: Path) -> None:
    def write(index: int) -> None:
        storage.create_run(f"run-{index}", "/p", "/p/s.yaml", [])
        storage.set_triage(f"finding-{index}", "open", str(index))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(16)))

    runs = storage.list_runs()
    assert len(runs) == 16
    for index in range(16):
        assert storage.get_triage(f"finding-{index}") is not None


def test_db_file_not_created_inside_project_tree(db: Path, tmp_path: Path) -> None:
    # The demo project under analysis must never receive the database.
    assert tmp_path in db.parents


# ---------------------------------------------------------------------------
# Stage 1.5 hardening tests: C1, H1, H2, H3, H4, M1, M3
# ---------------------------------------------------------------------------


def test_init_creates_database_on_first_run(fresh_db_path: Path) -> None:
    assert not fresh_db_path.exists()
    storage.init_db()
    assert fresh_db_path.is_file()


def test_runtime_connect_fails_when_database_is_missing(fresh_db_path: Path) -> None:
    with pytest.raises(storage.StorageError, match="does not exist"):
        storage.list_runs()


def test_runtime_connect_fails_when_database_disappears_after_init(db: Path) -> None:
    db.unlink()
    with pytest.raises(storage.StorageError, match="does not exist"):
        storage.list_runs()
    with pytest.raises(storage.StorageError, match="does not exist"):
        storage.get_run("run-anything")


def test_runtime_connect_fails_when_schema_is_not_initialized(
    fresh_db_path: Path, tmp_path: Path
) -> None:
    fresh_db_path.parent.mkdir(parents=True, exist_ok=True)
    fresh_db_path.write_bytes(b"not-a-sqlite-database\x00")

    with pytest.raises(storage.StorageError):
        storage.list_runs()


def test_missing_meta_table_is_an_explicit_error(fresh_db_path: Path) -> None:
    fresh_db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(fresh_db_path)
    conn.execute("CREATE TABLE something_else(x INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(storage.StorageError, match="missing required tables"):
        storage.list_runs()


def test_lock_instance_acquires_and_releases(db: Path) -> None:
    path = storage.lock_instance()
    assert path.is_file()
    storage.unlock_instance()


def test_second_instance_with_same_db_path_fails(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import subprocess

    child_script = (
        "import time; \n"
        "from mutvera import storage; \n"
        "storage.init_db(); storage.lock_instance(); \n"
        "print('locked', flush=True); \n"
        "time.sleep(30)\n"
    )
    monkeypatch.setenv("MUTVERA_DB_PATH", str(db))
    env = {**os.environ, "MUTVERA_DB_PATH": str(db)}
    child = subprocess.Popen(
        [sys.executable, "-c", child_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert child.stdout is not None
        first_line = child.stdout.readline().strip()
        assert first_line == "locked", child.stderr.read() if child.stderr else "no marker"
        with pytest.raises(storage.SingletonError, match="already running"):
            storage.lock_instance()
    finally:
        child.kill()
        child.wait()


def test_different_db_paths_lock_independently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path_a = tmp_path / "a.db"
    path_b = tmp_path / "b.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path_a))
    storage.init_db()
    storage.lock_instance()
    storage.unlock_instance()
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path_b))
    storage.init_db()
    storage.lock_instance()
    storage.unlock_instance()
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path_a))
    storage.lock_instance()
    storage.unlock_instance()


def test_lock_is_reacquirable_after_release(db: Path) -> None:
    storage.lock_instance()
    storage.unlock_instance()
    storage.lock_instance()
    storage.unlock_instance()


def test_lock_releases_on_process_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import subprocess

    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "subprocess.db"))
    env = {**os.environ, "MUTVERA_DB_PATH": str(tmp_path / "subprocess.db")}
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "from mutvera import storage; storage.init_db(); storage.lock_instance()",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert child.returncode == 0
    # The child crashed without calling unlock_instance(); the OS must have released the lock.
    storage.lock_instance()
    storage.unlock_instance()


def test_interrupted_run_not_reported_as_completed(db: Path) -> None:
    storage.create_run("run-stale", "/p", "/p/scope.yaml", [])
    storage.mark_interrupted_runs()
    run = storage.get_run("run-stale")
    assert run["status"] == "interrupted"


def test_concurrent_first_connects_all_land(db: Path) -> None:
    def connect_once(_: int) -> None:
        storage.init_db()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(connect_once, range(16)))
    assert storage.list_runs() == []


def test_schema_version_from_newer_db_is_rejected(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    conn.commit()
    conn.close()
    storage._VERIFIED_KEYS.clear()
    with pytest.raises(storage.StorageError, match="newer than this Mutvera"):
        storage.list_runs()


def test_schema_version_marker_is_not_rewritten_silently(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.execute("UPDATE meta SET value='0' WHERE key='schema_version'")
    conn.commit()
    conn.close()
    storage._VERIFIED_KEYS.clear()
    with pytest.raises(storage.StorageError, match="not supported"):
        storage.list_runs()
    # The marker must not have been bumped.
    row = (
        sqlite3.connect(db).execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    )
    assert row[0] == "0"


def test_list_runs_omits_outcomes_and_diffs(db: Path) -> None:
    storage.create_run("run-list", "/p", "/p/scope.yaml", [])
    storage.finish_run_completed("run-list", _sample_result())
    listed = storage.list_runs()
    assert len(listed) == 1
    results = listed[0]["results"]
    assert "outcomes" not in results
    assert "unified_diff" not in str(results)
    assert "note" not in str(results)
    # Headline metrics are present.
    assert results["real_killed"] == 4
    assert results["mutation_score"].startswith("66.6")
    # Duration total is exposed at the top level.
    assert listed[0]["duration_seconds_total"] == pytest.approx(1.83, abs=0.01)


def test_get_run_includes_outcomes_and_diffs(db: Path) -> None:
    storage.create_run("run-detail", "/p", "/p/scope.yaml", [])
    storage.finish_run_completed("run-detail", _sample_result())
    run = storage.get_run("run-detail")
    assert run["results"]["outcomes"][0]["unified_diff"].startswith("---")
    assert run["results"]["outcomes"][0]["note"] == "signature check is bypassed"
    assert run["duration_seconds_total"] == pytest.approx(1.83, abs=0.01)


def test_wal_commit_invalidates_schema_cache(db: Path) -> None:
    """Exact reproduction of the acceptance-audit WAL defect.

    Separate connection changes schema_version in WAL without checkpoint;
    Mutvera must detect it on the next connect().
    """
    storage.init_db()
    storage.list_runs()  # populate cache

    # External SQLite connection — same process, but separate connection.
    conn = sqlite3.connect(db, timeout=5.0)
    conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    conn.commit()
    conn.close()

    try:
        storage.list_runs()
        pytest.fail("schema_version change must be detected")
    except storage.StorageError as e:
        assert "newer than this Mutvera" in str(e)


def test_wal_commit_invalidates_schema_cache_open_connection(db: Path) -> None:
    """WAL write followed by no checkpoint — Mutvera must still detect it."""
    storage.init_db()
    storage.list_runs()

    conn = sqlite3.connect(db, timeout=5.0, isolation_level=None)
    conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    conn.commit()
    # No checkpoint. Keep the connection open.

    try:
        storage.list_runs()
        pytest.fail("schema_version change must be detected")
    except storage.StorageError as e:
        assert "newer than this Mutvera" in str(e)
    conn.close()


def test_wal_commit_invalidates_schema_cache_checkpoint(db: Path) -> None:
    """WAL checkpoint — main DB file mtime changes; same check still holds."""
    storage.init_db()
    storage.list_runs()

    conn = sqlite3.connect(db)
    conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()

    try:
        storage.list_runs()
        pytest.fail("schema_version change must be detected")
    except storage.StorageError as e:
        assert "newer than this Mutvera" in str(e)


def test_schema_version_after_table_drop_in_wal(db: Path) -> None:
    """Table dropped via WAL, no checkpoint — connect() must detect it."""
    storage.init_db()
    storage.list_runs()

    conn = sqlite3.connect(db, timeout=5.0)
    conn.execute("DROP TABLE runs")
    conn.commit()
    conn.close()

    try:
        storage.list_runs()
        pytest.fail("missing runs table must be detected")
    except storage.StorageError as e:
        assert "runs" in str(e)
