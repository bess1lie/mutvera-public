"""Benchmark harness for evaluating AI-generated security test suites.

This module evaluates independently produced pytest suites against a fixed
synthetic application. It reuses the existing scope, copy and runner
infrastructure. Invalid submissions are recorded, never silently dropped.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from mutvera import PROJECT_NAME, __version__
from mutvera.campaign import (
    CONTROL_OPERATOR_ID,
    CampaignBaselineError,
    CampaignOutcomeKind,
    run_campaign_on_project,
)
from mutvera.errors import ExperimentError, ProofixError
from mutvera.project import copy_project
from mutvera.runner import run_fixed_pytest
from mutvera.scope import ValidatedScope, load_scope
from mutvera.tempdir import TempDirToken

SCHEMA_VERSION = "1.0.0"
TASK_NAME = "TASK.md"
SPEC_NAME = "SPEC.md"
HASHES_NAME = "HASHES.json"
APP_DIR_NAME = "app_under_test"
SUBMISSIONS_DIRNAME = "submissions"
REFERENCE_DIRNAME = "references"
RESULTS_JSON = "results.json"
RESULTS_MD = "RESULTS.md"
TESTS_DIRNAME = "tests"
METADATA_FILENAME = "metadata.json"
FORBIDDEN_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".ruff_cache"})

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in FORBIDDEN_DIRS for part in relative.parts):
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


def _junit_failing(junit_path: Path) -> tuple[str, ...]:
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        return ()
    failing: list[str] = []
    for testcase in tree.iter("testcase"):
        if testcase.find("failure") is not None or testcase.find("error") is not None:
            name = testcase.get("name", "")
            classname = testcase.get("classname", "")
            failing.append(f"{classname}::{name}" if classname else name)
    return tuple(sorted(failing))


@dataclass(frozen=True)
class SubmissionRecord:
    source_dir: Path
    agent: str
    run: int
    submission_type: str
    model: str
    model_version: str | None
    date: str
    interface: str
    python_version: str
    operating_system: str
    task_sha256: str
    spec_sha256: str
    application_sha256: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        tests = sorted(
            path.relative_to(self.source_dir).as_posix()
            for path in (self.source_dir / TESTS_DIRNAME).rglob("*.py")
        )
        return {
            "agent": self.agent,
            "run": self.run,
            "submission_type": self.submission_type,
            "model": self.model,
            "model_version": self.model_version,
            "date": self.date,
            "interface": self.interface,
            "python_version": self.python_version,
            "operating_system": self.operating_system,
            "task_sha256": self.task_sha256,
            "spec_sha256": self.spec_sha256,
            "application_sha256": self.application_sha256,
            "notes": self.notes,
            "tests": tests,
        }


@dataclass
class SubmissionResult:
    submission: SubmissionRecord
    valid: bool | None = None
    baseline_status: str | None = None
    baseline_cases: int = 0
    invalid_reason: str | None = None
    outcomes: dict[str, Any] = field(default_factory=dict)
    real_applicable: int = 0
    killed: int = 0
    survived: int = 0
    invalid: int = 0
    ambiguous: int = 0
    timed_out: int = 0
    error: int = 0
    control_status: str | None = None
    mutation_score: str = "N/A"
    completeness: str = "incomplete"
    surviving_operators: list[str] = field(default_factory=list)
    failing_tests: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "submission": self.submission.to_dict(),
            "valid": self.valid,
            "baseline_status": self.baseline_status,
            "baseline_cases": self.baseline_cases,
            "invalid_reason": self.invalid_reason,
            "mutation_score": self.mutation_score,
            "completeness": self.completeness,
            "control_status": self.control_status,
            "real_applicable": self.real_applicable,
            "killed": self.killed,
            "survived": self.survived,
            "invalid": self.invalid,
            "ambiguous": self.ambiguous,
            "timeout": self.timed_out,
            "error": self.error,
            "surviving_operators": list(self.surviving_operators),
            "outcomes": self.outcomes,
        }


@dataclass(frozen=True)
class Workspace:
    root: Path
    application_dir: Path
    task_path: Path
    spec_path: Path
    hashes: dict[str, str]


def _load_metadata(submission_dir: Path) -> dict[str, Any]:
    metadata_path = submission_dir / METADATA_FILENAME
    try:
        raw = metadata_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ExperimentError(f"metadata file missing: {metadata_path}") from exc
    except OSError as exc:
        raise ExperimentError(f"metadata file unreadable: {exc}") from exc

    try:
        data: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ExperimentError(f"metadata is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ExperimentError("metadata must be a JSON object")

    agent = data.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        raise ExperimentError("metadata.agent must be a non-empty string")

    run = data.get("run")
    if not isinstance(run, int) or isinstance(run, bool) or run < 1:
        raise ExperimentError("metadata.run must be an integer >= 1")

    for key in ("task_sha256", "spec_sha256", "application_sha256"):
        value = data.get(key)
        if not isinstance(value, str) or _HEX64_RE.fullmatch(value) is None:
            raise ExperimentError(f"metadata.{key} must be a 64-character lower hex string")

    for key in ("model", "date", "interface", "python_version", "operating_system", "notes"):
        value = data.get(key)
        if value is not None and not isinstance(value, str):
            raise ExperimentError(f"metadata.{key} must be a string or null")

    model_version = data.get("model_version")
    if model_version is not None and not isinstance(model_version, str):
        raise ExperimentError("metadata.model_version must be a string or null")

    return {
        "agent": agent,
        "run": run,
        "model": data.get("model") or "unknown",
        "model_version": model_version,
        "date": data.get("date") or "unknown",
        "interface": data.get("interface") or "unknown",
        "python_version": data.get("python_version") or "unknown",
        "operating_system": data.get("operating_system") or "unknown",
        "task_sha256": data["task_sha256"],
        "spec_sha256": data["spec_sha256"],
        "application_sha256": data["application_sha256"],
        "notes": data.get("notes") or "",
    }


def _load_hashes(workspace_root: Path) -> dict[str, str]:
    hashes_file = workspace_root / HASHES_NAME
    if not hashes_file.is_file():
        raise ExperimentError(f"benchmark hashes file missing: {hashes_file}")

    data = json.loads(hashes_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ExperimentError(f"{HASHES_NAME} must be a JSON object")

    for key in ("task_sha256", "spec_sha256", "application_sha256"):
        value = data.get(key)
        if not isinstance(value, str) or _HEX64_RE.fullmatch(value) is None:
            raise ExperimentError(f"{HASHES_NAME}.{key} must be a 64-character lower hex string")
    return dict(data)


def load_workspace(submissions_dir: Path) -> Workspace:
    try:
        submitted = submissions_dir.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ExperimentError(f"submissions directory does not exist: {submissions_dir}") from exc
    except (OSError, RuntimeError) as exc:
        raise ExperimentError(
            f"submissions directory cannot be resolved safely: {submissions_dir} ({exc})"
        ) from exc
    if not submitted.is_dir():
        raise ExperimentError(f"submissions path must be a directory: {submitted}")

    candidates = [submitted.parent, submitted.parent.parent]
    root = None
    app_dir = None
    for candidate in candidates:
        cand_app = candidate / APP_DIR_NAME
        cand_hashes = candidate / HASHES_NAME
        if cand_app.is_dir() and cand_hashes.is_file():
            root = candidate
            app_dir = cand_app
            break
    if root is None or app_dir is None:
        raise ExperimentError(
            f"workspace near {submissions_dir} does not look like a benchmark workspace "
            f"(expected {APP_DIR_NAME}/ and {HASHES_NAME} in {submissions_dir.parent} or "
            f"{submissions_dir.parent.parent})"
        )

    task = root / TASK_NAME
    spec = root / SPEC_NAME
    hashes = _load_hashes(root)
    for path in (task, spec):
        if not path.is_file():
            raise ExperimentError(f"benchmark file missing: {path}")

    actual_task = hashlib.sha256(task.read_bytes()).hexdigest()
    actual_spec = hashlib.sha256(spec.read_bytes()).hexdigest()
    actual_app = _tree_digest(app_dir)

    if actual_task != hashes["task_sha256"]:
        raise ExperimentError(
            f"{TASK_NAME} hash does not match {HASHES_NAME}: "
            f"expected {hashes['task_sha256']}, got {actual_task}"
        )
    if actual_spec != hashes["spec_sha256"]:
        raise ExperimentError(
            f"{SPEC_NAME} hash does not match {HASHES_NAME}: "
            f"expected {hashes['spec_sha256']}, got {actual_spec}"
        )
    if actual_app != hashes["application_sha256"]:
        raise ExperimentError(
            f"{APP_DIR_NAME} hash does not match {HASHES_NAME}: "
            f"expected {hashes['application_sha256']}, got {actual_app}"
        )

    return Workspace(
        root=root,
        application_dir=app_dir,
        task_path=task,
        spec_path=spec,
        hashes=hashes,
    )


def _parse_submission_dir(
    workspace: Workspace, submission_dir: Path, submission_type: str
) -> SubmissionRecord:
    metadata = _load_metadata(submission_dir)
    if metadata["task_sha256"] != workspace.hashes["task_sha256"]:
        raise ExperimentError(
            f"{submission_dir}: task_sha256 {metadata['task_sha256']!r} "
            f"does not match workspace {workspace.hashes['task_sha256']!r}"
        )
    if metadata["spec_sha256"] != workspace.hashes["spec_sha256"]:
        raise ExperimentError(
            f"{submission_dir}: spec_sha256 {metadata['spec_sha256']!r} "
            f"does not match workspace {workspace.hashes['spec_sha256']!r}"
        )
    if metadata["application_sha256"] != workspace.hashes["application_sha256"]:
        raise ExperimentError(
            f"{submission_dir}: application_sha256 {metadata['application_sha256']!r} "
            f"does not match workspace {workspace.hashes['application_sha256']!r}"
        )

    agent_name = submission_dir.parent.name
    if metadata["agent"] != agent_name:
        raise ExperimentError(
            f"{submission_dir}: metadata.agent {metadata['agent']!r} "
            f"does not match agent directory {agent_name!r}"
        )

    try:
        run_number = int(submission_dir.name)
    except ValueError as exc:
        raise ExperimentError(
            f"{submission_dir}: run directory {submission_dir.name!r} must be an integer"
        ) from exc
    if run_number != metadata["run"]:
        raise ExperimentError(
            f"{submission_dir}: metadata.run={metadata['run']} does not "
            f"match directory {run_number}"
        )

    tests_dir = submission_dir / TESTS_DIRNAME
    if not tests_dir.is_dir():
        raise ExperimentError(f"{submission_dir}: tests/ directory is missing")
    test_files = list(tests_dir.rglob("*.py"))
    if not test_files:
        raise ExperimentError(f"{submission_dir}: tests/ contains no .py files")

    return SubmissionRecord(
        source_dir=submission_dir,
        agent=metadata["agent"],
        run=metadata["run"],
        submission_type=submission_type,
        model=metadata["model"],
        model_version=metadata["model_version"],
        date=metadata["date"],
        interface=metadata["interface"],
        python_version=metadata["python_version"],
        operating_system=metadata["operating_system"],
        task_sha256=metadata["task_sha256"],
        spec_sha256=metadata["spec_sha256"],
        application_sha256=metadata["application_sha256"],
        notes=metadata["notes"],
    )


def discover_submissions(
    submissions_dir: Path, workspace: Workspace, submission_type: str
) -> list[SubmissionRecord]:
    records: list[SubmissionRecord] = []
    if not submissions_dir.is_dir():
        raise ExperimentError(f"submissions directory does not exist: {submissions_dir}")

    for agent_dir in sorted(submissions_dir.iterdir()):
        if not agent_dir.is_dir() or agent_dir.name.startswith((".", "__")):
            continue
        for run_dir in sorted(agent_dir.iterdir()):
            if not run_dir.is_dir() or run_dir.name.startswith((".", "__")):
                continue
            records.append(_parse_submission_dir(workspace, run_dir, submission_type))

    records.sort(key=lambda rec: (rec.agent, rec.run))
    seen: set[tuple[str, int, str]] = set()
    for record in records:
        key = (record.agent, record.run, record.submission_type)
        if key in seen:
            raise ExperimentError(
                f"duplicate submission: agent={record.agent!r} run={record.run} "
                f"type={record.submission_type!r}"
            )
        seen.add(key)

    if records:
        return records

    raise ExperimentError(f"no submissions discovered in directory: {submissions_dir}")


def _inject_tests(submission_dir: Path, project_root: Path) -> Path:
    tests_dir = submission_dir / TESTS_DIRNAME
    destination = project_root / TESTS_DIRNAME
    if destination.exists():
        raise ExperimentError(f"injected tests directory already exists: {destination}")

    project_root_resolved = project_root.resolve()

    def _write(relative: Path, source_bytes: bytes) -> None:
        dst = destination / relative
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(source_bytes)

    destination.mkdir(parents=True)
    combined_src = tests_dir.resolve()
    for src in tests_dir.rglob("*"):
        relative = src.relative_to(tests_dir)
        if src.is_symlink():
            real = Path(os.path.realpath(src))
            if real != project_root_resolved and not real.is_relative_to(project_root_resolved):
                raise ExperimentError(f"submitted file escapes through a symlink: {src} -> {real}")
            _write(relative, real.read_bytes())
            continue
        if src.is_file():
            _write(relative, src.read_bytes())

    return combined_src


def evaluate_submission(
    workspace: Workspace,
    record: SubmissionRecord,
    timeout_seconds: int = 60,
) -> SubmissionResult:
    result = SubmissionResult(submission=record)

    token = TempDirToken("mutvera-experiment-")
    try:
        project_dir = token.directory / "project"
        copy_project(workspace.application_dir, project_dir, max_copy_mb=50)
        _inject_tests(record.source_dir, project_dir)

        try:
            scope = _build_experiment_scope(
                project_root=project_dir,
                workspace_root=workspace.root,
                timeout_seconds=timeout_seconds,
            )
        except ExperimentError as exc:
            result.valid = False
            result.invalid_reason = f"scope validation failed: {exc}"
            baseline = run_fixed_pytest(
                project_dir, [TESTS_DIRNAME], timeout_seconds=timeout_seconds
            )
            result.baseline_status = baseline.status.value
            result.baseline_cases = _junit_cases(baseline.junit_path)
            baseline.cleanup()
            return result

        try:
            campaign = run_campaign_on_project(scope, project_dir, [TESTS_DIRNAME])
        except CampaignBaselineError as exc:
            result.valid = False
            result.invalid_reason = f"baseline did not pass: {exc}"
            result.baseline_status = exc.status.value
            result.baseline_cases = exc.baseline_cases
            return result

        result.valid = True
        result.baseline_status = "PASS"
        result.baseline_cases = campaign.baseline_cases

        result.real_applicable = campaign.real_applicable
        result.killed = campaign.real_killed
        result.survived = campaign.real_survived
        result.invalid = campaign.invalid
        result.ambiguous = campaign.ambiguous
        result.timed_out = campaign.timed_out
        result.error = campaign.errored
        result.control_status = campaign.control_status
        result.completeness = "complete" if campaign.completeness else "incomplete"

        score = campaign.mutation_score
        result.mutation_score = "N/A" if score is None else f"{score.quantize(Decimal('0.1'))}"

        outcomes: dict[str, Any] = {}
        surviving: list[str] = []
        all_failing: list[str] = []
        for outcome in campaign.outcomes:
            outcomes[outcome.operator_id] = {
                "kind": outcome.kind.value,
                "failing_tests": list(outcome.failing_tests),
            }
            all_failing.extend(outcome.failing_tests)
            if (
                outcome.operator_id != CONTROL_OPERATOR_ID
                and outcome.kind.value == CampaignOutcomeKind.SURVIVED.value
            ):
                surviving.append(outcome.operator_id)
        result.outcomes = outcomes
        result.surviving_operators = sorted(surviving)
        result.failing_tests = sorted(set(all_failing))
    finally:
        token.cleanup()

    return result


def _build_experiment_scope(
    project_root: Path,
    workspace_root: Path,
    timeout_seconds: int = 60,
) -> ValidatedScope:
    scope_token = TempDirToken("mutvera-exp-scope-")
    try:
        scope_path = scope_token.directory / "mutvera.yaml"
        scope = {
            "version": 1,
            "authorization": {"approved": True, "owner": "proofix benchmark"},
            "project": {
                "root": str(project_root.resolve()),
                # The injected copy lives under a temp dir outside the
                # workspace; the allowed root must contain it. The outer
                # TempDirToken owns the parent until evaluation completes.
                "allowed_root": str(project_root.parent.resolve()),
                "project_id": "mutvera-experiment-app",
            },
            "roles": {
                "signature_verifier": "app/security.py::verify_signature",
                "timestamp_check": "app/security.py::check_timestamp",
                "dedupe_claim": "app/store.py::claim_event",
                "dedupe_key": "app/store.py::make_dedupe_key",
            },
            "execution": {"timeout_seconds": timeout_seconds, "max_copy_mb": 50},
        }
        scope_path.write_text(yaml.safe_dump(scope), encoding="utf-8")
        return load_scope(scope_path)
    finally:
        scope_token.cleanup()


def _external_results(results: Sequence[SubmissionResult]) -> list[SubmissionResult]:
    return [r for r in results if r.submission.submission_type == "external_agent"]


def _reference_results(results: Sequence[SubmissionResult]) -> list[SubmissionResult]:
    return [r for r in results if r.submission.submission_type == "reference"]


def aggregate_agent(agent: str, results: Sequence[SubmissionResult]) -> dict[str, Any]:
    agent_results = [r for r in results if r.submission.agent == agent]
    agent_results.sort(key=lambda r: r.submission.run)
    valid_runs = [r for r in agent_results if r.valid]

    def _score(r: SubmissionResult) -> Decimal:
        if r.mutation_score == "N/A":
            return Decimal(0)
        return Decimal(r.mutation_score)

    scores = sorted(_score(r) for r in valid_runs)
    count = len(scores)
    mean_value = "N/A"
    median_value = "N/A"
    min_value = "N/A"
    max_value = "N/A"
    if count:
        mean_dec = sum(scores) / Decimal(count)
        mid = count // 2
        median_dec = scores[mid] if count % 2 else (scores[mid - 1] + scores[mid]) / Decimal(2)
        mean_value = str(mean_dec.quantize(Decimal("0.1")))
        median_value = str(median_dec.quantize(Decimal("0.1")))
        min_value = str(min(scores).quantize(Decimal("0.1")))
        max_value = str(max(scores).quantize(Decimal("0.1")))

    counter = Counter(op for r in valid_runs for op in r.surviving_operators)
    common = sorted(f"{op} ({counter[op]})" for op in counter)

    return {
        "agent": agent,
        "requested_runs": len(agent_results),
        "valid_runs": len(valid_runs),
        "invalid_runs": len(agent_results) - len(valid_runs),
        "mean_mutation_score": mean_value,
        "median_mutation_score": median_value,
        "min_mutation_score": min_value,
        "max_mutation_score": max_value,
        "incomplete_campaigns": sum(1 for r in valid_runs if r.completeness != "complete"),
        "common_surviving_operators": common,
        "incomplete": len(agent_results) < 3,
    }


def aggregate_agents(results: Sequence[SubmissionResult]) -> list[dict[str, Any]]:
    """Aggregate only external_agent submissions; references are excluded."""
    external = _external_results(results)
    agents = sorted({r.submission.agent for r in external})
    return [aggregate_agent(agent, external) for agent in agents]


def build_summary(results: Sequence[SubmissionResult]) -> dict[str, Any]:
    return {
        "total_submissions": len(results),
        "valid_submissions": sum(1 for r in results if r.valid is True),
        "external_agent_submissions": len(_external_results(results)),
        "reference_submissions": len(_reference_results(results)),
        "external_agents": aggregate_agents(results),
    }


def write_results_json(out_dir: Path, results: Sequence[SubmissionResult]) -> Path:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_name": PROJECT_NAME,
        "tool_version": __version__,
        "submissions": [r.to_dict() for r in results],
        "summary": build_summary(results),
    }
    target = out_dir / RESULTS_JSON
    target.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def render_results_md(results: Sequence[SubmissionResult]) -> str:
    summary = build_summary(results)
    lines: list[str] = [
        "# Benchmark results",
        "",
        f"- Tool: {PROJECT_NAME} {__version__}",
        f"- Schema version: {SCHEMA_VERSION}",
        f"- Total submissions: {summary['total_submissions']}",
        f"- Valid submissions: {summary['valid_submissions']}",
        f"- External AI agent submissions: {summary['external_agent_submissions']}",
        f"- Reference calibration submissions: {summary['reference_submissions']}",
        "",
        ("This is an exploratory case study. It does not claim general model superiority."),
        "",
    ]

    # Reference Calibration section
    lines.append("## Reference Calibration")
    reference_results = _reference_results(results)
    if reference_results:
        lines.append("")
        lines.append(
            "| Agent | Run | Type | Valid | Score | Complete | Control | Surviving real mutants |"
        )
        lines.append("|---|---|---|---|---|---|---|---|")
        for result in sorted(
            reference_results, key=lambda r: (r.submission.agent, r.submission.run)
        ):
            surviving = ", ".join(result.surviving_operators) if result.surviving_operators else "-"
            lines.append(
                f"| {result.submission.agent} | {result.submission.run} "
                f"| {result.submission.submission_type} "
                f"| {'yes' if result.valid else 'no'} "
                f"| {result.mutation_score} "
                f"| {result.completeness} "
                f"| {result.control_status or 'unknown'} "
                f"| {surviving} |"
            )
    else:
        lines.append("- No reference calibration submissions found.")
    lines.append("")

    # External AI Agent Results section
    lines.append("## External AI Agent Results")
    external_results = _external_results(results)
    if not external_results:
        lines.append("No external AI agent submissions have been evaluated yet.")
        lines.append("")
        return "\n".join(lines) + "\n"

    lines.append("")
    lines.append("| Agent | Run | Valid | Score | Complete | Control | Surviving real mutants |")
    lines.append("|---|---|---|---|---|---|---|")

    for result in sorted(external_results, key=lambda r: (r.submission.agent, r.submission.run)):
        surviving = ", ".join(result.surviving_operators) if result.surviving_operators else "-"
        lines.append(
            f"| {result.submission.agent} | {result.submission.run} "
            f"| {'yes' if result.valid else 'no'} "
            f"| {result.mutation_score} "
            f"| {result.completeness} "
            f"| {result.control_status or 'unknown'} "
            f"| {surviving} |"
        )

    lines.append("")
    lines.append("### External agent aggregates")
    for agent in summary["external_agents"]:
        label = agent["agent"]
        if agent["incomplete"]:
            label += " (INCOMPLETE)"
        lines.append(f"#### {label}")
        lines.append(f"- Valid runs: {agent['valid_runs']} / {agent['requested_runs']}")
        if agent["valid_runs"] == 0:
            lines.append("- Mutation score: n/a (no valid runs)")
            lines.append("")
            continue
        lines.append(f"- Mean mutation score: {agent['mean_mutation_score']}")
        lines.append(f"- Median mutation score: {agent['median_mutation_score']}")
        lines.append(f"- Min mutation score: {agent['min_mutation_score']}")
        lines.append(f"- Max mutation score: {agent['max_mutation_score']}")
        lines.append(f"- Incomplete campaigns: {agent['incomplete_campaigns']}")
        common = agent["common_surviving_operators"]
        lines.append(f"- Common surviving operators: {', '.join(common) if common else 'none'}")
        lines.append("")

    return "\n".join(lines) + "\n"


def write_results_md(out_dir: Path, results: Sequence[SubmissionResult]) -> Path:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / RESULTS_MD
    target.write_text(render_results_md(results), encoding="utf-8")
    return target


def run_experiment(
    submissions_dir: Path,
    scope_path: Path,
    out_dir: Path,
) -> tuple[list[SubmissionResult], dict[str, Path]]:
    try:
        scope = load_scope(scope_path)
    except ProofixError as exc:
        raise ExperimentError(f"scope is invalid: {exc}") from exc

    workspace = load_workspace(submissions_dir)
    submission_type = (
        "reference"
        if submissions_dir.resolve() == (workspace.root / REFERENCE_DIRNAME).resolve()
        else "external_agent"
    )
    records = discover_submissions(submissions_dir.resolve(strict=True), workspace, submission_type)

    results: list[SubmissionResult] = []
    for record in records:
        results.append(
            evaluate_submission(
                workspace,
                record,
                timeout_seconds=scope.timeout_seconds,
            )
        )

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    return results, {
        "json": write_results_json(out_dir, results),
        "markdown": write_results_md(out_dir, results),
    }
