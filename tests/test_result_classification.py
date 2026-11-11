from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from mutvera.campaign import (
    REAL_OPERATOR_IDS,
    CampaignOutcome,
    CampaignOutcomeKind,
    CampaignResult,
    _classify_run,
    campaign_exit_code,
    format_mutation_score,
)
from mutvera.errors import RunnerError
from mutvera.pack_adapter import junit_failing_tests, normalize_property_id, property_test_name
from mutvera.runner import RunnerResult, RunnerStatus


def _result_stub(
    *,
    kinds: dict[str, CampaignOutcomeKind],
    score: Decimal | None = None,
) -> CampaignResult:
    """Build a CampaignResult with a PASS baseline and the given outcomes."""
    outcomes = []
    for op, kind in kinds.items():
        outcomes.append(
            CampaignOutcome(
                operator_id=op,
                role="role",
                file="app/x.py",
                function="f",
                kind=kind,
            )
        )
    baseline = RunnerResult(
        status=RunnerStatus.PASS,
        exit_code=0,
        duration_seconds=0.1,
        stdout="",
        stderr="",
        junit_path=Path("/tmp/junit.xml"),
        timed_out=False,
        error_type=None,
    )
    return CampaignResult(
        scope_path=Path("/tmp/scope.yaml"),
        project_root=Path("/tmp/proj"),
        baseline=baseline,
        baseline_cases=10,
        outcomes=tuple(outcomes),
        original_digest_before="abc",
        original_digest_after="abc",
    )


def test_classify_run_maps_outcomes() -> None:
    assert _classify_run(RunnerStatus.PASS, False) is CampaignOutcomeKind.SURVIVED
    assert _classify_run(RunnerStatus.TEST_FAILURE, False) is CampaignOutcomeKind.KILLED
    assert _classify_run(RunnerStatus.TIMEOUT, True) is CampaignOutcomeKind.TIMEOUT
    assert _classify_run(RunnerStatus.IMPORT_ERROR, False) is CampaignOutcomeKind.ERROR
    assert _classify_run(RunnerStatus.COLLECTION_ERROR, False) is CampaignOutcomeKind.ERROR
    assert _classify_run(RunnerStatus.RUNNER_ERROR, False) is CampaignOutcomeKind.ERROR


def test_exit_code_complete_all_killed() -> None:
    result = _result_stub(
        kinds={op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
        | {"CONTROL_NOOP": CampaignOutcomeKind.CONTROL_SURVIVED}
    )
    assert result.completeness
    assert result.real_survived == 0
    assert campaign_exit_code(result) == 0


def test_exit_code_survivors() -> None:
    kinds = {op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
    kinds["TS_WIDEN"] = CampaignOutcomeKind.SURVIVED
    kinds["CONTROL_NOOP"] = CampaignOutcomeKind.CONTROL_SURVIVED
    result = _result_stub(kinds=kinds)
    assert result.completeness
    assert result.real_survived == 1
    assert campaign_exit_code(result) == 1


def test_exit_code_timeout_marks_incomplete() -> None:
    kinds = {op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
    kinds["TS_WIDEN"] = CampaignOutcomeKind.TIMEOUT
    kinds["CONTROL_NOOP"] = CampaignOutcomeKind.CONTROL_SURVIVED
    result = _result_stub(kinds=kinds)
    assert not result.completeness
    assert result.timed_out == 1
    assert campaign_exit_code(result) == 3


def test_exit_code_runner_error_marks_incomplete() -> None:
    kinds = {op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
    kinds["DEDUPE_DISABLE"] = CampaignOutcomeKind.ERROR
    kinds["CONTROL_NOOP"] = CampaignOutcomeKind.CONTROL_SURVIVED
    result = _result_stub(kinds=kinds)
    assert not result.completeness
    assert campaign_exit_code(result) == 3


def test_exit_code_invalid_outcome_excluded_from_score() -> None:
    kinds = {op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
    kinds["TS_DISABLE"] = CampaignOutcomeKind.INVALID
    kinds["CONTROL_NOOP"] = CampaignOutcomeKind.CONTROL_SURVIVED
    result = _result_stub(kinds=kinds)
    assert result.real_applicable == 5
    assert result.invalid == 1
    assert result.mutation_score == Decimal("100")
    assert not result.completeness
    assert campaign_exit_code(result) == 3


def test_exit_code_control_killed_is_integrity_failure() -> None:
    kinds = {op: CampaignOutcomeKind.KILLED for op in REAL_OPERATOR_IDS}
    kinds["CONTROL_NOOP"] = CampaignOutcomeKind.CONTROL_KILLED
    result = _result_stub(kinds=kinds)
    assert not result.completeness
    assert result.control_status == "CONTROL_KILLED"
    assert campaign_exit_code(result) == 4


def test_format_mutation_score_na() -> None:
    assert format_mutation_score(None).startswith("N/A")


def test_format_mutation_score_rounding() -> None:
    score = format_mutation_score(Decimal("83.3333"))
    assert score == "83.3%"


def test_property_id_normalization() -> None:
    assert property_test_name("WH-SIG-001") == "wh_sig_001"
    assert property_test_name("wh-dedup-005") == "wh_dedup_005"
    with pytest.raises(RunnerError):
        normalize_property_id("WH-SIG-999")
    with pytest.raises(RunnerError):
        normalize_property_id("not-a-property")


def test_junit_failing_tests_parses(tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite>
  <testcase classname="tests.test_x" name="test_a"></testcase>
  <testcase classname="tests.test_x" name="test_b">
    <failure message="boom">trace</failure>
  </testcase>
  <testcase classname="tests.test_x" name="test_c"><error message="x">e</error></testcase>
</testsuite>
""",
        encoding="utf-8",
    )
    failing = junit_failing_tests(junit)
    assert failing == ("tests.test_x::test_b", "tests.test_x::test_c")


def test_junit_failing_tests_missing_file(tmp_path: Path) -> None:
    assert junit_failing_tests(tmp_path / "missing.xml") == ()
