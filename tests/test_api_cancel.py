"""API tests for POST /api/runs/{run_id}/cancel (Stage 2.2).

Test databases live under /tmp/mutvera-stage22/. Races are controlled with
threading.Event / Barrier / monkeypatch — not with sleep-based timing.

Note: under starlette's TestClient the portal cancels request-spawned
asyncio tasks almost immediately after the response is sent. Real uvicorn
keeps those tasks (campaigns complete in the background on the live server),
so tests that need a *live* worker drive ``_run_campaign_background`` in a
dedicated thread with its own event loop — the registry is then populated by
that thread and POST /cancel sees it. Tests that do not need a live worker
go through TestClient directly.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from mutvera import storage
from mutvera.api import runs as runs_api
from mutvera.api.runs import _run_campaign_background
from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind, CampaignResult
from mutvera.runner import RunnerResult, RunnerStatus
from mutvera.scope import load_scope
from mutvera.server import app

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"
TEST_ROOT = Path("/tmp/mutvera-stage22")


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Path:
    import tempfile

    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="cancel-api-", dir=TEST_ROOT)) / "mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(path))
    storage.init_db()
    return path


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    with runs_api._ACTIVE_CAMPAIGNS_LOCK:
        runs_api._ACTIVE_CAMPAIGNS.clear()


def _write_scope(base: Path, project_root: Path) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "api-cancel-test"},
        "project": {"root": str(project_root), "allowed_root": str(project_root.parent)},
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 60, "max_copy_mb": 50},
    }
    path = base / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _client() -> TestClient:
    return TestClient(app)


def _make_result() -> CampaignResult:
    baseline = RunnerResult(
        status=RunnerStatus.PASS,
        exit_code=0,
        duration_seconds=1.0,
        stdout="",
        stderr="",
        junit_path=Path("/tmp/junit.xml"),
        timed_out=False,
        error_type=None,
        exec_dir=None,
    )
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            kind=CampaignOutcomeKind.KILLED,
            failing_tests=("test_sig",),
            duration_seconds=0.5,
            error_type=None,
            note="",
            unified_diff="",
            line=10,
        ),
        CampaignOutcome(
            operator_id="CONTROL_NOOP",
            role="control",
            file="app/security.py",
            function="verify_signature",
            kind=CampaignOutcomeKind.CONTROL_SURVIVED,
            failing_tests=(),
            duration_seconds=0.2,
            error_type=None,
            note="",
            unified_diff="",
            line=0,
        ),
    )
    return CampaignResult(
        scope_path=Path("/tmp/scope.yaml"),
        project_root=PROTECTED,
        baseline=baseline,
        baseline_cases=1,
        outcomes=outcomes,
        original_digest_before="abc",
        original_digest_after="abc",
    )


class _GateEngine:
    """Engine stand-in that blocks until the test releases it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.cancel_event_seen = None

    def __call__(self, scope, test_paths, **kwargs):
        self.cancel_event_seen = kwargs.get("cancel_event")
        self.entered.set()
        self.release.wait(timeout=30)
        return _make_result()


def _register_event(run_id: str, event: threading.Event) -> None:
    with runs_api._ACTIVE_CAMPAIGNS_LOCK:
        runs_api._ACTIVE_CAMPAIGNS[run_id] = event


def _new_run(scope_path: Path) -> str:
    run_id = f"run-{uuid.uuid4().hex[:8]}"
    storage.create_run(run_id, str(PROTECTED), str(scope_path), [])
    return run_id


def _drive_worker(run_id: str, scope_path: Path, event: threading.Event):
    """Run the worker coroutine in a dedicated thread with its own loop."""
    scope = load_scope(scope_path)

    def drive() -> None:
        asyncio.run(_run_campaign_background(run_id, scope, [], event))

    t = threading.Thread(target=drive, daemon=True)
    t.start()
    return t


