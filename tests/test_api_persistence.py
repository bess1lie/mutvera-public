"""End-to-end persistence tests: restart the API surface against the same database."""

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
        "authorization": {"approved": True, "owner": "persistence-test"},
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
            duration_seconds=0.9,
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
            duration_seconds=0.8,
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


def test_restart_preserves_projects_runs_outcomes_and_triage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.api.runs as runs_api

    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr(runs_api, "run_campaign", lambda scope, tests, **_: _make_result())

    # "Server 1": add project, start and complete a run, triage a finding.
    client = TestClient(app)
    created = client.post("/api/projects", json={"scope_path": str(scope_path)})
    assert created.status_code == 200, created.text

    start = client.post(
        "/api/runs",
        json={"project_path": "", "tests": [], "scope_file": str(scope_path)},
    )
    assert start.status_code == 200, start.text
    run_id = start.json()["id"]

    asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))

    triage = client.post(
        f"/api/findings/run-{run_id[4:]}/triage",
        json={"status": "reviewing", "comment": "restart persistence check"},
    )
    assert triage.status_code == 200
    triage_key = f"run-{run_id[4:]}"

    # "Restart": a fresh client sees the same database.
    client2 = TestClient(app)

    projects = client2.get("/api/projects").json()
    assert [p["name"] for p in projects] == [PROTECTED.name]

    run = client2.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "completed"
    assert run["project_path"] == str(PROTECTED)
    assert run["created_at"] and run["finished_at"]
    assert run["results"]["real_killed"] == 1
    assert run["results"]["outcomes"][0]["operator_id"] == "SIG_BYPASS"

    listed = client2.get("/api/runs").json()
    assert [r["id"] for r in listed] == [run_id]

    outcomes = client2.get(f"/api/runs/{run_id}/outcomes").json()
    assert len(outcomes) == 2

    stored_triage = storage.get_triage(triage_key)
    assert stored_triage is not None
    assert stored_triage["status"] == "reviewing"
    assert stored_triage["comment"] == "restart persistence check"


def test_interrupted_run_is_not_reported_as_completed(tmp_path: Path) -> None:
    storage.create_run("run-stale", "/p", "/p/mutvera.yaml", [])

    marked = storage.mark_interrupted_runs()
    assert marked == 1

    client = TestClient(app)
    run = client.get("/api/runs/run-stale").json()
    assert run["status"] == "interrupted"
    assert run["results"] is None
    assert "server stopped" in run["error"]


def test_list_campaigns_returns_persisted_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.api.runs as runs_api

    scope_path = _write_scope(tmp_path, PROTECTED)
    monkeypatch.setattr(runs_api, "run_campaign", lambda scope, tests, **_: _make_result())

    client = TestClient(app)
    for _ in range(2):
        start = client.post(
            "/api/runs",
            json={"project_path": "", "tests": [], "scope_file": str(scope_path)},
        )
        run_id = start.json()["id"]
        asyncio.run(_run_campaign_background(run_id, load_scope(scope_path), []))

    listed = client.get("/api/runs").json()
    assert len(listed) == 2
    assert all(r["status"] == "completed" for r in listed)
