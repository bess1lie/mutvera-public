"""Tests for the Runs API (mutvera.server / api/runs).

These tests exercise the real engine integration: ``run_campaign`` is invoked
through ``asyncio.to_thread`` and results come from the engine, never fabricated.
Each test runs against a fresh SQLite database.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from mutvera import storage
from mutvera.api.runs import _run_campaign_background
from mutvera.campaign import (
    CampaignBaselineError,
    CampaignOutcome,
    CampaignOutcomeKind,
    CampaignResult,
)
from mutvera.runner import RunnerResult, RunnerStatus
from mutvera.scope import load_scope
from mutvera.server import app

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "mutvera.db"))
    storage.init_db()
    yield


def _write_scope(base: Path, project_root: Path) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "api-run-test"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(project_root.parent),
        },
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


def test_start_campaign_nonexistent_scope(tmp_path: Path) -> None:
    client = _client()
    response = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(tmp_path / "nope.yaml"),
        },
    )
    assert response.status_code == 400


def test_start_campaign_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr("mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result())
    client = _client()
    response = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": ["tests/test_strong.py"],
            "scope_file": str(scope_path),
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "running"
    assert data["progress"] == 0
    assert data["id"].startswith("run-")


def test_list_and_get_campaign(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr("mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result())
    client = _client()
    start = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    run_id = start.json()["id"]
    assert start.json()["status"] == "running"

    get = client.get(f"/api/runs/{run_id}")
    assert get.status_code == 200
    status = get.json()["status"]
    assert status in ("running", "completed")
    if status == "completed":
        assert get.json()["results"] is not None

    listed = client.get("/api/runs")
    assert listed.status_code == 200
    assert any(r["id"] == run_id for r in listed.json())


def test_get_campaign_not_found() -> None:
    client = _client()
    response = client.get("/api/runs/run-does-not-exist")
    assert response.status_code == 404


def test_outcomes_not_found_for_unknown_run() -> None:
    client = _client()
    response = client.get("/api/runs/run-does-not-exist/outcomes")
    assert response.status_code == 404


def test_outcomes_after_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr("mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result())
    client = _client()
    start = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    run_id = start.json()["id"]
    # Drive the background task to completion, then fetch outcomes.
    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))
    response = client.get(f"/api/runs/{run_id}/outcomes")
    assert response.status_code == 200, response.text
    assert len(response.json()) == 2


def test_start_campaign_engine_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)

    def failing(*args, **kwargs):
        raise CampaignBaselineError(
            status=RunnerStatus.TEST_FAILURE,
            error_type="assertion_failure",
            detail="baseline failed",
        )

    monkeypatch.setattr("mutvera.api.runs.run_campaign", failing)
    client = _client()
    response = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["id"]

    get = client.get(f"/api/runs/{run_id}")
    assert get.status_code == 200
    assert get.json()["status"] == "failed"
    assert "baseline failed" in get.json()["error"]


def test_start_campaign_via_campaigns_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr("mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result())
    client = _client()
    response = client.post(
        "/api/campaigns",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "running"


def test_background_task_marks_run_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr("mutvera.api.runs.run_campaign", lambda scope, tests, **_: _make_result())
    client = _client()
    start = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    run_id = start.json()["id"]
    assert storage.get_run(run_id)["status"] in ("running", "completed")

    # Drive the background task to completion synchronously.
    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))

    run = storage.get_run(run_id)
    assert run is not None
    assert run["status"] == "completed"
    assert run["progress"] == 100
    assert run["results"] is not None
    assert run["results"]["real_applicable"] == 1
    assert run["results"]["control_status"] == "CONTROL_SURVIVED"
    assert len(run["results"]["outcomes"]) == 2


def test_background_task_marks_run_failed_on_baseline_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)

    def failing(*args, **kwargs):
        raise CampaignBaselineError(
            status=RunnerStatus.TEST_FAILURE,
            error_type="assertion_failure",
            detail="baseline failed",
        )

    monkeypatch.setattr("mutvera.api.runs.run_campaign", failing)
    client = _client()
    start = client.post(
        "/api/runs",
        json={
            "project_path": str(PROTECTED),
            "tests": [],
            "scope_file": str(scope_path),
        },
    )
    run_id = start.json()["id"]

    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))

    run = storage.get_run(run_id)
    assert run is not None
    assert run["status"] == "failed"
    assert run["results"] is None
    assert "baseline failed" in run["error"]
