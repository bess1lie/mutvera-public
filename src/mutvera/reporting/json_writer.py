"""Deterministic JSON writer for proofix reports."""

from __future__ import annotations

import json
from typing import Any

from mutvera.reporting.models import AuditSuiteReport, ProveReport
from mutvera.reporting.redaction import redact_string_maybe

_JSON_OPTIONS = {
    "sort_keys": True,
    "separators": (",", ":"),
    "ensure_ascii": True,
    "indent": 2,
}


def _redact_string(value: str, *, preserve_hashes: bool = False) -> str:
    return redact_string_maybe(value, preserve_hashes=preserve_hashes)


def _scope_dict(scope) -> dict[str, Any]:
    return {
        "owner": _redact_string(scope.owner),
        "timeout_seconds": scope.timeout_seconds,
        "max_copy_mb": scope.max_copy_mb,
        "roles": {name: _redact_string(spec) for name, spec in scope.roles.items()},
    }


def _outcome_dict(outcome) -> dict[str, Any]:
    result = {
        "id": outcome.id,
        "operator_id": outcome.operator_id,
        "role": outcome.role,
        "file": outcome.file,
        "function": outcome.function,
        "line": outcome.line,
        "kind": outcome.kind,
        "failing_tests": list(outcome.failing_tests),
        "error_type": outcome.error_type,
        "note": _redact_string(outcome.note),
        "unified_diff": _redact_string(outcome.unified_diff),
        "is_control": outcome.is_control,
    }
    if outcome.failure_evidence:
        result["failure_evidence"] = [item.to_dict() for item in outcome.failure_evidence]
    return result


def audit_suite_dict(result: AuditSuiteReport) -> dict[str, Any]:
    kind_counts = {
        "KILLED": sum(
            1 for o in result.mutation_results if o.kind == "KILLED" and not o.is_control
        ),
        "SURVIVED": sum(
            1 for o in result.mutation_results if o.kind == "SURVIVED" and not o.is_control
        ),
        "INVALID": result.invalid,
        "AMBIGUOUS": result.ambiguous,
        "TIMEOUT": result.timeout,
        "ERROR": result.error,
    }

    return {
        "schema_version": result.schema_version,
        "tool_name": result.tool_name,
        "tool_version": result.tool_version,
        "report_type": result.report_type,
        "timestamp": result.timestamp,
        "project": {"identifier": result.project.identifier},
        "scope": _scope_dict(result.scope),
        "baseline": {
            "status": result.baseline_status,
            "tests_collected": result.baseline_tests_collected,
            "failing_tests": list(result.baseline_failing_tests),
        },
        "candidates": {
            "total": result.total_candidates,
            "real_applicable": result.real_applicable,
        },
        "summary": {
            "killed": kind_counts["KILLED"],
            "survived": kind_counts["SURVIVED"],
            "invalid": kind_counts["INVALID"],
            "ambiguous": kind_counts["AMBIGUOUS"],
            "timeout": kind_counts["TIMEOUT"],
            "error": kind_counts["ERROR"],
            "observed_mutation_score": result.mutation_score,
            "completeness": result.completeness,
            "control_status": result.control_status,
            "original_tree_unchanged": result.original_tree_unchanged,
        },
        "results": [_outcome_dict(o) for o in result.mutation_results if not o.is_control],
        "integrity": result.integrity,
    }


def _step_dict(step) -> dict[str, Any]:
    return {
        "name": step.name,
        "status": step.status,
        "detail": _redact_string(step.detail),
        "failing_tests": list(step.failing_tests),
    }


def prove_dict(result: ProveReport) -> dict[str, Any]:
    return {
        "schema_version": result.schema_version,
        "tool_name": result.tool_name,
        "tool_version": result.tool_version,
        "report_type": result.report_type,
        "timestamp": result.timestamp,
        "project": {
            "before": result.before.identifier,
            "after": result.after.identifier,
        },
        "scope": _scope_dict(result.scope),
        "property": result.property_id,
        "relevant_mutants": list(result.relevant_mutants),
        "steps": [_step_dict(s) for s in result.steps],
        "verdict": result.verdict,
    }


def render_json(report) -> bytes:
    if isinstance(report, AuditSuiteReport):
        payload = audit_suite_dict(report)
    elif isinstance(report, ProveReport):
        payload = prove_dict(report)
    else:  # pragma: no cover - defensive
        raise TypeError(f"unsupported report type: {type(report)!r}")
    return json.dumps(payload, **_JSON_OPTIONS).encode("utf-8") + b"\n"


def write_json(report, path) -> None:
    path.write_bytes(render_json(report))
