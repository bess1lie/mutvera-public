"""Determinism tests for the mutvera reporting layer."""

from __future__ import annotations

from pathlib import Path

from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind, CampaignResult
from mutvera.prove import ProveResult, ProveStep, ProveStepStatus
from mutvera.reporting.json_writer import render_json
from mutvera.reporting.markdown_writer import render_markdown
from mutvera.reporting.models import build_audit_suite_report, build_prove_report
from mutvera.reporting.sarif_writer import render_sarif
from mutvera.runner import RunnerResult, RunnerStatus
from mutvera.scope import ValidatedScope


def _validated_scope(root: Path, *, project_id: str | None = None) -> ValidatedScope:
    project_root = root / "project"
    project_root.mkdir(parents=True, exist_ok=True)
    return ValidatedScope(
        scope_path=root / "scope.yaml",
        project_root=project_root,
        allowed_root=root,
        owner="owner",
        roles={
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        timeout_seconds=60,
        max_copy_mb=50,
        project_id=project_id,
    )


def _make_campaign(root: Path) -> CampaignResult:
    outcomes = (
        CampaignOutcome(
            operator_id="TS_WIDEN",
            role="timestamp_check",
            file="app/security.py",
            function="check_timestamp",
            line=64,
            kind=CampaignOutcomeKind.SURVIVED,
            note="widened tolerance",
            unified_diff="--- a/app/security.py\n+++ b/app/security.py\n@@\n-    return True\n",
        ),
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.KILLED,
            note="body replaced",
            failing_tests=("test_signature",),
        ),
    )
    return CampaignResult(
        scope_path=root / "scope.yaml",
        project_root=root / "project",
        baseline=RunnerResult(
            status=RunnerStatus.PASS,
            exit_code=0,
            duration_seconds=0.1,
            stdout="",
            stderr="",
            junit_path=root / "junit.xml",
            timed_out=False,
        ),
        baseline_cases=4,
        outcomes=outcomes,
        original_digest_before="abc",
        original_digest_after="abc",
    )


def test_json_is_byte_identical_for_same_inputs(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)
    result = _make_campaign(tmp_path)
    first = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    second = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    assert render_json(first) == render_json(second)


def test_identical_across_tmp_roots(tmp_path: Path) -> None:
    first_root = tmp_path / "one"
    second_root = tmp_path / "two"
    first_root.mkdir()
    second_root.mkdir()

    scope_a = _validated_scope(first_root, project_id="demo")
    scope_b = _validated_scope(second_root, project_id="demo")

    result_a = _make_campaign(first_root)
    result_b = _make_campaign(second_root)

    report_a = build_audit_suite_report(result_a, scope_a, timestamp="2026-01-01T00:00:00Z")
    report_b = build_audit_suite_report(result_b, scope_b, timestamp="2026-01-01T00:00:00Z")

    assert render_json(report_a) == render_json(report_b)
    assert render_markdown(report_a) == render_markdown(report_b)
    assert render_sarif(report_a) == render_sarif(report_b)


def test_default_identifier_is_basename_only(tmp_path: Path) -> None:
    first_root = tmp_path / "one"
    second_root = tmp_path / "two"
    first_root.mkdir()
    second_root.mkdir()

    scope_a = _validated_scope(first_root)
    scope_b = _validated_scope(second_root)

    result_a = _make_campaign(first_root)
    result_b = _make_campaign(second_root)

    report_a = build_audit_suite_report(result_a, scope_a, timestamp="2026-01-01T00:00:00Z")
    report_b = build_audit_suite_report(result_b, scope_b, timestamp="2026-01-01T00:00:00Z")

    assert render_json(report_a) == render_json(report_b)
    assert render_markdown(report_a) == render_markdown(report_b)
    assert render_sarif(report_a) == render_sarif(report_b)


def test_outcome_order_invariant(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)
    outcomes_direct = (
        CampaignOutcome(
            operator_id="A_OPERATOR",
            role="r",
            file="a.py",
            function="f",
            line=1,
            kind=CampaignOutcomeKind.KILLED,
        ),
        CampaignOutcome(
            operator_id="B_OPERATOR",
            role="r",
            file="b.py",
            function="f",
            line=2,
            kind=CampaignOutcomeKind.SURVIVED,
        ),
    )
    outcomes_reversed = tuple(reversed(outcomes_direct))

    def _build(outcomes):
        result = CampaignResult(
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
            baseline_cases=1,
            outcomes=outcomes,
            original_digest_before="a",
            original_digest_after="a",
        )
        return build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")

    assert render_json(_build(outcomes_direct)) == render_json(_build(outcomes_reversed))
    assert render_markdown(_build(outcomes_direct)) == render_markdown(_build(outcomes_reversed))
    assert render_sarif(_build(outcomes_direct)) == render_sarif(_build(outcomes_reversed))


def test_prove_report_is_byte_identical_across_tmp_roots(tmp_path: Path) -> None:
    root_a = tmp_path / "one"
    root_b = tmp_path / "two"
    root_a.mkdir()
    root_b.mkdir()

    def _scope(root: Path) -> ValidatedScope:
        project_root = root / "project"
        project_root.mkdir(parents=True, exist_ok=True)
        return ValidatedScope(
            scope_path=root / "scope.yaml",
            project_root=project_root,
            allowed_root=root,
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

    def _result(root: Path) -> ProveResult:
        steps = (
            ProveStep("P1", ProveStepStatus.PASS, "before fails", ("t",)),
            ProveStep("P2", ProveStepStatus.PASS, "after passes", ()),
            ProveStep("P3:DEDUPE_NAMESPACE_OMIT", ProveStepStatus.PASS, "mutant killed", ("t",)),
            ProveStep("P4", ProveStepStatus.PASS, "suite passes", ()),
        )
        (root / "before").mkdir(parents=True, exist_ok=True)
        (root / "after").mkdir(parents=True, exist_ok=True)
        return ProveResult(
            scope_path=root / "scope.yaml",
            before=root / "before",
            after=root / "after",
            property_id="WH-DEDUP-005",
            test=None,
            suite=None,
            steps=steps,
        )

    report_a = build_prove_report(
        _result(root_a),
        _scope(root_a),
        "WH-DEDUP-005",
        root_a / "before",
        root_a / "after",
        ("DEDUPE_NAMESPACE_OMIT",),
        timestamp="2026-01-01T00:00:00Z",
    )
    report_b = build_prove_report(
        _result(root_b),
        _scope(root_b),
        "WH-DEDUP-005",
        root_b / "before",
        root_b / "after",
        ("DEDUPE_NAMESPACE_OMIT",),
        timestamp="2026-01-01T00:00:00Z",
    )

    assert render_json(report_a) == render_json(report_b)
    assert render_markdown(report_a) == render_markdown(report_b)
    assert render_sarif(report_a) == render_sarif(report_b)
    assert report_a.before.identifier == "before"
    assert report_a.after.identifier == "after"


def test_markdown_and_sarif_are_byte_identical(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)
    result = _make_campaign(tmp_path)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    assert render_markdown(report) == render_markdown(report)
    assert render_sarif(report) == render_sarif(report)


def test_source_integrity_hash_affects_output(tmp_path: Path) -> None:
    scope = _validated_scope(tmp_path)

    def _build(before_digest: str) -> bytes:
        result = CampaignResult(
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
            baseline_cases=1,
            outcomes=(),
            original_digest_before=before_digest,
            original_digest_after=before_digest,
        )
        report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
        return render_json(report)

    assert _build("abc") != _build("def")
    assert _build("abc") == _build("abc")