def _wait_status(run_id: str, predicate, timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = storage.get_run(run_id)
        if row and predicate(row["status"]):
            return row["status"]
        time.sleep(0.02)
    row = storage.get_run(run_id)
    return row["status"] if row else "<missing>"


def _sample_result_dict() -> dict:
    return {
        "baseline_status": "pass",
        "baseline_cases": 1,
        "total_candidates": 1,
        "real_applicable": 1,
        "real_killed": 1,
        "real_survived": 0,
        "invalid": 0,
        "ambiguous": 0,
        "timeout": 0,
        "error": 0,
        "mutation_score": "100",
        "completeness": True,
        "control_status": "CONTROL_SURVIVED",
        "original_unchanged": True,
        "outcomes": [],
    }


# ---------------------------------------------------------------------------
# Basic endpoint semantics (no live worker needed)
# ---------------------------------------------------------------------------


def test_cancel_unknown_run_returns_404(db: Path) -> None:
    response = _client().post("/api/runs/run-nope/cancel")
    assert response.status_code == 404


@pytest.mark.parametrize("terminal", ["completed", "failed", "cancelled", "interrupted"])
def test_cancel_terminal_run_returns_200_with_factual_status(db: Path, terminal: str) -> None:
    storage.create_run("run-term", str(PROTECTED), "/tmp/x.yaml", [])
    if terminal == "completed":
        storage.finish_run_completed("run-term", _sample_result_dict())
    elif terminal == "failed":
        storage.finish_run_failed("run-term", "boom")
    elif terminal == "cancelled":
        storage.request_cancel("run-term")
        storage.finish_run_cancelled("run-term")
    else:
        storage.mark_interrupted_runs()
    response = _client().post("/api/runs/run-term/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == terminal


def test_storage_error_returns_500_and_keeps_running(db: Path, monkeypatch) -> None:
    storage.create_run("run-err", str(PROTECTED), "/tmp/x.yaml", [])

    def boom(run_id: str):
        raise storage.StorageError("injected failure")

    monkeypatch.setattr(storage, "request_cancel", boom)
    response = _client().post("/api/runs/run-err/cancel")
    assert response.status_code == 500
    assert "cancelled" not in response.text
    assert storage.get_run("run-err")["status"] == "running"


# ---------------------------------------------------------------------------
# Missing event: honest 503 (the INSERT -> register window)
# ---------------------------------------------------------------------------


def test_cancel_with_missing_event_returns_503_and_keeps_cancelling(db: Path) -> None:
    storage.create_run("run-orphan", str(PROTECTED), "/tmp/x.yaml", [])
    response = _client().post("/api/runs/run-orphan/cancel")
    assert response.status_code == 503
    assert "cancelling" in response.text
    assert storage.get_run("run-orphan")["status"] == "cancelling"


def test_cancel_already_cancelling_without_event_returns_503(db: Path) -> None:
    storage.create_run("run-orphan2", str(PROTECTED), "/tmp/x.yaml", [])
    status, _ = storage.request_cancel("run-orphan2")
    assert status == "cancelling"
    response = _client().post("/api/runs/run-orphan2/cancel")
    assert response.status_code == 503
    assert storage.get_run("run-orphan2")["status"] == "cancelling"


# ---------------------------------------------------------------------------
# Accepted cancellation with a live worker (driver thread owns the loop)
# ---------------------------------------------------------------------------


def test_cancel_accepted_returns_202(db: Path, tmp_path: Path, monkeypatch) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)

    response = _client().post(f"/api/runs/{run_id}/cancel")
    assert response.status_code == 202
    assert response.json()["status"] == "cancelling"
    assert engine.cancel_event_seen is event  # the engine got the signal object

    engine.release.set()
    worker.join(timeout=15)
    assert storage.get_run(run_id)["status"] == "cancelled"
    # The cancellation handler must not have marked the run anything else.
    assert storage.get_outcomes(run_id) == []


def test_cancel_is_idempotent_while_cancelling(db: Path, tmp_path: Path, monkeypatch) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)

    first = _client().post(f"/api/runs/{run_id}/cancel")
    second = _client().post(f"/api/runs/{run_id}/cancel")
    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["status"] == "cancelling"

    engine.release.set()
    worker.join(timeout=15)
    assert storage.get_run(run_id)["status"] == "cancelled"


