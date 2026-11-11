"""Regression tests for the TOCTOU file-replacement defect (Stage 1.8).

These tests verify that after lock_instance() acquires the singleton lock,
replacing or removing the database file does not allow the process to observe
a different database. Verification happens at connect() time.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from mutvera import storage


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    storage.init_db()
    return path


def test_normal_startup_and_connect(db_path: Path) -> None:
    storage.lock_instance()
    storage.list_runs()
    storage.unlock_instance()


def test_replace_db_between_lock_and_connect(db_path: Path) -> None:
    storage.lock_instance()
    _create_run(storage, "run-original")

    backup = db_path.parent / "backup.db"
    shutil.copy2(db_path, backup)
    os.unlink(db_path)
    shutil.copy2(backup, db_path)

    with pytest.raises(storage.StorageError, match="replaced"):
        storage.list_runs()
    storage.unlock_instance()


def test_replace_db_after_first_connect(db_path: Path) -> None:
    storage.lock_instance()
    storage.list_runs()
    _create_run(storage, "run-original")

    other = db_path.parent / "other.db"
    shutil.copy2(db_path, other)
    os.unlink(db_path)
    shutil.copy2(other, db_path)

    with pytest.raises(storage.StorageError, match="replaced"):
        storage.list_runs()
    storage.unlock_instance()


def test_unlink_db_between_lock_and_connect(db_path: Path) -> None:
    storage.lock_instance()
    os.unlink(db_path)

    with pytest.raises(storage.StorageError):
        storage.list_runs()
    storage.unlock_instance()


def test_no_reading_of_replacement_data(db_path: Path) -> None:
    storage.lock_instance()
    _create_run(storage, "run-secret")

    other = db_path.parent / "other.db"
    shutil.copy2(db_path, other)
    os.unlink(db_path)
    shutil.copy2(other, db_path)

    with pytest.raises(storage.StorageError):
        storage.get_run("run-secret")
    storage.unlock_instance()


def test_unlock_after_replacement_error(db_path: Path) -> None:
    storage.lock_instance()
    storage.list_runs()
    other = db_path.parent / "other.db"
    shutil.copy2(db_path, other)
    os.unlink(db_path)
    shutil.copy2(other, db_path)

    try:
        storage.list_runs()
        pytest.fail("expected StorageError")
    except storage.StorageError:
        pass
    storage.unlock_instance()

    os.unlink(db_path)
    shutil.copy2(other, db_path)
    # After unlock, fresh lock should work because the replacement DB is valid v1
    storage.lock_instance()
    storage.unlock_instance()


def test_replace_with_different_schema_version(
    db_path: Path,
    tmp_path: Path,
) -> None:
    storage.lock_instance()
    storage.list_runs()

    # Build a "future" DB via subprocess so the running process/environ is isolated
    future = tmp_path / "future.db"
    import subprocess

    subprocess.check_call(
        [
            __import__("sys").executable,
            "-c",
            f"""
from mutvera import storage
import os
os.environ['MUTVERA_DB_PATH'] = {str(future)!r}
storage.init_db()
import sqlite3
conn = sqlite3.connect({str(future)!r})
conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
conn.commit()
conn.close()
""",
        ]
    )

    os.unlink(db_path)
    shutil.copy2(future, db_path)

    with pytest.raises(storage.StorageError, match="replaced"):
        storage.list_runs()
    storage.unlock_instance()


def _create_run(storage_mod, run_id: str = "run-toctou") -> None:
    storage_mod.create_run(run_id, "/p", "/p/scope.yaml", [])
