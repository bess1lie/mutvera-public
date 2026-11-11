"""Cancellation state machine tests (Stage 2.2).

Covers the guarded transitions implemented in ``storage.py``:

    running    -> cancelling   (request_cancel)
    cancelling -> cancelled    (finish_run_cancelled)
    running    -> completed    (finish_run_completed; rejected from 'cancelling')
    running    -> failed       (finish_run_failed; rejected from 'cancelling')
    running|cancelling -> interrupted (mark_interrupted_runs)

Test databases live under /tmp/mutvera-stage22/.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from mutvera import storage

TEST_ROOT = Path("/tmp/mutvera-stage22")


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Path:
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="cancel-storage-", dir=TEST_ROOT)) / "mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    storage.init_db()
    return path


def _sample_result(marker_op: str = "SIG_BYPASS") -> dict:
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
                "operator_id": marker_op,
                "role": "signature_verifier",
                "file": "app/security.py",
                "function": "verify_signature",
                "line": 54,
                "kind": "KILLED",
                "failing_tests": ["tests.test_webhook::test_wrong_signature"],
                "duration_seconds": 0.95,
                "error_type": "assertion_failure",
                "note": "note",
                "unified_diff": "--- a/x\n+++ b/x\n",
            },
        ],
    }


def _make_run(run_id: str) -> None:
    storage.create_run(run_id, "/tmp/project", "/tmp/project/mutvera.yaml", [])


def _status(run_id: str) -> str | None:
    row = storage.get_run(run_id)
    return row["status"] if row else None


def _raw_set_status(db_path: Path, run_id: str, status: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE runs SET status=? WHERE run_id=?", (status, run_id))
        conn.commit()
    finally:
        conn.close()


def _raw_outcomes(db_path: Path, run_id: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT COUNT(*) FROM outcomes WHERE run_id=?", (run_id,)).fetchone()
        return int(row[0])
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Completion vs cancellation
# ---------------------------------------------------------------------------


def test_completion_wins_over_cancel(db: Path) -> None:
    _make_run("run-1")
    assert storage.finish_run_completed("run-1", _sample_result()) is True

    status, transitioned = storage.request_cancel("run-1")
    assert (status, transitioned) == ("completed", False)
    assert _status("run-1") == "completed"
    assert len(storage.get_outcomes("run-1") or []) == 1


def test_cancellation_wins_over_completion(db: Path) -> None:
    _make_run("run-2")
    status, transitioned = storage.request_cancel("run-2")
    assert (status, transitioned) == ("cancelling", True)

    completed = storage.finish_run_completed("run-2", _sample_result())
    assert completed is False
    assert _status("run-2") == "cancelling"
    assert _raw_outcomes(db, "run-2") == 0

    # The worker confirms the cancellation afterwards.
    assert storage.finish_run_cancelled("run-2") is True
    assert _status("run-2") == "cancelled"
    assert _raw_outcomes(db, "run-2") == 0


def test_failure_wins_over_cancel(db: Path) -> None:
    _make_run("run-3")
    assert storage.finish_run_failed("run-3", "boom") is True

    status, transitioned = storage.request_cancel("run-3")
    assert (status, transitioned) == ("failed", False)
    assert _status("run-3") == "failed"


def test_cancellation_wins_over_failure(db: Path) -> None:
    _make_run("run-4")
    status, transitioned = storage.request_cancel("run-4")
    assert transitioned

    failed = storage.finish_run_failed("run-4", "boom")
    assert failed is False
    assert _status("run-4") == "cancelling"

    assert storage.finish_run_cancelled("run-4") is True
    assert _status("run-4") == "cancelled"


def test_completion_and_cancel_simultaneously_single_winner(db: Path) -> None:
    """Two threads race; exactly one of completion / cancellation wins."""
    _make_run("run-5")
    start = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def do_complete() -> None:
        start.wait()
        outcomes["completed"] = storage.finish_run_completed("run-5", _sample_result())

    def do_cancel() -> None:
        start.wait()
        outcomes["cancel_status"], outcomes["cancelled_flag"] = storage.request_cancel("run-5")

    t1 = threading.Thread(target=do_complete)
    t2 = threading.Thread(target=do_cancel)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    final = _status("run-5")
    if outcomes["completed"]:
        assert final == "completed"
        assert outcomes["cancelled_flag"] is False
    else:
        assert final == "cancelling"
        assert outcomes["cancel_status"] == "cancelling"
        # Confirmation path completes the transition deterministically.
        assert storage.finish_run_cancelled("run-5") is True
        assert _status("run-5") == "cancelled"
    # Invariants: either fully completed (outcomes present) or no outcomes at all.
    if final == "completed":
        assert _raw_outcomes(db, "run-5") == 1
    else:
        assert _raw_outcomes(db, "run-5") == 0


def test_rejected_completion_does_not_delete_existing_outcomes(db: Path) -> None:
    """A completion rejected by the cancel guard must not touch outcomes."""
    _make_run("run-6")
    # Pre-existing outcomes (as if a previous run had completed) are preserved
    # when a guarded completion is rejected.
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO outcomes(run_id, operator_id, kind, failing_tests_json) "
            "VALUES ('run-6', 'SENTINEL', 'KILLED', '[]')"
        )
        conn.commit()
    finally:
        conn.close()

    storage.request_cancel("run-6")
    assert storage.finish_run_completed("run-6", _sample_result("NEW_OP")) is False

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT operator_id FROM outcomes WHERE run_id='run-6'"
        ).fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == ["SENTINEL"]


# ---------------------------------------------------------------------------
# Cancellation confirm: cancelling -> cancelled only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("initial", ["running", "completed", "failed", "interrupted", "cancelled"])
def test_confirm_rejected_outside_cancelling(db: Path, initial: str) -> None:
    _make_run("run-7")
    if initial != "running":
        _raw_set_status(db, "run-7", initial)
    assert storage.finish_run_cancelled("run-7") is False
    assert _status("run-7") == initial


def test_double_confirm(db: Path) -> None:
    _make_run("run-8")
    storage.request_cancel("run-8")
    assert storage.finish_run_cancelled("run-8") is True
    assert storage.finish_run_cancelled("run-8") is False
    assert _status("run-8") == "cancelled"


# ---------------------------------------------------------------------------
# Double cancel / idempotency
# ---------------------------------------------------------------------------


def test_double_cancel(db: Path) -> None:
    _make_run("run-9")
    first, t1 = storage.request_cancel("run-9")
    second, t2 = storage.request_cancel("run-9")
    assert (first, t1) == ("cancelling", True)
    assert (second, t2) == ("cancelling", False)
    assert _status("run-9") == "cancelling"


@pytest.mark.parametrize("initial", ["completed", "failed", "interrupted", "cancelled"])
def test_cancel_rejected_in_terminal_states(db: Path, initial: str) -> None:
    _make_run("run-10")
    _raw_set_status(db, "run-10", initial)
    status, transitioned = storage.request_cancel("run-10")
    assert (status, transitioned) == (initial, False)
    assert _status("run-10") == initial


# ---------------------------------------------------------------------------
# Cancelled must not transition into anything else
# ---------------------------------------------------------------------------


def test_cancelled_blocks_completion_and_failure(db: Path) -> None:
    _make_run("run-11")
    storage.request_cancel("run-11")
    assert storage.finish_run_cancelled("run-11") is True

    assert storage.finish_run_completed("run-11", _sample_result()) is False
    assert storage.finish_run_failed("run-11", "boom") is False
    assert _status("run-11") == "cancelled"
    assert _raw_outcomes(db, "run-11") == 0


def test_cancelled_survives_recovery(db: Path) -> None:
    _make_run("run-12")
    storage.request_cancel("run-12")
    assert storage.finish_run_cancelled("run-12") is True

    marked = storage.mark_interrupted_runs()
    assert marked == 0
    assert _status("run-12") == "cancelled"


# ---------------------------------------------------------------------------
# Recovery: running/cancelling -> interrupted only
# ---------------------------------------------------------------------------


def test_recovery_marks_running_and_cancelling(db: Path) -> None:
    _make_run("run-13a")
    _make_run("run-13b")
    storage.request_cancel("run-13b")  # running -> cancelling
    _raw_set_status(db, "run-13b", "cancelling")

    marked = storage.mark_interrupted_runs()
    assert marked == 2
    assert _status("run-13a") == "interrupted"
    assert _status("run-13b") == "interrupted"


@pytest.mark.parametrize("initial", ["completed", "failed", "cancelled", "interrupted"])
def test_recovery_leaves_other_states_alone(db: Path, initial: str) -> None:
    _make_run("run-14")
    _raw_set_status(db, "run-14", initial)
    assert storage.mark_interrupted_runs() == 0
    assert _status("run-14") == initial


# ---------------------------------------------------------------------------
# Atomicity of result persistence (regression for the guarded path)
# ---------------------------------------------------------------------------


def test_finish_run_completed_atomic_when_guard_trips(db: Path) -> None:
    _make_run("run-15")
    storage.request_cancel("run-15")

    broken = _sample_result()
    broken["outcomes"] = [
        {
            "operator_id": None,  # violates NOT NULL if inserted
            "role": "r",
            "file": "f",
            "function": "g",
            "line": 1,
            "kind": "KILLED",
            "failing_tests": [],
            "duration_seconds": 0.1,
            "error_type": None,
            "note": "",
            "unified_diff": "",
        }
    ]
    # Guarded UPDATE matches 0 rows -> returns False before any outcome insert.
    assert storage.finish_run_completed("run-15", broken) is False
    assert _status("run-15") == "cancelling"
    assert _raw_outcomes(db, "run-15") == 0


def test_full_completion_then_cancel_end_to_end(db: Path) -> None:
    _make_run("run-16")
    assert storage.finish_run_completed("run-16", _sample_result()) is True
    status, transitioned = storage.request_cancel("run-16")
    assert (status, transitioned) == ("completed", False)
    assert storage.finish_run_cancelled("run-16") is False
    run = storage.get_run("run-16")
    assert run is not None
    assert run["status"] == "completed"
    assert run["results"] is not None
