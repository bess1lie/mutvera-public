"""Deterministic SARIF 2.1.0 writer for proofix reports."""

from __future__ import annotations

import json
from typing import Any

from mutvera.reporting.models import AuditSuiteReport, ProveReport
from mutvera.reporting.redaction import redact_text

_SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"

_SURVIVED_INFO: dict[str, tuple[str, str]] = {
    "PROOFIX-SURVIVED-SIG-BYPASS": (
        "signature-verifier mutant survived",
        "The SIG_BYPASS mutant was not detected by the regression suite.",
    ),
    "PROOFIX-SURVIVED-SIG-COMPARE-EQ": (
        "signature-comparison mutant survived",
        "The SIG_COMPARE_EQ mutant was not detected by the regression suite.",
    ),
    "PROOFIX-SURVIVED-TS-DISABLE": (
        "timestamp-tolerance mutant survived",
        "The TS_DISABLE mutant was not detected by the regression suite.",
    ),
    "PROOFIX-SURVIVED-TS-WIDEN": (
        "widened-tolerance mutant survived",
        "The TS_WIDEN mutant was not detected by the regression suite.",
    ),
    "PROOFIX-SURVIVED-DEDUPE-DISABLE": (
        "deduplication-disable mutant survived",
        "The DEDUPE_DISABLE mutant was not detected by the regression suite.",
    ),
    "PROOFIX-SURVIVED-DEDUPE-NAMESPACE-OMIT": (
        "namespace-omit mutant survived",
        "The DEDUPE_NAMESPACE_OMIT mutant was not detected by the regression suite.",
    ),
}

_DIAGNOSTIC_INFO: dict[str, tuple[str, str]] = {
    "PROOFIX-DIAGNOSTIC-INVALID": (
        "operator produced an invalid mutant",
        "Invalid mutations are not security findings and are excluded from score denominators.",
    ),
    "PROOFIX-DIAGNOSTIC-AMBIGUOUS": (
        "operator could not select a unique transformation",
        "Ambiguous mutations are not security findings and are excluded from score denominators.",
    ),
    "PROOFIX-DIAGNOSTIC-TIMEOUT": (
        "mutant timed out",
        "Timeouts are not security findings and are excluded from score denominators.",
    ),
    "PROOFIX-DIAGNOSTIC-ERROR": (
        "mutant execution failed",
        "Errors are not security findings and are excluded from score denominators.",
    ),
    "PROOFIX-DIAGNOSTIC-INCOMPLETE": (
        "campaign execution was incomplete",
        "The result is a partial observation and not a conclusive mutation score.",
    ),
    "PROOFIX-DIAGNOSTIC-BASELINE": (
        "baseline suite could not pass",
        "Baseline failure is a campaign execution diagnostic; no mutant in this run was scored.",
    ),
}

_PROVE_FAILED_RULE = "PROOFIX-FAILED"
_PROVE_INCONCLUSIVE_RULE = "PROOFIX-DIAGNOSTIC-INCOMPLETE"

_PROVE_FAILED_INFO: dict[str, tuple[str, str]] = {
    _PROVE_FAILED_RULE: (
        "prove verification failed",
        "A prove step was FAILED for the selected property.",
    ),
}

_RULE_INFO: dict[str, tuple[str, str]] = {
    **_SURVIVED_INFO,
    **_DIAGNOSTIC_INFO,
    **_PROVE_FAILED_INFO,
}

_KIND_TO_RULE = {
    "INVALID": "PROOFIX-DIAGNOSTIC-INVALID",
    "AMBIGUOUS": "PROOFIX-DIAGNOSTIC-AMBIGUOUS",
    "TIMEOUT": "PROOFIX-DIAGNOSTIC-TIMEOUT",
    "ERROR": "PROOFIX-DIAGNOSTIC-ERROR",
}


def _title(rule_id: str) -> str:
    return _RULE_INFO[rule_id][0]


def _description(rule_id: str) -> str:
    return _RULE_INFO[rule_id][1]


def _driver(tool_version: str) -> dict[str, Any]:
    rules = [
        {
            "id": rule_id,
            "name": _title(rule_id),
            "shortDescription": {"text": _description(rule_id)},
            "properties": {
                "category": "mutation-survived" if "SURVIVED" in rule_id else "campaign-diagnostic",
            },
            "defaultConfiguration": {
                "level": "warning" if "SURVIVED" in rule_id else "note",
            },
        }
        for rule_id in sorted(_RULE_INFO)
    ]
    return {
        "name": "mutvera",
        "version": tool_version,
        "semanticVersion": tool_version,
        "rules": rules,
    }


