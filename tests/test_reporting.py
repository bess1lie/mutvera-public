"""Report content tests (JSON, Markdown) for audit-suite and prove."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind, CampaignResult
from mutvera.prove import ProveResult, ProveStep, ProveStepStatus
from mutvera.reporting.html_writer import render_html
from mutvera.reporting.json_writer import render_json
from mutvera.reporting.markdown_writer import render_markdown
from mutvera.reporting.models import (
    build_audit_suite_report,
    build_prove_report,
)
from mutvera.runner import RunnerResult, RunnerStatus
from mutvera.scope import ValidatedScope


def _validated_scope(tmp_path: Path) -> ValidatedScope:
    return ValidatedScope(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        allowed_root=tmp_path,
        owner="owner",
        roles={
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        timeout_seconds=60,
        max_copy_mb=50,
    )


def _campaign(tmp_path: Path, outcomes) -> CampaignResult:
    return CampaignResult(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        baseline=RunnerResult(
            status=RunnerStatus.PASS,
            exit_code=0,
            duration_seconds=0.1,
            stdout="",
            stderr="",
            junit_path=tmp_path / "junit.xml",
            timed_out=False,
        ),
        baseline_cases=3,
        outcomes=outcomes,
        original_digest_before="sha",
        original_digest_after="sha",
    )


def _kinds(tmp_path: Path, outcomes) -> dict:
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    return json.loads(render_json(report))


_ALL_OPERATORS = (
    "SIG_BYPASS",
    "SIG_COMPARE_EQ",
    "TS_DISABLE",
    "TS_WIDEN",
    "DEDUPE_DISABLE",
    "DEDUPE_NAMESPACE_OMIT",
)


def test_audit_suite_json_shape(tmp_path: Path) -> None:
    outcomes = tuple(
        CampaignOutcome(
            operator_id=op,
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.KILLED,
        )
        for op in _ALL_OPERATORS
    ) + (
        CampaignOutcome(
            operator_id="CONTROL_NOOP",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.CONTROL_SURVIVED,
        ),
    )
    data = _kinds(tmp_path, outcomes)

    assert data["schema_version"] == 1
    assert data["report_type"] == "audit_suite"
    assert data["tool_name"] == "mutvera"
    assert data["baseline"]["status"] == "PASS"
    assert data["summary"]["killed"] == 6
    assert data["summary"]["survived"] == 0
    assert data["summary"]["observed_mutation_score"] == "100.0"
    assert data["summary"]["completeness"] == "complete"
    assert len(data["results"]) == 6


def test_control_excluded_from_json_results(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.KILLED,
        ),
        CampaignOutcome(
            operator_id="CONTROL_NOOP",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.CONTROL_KILLED,
        ),
    )
    data = _kinds(tmp_path, outcomes)
    controls = [o for o in data["results"] if o["operator_id"] == "CONTROL_NOOP"]
    assert controls == []
    assert data["summary"]["killed"] == 1


def test_incomplete_campaign_is_flagged(tmp_path: Path) -> None:
    outcomes = tuple(
        CampaignOutcome(
            operator_id=op,
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.TIMEOUT,
        )
        for op in _ALL_OPERATORS
    )
    data = _kinds(tmp_path, outcomes)
    assert data["summary"]["completeness"] == "incomplete"


def test_audit_suite_markdown(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="TS_WIDEN",
            role="timestamp_check",
            file="app/security.py",
            function="check_timestamp",
            line=64,
            kind=CampaignOutcomeKind.SURVIVED,
            note="widened tolerance",
            unified_diff=(
                "--- a/app/security.py\n"
                "+++ b/app/security.py\n"
                "@@\n"
                "-    return True\n"
                "+    return True\n"
            ),
        ),
    )
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_markdown(report)

    assert body.startswith("# Mutvera audit-suite report")
    complete = replace(report, control_status="CONTROL_SURVIVED", completeness="complete")
    for render in (render_markdown, render_html):
        assert "Exit code 1" in render(complete)
        for invalid in (
            replace(complete, control_status="CONTROL_KILLED"),
            replace(complete, baseline_status="ERROR"),
            replace(complete, completeness="incomplete"),
            replace(complete, original_tree_unchanged=False),
        ):
            assert "Exit code 1" not in render(invalid)

    assert "SURVIVED (1)" in body
    assert "## Mutation results" in body
    assert "## Limitations" in body
    assert "Verified means these specific properties held" in body
    assert str(tmp_path) not in body


def test_prove_report_verdict_and_steps(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)
    steps = (
        ProveStep("P1", ProveStepStatus.PASS, "before fails", ("t",)),
        ProveStep("P2", ProveStepStatus.PASS, "after passes", ()),
        ProveStep("P4", ProveStepStatus.PASS, "suite passes", ()),
    )
    result = ProveResult(
        scope_path=tmp_path / "scope.yaml",
        before=tmp_path / "before",
        after=tmp_path / "after",
        property_id="WH-DEDUP-005",
        test=None,
        suite=None,
        steps=steps,
    )
    report = build_prove_report(
        result,
        scope,
        "WH-DEDUP-005",
        result.before,
        result.after,
        ("DEDUPE_NAMESPACE_OMIT",),
        timestamp="2026-01-01T00:00:00Z",
    )
    body = render_markdown(report)

    assert "## Verdict: VERIFIED" in body
    assert "P1" in body
    assert "DEDUPE_NAMESPACE_OMIT" in body


def test_prove_paths_are_relative(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)
    steps = (ProveStep("P1", ProveStepStatus.PASS, "ok", ()),)
    result = ProveResult(
        scope_path=tmp_path / "scope.yaml",
        before=tmp_path / "before",
        after=tmp_path / "after",
        property_id="WH-DEDUP-005",
        test=None,
        suite=None,
        steps=steps,
    )
    report = build_prove_report(
        result,
        scope,
        "WH-DEDUP-005",
        result.before,
        result.after,
        (),
        timestamp="2026-01-01T00:00:00Z",
    )
    data = json.loads(render_json(report))
    assert data["project"]["before"] == "before"
    assert data["project"]["after"] == "after"
