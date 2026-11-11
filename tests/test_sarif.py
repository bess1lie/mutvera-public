"""SARIF 2.1.0 structure and rule-coverage tests."""

from __future__ import annotations

import json
from pathlib import Path

from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind, CampaignResult
from mutvera.reporting.models import AuditSuiteReport, build_audit_suite_report
from mutvera.reporting.sarif_writer import render_sarif, write_sarif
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
        original_digest_before="a",
        original_digest_after="a",
    )


def _report(tmp_path: Path, outcomes) -> AuditSuiteReport:
    scope = _validated_scope(tmp_path)
    result = _campaign(tmp_path, outcomes)
    return build_audit_suite_report(result, scope, timestamp="2026-01-01T00:00:00Z")


def test_sarif_version_and_schema(tmp_path: Path) -> None:
    report = _report(tmp_path, ())
    sarif = render_sarif(report)

    assert sarif["version"] == "2.1.0"
    assert sarif["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"


def test_sarif_driver_metadata(tmp_path: Path) -> None:
    report = _report(tmp_path, ())
    sarif = render_sarif(report)
    driver = sarif["runs"][0]["tool"]["driver"]

    assert driver["name"] == "mutvera"
    assert driver["version"]
    assert driver["semanticVersion"] == driver["version"]
    assert isinstance(driver["rules"], list)
    assert all("id" in rule for rule in driver["rules"])
    assert all("name" in rule for rule in driver["rules"])


def test_sarif_survived_emits_warning(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.SURVIVED,
            note="mutant survived",
        ),
    )
    report = _report(tmp_path, outcomes)
    sarif = render_sarif(report)

    warning_results = [r for r in sarif["runs"][0]["results"] if r["level"] == "warning"]
    assert warning_results
    assert warning_results[0]["ruleId"] == "PROOFIX-SURVIVED-SIG-BYPASS"
    assert (
        warning_results[0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        == "app/security.py"
    )
    assert warning_results[0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 54


def test_sarif_error_excluded_when_only_killed(tmp_path: Path) -> None:
    outcomes = tuple(
        CampaignOutcome(
            operator_id=op,
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54 + i,
            kind=CampaignOutcomeKind.KILLED,
        )
        for i, op in enumerate(
            (
                "SIG_BYPASS",
                "SIG_COMPARE_EQ",
                "TS_DISABLE",
                "TS_WIDEN",
                "DEDUPE_DISABLE",
                "DEDUPE_NAMESPACE_OMIT",
            )
        )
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
    report = _report(tmp_path, outcomes)
    sarif = render_sarif(report)

    assert sarif["runs"][0]["results"] == []


def test_sarif_errors_are_diagnostic_not_security(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="TS_WIDEN",
            role="timestamp_check",
            file="app/security.py",
            function="check_timestamp",
            line=64,
            kind=CampaignOutcomeKind.TIMEOUT,
            note="timed out",
        ),
    )
    report = _report(tmp_path, outcomes)
    sarif = render_sarif(report)

    results = sarif["runs"][0]["results"]
    assert results
    assert all(r["level"] == "note" for r in results)
    assert results[0]["ruleId"] == "PROOFIX-DIAGNOSTIC-TIMEOUT"


def test_sarif_control_noop_excluded(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="CONTROL_NOOP",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.CONTROL_KILLED,
            note="control detected",
        ),
    )
    report = _report(tmp_path, outcomes)
    sarif = render_sarif(report)

    results = sarif["runs"][0]["results"]
    assert all("CONTROL_NOOP" not in r["ruleId"] for r in results)
    assert all("control" not in r["message"]["text"].lower() for r in results)


def test_sarif_empty_results_validate(tmp_path: Path) -> None:
    report = _report(tmp_path, ())
    sarif = render_sarif(report)

    results = sarif["runs"][0]["results"]
    assert all(r["level"] == "note" for r in results)


def test_sarif_rule_refs_all_defined(tmp_path: Path) -> None:
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.SURVIVED,
        ),
        CampaignOutcome(
            operator_id="TS_WIDEN",
            role="timestamp_check",
            file="app/security.py",
            function="check_timestamp",
            line=64,
            kind=CampaignOutcomeKind.INVALID,
        ),
    )
    report = _report(tmp_path, outcomes)
    sarif = render_sarif(report)

    rule_ids = {rule["id"] for rule in sarif["runs"][0]["tool"]["driver"]["rules"]}
    result_rule_ids = {r["ruleId"] for r in sarif["runs"][0]["results"]}
    assert result_rule_ids <= rule_ids


def test_sarif_contains_no_absolute_paths(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        (
            CampaignOutcome(
                operator_id="SIG_BYPASS",
                role="signature_verifier",
                file="app/security.py",
                function="verify_signature",
                line=54,
                kind=CampaignOutcomeKind.SURVIVED,
            ),
        ),
    )
    body = json.dumps(render_sarif(report))
    assert str(tmp_path) not in body


def test_sarif_file_is_parseable(tmp_path: Path) -> None:
    report = _report(tmp_path, ())
    target = tmp_path / "report.sarif"
    write_sarif(report, target)

    parsed = json.loads(target.read_text(encoding="utf-8"))
    assert parsed["version"] == "2.1.0"
    assert parsed["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
