"""Before/after fix verification for security regressions.

P1: the regression test must fail on the vulnerable ``before`` copy.
P2: the regression test must pass on the fixed ``after`` copy.
P3: the relevant mutation(s) that reintroduce the defect must kill the test.
P4: the after-copy regression suite must stay green on the fixed copy.
"""

from __future__ import annotations

import ast
import json
import shutil
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from mutvera.errors import ProofixError
from mutvera.mutation.diff import apply_edits, line_start_offsets
from mutvera.mutation.operators import OPERATOR_DISPATCH, OPERATORS
from mutvera.pack_adapter import (
    ALL_PROPERTY_IDS,
    junit_failing_tests,
    normalize_property_id,
    run_property_pack,
)
from mutvera.project import temporary_project_copy
from mutvera.runner import RunnerStatus, run_fixed_pytest
from mutvera.scope import ValidatedScope

PROPERTY_MUTANTS: dict[str, tuple[str, ...]] = {
    "WH-SIG-001": (),
    "WH-SIG-002": ("SIG_BYPASS",),
    "WH-SIG-003": ("SIG_BYPASS",),
    "WH-CMP-001": ("SIG_BYPASS", "SIG_COMPARE_EQ"),
    "WH-TS-001": ("TS_DISABLE", "TS_WIDEN"),
    "WH-DEDUP-001": ("DEDUPE_DISABLE",),
    "WH-DEDUP-002": (),
    "WH-DEDUP-003": ("DEDUPE_DISABLE",),
    "WH-DEDUP-004": ("DEDUPE_DISABLE",),
    "WH-DEDUP-005": ("DEDUPE_NAMESPACE_OMIT",),
}

AFTER_SUITE_PKG_DIR = Path(__file__).resolve().parent / "after_suite"

_AFTER_SUITE_CONFIG: dict[str, object] = {
    "project_root": "<project>",  # filled by _write_after_config
    "create_app_import": "app.main:create_app",
    "signature_verifier_import": "app.security:verify_signature",
    "endpoint": "/webhooks/events",
    "signature_header": "X-Signature",
    "synthetic_secret": "mutvera-demo-secret-not-real",
    "fixed_timestamp": 1_700_000_000.0,
    "database_path": "<project>",  # filled by _write_after_config
    "provider_namespace": "tenant-a",
    "event_id": "evt-1",
}


def _write_after_config(project_dir: Path) -> Path:
    config = dict(_AFTER_SUITE_CONFIG)
    config["project_root"] = str(project_dir)
    db_dir = project_dir / ".proofix-after-db"
    db_dir.mkdir(exist_ok=True)
    config["database_path"] = str(db_dir)
    path = project_dir / ".proofix-after-config.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


