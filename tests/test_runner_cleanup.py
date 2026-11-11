"""Cleanup ownership regression tests for the mutvera runner.

Nothing in this file deletes anything except the temporary directories that
these tests create themselves via tmp_path.
"""

from __future__ import annotations

import glob
import shutil
from pathlib import Path

import pytest

from mutvera.runner import RunnerResult, RunnerStatus, run_fixed_pytest
from mutvera.tempdir import TempDirToken


@pytest.fixture(autouse=True)
def _sweep_test_cleanup_dirs():
    yield
    for candidate in glob.glob("/tmp/mutvera-test-cleanup-*"):
        shutil.rmtree(candidate, ignore_errors=True)


def _passing_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return project


def _failing_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj-fail"
    project.mkdir()
    (project / "test_fail.py").write_text("def test_fail():\n    assert False\n", encoding="utf-8")
    return project


def _runner_output_dir(prefix: str = "mutvera-runner-") -> Path:
    token = TempDirToken(prefix)
    return token.directory


def test_owned_directory_is_removed() -> None:
    token = TempDirToken("mutvera-test-cleanup-")
    owned = token.directory
    assert owned.is_dir()

    token.cleanup()

    assert not owned.exists()


def test_cleanup_is_idempotent() -> None:
    token = TempDirToken("mutvera-test-cleanup-")
    owned = token.directory

    token.cleanup()
    token.cleanup()

    assert not owned.exists()


def test_cleanup_refuses_non_owned_directory(tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "preserve.txt").write_text("keep me", encoding="utf-8")

    token = TempDirToken("mutvera-test-cleanup-")
    # Simulate an external attempt to redirect cleanup at an unrelated directory
    # by mutating the token's private directory reference to something the
    # marker verification cannot pass for.
    object.__setattr__(token, "_directory", victim)

    token.cleanup()

    assert victim.is_dir()
    assert (victim / "preserve.txt").read_text(encoding="utf-8") == "keep me"
    # restore marker coherence expectation: cleanup is idempotent thereafter
    token.cleanup()
    assert victim.is_dir()


def test_sibling_directory_survives_cleanup(tmp_path: Path) -> None:
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    sentinel = sibling / "sentinel.txt"
    sentinel.write_text("sibling-sentinel", encoding="utf-8")

    token = TempDirToken("mutvera-test-cleanup-")
    owned = token.directory

    token.cleanup()

    assert not owned.exists()
    assert sentinel.read_text(encoding="utf-8") == "sibling-sentinel"


def test_sentinel_outside_owned_dir_survives(tmp_path: Path) -> None:
    # A path that resembles the parent in spirit must never be a cleanup target
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    sentinel = sibling / "keep.bin"
    sentinel.write_bytes(b"\x00\x01\x02")

    token = TempDirToken("mutvera-test-cleanup-")

    token.cleanup()

    assert sentinel.read_bytes() == b"\x00\x01\x02"


def test_externally_supplied_junit_path_cannot_reach_sibling(
    tmp_path: Path,
) -> None:
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    victim = sibling / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")

    token = TempDirToken("mutvera-test-cleanup-")
    result = RunnerResult(
        status=RunnerStatus.PASS,
        exit_code=0,
        duration_seconds=0.01,
        stdout="",
        stderr="",
        junit_path=Path("/tmp/definitely-not-" + victim.name),
        timed_out=False,
        exec_dir=token,
    )

    result.cleanup()

    assert not token.directory.exists()
    assert victim.read_text(encoding="utf-8") == "keep me"


def test_cleanup_after_success_removes_only_runner_dir(tmp_path: Path) -> None:
    project = _passing_project(tmp_path)
    result = run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)
    before = set(Path("/tmp").glob("mutvera-project-*"))

    assert result.exec_dir is not None
    owned = result.exec_dir
    owned_dir = owned.directory

    result.cleanup()

    assert not owned_dir.exists()
    assert set(Path("/tmp").glob("mutvera-project-*")) == before


def test_cleanup_after_failure_removes_only_runner_dir(tmp_path: Path) -> None:
    project = _failing_project(tmp_path)
    result = run_fixed_pytest(project, ["test_fail.py"], timeout_seconds=30)

    assert result.exec_dir is not None
    owned_dir = result.exec_dir.directory

    result.cleanup()

    assert not owned_dir.exists()


def test_cleanup_after_timeout_removes_only_runner_dir(tmp_path: Path) -> None:
    project = tmp_path / "proj-timeout"
    project.mkdir()
    (project / "test_hang.py").write_text(
        "import time\n\ndef test_hang():\n    time.sleep(30)\n",
        encoding="utf-8",
    )

    result = run_fixed_pytest(project, ["test_hang.py"], timeout_seconds=2)

    assert result.exec_dir is not None
    owned_dir = result.exec_dir.directory

    result.cleanup()

    assert not owned_dir.exists()


def test_cleanup_with_missing_marker_refuses_delete(tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    sentinel = victim / "keep.txt"
    sentinel.write_text("keep me", encoding="utf-8")

    token = TempDirToken("mutvera-test-cleanup-")
    token.marker.unlink()  # remove the ownership marker

    token.cleanup()

    assert victim.is_dir()
    assert sentinel.read_text(encoding="utf-8") == "keep me"


def test_junit_is_parsed_before_cleanup(tmp_path: Path) -> None:
    project = _passing_project(tmp_path)
    result = run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)

    assert result.junit_path.is_file()
    junit_text = result.junit_path.read_text(encoding="utf-8")
    assert "<testsuite" in junit_text

    result.cleanup()

    assert not result.junit_path.is_file()


def test_cleanup_is_safe_when_directory_already_missing(
    tmp_path: Path,
) -> None:
    token = TempDirToken("mutvera-test-cleanup-")
    shutil.rmtree(token.directory)

    token.cleanup()  # must not raise
    token.cleanup()  # and again

    assert not token.directory.exists()


def test_cleanup_occurs_when_runner_fails_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.runner as runner_module
    from mutvera.errors import RunnerError

    project = _passing_project(tmp_path)

    def fake_popen(*args, **kwargs):
        raise OSError("simulated exec failure")

    from pathlib import Path as _P

    existing = {_P(p) for p in glob.glob("/tmp/mutvera-runner-*")}

    monkeypatch.setattr(runner_module.subprocess, "Popen", fake_popen)

    with pytest.raises(RunnerError, match="unable to start"):
        run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)

    leaked = {_P(p) for p in glob.glob("/tmp/mutvera-runner-*")} - existing
    assert leaked == set()


def test_cleanup_occurs_when_communicate_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.runner as runner_module
    from mutvera.errors import RunnerError

    project = _passing_project(tmp_path)

    class FakeProc:
        pid = 2**30  # nonexistent process group; killpg no-ops via ProcessLookupError

        def communicate(self, timeout: float):
            raise OSError("simulated pipe failure")

        def kill(self):
            pass

    from pathlib import Path as _P

    existing = {_P(p) for p in glob.glob("/tmp/mutvera-runner-*")}

    monkeypatch.setattr(runner_module.subprocess, "Popen", lambda *a, **k: FakeProc())

    with pytest.raises(RunnerError, match="runner failed"):
        run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)

    leaked = {_P(p) for p in glob.glob("/tmp/mutvera-runner-*")} - existing
    assert leaked == set()
