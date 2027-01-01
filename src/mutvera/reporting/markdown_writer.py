"""Deterministic Markdown writer for proofix reports."""

from __future__ import annotations

from mutvera.reporting.models import AuditSuiteReport, ProveReport
from mutvera.reporting.redaction import redact_string_maybe, redact_text

LIMITATIONS = (
    "Verified means these specific properties held and these specific mutations "
    "were detected on this project. It does not prove overall application security.\n"
    "\n"
    "- Trust Model A: trusted local projects only.\n"
    "- A temporary copy is not a sandbox; execution uses the current user's "
    "permissions.\n"
    "- No network isolation is guaranteed.\n"
    "- Mutation score depends on the implemented operator set.\n"
    "- Passing this report does not establish formal security.\n"
)


def _escape(cell: str) -> str:
    escaped = redact_text(cell)
    return escaped.replace("|", "\\|").replace("\n", " ")


def _fence(language: str, text: str) -> str:
    fence = "```"
    body = redact_text(text)
    return f"{fence}{language}\n{body}\n{fence}\n"


def _evidence_summary(evidence) -> str:
    counts: dict[str, int] = {}
    for item in evidence:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    if not counts:
        return "-"
    order = ("ASSERTION_FAILURE", "EXCEPTION", "UNKNOWN")
    return " ".join(f"{kind}×{counts[kind]}" for kind in order if kind in counts)


def _table_row(cells) -> str:
    return "| " + " | ".join(_escape(str(cell)) for cell in cells) + " |"


def render_audit_suite(report: AuditSuiteReport) -> str:
    lines: list[str] = []
    lines.append("# Mutvera audit-suite report")
    lines.append("")
    lines.append(f"- Tool: {report.tool_name} {report.tool_version}")
    lines.append(f"- Schema version: {report.schema_version}")
    lines.append(f"- Timestamp: {report.timestamp}")
    lines.append(f"- Project: {report.project.identifier}")
    lines.append(f"- Owner: {redact_text(report.scope.owner)}")
    lines.append(f"- Timeout: {report.scope.timeout_seconds}s")
    lines.append(f"- Max copy size: {report.scope.max_copy_mb} MB")
    lines.append("")
    lines.append("## Executive summary")
    lines.extend(["", report.interpretation])
    lines.append("")
    lines.append(
        f"- Baseline: {report.baseline_status} (collected: {report.baseline_tests_collected})"
    )
    if report.baseline_failing_tests:
        joined = ", ".join(redact_text(t) for t in report.baseline_failing_tests)
        lines.append(f"- Baseline failing tests: {joined}")
    lines.append(f"- Mutation score: {report.mutation_score}")
    lines.append(f"- Campaign completeness: {report.completeness}")
    lines.append(f"- Control (CONTROL_NOOP): {report.control_status}")
    lines.append(f"- Total candidates: {report.total_candidates}")
    lines.append(f"- Applicable real mutants: {report.real_applicable}")
    real = [o for o in report.mutation_results if not o.is_control]
    killed = sum(1 for o in real if o.kind == "KILLED")
    survived = sum(1 for o in real if o.kind == "SURVIVED")
    lines.append(
        f"- Counts — killed: {killed}, survived: {survived}, "
        f"invalid: {report.invalid}, ambiguous: {report.ambiguous}, "
        f"timeout: {report.timeout}, error: {report.error}"
    )
    lines.append(f"- Original tree unchanged: {'yes' if report.original_tree_unchanged else 'NO'}")
    if report.integrity:
        lines.append("- Integrity:")
        for key, value in sorted(report.integrity.items()):
            lines.append(f"  - `{key}`: `{redact_string_maybe(value, preserve_hashes=True)}`")
    lines.append("")
    lines.append("## Mutation results")
    lines.append("")
    lines.append("| Operator | Kind | File | Function | Line | Failing tests | Evidence |")
    lines.append("|---|---|---|---|---|---|---|")
    for outcome in report.mutation_results:
        if outcome.is_control:
            continue
        lines.append(
            _table_row(
                (
                    outcome.operator_id,
                    outcome.kind,
                    outcome.file,
                    outcome.function,
                    outcome.line,
                    ", ".join(outcome.failing_tests) if outcome.failing_tests else "-",
                    _evidence_summary(outcome.failure_evidence),
                )
            )
        )

    real = [o for o in report.mutation_results if not o.is_control]
    killed = [o for o in real if o.kind == "KILLED"]
    survived = [o for o in real if o.kind == "SURVIVED"]
    invalid = [o for o in real if o.kind == "INVALID"]
    ambiguous = [o for o in real if o.kind == "AMBIGUOUS"]
    errored = [o for o in real if o.kind == "ERROR"]
    timed_out = [o for o in real if o.kind == "TIMEOUT"]

    with_evidence = [o for o in real if o.failure_evidence]
    if with_evidence:
        lines.append("")
        lines.append("## Evidence")
        lines.append("")
        lines.append("What the failing tests reported. This is test-level evidence, not a")
        lines.append("proof that the mutated defect was discovered.")
        lines.append("")
        for outcome in with_evidence:
            for item in outcome.failure_evidence:
                message = redact_text(item.message) if item.message else "(no message)"
                lines.append(
                    f"- `{outcome.operator_id}` — `{redact_text(item.test_node_id)}`"
                    f" — {item.kind} ({item.source}): {message}"
                )

    lines.append("")
    lines.append(f"## KILLED ({len(killed)})")
    lines.append("")
    if killed:
        for outcome in killed:
            lines.append(
                f"- `{outcome.operator_id}` — {outcome.file}::{outcome.function}"
                + (
                    f" — failing: {', '.join(redact_text(t) for t in outcome.failing_tests)}"
                    if outcome.failing_tests
                    else ""
                )
                + (
                    f" — evidence: {_evidence_summary(outcome.failure_evidence)}"
                    if outcome.failure_evidence
                    else ""
                )
            )
    else:
        lines.append("(none)")

    lines.append("")
    lines.append(f"## SURVIVED ({len(survived)})")
    lines.append("")
    if survived:
        for outcome in survived:
            lines.append(f"### {outcome.operator_id}")
            lines.append("")
            lines.append(f"- File: `{outcome.file}:{outcome.line}`")
            lines.append(f"- Function: `{outcome.function}`")
            lines.append(f"- Role: `{outcome.role}`")
            lines.append(f"- Detail: {redact_text(outcome.note)}")
            if outcome.unified_diff:
                lines.append("")
                lines.append(_fence("diff", outcome.unified_diff))
    else:
        lines.append("(none)")

    lines.append("")
    lines.append(f"## INVALID ({len(invalid)}) and AMBIGUOUS ({len(ambiguous)})")
    lines.append("")
    if invalid or ambiguous:
        for outcome in invalid + ambiguous:
            lines.append(
                f"- `{outcome.operator_id}` — {outcome.kind} — {redact_text(outcome.note)}"
            )
    else:
        lines.append("(none)")

    lines.append("")
    lines.append(f"## TIMEOUT ({len(timed_out)}) and ERROR ({len(errored)})")
    lines.append("")
    if timed_out or errored:
        for outcome in timed_out + errored:
            lines.append(
                f"- `{outcome.operator_id}` — {outcome.kind} — {redact_text(outcome.note)}"
            )
    else:
        lines.append("(none)")

    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(LIMITATIONS)
    return "\n".join(lines) + "\n"