def test_two_concurrent_cancels_yield_202_and_200(db: Path, tmp_path: Path, monkeypatch) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)

    client = _client()
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def hit() -> None:
        barrier.wait()
        codes.append(client.post(f"/api/runs/{run_id}/cancel").status_code)

    t1 = threading.Thread(target=hit, daemon=True)
    t2 = threading.Thread(target=hit, daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert sorted(codes) == [200, 202]
    assert storage.get_run(run_id)["status"] in ("cancelling", "cancelled")
    engine.release.set()
    worker.join(timeout=15)
    assert storage.get_run(run_id)["status"] == "cancelled"


# ---------------------------------------------------------------------------
# Worker bootstrap / finalization behaviour
# ---------------------------------------------------------------------------


def test_worker_bootstrap_finalizes_pre_cancelled_run(
    db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Run already in 'cancelling' before the worker starts: the engine must
    never run, and the run must become 'cancelled'."""
    storage.create_run("run-boot", str(PROTECTED), str(tmp_path / "mutvera.yaml"), [])
    storage.request_cancel("run-boot")
    called = threading.Event()

    def forbidden_engine(*args, **kwargs):
        called.set()
        raise AssertionError("engine must not run for a pre-cancelled run")

    monkeypatch.setattr("mutvera.api.runs.run_campaign", forbidden_engine)
    scope = load_scope(_write_scope(tmp_path, PROTECTED))

    asyncio.run(_run_campaign_background("run-boot", scope, [], threading.Event()))

    assert not called.is_set()
    assert storage.get_run("run-boot")["status"] == "cancelled"


def test_completed_result_is_discarded_when_cancel_won(
    db: Path, tmp_path: Path, monkeypatch
) -> None:
    """Engine returned a full result, but the cancellation was requested first:
    the completion must be rejected and the run must end as 'cancelled'."""
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)

    status, _ = storage.request_cancel(run_id)  # cancel wins while the engine is stuck
    assert status == "cancelling"

    engine.release.set()  # engine now returns a valid CampaignResult
    worker.join(timeout=15)

    assert storage.get_run(run_id)["status"] == "cancelled"
    assert storage.get_outcomes(run_id) == []


def test_completion_failure_falls_back_to_failed(
    db: Path, tmp_path: Path, monkeypatch
) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    monkeypatch.setattr(
        storage,
        "finish_run_completed",
        lambda *a, **kw: (_ for _ in ()).throw(storage.StorageError("injected")),
    )
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)
    engine.release.set()
    worker.join(timeout=15)

    # finish_run_failed is genuine: running -> failed, never 'completed'.
    assert storage.get_run(run_id)["status"] == "failed"


def test_persist_failure_recovery_moves_run_to_interrupted(
    db: Path, tmp_path: Path, monkeypatch
) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)

    def fail_all(*a, **kw):
        raise storage.StorageError("injected")

    monkeypatch.setattr(storage, "finish_run_completed", fail_all)
    monkeypatch.setattr(storage, "finish_run_failed", fail_all)
    monkeypatch.setattr(storage, "finish_run_cancelled", fail_all)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)
    engine.release.set()
    worker.join(timeout=15)

    # SQLite cannot persist any terminal status: the run stays 'running', and
    # restart recovery must move it to 'interrupted'.
    assert storage.get_run(run_id)["status"] == "running"
    assert storage.mark_interrupted_runs() == 1
    assert storage.get_run(run_id)["status"] == "interrupted"


# ---------------------------------------------------------------------------
# Normal completion then cancel (completion wins)
# ---------------------------------------------------------------------------


def test_completed_run_cannot_be_cancelled_afterwards(
    db: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result()
    )
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), [], None))

    response = _client().post(f"/api/runs/{run_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "completed"

    outcomes = _client().get(f"/api/runs/{run_id}/outcomes")
    assert outcomes.status_code == 200
    assert len(outcomes.json()) == 2


def test_cancelled_run_has_no_outcomes(db: Path, tmp_path: Path, monkeypatch) -> None:
    engine = _GateEngine()
    monkeypatch.setattr("mutvera.api.runs.run_campaign", engine)
    scope_path = _write_scope(tmp_path, PROTECTED)
    run_id = _new_run(scope_path)
    event = threading.Event()
    _register_event(run_id, event)
    worker = _drive_worker(run_id, scope_path, event)
    assert engine.entered.wait(timeout=10)
    assert _client().post(f"/api/runs/{run_id}/cancel").status_code == 202
    engine.release.set()
    worker.join(timeout=15)
    assert storage.get_run(run_id)["status"] == "cancelled"

    outcomes = _client().get(f"/api/runs/{run_id}/outcomes")
    assert outcomes.status_code == 404  # no outcomes for a cancelled run
    assert storage.get_outcomes(run_id) == []


# ---------------------------------------------------------------------------
# ASGI shutdown does not mark a run cancelled
# ---------------------------------------------------------------------------


def test_asgi_shutdown_does_not_mark_cancelled(db: Path, tmp_path: Path, monkeypatch) -> None:
    entered = threading.Event()
    release = threading.Event()

    def hanging_engine(scope, test_paths, **kwargs):
        entered.set()
        release.wait(timeout=30)
        return _make_result()

    monkeypatch.setattr("mutvera.api.runs.run_campaign", hanging_engine)
    storage.create_run("run-shutdown", str(PROTECTED), str(tmp_path / "mutvera.yaml"), [])
    cancel_event = threading.Event()
    _register_event("run-shutdown", cancel_event)

    async def scenario() -> None:
        task = asyncio.create_task(
            _run_campaign_background(
                "run-shutdown", load_scope(_write_scope(tmp_path, PROTECTED)), [], cancel_event
            )
        )
        for _ in range(1000):
            if entered.is_set():
                break
            await asyncio.sleep(0.005)
        task.cancel()  # simulate ASGI shutdown delivering CancelledError
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    # The engine thread outlives the coroutine: the run must remain honest.
    assert storage.get_run("run-shutdown")["status"] == "running"
    assert "run-shutdown" not in runs_api._ACTIVE_CAMPAIGNS  # finally popped the event

    release.set()  # let the orphaned engine thread finish
    assert storage.mark_interrupted_runs() == 1
    assert storage.get_run("run-shutdown")["status"] == "interrupted"