def _title(rule_id: str) -> str:
    return _RULE_INFO[rule_id][0]


def _description(rule_id: str) -> str:
    return _RULE_INFO[rule_id][1]


def _survived_rule_id(outcome) -> str:
    operator = outcome.operator_id
    dashed = operator.replace("_", "-")
    return f"PROOFIX-SURVIVED-{dashed}"


def _physical_location(file: str, line: int) -> dict[str, Any]:
    artifact = {"uri": file, "uriBaseId": "%SRCROOT%"}
    region = {"startLine": max(1, int(line or 1))}
    return {
        "physicalLocation": {
            "artifactLocation": artifact,
            "region": region,
        }
    }


def _relative(file: str) -> str:
    return file.replace("\\", "/").lstrip("/")


def _location(outcome) -> dict[str, Any]:
    return _physical_location(_relative(outcome.file), outcome.line)


def _message(text: str) -> dict[str, Any]:
    return {"text": redact_text(text)}


def _audit_suite_results(
    report: AuditSuiteReport,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    security_results: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []

    for outcome in report.mutation_results:
        if outcome.is_control:
            continue
        if outcome.kind == "SURVIVED":
            security_results.append(
                {
                    "ruleId": _survived_rule_id(outcome),
                    "level": "warning",
                    "message": _message(
                        f"{outcome.operator_id} survived in {outcome.file}::{outcome.function}; "
                        f"no regression test detected the mutation"
                    ),
                    "locations": [_location(outcome)],
                }
            )
        elif outcome.kind in _KIND_TO_RULE:
            diagnostics.append(
                {
                    "ruleId": _KIND_TO_RULE[outcome.kind],
                    "level": "note",
                    "message": _message(
                        f"{outcome.operator_id} produced a {outcome.kind.lower()} campaign outcome"
                    ),
                    "locations": [_location(outcome)],
                }
            )

    if report.baseline_failing_tests:
        diagnostics.append(
            {
                "ruleId": "PROOFIX-DIAGNOSTIC-BASELINE",
                "level": "note",
                "message": _message(
                    "Baseline suite could not pass. Mutant results in this report are not scored."
                ),
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": "campaign", "uriBaseId": "%SRCROOT%"},
                            "region": {"startLine": 1},
                        }
                    }
                ],
            }
        )
    if report.completeness != "complete" and not diagnostics:
        diagnostics.append(
            {
                "ruleId": "PROOFIX-DIAGNOSTIC-INCOMPLETE",
                "level": "note",
                "message": _message("Campaign completeness is incomplete; score is partial."),
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": "campaign", "uriBaseId": "%SRCROOT%"},
                            "region": {"startLine": 1},
                        }
                    }
                ],
            }
        )
    return security_results, diagnostics


def _prove_results(report: ProveReport) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if report.verdict == "VERIFIED":
        return [], []
    if report.verdict == "INCONCLUSIVE":
        steps = ", ".join(
            f"{step.name}: {redact_text(step.detail)}"
            for step in report.steps
            if step.status == "INCONCLUSIVE"
        )
        return [], [
            {
                "ruleId": "PROOFIX-DIAGNOSTIC-INCOMPLETE",
                "level": "note",
                "message": _message(f"Prove execution was inconclusive ({steps})"),
                "locations": [],
            }
        ]

    failed_steps = [step for step in report.steps if step.status == "FAIL"]
    detail = (
        "; ".join(f"{step.name}: {redact_text(step.detail)}" for step in failed_steps)
        or "prove failed"
    )
    failed_result = {
        "ruleId": _PROVE_FAILED_RULE,
        "level": "error",
        "message": _message(f"{report.property_id}: {detail}"),
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {
                        "uri": _relative(report.after.identifier),
                        "uriBaseId": "%SRCROOT%",
                    },
                    "region": {"startLine": 1},
                }
            }
        ],
    }
    return [failed_result], []


def render_sarif(report) -> dict[str, Any]:
    driver = _driver(report.tool_version)
    if isinstance(report, AuditSuiteReport):
        security, diagnostics = _audit_suite_results(report)
    elif isinstance(report, ProveReport):
        security, diagnostics = _prove_results(report)
    else:  # pragma: no cover
        raise TypeError(f"unsupported report type: {type(report)!r}")

    return {
        "version": "2.1.0",
        "$schema": _SARIF_SCHEMA,
        "runs": [
            {
                "tool": {"driver": driver},
                "results": sorted(
                    security + diagnostics, key=lambda item: (item["ruleId"], item["level"])
                ),
            }
        ],
    }


def write_sarif(report, path) -> None:
    path.write_text(
        json.dumps(render_sarif(report), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
