"""Subprocess cancellation tests for the fixed pytest runner (Stage 2.2).

These tests spawn real process groups. POSIX is required for the group-kill
semantics; Windows-specific tests are skipped. Test databases are not used.
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from mutvera import runner
from mutvera.errors import RunnerCancelled, RunnerError
from mutvera.runner import RunnerStatus

POSIX = os.name == "posix" and hasattr(os, "killpg")

pytestmark = pytest.mark.skipif(not POSIX, reason="needs POSIX process groups")


def _leftover_runner_dirs() -> set[str]:
    # glob() right after rmtree() may return a stale directory entry on this
    # filesystem; isdir filters entries that are already gone.
    return {p for p in glob.glob(f"{tempfile.gettempdir()}/mutvera-runner-*") if os.path.isdir(p)}


def _group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until(predicate, timeout: float = 15.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@pytest.fixture()
def slow_project(tmp_path: Path) -> Path:
    """Minimal pytest project whose single test blocks until cancelled."""
    proj = tmp_path / "slowproj"
    tests = proj / "tests"
    tests.mkdir(parents=True)
    marker = tmp_path / "pytest-started.txt"
    (tests / "test_waits.py").write_text(
        "import pathlib, time\n\n"
        "def test_waits():\n"
        f"    pathlib.Path({str(marker)!r}).write_text('started')\n"
        "    for _ in range(600):\n"
        "        time.sleep(0.1)\n",
        encoding="utf-8",
    )
    return proj


def _start_pytest_in_thread(
    project: Path, cancel: threading.Event
) -> tuple[threading.Thread, dict]:
    holder: dict = {}

    def worker() -> None:
        try:
            result = runner.run_fixed_pytest(
                project, ["tests/test_waits.py"], timeout_seconds=60, cancel_event=cancel
            )
            holder["result"] = result
        except Exception as exc:  # noqa: BLE001 - asserted by the test
            holder["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread, holder


def test_cancel_during_subprocess_kills_pytest_group(
    slow_project: Path, tmp_path: Path
) -> None:
    baseline_dirs = _leftover_runner_dirs()
    cancel = threading.Event()
    marker = tmp_path / "pytest-started.txt"

    thread, holder = _start_pytest_in_thread(slow_project, cancel)
    assert _wait_until(marker.exists, timeout=30), "pytest never reached the marker"
    cancel.set()
    thread.join(timeout=10)

    assert not thread.is_alive(), "runner did not return after cancel"
    assert isinstance(holder.get("error"), RunnerCancelled)
    assert holder.get("result") is None
    assert _leftover_runner_dirs() - baseline_dirs == set()


def test_cancel_with_chatty_output_does_not_deadlock(slow_project: Path, tmp_path: Path) -> None:
    """The runner drains pipes while terminating — a full pipe must not hang it."""
    tests = slow_project / "tests"
    marker = tmp_path / "pytest-started.txt"
    (tests / "test_waits.py").write_text(
        "import pathlib, time\n\n"
        "def test_waits():\n"
        f"    pathlib.Path({str(marker)!r}).write_text('started')\n"
        "    print('x' * 4096)\n" * 50
        + "    for _ in range(600):\n        time.sleep(0.1)\n",
        encoding="utf-8",
    )
    baseline_dirs = _leftover_runner_dirs()
    cancel = threading.Event()

    thread, holder = _start_pytest_in_thread(slow_project, cancel)
    assert _wait_until(marker.exists, timeout=30), "pytest never reached the marker"
    time.sleep(0.3)  # let pytest fill the pipe
    cancel.set()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert isinstance(holder.get("error"), RunnerCancelled)
    assert _leftover_runner_dirs() - baseline_dirs == set()


def test_parent_exits_but_sigterm_ignoring_grandchild_is_killed(tmp_path: Path) -> None:
    """The KEY case: the direct child dies on SIGTERM while the grandchild
    (same process group, ignoring SIGTERM) must still receive SIGKILL."""
    marker = tmp_path / "grandchild-pid.txt"
    grandchild_src = (
        "import signal,time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "time.sleep(120)\n"
    )
    parent_src = (
        "import subprocess, sys, time\n"
        f"gc = subprocess.Popen([sys.executable, '-c', {grandchild_src!r}])\n"
        f"open({str(marker)!r}, 'w').write(str(gc.pid))\n"
        "time.sleep(120)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", parent_src],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    pgid = proc.pid
    assert _wait_until(marker.exists, timeout=15), "grandchild never started"
    grandchild_pid = int(marker.read_text().strip())

    runner._terminate_process_group(proc, grace_seconds=1.0)

    assert _wait_until(lambda: not _group_exists(pgid), timeout=15), "process group survived"
    proc.wait(timeout=5)
    assert not _group_exists(pgid)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild_pid, 0)


def test_terminate_process_group_idempotent_after_group_death(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", "time.sleep(0.2)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    proc.wait(timeout=5)  # parent already gone; group empty
    runner._terminate_process_group(proc, grace_seconds=0.5)  # must not raise
    runner._terminate_process_group(proc, grace_seconds=0.5)  # repeated call must not raise


def test_group_termination_does_not_touch_other_groups(tmp_path: Path) -> None:
    other = subprocess.Popen([sys.executable, "-c", "time.sleep(30)"], start_new_session=True)
    managed = subprocess.Popen([sys.executable, "-c", "time.sleep(30)"], start_new_session=True)
    try:
        runner._terminate_process_group(managed, grace_seconds=0.5)
        assert _wait_until(lambda: not _group_exists(managed.pid), timeout=10)
        assert _group_exists(other.pid)  # untouched
    finally:
        other.terminate()
        other.wait(timeout=5)
        with pytest.raises(ProcessLookupError):
            os.killpg(managed.pid, 0)


def test_ordinary_timeout_unchanged(slow_project: Path, tmp_path: Path) -> None:
    baseline_dirs = _leftover_runner_dirs()
    result = runner.run_fixed_pytest(
        slow_project, ["tests/test_waits.py"], timeout_seconds=1, cancel_event=None
    )
    assert result.status is RunnerStatus.TIMEOUT
    assert result.error_type == "timeout"
    assert result.timed_out is True
    result.cleanup()
    assert _leftover_runner_dirs() - baseline_dirs == set()


def test_cancel_preset_honoured_immediately(slow_project: Path, tmp_path: Path) -> None:
    """A pre-set cancel event stops the subprocess on the first check."""
    baseline_dirs = _leftover_runner_dirs()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RunnerCancelled):
        runner.run_fixed_pytest(slow_project, ["tests/test_waits.py"],
                                timeout_seconds=30, cancel_event=cancel)
    assert _leftover_runner_dirs() - baseline_dirs == set()


def test_canceled_run_is_not_timeout(slow_project: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RunnerCancelled) as excinfo:
        runner.run_fixed_pytest(slow_project, ["tests/test_waits.py"],
                                timeout_seconds=30, cancel_event=cancel)
    assert "timeout" not in str(excinfo.value).lower()


def test_popen_error_cleans_exec_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    tests = proj / "tests"
    tests.mkdir()
    (tests / "test_x.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

    baseline_dirs = _leftover_runner_dirs()

    class BrokenPopen:
        def __init__(self, *args, **kwargs):
            raise OSError("cannot spawn")

    monkeypatch.setattr(subprocess, "Popen", BrokenPopen)
    with pytest.raises(RunnerError):
        runner.run_fixed_pytest(proj, ["tests/test_x.py"], timeout_seconds=10)
    assert _leftover_runner_dirs() - baseline_dirs == set()


def test_communicate_error_kills_process_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    tests = proj / "tests"
    tests.mkdir()
    (tests / "test_x.py").write_text("def test_ok(): assert True\n", encoding="utf-8")

    baseline_dirs = _leftover_runner_dirs()
    real_popen = subprocess.Popen
    instances: list[BrokenCommunicatePopen] = []

    class BrokenCommunicatePopen:
        def __init__(self, *args, **kwargs):
            self._proc = real_popen(*args, **kwargs)
            self.pid = self._proc.pid
            instances.append(self)

        def communicate(self, timeout=None):
            raise RuntimeError("injected communicate failure")

        def poll(self):
            return self._proc.poll()

        def wait(self, timeout=None):
            return self._proc.wait(timeout)

    monkeypatch.setattr(subprocess, "Popen", BrokenCommunicatePopen)
    with pytest.raises(RunnerError):
        runner.run_fixed_pytest(proj, ["tests/test_x.py"], timeout_seconds=10)

    assert _leftover_runner_dirs() - baseline_dirs == set()
    # The managed process group must be dead even though communicate failed.
    pgid = instances[0].pid
    assert _wait_until(lambda: not _group_exists(pgid), timeout=15)


def test_independent_process_groups_two_runs(slow_project: Path, tmp_path: Path) -> None:
    """Cancelling run A must not disturb a concurrent ordinary pytest run B."""
    fast_proj = tmp_path / "fastproj"
    tests = fast_proj / "tests"
    tests.mkdir(parents=True)
    (tests / "test_fast.py").write_text("def test_fast(): assert True\n", encoding="utf-8")

    cancel = threading.Event()
    thread_a, holder_a = _start_pytest_in_thread(slow_project, cancel)
    result_b_holder: dict = {}

    def run_b() -> None:
        result_b_holder["result"] = runner.run_fixed_pytest(
            fast_proj, ["tests/test_fast.py"], timeout_seconds=60
        )

    thread_b = threading.Thread(target=run_b, daemon=True)
    thread_b.start()
    assert _wait_until(
        lambda: (tmp_path / "pytest-started.txt").exists(), timeout=30
    ), "run A pytest never started"
    cancel.set()
    thread_b.join(timeout=30)
    thread_a.join(timeout=15)

    assert not thread_b.is_alive()
    assert result_b_holder["result"].status is RunnerStatus.PASS  # run B unaffected
    assert isinstance(holder_a.get("error"), RunnerCancelled)  # run A cancelled
    result_b_holder["result"].cleanup()