def render_prove(report: ProveReport) -> str:
    lines: list[str] = []
    lines.append("# Mutvera prove report")
    lines.append("")
    lines.append(f"- Tool: {report.tool_name} {report.tool_version}")
    lines.append(f"- Schema version: {report.schema_version}")
    lines.append(f"- Timestamp: {report.timestamp}")
    lines.append(f"- Before: {report.before.identifier}")
    lines.append(f"- After: {report.after.identifier}")
    lines.append(f"- Property: {report.property_id}")
    if report.relevant_mutants:
        lines.append(f"- Relevant mutations: {', '.join(report.relevant_mutants)}")
    lines.append("")
    lines.append("## Steps")
    lines.append("")
    lines.append("| Step | Status | Evidence | Failing tests |")
    lines.append("|---|---|---|---|")
    for step in report.steps:
        lines.append(
            _table_row(
                (
                    step.name,
                    step.status,
                    step.detail,
                    ", ".join(step.failing_tests) if step.failing_tests else "-",
                )
            )
        )
    lines.append("")
    lines.append(f"## Verdict: {report.verdict}")
    lines.append("")
    inconclusive = [s for s in report.steps if s.status == "INCONCLUSIVE"]
    if inconclusive:
        lines.append("### Inconclusive reasons")
        lines.append("")
        for step in inconclusive:
            lines.append(f"- {step.name}: {redact_text(step.detail)}")
        lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(LIMITATIONS)
    return "\n".join(lines) + "\n"


def render_markdown(report) -> str:
    if isinstance(report, AuditSuiteReport):
        return render_audit_suite(report)
    if isinstance(report, ProveReport):
        return render_prove(report)
    raise TypeError(f"unsupported report type: {type(report)!r}")


def write_markdown(report, path) -> None:
    path.write_text(render_markdown(report), encoding="utf-8")
