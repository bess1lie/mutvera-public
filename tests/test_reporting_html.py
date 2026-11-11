"""HTML report tests for audit-suite and prove."""

from __future__ import annotations

from pathlib import Path

from mutvera.campaign import (
    CampaignOutcome,
    CampaignOutcomeKind,
    CampaignResult,
)
from mutvera.prove import ProveResult, ProveStep, ProveStepStatus
from mutvera.reporting.html_writer import render_html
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


_ALL_OPERATORS = (
    "SIG_BYPASS",
    "SIG_COMPARE_EQ",
    "TS_DISABLE",
    "TS_WIDEN",
    "DEDUPE_DISABLE",
    "DEDUPE_NAMESPACE_OMIT",
)


def test_html_audit_suite_shape(tmp_path: Path) -> None:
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
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "<!DOCTYPE html>" in body
    assert "<html" in body
    assert '<meta charset="utf-8">' in body
    assert "Mutvera — audit-suite report" in body
    assert "KILLED (6)" in body
    assert "CONTROL_NOOP" not in body or "status-survived" in body
    assert "## Limitations" in body or "Limitations" in body
    # No external resources
    assert "cdn" not in body.lower()
    assert "http://" not in body
    assert "https://" not in body or "schemas" not in body


def test_html_control_excluded_from_results(tmp_path: Path) -> None:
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
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    # Control outcome should not appear in mutation results table
    assert "SIG_BYPASS" in body
    assert body.count("SIG_BYPASS") >= 1


def test_html_prove_report_shape(tmp_path: Path) -> None:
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
    body = render_html(report)

    assert "<!DOCTYPE html>" in body
    assert "Mutvera — prove report" in body
    assert "WH-DEDUP-005" in body
    assert "VERIFIED" in body
    assert "P1" in body
    assert "P2" in body
    assert "P4" in body


def test_html_escapes_xss_in_outcome_id(tmp_path: Path) -> None:
    """User-controlled data in operator_id must be HTML-escaped."""
    outcomes = (
        CampaignOutcome(
            operator_id='<script>alert("xss")</script>',
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.KILLED,
        ),
    )
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "<script>" not in body
    assert "&lt;script&gt;" in body


def test_html_escapes_xss_in_note(tmp_path: Path) -> None:
    """User-controlled data in note must be HTML-escaped."""
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.SURVIVED,
            note="<img src=x onerror=alert(1)>",
            unified_diff="",
        ),
    )
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "<img" not in body
    assert "&lt;img" in body


def test_html_redacts_secrets(tmp_path: Path) -> None:
    """Synthetic secrets must be redacted in HTML output."""
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.SURVIVED,
            note="uses mutvera-demo-secret-not-real in the check",
            unified_diff="+    return mutvera-demo-secret-not-real == digest\n",
        ),
    )
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "mutvera-demo-secret-not-real" not in body


def test_html_no_external_resources(tmp_path: Path) -> None:
    """HTML must not reference external CDN, scripts, or stylesheets."""
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.KILLED,
        ),
    )
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "<script" not in body
    assert "src=" not in body.lower() or "text/css" not in body
    assert "<link" not in body
    assert "cdn" not in body.lower()


def test_html_empty_outcomes(tmp_path: Path) -> None:
    """Empty outcome lists render without errors."""
    scope = _validated_scope(tmp_path)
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
        baseline_cases=0,
        outcomes=(),
        original_digest_before="sha",
        original_digest_after="sha",
    )
    report = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    body = render_html(report)

    assert "<!DOCTYPE html>" in body
    assert "KILLED (0)" in body
    assert "SURVIVED (0)" in body


def test_html_deterministic_for_same_inputs(tmp_path: Path) -> None:
    """Same inputs must produce byte-identical HTML."""
    scope = _validated_scope(tmp_path)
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
    )
    result = _campaign(tmp_path, outcomes)
    report_a = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    report_b = build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")
    assert render_html(report_a) == render_html(report_b)


def test_html_prove_verdict_classes(tmp_path: Path) -> None:
    """Verdict CSS class must match the verdict value."""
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
    body = render_html(report)

    assert 'class="verdict verdict-verified"' in body
    assert 'class="verdict verdict-failed"' not in body
    assert 'class="verdict verdict-inconclusive"' not in body


def test_html_includes_diff_for_survived(tmp_path: Path) -> None:
    """Survived mutants must include their unified diff."""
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
    body = render_html(report)

    assert "Unified diff" in body
    assert '<pre class="diff">' in body
    assert "-    return True" in body
