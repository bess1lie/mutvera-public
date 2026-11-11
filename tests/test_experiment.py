"""Execution tests for the Stage 7 experiment harness.

Uses only real internal reference suites; no external-agent results are
simulated and no model API is called.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from mutvera.experiment import discover_submissions, evaluate_submission, load_workspace

WORKSPACE = Path("experiments/webhook-tests")
REFERENCES = WORKSPACE / "references"


def _submissions_dir(tmp_path: Path, agent: str, run: int) -> Path:
    dst = tmp_path / "submissions" / agent / str(run)
    shutil.copytree(REFERENCES / agent / str(run), dst)
    return tmp_path / "submissions"


def test_reference_weak_valid_complete(tmp_path: Path) -> None:
    workspace = load_workspace(WORKSPACE / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is True
    assert result.baseline_status == "PASS"
    assert result.baseline_cases == 2
    assert result.completeness == "complete"
    assert result.real_applicable == 6
    assert result.killed == 0
    assert result.survived == 6
    assert result.invalid == 0
    assert result.ambiguous == 0
    assert result.timed_out == 0
    assert result.error == 0
    assert result.control_status == "CONTROL_SURVIVED"
    assert result.mutation_score == "0.0"
    assert result.surviving_operators == [
        "DEDUPE_DISABLE",
        "DEDUPE_NAMESPACE_OMIT",
        "SIG_BYPASS",
        "SIG_COMPARE_EQ",
        "TS_DISABLE",
        "TS_WIDEN",
    ]


def test_reference_strong_valid_complete(tmp_path: Path) -> None:
    workspace = load_workspace(WORKSPACE / "references")
    submissions = _submissions_dir(tmp_path, "reference-strong", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is True
    assert result.baseline_status == "PASS"
    assert result.baseline_cases == 10
    assert result.completeness == "complete"
    assert result.real_applicable == 6
    assert result.killed == 6
    assert result.survived == 0
    assert result.invalid == 0
    assert result.ambiguous == 0
    assert result.timed_out == 0
    assert result.error == 0
    assert result.control_status == "CONTROL_SURVIVED"
    assert result.mutation_score == "100.0"
    assert result.surviving_operators == []


def test_control_survived_both_references(tmp_path: Path) -> None:
    workspace = load_workspace(WORKSPACE / "references")
    for agent in ("reference-weak", "reference-strong"):
        submissions = _submissions_dir(tmp_path, agent, 1)
        records = discover_submissions(submissions, workspace, "reference")
        result = evaluate_submission(workspace, records[0])
        assert result.control_status == "CONTROL_SURVIVED", agent


def test_invalid_baseline_no_fabricated_score(tmp_path: Path) -> None:
    workspace = load_workspace(WORKSPACE / "references")
    dst = tmp_path / "submissions" / "failing-agent" / "1"
    shutil.copytree(REFERENCES / "reference-weak" / "1", dst)
    meta = json.loads((dst / "metadata.json").read_text(encoding="utf-8"))
    meta["agent"] = "failing-agent"
    meta["run"] = 1
    (dst / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    (dst / "tests" / "test_weak.py").write_text(
        "def test_always_fails():\n    assert False\n", encoding="utf-8"
    )
    records = discover_submissions(tmp_path / "submissions", workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is False
    assert result.baseline_status != "PASS"
    assert result.invalid_reason is not None
    assert result.mutation_score == "N/A"
    assert result.killed == 0
    assert result.survived == 0


def test_outcomes_record_per_operator(tmp_path: Path) -> None:
    workspace = load_workspace(WORKSPACE / "references")
    submissions = _submissions_dir(tmp_path, "reference-strong", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert set(result.outcomes.keys()) == {
        "CONTROL_NOOP",
        "DEDUPE_DISABLE",
        "DEDUPE_NAMESPACE_OMIT",
        "SIG_BYPASS",
        "SIG_COMPARE_EQ",
        "TS_DISABLE",
        "TS_WIDEN",
    }
    assert result.outcomes["CONTROL_NOOP"]["kind"] == "CONTROL_SURVIVED"
    for op in (
        "DEDUPE_DISABLE",
        "DEDUPE_NAMESPACE_OMIT",
        "SIG_BYPASS",
        "SIG_COMPARE_EQ",
        "TS_DISABLE",
        "TS_WIDEN",
    ):
        assert result.outcomes[op]["kind"] == "KILLED"
        assert result.outcomes[op]["failing_tests"]
