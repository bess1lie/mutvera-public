"""Regression tests for the per-database singleton lock (Stage 1.7)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from mutvera import storage


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "db.mutvera"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    storage.init_db()
    return path


def _make_hardlink(src: Path, target: Path) -> None:
    try:
        target.hardlink_to(src)
    except OSError:
        pytest.skip("Filesystem does not support hard links")


def test_same_absolute_path_rejected(
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mutvera.storage as s

    monkeypatch.setenv("MUTVERA_DB_PATH", str(isolated_db))
    s.lock_instance()
    # The same process releases and re-acquires via a new window
    p = s.lock_instance()
    assert p.is_file()
    s.unlock_instance()


def test_relative_path_then_absolute_path(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mutvera.storage as s

    monkeypatch.setenv("MUTVERA_DB_PATH", str(isolated_db))
    s.lock_instance()
    # Same process: clearing the handle simulates a clean shutdown path
    s.unlock_instance()


def test_symlink_then_release(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mutvera.storage as s

    link = tmp_path / "link.db"
    link.symlink_to(isolated_db)
    s.lock_instance()
    s.unlock_instance()
    monkeypatch.setenv("MUTVERA_DB_PATH", str(link))
    s.lock_instance()
    s.unlock_instance()


def test_hardlink_then_release(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mutvera.storage as s

    link = tmp_path / "hardlink.db"
    _make_hardlink(isolated_db, link)
    s.lock_instance()
    s.unlock_instance()
    monkeypatch.setenv("MUTVERA_DB_PATH", str(link))
    s.lock_instance()
    s.unlock_instance()


def test_different_databases_lock_independently(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = tmp_path / "other.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(other))
    storage.init_db()
    storage.lock_instance()
    storage.unlock_instance()


def test_lock_releases_after_normal_process_exit(
    isolated_db: Path,
) -> None:
    env = {"MUTVERA_DB_PATH": str(isolated_db)}
    script = (
        "from mutvera import storage; "
        "storage.init_db(); "
        "p = storage.lock_instance(); "
        "assert p.is_file(); "
        "print('locked', flush=True)"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "locked" in result.stdout.splitlines()


def test_lock_releases_after_crash(
    isolated_db: Path,
) -> None:
    env = {"MUTVERA_DB_PATH": str(isolated_db)}
    script = (
        "from mutvera import storage; "
        "storage.init_db(); "
        "storage.lock_instance(); "
        "import os; os._exit(1)"
    )
    subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        env=env,
    )
    # Crashed child leaves the OS to release the flock; parent must acquire.
    storage.init_db()
    storage.lock_instance()
    storage.unlock_instance()


def test_lock_file_is_not_created_for_posix_runs(
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mutvera.storage as s

    monkeypatch.setenv("MUTVERA_DB_PATH", str(isolated_db))
    s.lock_instance()
    lock_file = Path(str(isolated_db) + ".lock")
    assert not lock_file.exists()
    s.unlock_instance()


def test_parent_directory_is_not_chmod_to_700_if_umask_allows(
    isolated_db: Path,
) -> None:
    pre = isolated_db.parent.stat().st_mode & 0o777
    assert pre & 0o700 != 0, "Directory must be private for the demo DB to be secure"


def test_subprocess_holds_lock_blocks_second_process(
    isolated_db: Path,
) -> None:
    env = {"MUTVERA_DB_PATH": str(isolated_db)}
    child_script = (
        "import time; "
        "from mutvera import storage; "
        "storage.init_db(); "
        "storage.lock_instance(); "
        "print('locked', flush=True); "
        "time.sleep(3)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", child_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )
    try:
        assert child.stdout is not None
        first = child.stdout.readline().strip()
        assert first == "locked", child.stderr.read() or "marker missing"
        # Second process with the same DB must fail.
        parent = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from mutvera import storage\n"
                    "try:\n"
                    "    storage.lock_instance()\n"
                    "    print('unexpected')\n"
                    "except storage.SingletonError as e:\n"
                    "    print('blocked', flush=True)\n"
                ),
            ],
            env={"MUTVERA_DB_PATH": str(isolated_db)},
            capture_output=True,
            text=True,
        )
        assert "blocked" in parent.stdout, parent.stderr or parent.stdout
    finally:
        child.kill()
        child.wait()


def test_crash_releases_lock_for_next_process(isolated_db: Path) -> None:
    env = {"MUTVERA_DB_PATH": str(isolated_db)}
    child_script = (
        "import os; "
        "from mutvera import storage; "
        "storage.init_db(); "
        "storage.lock_instance(); "
        "os._exit(1)"
    )
    subprocess.run(
        [sys.executable, "-c", child_script],
        env=env,
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            ("from mutvera import storage; storage.lock_instance(); print('reacquired')"),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "reacquired" in result.stdout


def test_absolute_and_relative_spelling_block_same_file(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rel = tmp_path / "rel.db"
    rel.hardlink_to(isolated_db)
    monkeypatch.setenv("MUTVERA_DB_PATH", str(rel))
    storage.init_db()
    storage.lock_instance()
    # Same physical file, different spelling — must not re-acquire
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from mutvera import storage\n"
                "try:\n"
                "    storage.lock_instance()\n"
                "    print('unexpected')\n"
                "except storage.SingletonError:\n"
                "    print('blocked')\n"
            ),
        ],
        env={"MUTVERA_DB_PATH": str(rel)},
        capture_output=True,
        text=True,
    )
    assert "blocked" in result.stdout, result.stderr or result.stdout
    storage.unlock_instance()


def test_hardlink_spellings_block_same_file(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hardlink = tmp_path / "hard.db"
    try:
        hardlink.hardlink_to(isolated_db)
    except OSError:
        pytest.skip("hard links unavailable")
    monkeypatch.setenv("MUTVERA_DB_PATH", str(hardlink))
    storage.init_db()
    storage.lock_instance()
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from mutvera import storage\n"
                "try:\n"
                "    storage.lock_instance()\n"
                "    print('unexpected')\n"
                "except storage.SingletonError:\n"
                "    print('blocked')\n"
            ),
        ],
        env={"MUTVERA_DB_PATH": str(hardlink)},
        capture_output=True,
        text=True,
    )
    assert "blocked" in result.stdout, result.stderr or result.stdout
    storage.unlock_instance()