class ProveVerdict(StrEnum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    INCONCLUSIVE = "INCONCLUSIVE"


class ProveStepStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_RUN = "NOT_RUN"


@dataclass(frozen=True)
class ProveStep:
    name: str
    status: ProveStepStatus
    detail: str
    failing_tests: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProveResult:
    scope_path: Path
    before: Path
    after: Path
    property_id: str
    test: Path | None
    suite: Path | None
    steps: tuple[ProveStep, ...]

    @property
    def verdict(self) -> ProveVerdict:
        statuses = [step.status for step in self.steps]
        if any(status is ProveStepStatus.FAIL for status in statuses):
            return ProveVerdict.FAILED
        if all(status in (ProveStepStatus.PASS, ProveStepStatus.NOT_RUN) for status in statuses):
            return ProveVerdict.VERIFIED
        return ProveVerdict.INCONCLUSIVE

    @property
    def exit_code(self) -> int:
        return {
            ProveVerdict.VERIFIED: 0,
            ProveVerdict.FAILED: 1,
            ProveVerdict.INCONCLUSIVE: 3,
        }[self.verdict]


def _is_python_path(path: Path) -> bool:
    return path.suffix == ".py" and path.is_file()


def _resolve_within(
    base: Path,
    candidate: Path,
    allowed_root: Path,
    field_name: str,
) -> Path:
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ProofixError(
            f"{field_name} does not exist: {candidate} ({exc.strerror or exc})"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise ProofixError(f"{field_name} cannot be resolved safely: {candidate} ({exc})") from exc

    if resolved != allowed_root and not resolved.is_relative_to(allowed_root):
        raise ProofixError(f"{field_name} must remain inside the authorized root: {candidate}")
    return resolved


def _check_side(side: Path, allowed_root: Path, name: str) -> Path:
    resolved = _resolve_within(Path.cwd(), side, allowed_root, name)
    if not resolved.is_dir():
        raise ProofixError(f"{name} must be a directory: {resolved}")
    return resolved


def _copy_test_file(test_file: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(test_file, dest)
    return dest


def _apply_operator_to_copy(
    project_dir: Path,
    operator_id: str,
    role_spec: str,
) -> tuple[str, str, str]:
    """Return (status, relative_file, note)."""
    if "::" not in role_spec:
        raise ProofixError(f"invalid role spec: {role_spec!r}")
    relative, function = role_spec.split("::", 1)
    path = project_dir / relative
    if not path.is_file():
        return "INVALID", relative, f"role file does not exist: {relative}"

    source = path.read_bytes()
    starts = line_start_offsets(source)
    tree = ast.parse(source, filename=relative)
    outcome = OPERATOR_DISPATCH[operator_id](source, tree, starts, function)
    if outcome.status.value != "APPLIED":
        return outcome.status.value, relative, outcome.description

    mutated = apply_edits(source, list(outcome.edits))
    compile(mutated, relative, "exec")
    path.write_bytes(mutated)
    return "APPLIED", relative, outcome.description


def _mutation_by_operator(operator_id: str):
    for spec in OPERATORS:
        if spec.operator_id == operator_id:
            return spec
    raise AssertionError(f"unknown operator: {operator_id}")


def prove(
    scope: ValidatedScope,
    *,
    before: str | Path,
    after: str | Path,
    property_id: str,
    suite: str | Path | None = None,
    test: str | Path | None = None,
) -> ProveResult:
    allowed = scope.allowed_root
    before_path = _check_side(Path(before), allowed, "before")
    after_path = _check_side(Path(after), allowed, "after")

    property_id = normalize_property_id(property_id)
    if property_id not in PROPERTY_MUTANTS:
        raise ProofixError(f"unknown property {property_id!r}")

    suite_path: Path | None = None
    if suite is not None:
        candidate = Path(suite)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        resolved = candidate.resolve(strict=True)
        if resolved != allowed and not resolved.is_relative_to(allowed):
            raise ProofixError(f"suite must remain inside the authorized root: {candidate}")
        if not resolved.is_dir():
            raise ProofixError(f"suite must be a directory: {resolved}")
        suite_path = resolved

    test_path: Path | None = None
    if test is not None:
        candidate = Path(test)
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        resolved = candidate.resolve(strict=True)
        if resolved != allowed and not resolved.is_relative_to(allowed):
            raise ProofixError(f"test must remain inside the authorized root: {candidate}")
        if not _is_python_path(resolved):
            raise ProofixError(f"test must be a .py file: {resolved}")
        test_path = resolved

    timeout_seconds = scope.timeout_seconds
    steps: list[ProveStep] = []

    role_map = scope.roles

    # ------------------------------------------------------------------ P1
    def _project_copy(source: Path):
        return temporary_project_copy(source, max_copy_mb=scope.max_copy_mb)

    with _project_copy(before_path) as project:
        dest = project.destination
        if test_path is not None:
            _copy_test_file(test_path, dest / "proofix_claim_test.py")
            run = run_fixed_pytest(
                dest,
                ["proofix_claim_test.py"],
                timeout_seconds=timeout_seconds,
            )
            failing = junit_failing_tests(run.junit_path)
            if run.timed_out:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.INCONCLUSIVE,
                        "claimed test timed out on before",
                        failing,
                    )
                )
            elif run.status is RunnerStatus.TEST_FAILURE:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.PASS,
                        "claimed test fails on before (assertion)",
                        failing,
                    )
                )
            elif run.status is RunnerStatus.PASS:
                steps.append(
                    ProveStep(
                        "P1", ProveStepStatus.FAIL, "claimed test passes on vulnerable before"
                    )
                )
            else:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.INCONCLUSIVE,
                        f"claimed test inconclusive on before: "
                        f"status={run.status.value} error_type={run.error_type}",
                        failing,
                    )
                )
            run.cleanup()
        else:
            run = run_property_pack(dest, property_id, timeout_seconds=timeout_seconds)
            if run.timed_out:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.INCONCLUSIVE,
                        f"property pack timed out on before ({property_id})",
                        run.failing_tests,
                    )
                )
            elif run.status is RunnerStatus.TEST_FAILURE:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.PASS,
                        f"property {property_id} fails on before (assertion)",
                        run.failing_tests,
                    )
                )
            elif run.status is RunnerStatus.PASS:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.FAIL,
                        f"property {property_id} passes on vulnerable before",
                    )
                )
            else:
                steps.append(
                    ProveStep(
                        "P1",
                        ProveStepStatus.INCONCLUSIVE,
                        f"property pack inconclusive on before: status={run.status.value}",
                        run.failing_tests,
                    )
                )
            run.cleanup()

    # ------------------------------------------------------------------ P2
    with _project_copy(after_path) as project:
        dest = project.destination
        if test_path is not None:
            _copy_test_file(test_path, dest / "proofix_claim_test.py")
            run = run_fixed_pytest(
                dest,
                ["proofix_claim_test.py"],
                timeout_seconds=timeout_seconds,
            )
            if run.timed_out:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.INCONCLUSIVE,
                        "claimed test timed out on after",
                        junit_failing_tests(run.junit_path),
                    )
                )
            elif run.status is RunnerStatus.TEST_FAILURE:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.FAIL,
                        "claimed test fails on fixed after",
                        junit_failing_tests(run.junit_path),
                    )
                )
            elif run.status is RunnerStatus.PASS:
                steps.append(ProveStep("P2", ProveStepStatus.PASS, "claimed test passes on after"))
            else:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.INCONCLUSIVE,
                        f"claimed test inconclusive on after: "
                        f"status={run.status.value} error_type={run.error_type}",
                        junit_failing_tests(run.junit_path),
                    )
                )
            run.cleanup()
        else:
            run = run_property_pack(dest, property_id, timeout_seconds=timeout_seconds)
            if run.timed_out:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.INCONCLUSIVE,
                        f"property pack timed out on after ({property_id})",
                        run.failing_tests,
                    )
                )
            elif run.status is RunnerStatus.TEST_FAILURE:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.FAIL,
                        f"property {property_id} fails on fixed after",
                        run.failing_tests,
                    )
                )
            elif run.status is RunnerStatus.PASS:
                steps.append(
                    ProveStep("P2", ProveStepStatus.PASS, f"property {property_id} passes on after")
                )
            else:
                steps.append(
                    ProveStep(
                        "P2",
                        ProveStepStatus.INCONCLUSIVE,
                        f"property pack inconclusive on after: status={run.status.value}",
                        run.failing_tests,
                    )
                )
            run.cleanup()

    # ------------------------------------------------------------------ P3
    if not PROPERTY_MUTANTS[property_id]:
        steps.append(
            ProveStep(
                "P3",
                ProveStepStatus.INCONCLUSIVE,
                "No directly relevant mutation operator exists.",
            )
        )
    elif test_path is not None:
        for operator_id in PROPERTY_MUTANTS[property_id]:
            spec = _mutation_by_operator(operator_id)
            with temporary_project_copy(after_path, max_copy_mb=scope.max_copy_mb) as project:
                dest = project.destination
                status, relative, note = _apply_operator_to_copy(
                    dest, operator_id, role_map[spec.role]
                )
                if status != "APPLIED":
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.INCONCLUSIVE,
                            detail=f"{operator_id} did not apply cleanly: {note}",
                        )
                    )
                    continue
                _copy_test_file(test_path, dest / "proofix_claim_test.py")
                run = run_fixed_pytest(
                    dest,
                    ["proofix_claim_test.py"],
                    timeout_seconds=timeout_seconds,
                )
                if run.status is RunnerStatus.TEST_FAILURE:
                    failing = junit_failing_tests(run.junit_path)
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.PASS,
                            detail=f"{operator_id}: killed by claimed test",
                            failing_tests=failing,
                        )
                    )
                elif run.status is RunnerStatus.PASS:
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.FAIL,
                            detail=f"{operator_id}: mutant SURVIVES the claimed test",
                        )
                    )
                else:
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.INCONCLUSIVE,
                            detail=f"{operator_id}: mutant run inconclusive "
                            f"(status={run.status.value})",
                            failing_tests=junit_failing_tests(run.junit_path),
                        )
                    )
                run.cleanup()
    else:
        for operator_id in PROPERTY_MUTANTS[property_id]:
            spec = _mutation_by_operator(operator_id)
            with temporary_project_copy(after_path, max_copy_mb=scope.max_copy_mb) as project:
                dest = project.destination
                status, relative, note = _apply_operator_to_copy(
                    dest, operator_id, role_map[spec.role]
                )
                if status != "APPLIED":
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.INCONCLUSIVE,
                            detail=f"{operator_id} did not apply cleanly: {note}",
                        )
                    )
                    continue
                run = run_property_pack(
                    dest,
                    property_id,
                    timeout_seconds=timeout_seconds,
                )
                if run.status is RunnerStatus.TEST_FAILURE:
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.PASS,
                            detail=f"{operator_id}: property {property_id} fails on the mutant",
                            failing_tests=run.failing_tests,
                        )
                    )
                elif run.status is RunnerStatus.PASS:
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.FAIL,
                            detail=f"{operator_id}: mutant SURVIVES the property test",
                        )
                    )
                else:
                    steps.append(
                        ProveStep(
                            name=f"P3:{operator_id}",
                            status=ProveStepStatus.INCONCLUSIVE,
                            detail=f"{operator_id}: property run inconclusive "
                            f"(status={run.status.value})",
                            failing_tests=run.failing_tests,
                        )
                    )
                run.cleanup()

    # ------------------------------------------------------------------ P4
    with _project_copy(after_path) as project:
        dest = project.destination

        if suite_path is not None:
            test_paths = [str(suite_path)]
            run_cwd = allowed
        else:
            test_paths = [str(AFTER_SUITE_PKG_DIR)]
            run_cwd = AFTER_SUITE_PKG_DIR

        config_path = _write_after_config(dest)
        run = run_fixed_pytest(
            dest,
            test_paths,
            timeout_seconds=timeout_seconds,
            cwd=run_cwd,
            pack_config_json=config_path,
        )
        if run.status is RunnerStatus.PASS:
            detail = "after-copy suite passes on after" + (
                " (custom suite)" if suite_path else " (bundled after_suite)"
            )
            steps.append(ProveStep("P4", ProveStepStatus.PASS, detail))
        elif run.status is RunnerStatus.TEST_FAILURE:
            detail = "after-copy suite fails on after" + (
                " (custom suite)" if suite_path else " (bundled after_suite)"
            )
            steps.append(
                ProveStep(
                    "P4",
                    ProveStepStatus.FAIL,
                    detail,
                    junit_failing_tests(run.junit_path),
                )
            )
        else:
            detail = (
                "after-copy suite inconclusive on after: "
                + f"status={run.status.value} error_type={run.error_type}"
            )
            steps.append(
                ProveStep(
                    "P4",
                    ProveStepStatus.INCONCLUSIVE,
                    detail,
                    junit_failing_tests(run.junit_path),
                )
            )
        run.cleanup()

    return ProveResult(
        scope_path=scope.scope_path,
        before=before_path,
        after=after_path,
        property_id=property_id,
        test=test_path,
        suite=suite_path,
        steps=tuple(steps),
    )


__all__ = [
    "ALL_PROPERTY_IDS",
    "PROPERTY_MUTANTS",
    "ProveResult",
    "ProveStep",
    "ProveStepStatus",
    "ProveVerdict",
    "prove",
]
