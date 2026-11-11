"""Aggregation tests for the Stage 7 experiment harness.

Uses only real internal reference suites; no external-agent results are
simulated and no model API is called.
"""

from __future__ import annotations

from pathlib import Path

from mutvera.experiment import (
    SubmissionRecord,
    SubmissionResult,
    aggregate_agent,
    aggregate_agents,
)

WORKSPACE = Path("experiments/webhook-tests")
REFERENCES = WORKSPACE / "references"


def _record(agent: str, run: int, submission_type: str = "external_agent") -> SubmissionRecord:
    return SubmissionRecord(
        source_dir=REFERENCES / agent / str(run),
        agent=agent,
        run=run,
        submission_type=submission_type,
        model="unknown",
        model_version=None,
        date="2026-11-08",
        interface="cli",
        python_version="3.14.8",
        operating_system="linux",
        task_sha256="x" * 64,
        spec_sha256="x" * 64,
        application_sha256="x" * 64,
        notes="",
    )


def _result(
    agent: str,
    run: int,
    *,
    valid: bool = True,
    score: str = "100.0",
    complete: bool = True,
    surviving: list[str] | None = None,
    submission_type: str = "external_agent",
) -> SubmissionResult:
    return SubmissionResult(
        submission=_record(agent, run, submission_type=submission_type),
        valid=valid,
        baseline_status="PASS" if valid else "TEST_FAILURE",
        baseline_cases=2 if valid else 0,
        invalid_reason=None if valid else "baseline failed",
        mutation_score=score,
        completeness="complete" if complete else "incomplete",
        control_status="CONTROL_SURVIVED" if valid else None,
        real_applicable=6 if valid else 0,
        killed=6 if valid else 0,
        survived=0 if valid else 6,
        surviving_operators=list(surviving or []),
    )


def test_one_run_agent_group_incomplete() -> None:
    results = [_result("agent-a", 1)]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 1
    assert aggregate["valid_runs"] == 1
    assert aggregate["invalid_runs"] == 0
    assert aggregate["incomplete"] is True
    assert aggregate["mean_mutation_score"] == "100.0"
    assert aggregate["median_mutation_score"] == "100.0"
    assert aggregate["min_mutation_score"] == "100.0"
    assert aggregate["max_mutation_score"] == "100.0"


def test_two_run_agent_group_incomplete() -> None:
    results = [_result("agent-a", 1), _result("agent-a", 2, score="50.0")]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 2
    assert aggregate["valid_runs"] == 2
    assert aggregate["incomplete"] is True
    assert aggregate["mean_mutation_score"] == "75.0"
    assert aggregate["median_mutation_score"] == "75.0"


