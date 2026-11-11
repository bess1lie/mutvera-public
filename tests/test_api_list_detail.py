"""API tests for the list/detail split of GET /api/runs."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from mutvera import storage
from mutvera.api.runs import _run_campaign_background
from mutvera.campaign import (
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
        "authorization": {"approved": True, "owner": "list-detail-test"},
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


def _make_result() -> CampaignResult:
    baseline = RunnerResult(
        status=RunnerStatus.PASS,
        exit_code=0,
        duration_seconds=0.8,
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
            failing_tests=("tests.test_webhook::test_wrong_signature",),
            duration_seconds=0.95,
            error_type="assertion_failure",
            note="",
            unified_diff="--- a/x\n+++ b/x\n@@\n-old\n+new\n",
            line=54,
        ),
        CampaignOutcome(
            operator_id="SIG_COMPARE_EQ",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            kind=CampaignOutcomeKind.SURVIVED,
            failing_tests=(),
            duration_seconds=0.88,
            error_type=None,
            note="compares digests with ==",
            unified_diff="",
            line=61,
        ),
    )
    return CampaignResult(
        scope_path=Path("/tmp/demo/mutvera.yaml"),
        project_root=PROTECTED,
        baseline=baseline,
        baseline_cases=6,
        outcomes=outcomes,
        original_digest_before="a",
        original_digest_after="a",
    )


def _start_and_complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    import mutvera.api.runs as runs_api

    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr(runs_api, "run_campaign", lambda scope, tests, **_: _make_result())
    client = TestClient(app)
    start = client.post(
        "/api/runs",
        json={"project_path": "", "tests": [], "scope_file": str(scope_path)},
    )
    run_id = start.json()["id"]
    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))
    return run_id


def test_list_runs_omits_outcomes_and_diffs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = _start_and_complete(tmp_path, monkeypatch)
    client = TestClient(app)
    listed = client.get("/api/runs").json()
    assert len(listed) == 1
    run = listed[0]
    assert run["id"] == run_id
    assert "outcomes" not in run["results"]
    assert "unified_diff" not in run["results"]
    assert "note" not in str(run["results"])
    assert run["duration_seconds_total"] == pytest.approx(1.83, abs=0.01)
    assert run["results"]["real_killed"] == 1
    assert run["results"]["real_survived"] == 1


def test_get_run_includes_outcomes_and_diffs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = _start_and_complete(tmp_path, monkeypatch)
    client = TestClient(app)
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "completed"
    assert len(run["results"]["outcomes"]) == 2
    assert run["results"]["outcomes"][0]["unified_diff"].startswith("---")
    assert run["duration_seconds_total"] == pytest.approx(1.83, abs=0.01)


def test_list_and_detail_metrics_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = _start_and_complete(tmp_path, monkeypatch)
    client = TestClient(app)
    listed = client.get("/api/runs").json()[0]
    detail = client.get(f"/api/runs/{run_id}").json()
    for key in (
        "baseline_status",
        "baseline_cases",
        "real_applicable",
        "real_killed",
        "real_survived",
        "mutation_score",
        "control_status",
        "completeness",
        "original_unchanged",
    ):
        assert listed["results"][key] == detail["results"][key]
    assert listed["duration_seconds_total"] == detail["duration_seconds_total"]


def test_list_runs_includes_created_at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _start_and_complete(tmp_path, monkeypatch)
    client = TestClient(app)
    listed = client.get("/api/runs").json()[0]
    assert listed["created_at"] is not None
    assert listed["finished_at"] is not None


def test_start_campaign_response_includes_created_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.api.runs as runs_api

    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr(runs_api, "run_campaign", lambda scope, tests, **_: _make_result())
    client = TestClient(app)
    start = client.post(
        "/api/runs",
        json={"project_path": "", "tests": [], "scope_file": str(scope_path)},
    )
    assert start.status_code == 200
    assert start.json()["created_at"] is not None


def test_background_task_survives_persist_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If finish_run_completed fails mid-campaign, the run must not be reported completed."""
    import mutvera.api.runs as runs_api
    from mutvera import storage as storage_module

    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr(runs_api, "run_campaign", lambda scope, tests, **_: _make_result())

    def boom_persist(run_id: str, results) -> None:
        raise runs_api.storage.StorageError("simulated persist failure")

    monkeypatch.setattr(runs_api.storage, "finish_run_completed", boom_persist)

    client = TestClient(app)
    start = client.post(
        "/api/runs",
        json={"project_path": "", "tests": [], "scope_file": str(scope_path)},
    )
    assert start.status_code == 200
    run_id = start.json()["id"]

    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))

    # Fallback must have marked the run failed — never completed, never silent.
    run = storage_module.get_run(run_id)
    assert run["status"] == "failed"
    assert run["results"] is None
    assert "could not be persisted" in (run["error"] or "")
