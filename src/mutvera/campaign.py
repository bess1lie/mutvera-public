"""Mutation campaigns: baseline validation plus per-mutant fresh-copy runs.

Stage 5 uses the Stage 3 scope/copy/runner and the Stage 4 operators. No
project code is ever executed by this module itself; execution goes through the
fixed Stage 3 runner on temporary copies.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from mutvera.errors import ProofixError, RunnerCancelled, RunnerError
from mutvera.mutation.diff import apply_edits, line_start_offsets
from mutvera.mutation.operators import OPERATOR_DISPATCH, OPERATORS
from mutvera.pack_adapter import FailureEvidence, junit_failing_tests, junit_failure_evidence
from mutvera.project import temporary_project_copy
from mutvera.runner import RunnerResult, RunnerStatus, run_fixed_pytest
from mutvera.scope import ValidatedScope

REAL_OPERATOR_IDS: tuple[str, ...] = tuple(
    spec.operator_id for spec in OPERATORS if spec.operator_id != "CONTROL_NOOP"
)
CONTROL_OPERATOR_ID = "CONTROL_NOOP"


class CampaignOutcomeKind(StrEnum):
    KILLED = "KILLED"
    SURVIVED = "SURVIVED"
    INVALID = "INVALID"
    AMBIGUOUS = "AMBIGUOUS"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"
    CONTROL_SURVIVED = "CONTROL_SURVIVED"
    CONTROL_KILLED = "CONTROL_KILLED"


@dataclass(frozen=True)
class CampaignOutcome:
    operator_id: str
    role: str
    file: str
    function: str
    kind: CampaignOutcomeKind
    failing_tests: tuple[str, ...] = ()
    duration_seconds: float = 0.0
    error_type: str | None = None
    note: str = ""
    unified_diff: str = ""
    line: int = 0
    # Observable JUnit evidence, one entry per failing test. Not a verdict.
    failure_evidence: tuple[FailureEvidence, ...] = ()


@dataclass(frozen=True)
class CampaignResult:
    scope_path: Path
    project_root: Path
    baseline: RunnerResult
    baseline_cases: int
    outcomes: tuple[CampaignOutcome, ...]
    original_digest_before: str
    original_digest_after: str

    @property
    def real_outcomes(self) -> tuple[CampaignOutcome, ...]:
        return tuple(o for o in self.outcomes if o.operator_id != CONTROL_OPERATOR_ID)

    @property
    def control_outcome(self) -> CampaignOutcome | None:
        for outcome in self.outcomes:
            if outcome.operator_id == CONTROL_OPERATOR_ID:
                return outcome
        return None

    @property
    def real_killed(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.KILLED)

    @property
    def real_survived(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.SURVIVED)

    @property
    def invalid(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.INVALID)

    @property
    def ambiguous(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.AMBIGUOUS)

    @property
    def timed_out(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.TIMEOUT)

    @property
    def errored(self) -> int:
        return sum(1 for o in self.real_outcomes if o.kind is CampaignOutcomeKind.ERROR)

    @property
    def real_applicable(self) -> int:
        return self.real_killed + self.real_survived

    @property
    def mutation_score(self) -> Decimal | None:
        if self.real_applicable == 0:
            return None
        return Decimal(self.real_killed) * Decimal(100) / Decimal(self.real_applicable)

    @property
    def completeness(self) -> bool:
        control = self.control_outcome
        control_ok = control is not None and control.kind is CampaignOutcomeKind.CONTROL_SURVIVED
        all_real_conclusive = all(
            o.kind in (CampaignOutcomeKind.KILLED, CampaignOutcomeKind.SURVIVED)
            for o in self.real_outcomes
        )
        return control_ok and all_real_conclusive

    @property
    def control_status(self) -> str:
        control = self.control_outcome
        return control.kind.value if control is not None else "MISSING"

    @property
    def original_unchanged(self) -> bool:
        return self.original_digest_before == self.original_digest_after


class CampaignCancelled(ProofixError):
    """The campaign stopped because a user cancellation was requested.

    Not a failure: raising this never produces a CampaignResult and never
    classifies the run as failed. If a cancellation was confirmed by the
    engine, the caller finalizes the run via ``finish_run_cancelled``.
    """


class CampaignBaselineError(ProofixError):
    """The baseline suite did not pass on an untouched copy."""

    def __init__(
        self,
        status: RunnerStatus,
        error_type: str | None,
        detail: str,
        *,
        baseline_cases: int = 0,
        timed_out: bool = False,
        failing_tests: tuple[str, ...] = (),
    ) -> None:
        self.status = status
        self.error_type = error_type
        self.baseline_cases = baseline_cases
        self.timed_out = timed_out
        self.failing_tests = tuple(failing_tests)
        super().__init__(
            f"baseline suite did not pass: status={status.value} error_type={error_type}: {detail}"
        )


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part == "__pycache__" for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(relative.as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _junit_cases(junit_path: Path) -> int:
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        return 0
    return sum(1 for _ in tree.iter("testcase"))


def _validate_tests(
    project_root: Path,
    test_paths: Sequence[str | Path],
) -> list[Path]:
    resolved: list[Path] = []
    for raw in test_paths:
        value = str(raw)
        if value.startswith("-"):
            raise RunnerError(f"test path must not start with '-': {value!r}")
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = project_root / candidate
        try:
            path = candidate.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise RunnerError(
                f"test path does not exist: {candidate} ({exc.strerror or exc})"
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise RunnerError(f"test path cannot be resolved safely: {candidate} ({exc})") from exc

        if path != project_root and not path.is_relative_to(project_root):
            raise RunnerError(f"test path must remain inside the project root: {raw!r}")
        if path.is_dir() or (path.suffix == ".py" and path.is_file()):
            resolved.append(path.relative_to(project_root))
            continue
        raise RunnerError(f"test path must be a .py file or a directory: {raw!r}")
    if not resolved:
        raise RunnerError("at least one test path is required")
    return resolved


def _parse_role_spec(spec: str) -> tuple[str, str]:
    relative, separator, function = spec.partition("::")
    if not separator:
        raise ProofixError(f"invalid role spec: {spec!r}")
    return relative, function


def _apply_operator_to_copy(
    project_dir: Path,
    operator_id: str,
    role_spec: str,
) -> tuple[str, str, str, int, str]:
    """Apply one operator to a fresh copy; return (status, file, function, line, note)."""
    relative, function = _parse_role_spec(role_spec)
    path = project_dir / relative
    if not path.is_file():
        return "INVALID", relative, function, 0, f"role file does not exist: {relative}", ""

    source = path.read_bytes()
    try:
        starts = line_start_offsets(source)
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, ValueError, UnicodeDecodeError) as exc:
        return "INVALID", relative, function, 0, f"source does not parse: {exc}", ""

    outcome = OPERATOR_DISPATCH[operator_id](source, tree, starts, function)
    if outcome.status.value != "APPLIED":
        return outcome.status.value, relative, function, outcome.line, outcome.description, ""

    try:
        mutated = apply_edits(source, list(outcome.edits))
        compile(mutated, relative, "exec")
    except SyntaxError as exc:
        return (
            "INVALID",
            relative,
            function,
            outcome.line,
            f"mutated source does not compile: {exc}",
            "",
        )
    except ValueError as exc:
        return "INVALID", relative, function, outcome.line, f"edit span rejected: {exc}", ""

    diff_lines = list(
        difflib.unified_diff(
            source.decode("utf-8").splitlines(keepends=True),
            mutated.decode("utf-8").splitlines(keepends=True),
            fromfile=f"a/{relative}",
            tofile=f"b/{relative}",
            lineterm="",
            n=3,
        )
    )
    path.write_bytes(mutated)
    return "APPLIED", relative, function, outcome.line, outcome.description, "\n".join(diff_lines)


def _run_single_candidate(
    scope: ValidatedScope,
    project_dir: Path,
    operator_id: str,
    role_spec: str,
    resolved_tests: list[Path],
    cancel_event: threading.Event | None = None,
) -> CampaignOutcome:
    spec = _operator_by_id(operator_id)
    with temporary_project_copy(project_dir, max_copy_mb=scope.max_copy_mb) as project:
        status, rel, fn, line, note, diff = _apply_operator_to_copy(
            project.destination, operator_id, role_spec
        )
        if status == "APPLIED":
            start = time.monotonic()
            _check_cancel(cancel_event)
            try:
                run = run_fixed_pytest(
                    project.destination,
                    resolved_tests,
                    timeout_seconds=scope.timeout_seconds,
                    cancel_event=cancel_event,
                )
            except RunnerCancelled as exc:
                raise CampaignCancelled("campaign cancelled by the user") from exc
            duration = time.monotonic() - start
            failing = junit_failing_tests(run.junit_path)
            evidence = junit_failure_evidence(run.junit_path)
            if operator_id == CONTROL_OPERATOR_ID:
                kind = (
                    CampaignOutcomeKind.CONTROL_SURVIVED
                    if run.status is RunnerStatus.PASS
                    else CampaignOutcomeKind.CONTROL_KILLED
                    if run.status is RunnerStatus.TEST_FAILURE
                    else CampaignOutcomeKind.ERROR
                )
            else:
                kind = _classify_run(run.status, run.timed_out)
            outcome = CampaignOutcome(
                operator_id=operator_id,
                role=spec.role,
                file=rel,
                function=fn,
                kind=kind,
                failing_tests=failing,
                duration_seconds=duration,
                error_type=run.error_type,
                note=note,
                unified_diff=diff,
                line=line,
                failure_evidence=evidence,
            )
            run.cleanup()
        else:
            kind = (
                CampaignOutcomeKind.AMBIGUOUS
                if status == "AMBIGUOUS"
                else CampaignOutcomeKind.INVALID
            )
            outcome = CampaignOutcome(
                operator_id=operator_id,
                role=spec.role,
                file=rel,
                function=fn,
                kind=kind,
                note=f"operator did not apply: {note}",
                line=line,
            )
    return outcome


def _operator_by_id(operator_id: str):
    for spec in OPERATORS:
        if spec.operator_id == operator_id:
            return spec
    raise AssertionError(f"unknown operator: {operator_id}")


def _classify_run(status: RunnerStatus, timed_out: bool) -> CampaignOutcomeKind:
    if timed_out:
        return CampaignOutcomeKind.TIMEOUT
    if status is RunnerStatus.PASS:
        return CampaignOutcomeKind.SURVIVED
    if status is RunnerStatus.TEST_FAILURE:
        return CampaignOutcomeKind.KILLED
    return CampaignOutcomeKind.ERROR


def _check_cancel(cancel_event: threading.Event | None) -> None:
    """Raise :class:`CampaignCancelled` when cancellation was requested."""
    if cancel_event is not None and cancel_event.is_set():
        raise CampaignCancelled("campaign cancelled by the user")


def _baseline_cases(junit_path: Path) -> int:
    return _junit_cases(junit_path)


def run_campaign_on_project(
    scope: ValidatedScope,
    project_dir: Path,
    test_paths: Sequence[str | Path],
    *,
    cancel_event: threading.Event | None = None,
) -> CampaignResult:
    _check_cancel(cancel_event)  # cancellation requested before the campaign started
    resolved_tests = _validate_tests(project_dir, test_paths)
    before_digest = _tree_digest(project_dir)

    _check_cancel(cancel_event)  # before the baseline pytest
    with temporary_project_copy(project_dir, max_copy_mb=scope.max_copy_mb) as project:
        try:
            baseline = run_fixed_pytest(
                project.destination,
                resolved_tests,
                timeout_seconds=scope.timeout_seconds,
                cancel_event=cancel_event,
            )
        except RunnerCancelled as exc:
            raise CampaignCancelled("campaign cancelled by the user") from exc
        baseline_cases = _baseline_cases(baseline.junit_path)
        if baseline.status is not RunnerStatus.PASS:
            _check_cancel(cancel_event)  # an in-flight cancellation wins over a baseline failure
            detail = (
                f"collected tests={baseline_cases}; see stdout/stderr below\n"
                f"stdout:\n{baseline.stdout[-2000:]}\nstderr:\n{baseline.stderr[-2000:]}"
            )
            failing = junit_failing_tests(baseline.junit_path)
            diagnostic = CampaignBaselineError(
                baseline.status,
                baseline.error_type,
                detail,
                baseline_cases=baseline_cases,
                timed_out=baseline.timed_out,
                failing_tests=tuple(failing),
            )
            baseline.cleanup()
            raise diagnostic
        baseline.cleanup()

    _check_cancel(cancel_event)  # before the first mutant
    outcomes: list[CampaignOutcome] = []
    for spec in OPERATORS:
        _check_cancel(cancel_event)  # before each mutant
        role_spec = scope.roles.get(spec.role, "")
        outcomes.append(
            _run_single_candidate(
                scope, project_dir, spec.operator_id, role_spec, resolved_tests, cancel_event
            )
        )
        _check_cancel(cancel_event)  # after each mutant

    _check_cancel(cancel_event)  # before the final result is built and returned
    after_digest = _tree_digest(project_dir)
    return CampaignResult(
        scope_path=scope.scope_path,
        project_root=project_dir,
        baseline=baseline,
        baseline_cases=baseline_cases,
        outcomes=tuple(outcomes),
        original_digest_before=before_digest,
        original_digest_after=after_digest,
    )


def run_campaign(
    scope: ValidatedScope,
    test_paths: Sequence[str | Path],
    *,
    cancel_event: threading.Event | None = None,
) -> CampaignResult:
    return run_campaign_on_project(scope, scope.project_root, test_paths, cancel_event=cancel_event)


def campaign_exit_code(result: CampaignResult) -> int:
    """0 complete+all killed, 1 survivors, 3 incomplete, 4 control failure."""
    if result.control_status == CampaignOutcomeKind.CONTROL_KILLED.value:
        return 4
    if not result.completeness:
        return 3
    if result.real_survived > 0:
        return 1
    return 0


def format_mutation_score(score: Decimal | None) -> str:
    if score is None:
        return "N/A (denominator is zero)"
    quantized = score.quantize(Decimal("0.1"))
    return f"{quantized}%"


__all__ = [
    "CONTROL_OPERATOR_ID",
    "CampaignBaselineError",
    "CampaignCancelled",
    "CampaignOutcome",
    "CampaignOutcomeKind",
    "CampaignResult",
    "REAL_OPERATOR_IDS",
    "campaign_exit_code",
    "format_mutation_score",
    "run_campaign",
    "run_campaign_on_project",
]