def test_three_run_agent_group_complete() -> None:
    results = [
        _result("agent-a", 1, score="100.0"),
        _result("agent-a", 2, score="50.0"),
        _result("agent-a", 3, score="0.0"),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 3
    assert aggregate["valid_runs"] == 3
    assert aggregate["incomplete"] is False
    assert aggregate["mean_mutation_score"] == "50.0"
    assert aggregate["median_mutation_score"] == "50.0"
    assert aggregate["min_mutation_score"] == "0.0"
    assert aggregate["max_mutation_score"] == "100.0"


def test_invalid_runs_not_treated_as_zero() -> None:
    results = [
        _result("agent-a", 1, valid=False, score="N/A", complete=False),
        _result("agent-a", 2, score="100.0"),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 2
    assert aggregate["valid_runs"] == 1
    assert aggregate["invalid_runs"] == 1
    # Mean computed only over valid runs, not 50.0 (which would be (0+100)/2).
    assert aggregate["mean_mutation_score"] == "100.0"
    assert aggregate["median_mutation_score"] == "100.0"


def test_invalid_submission_aggregation() -> None:
    results = [
        _result("agent-a", 1, valid=False, score="N/A", complete=False, surviving=[]),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["valid_runs"] == 0
    assert aggregate["invalid_runs"] == 1
    assert aggregate["mean_mutation_score"] == "N/A"
    assert aggregate["median_mutation_score"] == "N/A"
    assert aggregate["min_mutation_score"] == "N/A"
    assert aggregate["max_mutation_score"] == "N/A"


def test_common_surviving_operators() -> None:
    results = [
        _result("agent-a", 1, surviving=["SIG_BYPASS", "TS_DISABLE"]),
        _result("agent-a", 2, surviving=["SIG_BYPASS"]),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["common_surviving_operators"] == [
        "SIG_BYPASS (2)",
        "TS_DISABLE (1)",
    ]


def test_stable_result_ordering() -> None:
    results = [
        _result("zeta", 2),
        _result("alpha", 1),
        _result("zeta", 1),
        _result("alpha", 2),
    ]
    aggregates = aggregate_agents(results)
    agents = [a["agent"] for a in aggregates]
    assert agents == ["alpha", "zeta"]
    # Within an agent, runs sorted ascending.
    alpha_runs = [r.submission.run for r in results if r.submission.agent == "alpha"]
    assert alpha_runs == sorted(alpha_runs)


def test_aggregate_agents_multiple() -> None:
    results = [
        _result("agent-b", 1, score="0.0"),
        _result("agent-a", 1, score="100.0"),
    ]
    aggregates = aggregate_agents(results)
    assert [a["agent"] for a in aggregates] == ["agent-a", "agent-b"]
    assert aggregates[0]["max_mutation_score"] == "100.0"
    assert aggregates[1]["max_mutation_score"] == "0.0"


def test_decimal_median_even_count() -> None:
    results = [_result("agent-a", i, score=f"{i * 25}.0") for i in range(1, 5)]
    aggregate = aggregate_agent("agent-a", results)
    # scores: 25.0, 50.0, 75.0, 100.0 -> median = (50+75)/2 = 62.5
    assert aggregate["median_mutation_score"] == "62.5"
    assert aggregate["mean_mutation_score"] == "62.5"


def test_reference_excluded_from_external_aggregates() -> None:
    reference_result = _result("reference-strong", 1, submission_type="reference", score="100.0")
    external_result = _result("agent-a", 1, submission_type="external_agent", score="50.0")
    results = [reference_result, external_result]
    aggregates = aggregate_agents(results)
    assert [a["agent"] for a in aggregates] == ["agent-a"]
    assert aggregates[0]["max_mutation_score"] == "50.0"


def test_no_external_submissions_state() -> None:
    results = [
        _result("reference-weak", 1, submission_type="reference", score="0.0"),
        _result("reference-strong", 1, submission_type="reference", score="100.0"),
    ]
    aggregates = aggregate_agents(results)
    assert aggregates == []


def test_invalid_external_visible_but_excluded_from_average() -> None:
    results = [
        _result("agent-a", 1, valid=False, score="N/A", complete=False),
        _result("agent-a", 2, score="100.0"),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 2
    assert aggregate["valid_runs"] == 1
    assert aggregate["invalid_runs"] == 1
    assert aggregate["mean_mutation_score"] == "100.0"


def test_external_agent_fewer_than_three_runs_incomplete() -> None:
    results = [
        _result("agent-a", 1, score="100.0"),
        _result("agent-a", 2, score="0.0"),
    ]
    aggregate = aggregate_agent("agent-a", results)
    assert aggregate["requested_runs"] == 2
    assert aggregate["incomplete"] is True
    assert aggregate["mean_mutation_score"] == "50.0"


def test_stable_separation_of_reference_and_external() -> None:
    results = [
        _result("reference-weak", 1, submission_type="reference", score="0.0"),
        _result("agent-zeta", 2, submission_type="external_agent", score="100.0"),
        _result("reference-strong", 1, submission_type="reference", score="100.0"),
        _result("agent-alpha", 1, submission_type="external_agent", score="50.0"),
    ]
    aggregates = aggregate_agents(results)
    agents = [a["agent"] for a in aggregates]
    assert agents == ["agent-alpha", "agent-zeta"]
