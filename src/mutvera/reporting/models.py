"""Structured report models for Mutvera.

These models are deliberately independent of campaign execution. They carry
only data that is safe to serialize and accept a timestamp from the caller so
generated output is byte-identical across equivalent inputs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from mutvera import PROJECT_NAME, __version__
from mutvera.campaign import CampaignOutcomeKind, CampaignResult
from mutvera.pack_adapter import FailureEvidence
from mutvera.prove import ProveResult
from mutvera.scope import ValidatedScope

SCHEMA_VERSION = 1
TOOL_NAME = PROJECT_NAME
TOOL_VERSION = __version__

CONTROL_OPERATOR_ID = "CONTROL_NOOP"

_OUTCOME_SORT_ORDER = {
    CampaignOutcomeKind.KILLED.value: 0,
    CampaignOutcomeKind.SURVIVED.value: 1,
    CampaignOutcomeKind.INVALID.value: 2,
    CampaignOutcomeKind.AMBIGUOUS.value: 3,
    CampaignOutcomeKind.TIMEOUT.value: 4,
    CampaignOutcomeKind.ERROR.value: 5,
    CampaignOutcomeKind.CONTROL_SURVIVED.value: 6,
    CampaignOutcomeKind.CONTROL_KILLED.value: 7,
}


@dataclass(frozen=True)
class ProjectRef:
    identifier: str


@dataclass(frozen=True)
class ScopeSummary:
    owner: str
    timeout_seconds: int
    max_copy_mb: int
    roles: dict[str, str]


@dataclass(frozen=True)
class CampaignOutcomeReport:
    id: str
    operator_id: str
    role: str
    file: str
    function: str
    line: int
    kind: str
    failing_tests: tuple[str, ...]
    error_type: str | None
    note: str
    unified_diff: str
    line: int
    is_control: bool
    # Observable JUnit evidence per failing test; empty for old reports.
    failure_evidence: tuple[FailureEvidence, ...] = ()


@dataclass(frozen=True)
class AuditSuiteReport:
    timestamp: str
    project: ProjectRef
    scope: ScopeSummary
    schema_version: int = SCHEMA_VERSION
    tool_name: str = TOOL_NAME
    tool_version: str = TOOL_VERSION
    report_type: str = "audit_suite"
    baseline_status: str = ""
    baseline_tests_collected: int = 0
    total_candidates: int = 0
    real_applicable: int = 0
    mutation_score: str = "N/A"
    completeness: str = "incomplete"
    control_status: str = ""
    invalid: int = 0
    ambiguous: int = 0
    timeout: int = 0
    error: int = 0
    mutation_results: tuple[CampaignOutcomeReport, ...] = ()
    original_tree_unchanged: bool = True
    baseline_failing_tests: tuple[str, ...] = ()
    integrity: dict[str, str] = field(default_factory=dict)

    @property
    def interpretation(self) -> str:
        if self.baseline_status != "PASS":
            return "The original tests failed. Resolve the baseline before interpreting coverage."
        if not self.original_tree_unchanged or self.control_status != "CONTROL_SURVIVED":
            return "Check source integrity and the control result before relying on this run."
        if self.completeness != "complete":
            return "This run is incomplete. Review the unresolved results before comparing scores."
        if self.survived_count:
            return (
                "Exit code 1 means the tests still passed after some changes. "
                "Review the SURVIVED rows for gaps in test coverage. "
                "This is expected for the bundled route-only smoke test. "
                "The score measures detection of selected changes, not application security."
            )
        return "The score applies only to the selected changes and tests in this run."

    @property
    def real_outcomes(self) -> tuple[CampaignOutcomeReport, ...]:
        return tuple(o for o in self.mutation_results if not o.is_control)

    @property
    def killed_count(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind == CampaignOutcomeKind.KILLED.value)

    @property
    def survived_count(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind == CampaignOutcomeKind.SURVIVED.value)


@dataclass(frozen=True)
class ProveStepReport:
    name: str
    status: str
    detail: str
    failing_tests: tuple[str, ...]


@dataclass(frozen=True)
class ProveReport:
    timestamp: str
    before: ProjectRef
    after: ProjectRef
    property_id: str
    scope: ScopeSummary
    verdict: str
    steps: tuple[ProveStepReport, ...]
    relevant_mutants: tuple[str, ...]
    schema_version: int = SCHEMA_VERSION
    tool_name: str = TOOL_NAME
    tool_version: str = TOOL_VERSION
    report_type: str = "prove"


def _make_scope_summary(scope: ValidatedScope) -> ScopeSummary:
    roles = {name: _reduce_role(spec) for name, spec in sorted(scope.roles.items())}
    return ScopeSummary(
        owner=scope.owner,
        timeout_seconds=scope.timeout_seconds,
        max_copy_mb=scope.max_copy_mb,
        roles=roles,
    )


def _reduce_role(spec: str) -> str:
    relative, separator, function = spec.partition("::")
    if separator:
        cleaned = relative.replace("\\", "/")
        return f"{cleaned}::{function}"
    return spec


def _outcome_sort_key(o: CampaignOutcomeReport) -> tuple[int, str, str, int]:
    return (_OUTCOME_SORT_ORDER.get(o.kind, 99), o.operator_id, o.file, o.line)


def _mutant_report_id(o) -> str:
    return f"{o.operator_id}:{o.file}::{o.function}:{o.line}"


def _make_outcome_reports(
    outcomes: Sequence,
) -> tuple[CampaignOutcomeReport, ...]:
    reports = (
        CampaignOutcomeReport(
            id=_mutant_report_id(o),
            operator_id=o.operator_id,
            role=o.role,
            file=o.file.replace("\\", "/"),
            function=o.function,
            line=o.line,
            kind=o.kind.value,
            failing_tests=tuple(o.failing_tests),
            error_type=o.error_type,
            note=o.note,
            unified_diff=o.unified_diff,
            is_control=o.operator_id == CONTROL_OPERATOR_ID,
            failure_evidence=tuple(o.failure_evidence),
        )
        for o in outcomes
    )
    return tuple(sorted(reports, key=_outcome_sort_key))


def _render_score(result: CampaignResult) -> str:
    score = result.mutation_score
    if score is None:
        return "N/A"
    return f"{score.quantize(Decimal('0.1'))}"


def build_audit_suite_report(
    result: CampaignResult,
    scope: ValidatedScope,
    timestamp: str,
) -> AuditSuiteReport:
    """Build an audit-suite report from a campaign result."""
    project = ProjectRef(
        identifier=scope.project_id if scope.project_id else scope.project_root.name
    )

    outcomes = _make_outcome_reports(result.outcomes)

    invalid = sum(
        1 for o in outcomes if not o.is_control and o.kind == CampaignOutcomeKind.INVALID.value
    )
    ambiguous = sum(
        1 for o in outcomes if not o.is_control and o.kind == CampaignOutcomeKind.AMBIGUOUS.value
    )
    timed_out = sum(1 for o in outcomes if o.kind == CampaignOutcomeKind.TIMEOUT.value)
    errored = sum(1 for o in outcomes if o.kind == CampaignOutcomeKind.ERROR.value)

    control_outcome = next((o for o in outcomes if o.is_control), None)
    control_status = control_outcome.kind if control_outcome is not None else "MISSING"

    real = [o for o in outcomes if not o.is_control]
    killed = sum(1 for o in real if o.kind == CampaignOutcomeKind.KILLED.value)
    survived = sum(1 for o in real if o.kind == CampaignOutcomeKind.SURVIVED.value)
    applicable = killed + survived

    return AuditSuiteReport(
        timestamp=timestamp,
        project=project,
        scope=_make_scope_summary(scope),
        baseline_status=result.baseline.status.value,
        baseline_tests_collected=result.baseline_cases,
        total_candidates=len(outcomes),
        real_applicable=applicable,
        mutation_score=_render_score(result),
        completeness="complete" if result.completeness else "incomplete",
        control_status=control_status,
        invalid=invalid,
        ambiguous=ambiguous,
        timeout=timed_out,
        error=errored,
        mutation_results=outcomes,
        original_tree_unchanged=result.original_unchanged,
        integrity={
            "source_before_sha256": result.original_digest_before,
            "source_after_sha256": result.original_digest_after,
        },
    )


def build_audit_suite_baseline_failure_report(
    scope: ValidatedScope,
    *,
    baseline_status: str,
    error_type: str | None,
    baseline_cases: int,
    failing_tests: tuple[str, ...],
    timestamp: str,
) -> AuditSuiteReport:
    """Report used when the baseline suite cannot run or cannot pass."""
    project = ProjectRef(
        identifier=scope.project_id if scope.project_id else scope.project_root.name
    )
    return AuditSuiteReport(
        timestamp=timestamp,
        project=project,
        scope=_make_scope_summary(scope),
        baseline_status=baseline_status,
        baseline_tests_collected=baseline_cases,
        total_candidates=0,
        real_applicable=0,
        mutation_score="N/A",
        completeness="incomplete",
        control_status="MISSING",
        invalid=0,
        ambiguous=0,
        timeout=1 if baseline_status == "TIMEOUT" else 0,
        error=0 if baseline_status == "TIMEOUT" else 1,
        mutation_results=(),
        original_tree_unchanged=True,
        baseline_failing_tests=tuple(failing_tests),
        integrity={},
    )


def build_prove_report(
    result: ProveResult,
    scope: ValidatedScope,
    property_id: str,
    before_path: Path,
    after_path: Path,
    relevant_mutants: Sequence[str],
    timestamp: str,
) -> ProveReport:
    # Stable logical identifiers are used on purpose; paths are runtime-dependent.
    before = ProjectRef(identifier="before")
    after = ProjectRef(identifier="after")

    steps = tuple(
        ProveStepReport(
            name=step.name,
            status=step.status.value,
            detail=step.detail,
            failing_tests=tuple(step.failing_tests),
        )
        for step in result.steps
    )
    return ProveReport(
        timestamp=timestamp,
        before=before,
        after=after,
        property_id=property_id,
        scope=_make_scope_summary(scope),
        verdict=result.verdict.value,
        steps=steps,
        relevant_mutants=tuple(relevant_mutants),
    )
