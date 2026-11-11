"""Unit tests for failure evidence extraction (Stage 3.6).

Evidence is an observable fact layer, not a verdict: no test in this file
asserts (or should assert) that the mutated defect was discovered.
"""

from __future__ import annotations

import sqlite3
import textwrap
from pathlib import Path

import pytest

from mutvera import storage
from mutvera.campaign import CampaignOutcomeKind, run_campaign
from mutvera.pack_adapter import (
    ASSERTION_FAILURE,
    EXCEPTION,
    UNKNOWN,
    FailureEvidence,
    failure_evidence_from_dict,
    failure_evidence_list_from_json,
    junit_failing_tests,
    junit_failure_evidence,
)
from mutvera.reporting.html_writer import render_html
from mutvera.reporting.json_writer import _outcome_dict
from mutvera.reporting.markdown_writer import render_markdown
from mutvera.reporting.models import (
    AuditSuiteReport,
    CampaignOutcomeReport,
    ProjectRef,
    ScopeSummary,
)
from mutvera.scope import load_scope
from tests.test_campaign import STRONG_SUITE, _make_project, _write_scope


def _write_junit(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(textwrap.dedent(content).lstrip(), encoding="utf-8")
    return path


def _single_failure_junit(
    message: str | None, text: str | None, *, node_name: str = "test_x"
) -> str:
    message_attr = f' message="{message}"' if message is not None else ""
    body = text if text is not None else ""
    return f"""\
    <?xml version="1.0"?>
    <testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">
        <testcase classname="tests.test_mod" name="{node_name}" time="0.001">
            <failure{message_attr}>{body}</failure>
        </testcase>
    </testsuite>
    """


def test_assertion_failure_detected(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(
            "assert (2 + 2) == 5",
            "&gt;       assert (2 + 2) == 5\n\n"
            "E       AssertionError: assert (2 + 2) == 5\n\n"
            "tests/test_x.py:2: AssertionError",
        ),
    )
    evidence = junit_failure_evidence(junit)

    assert [item.test_node_id for item in evidence] == ["tests.test_mod::test_x"]
    assert evidence[0].kind == ASSERTION_FAILURE
    assert evidence[0].source == "junit_failure"
    assert evidence[0].message is not None and "assert (2 + 2) == 5" in evidence[0].message


def test_runtime_error_in_test_is_not_assertion(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(
            "RuntimeError: dedupe violated",
            'def test_x():\n&gt;   raise RuntimeError("dedupe violated")\n\n'
            "E       RuntimeError: dedupe violated\n\n"
            "tests/test_x.py:3: RuntimeError",
        ),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].kind == EXCEPTION
    assert evidence[0].kind != ASSERTION_FAILURE
    assert evidence[0].source == "junit_failure"


def test_error_element_is_exception_with_error_source(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="1" failures="0" skipped="0" tests="1">
            <testcase classname="tests.fixtures"
                       name="test_setup" time="0.001">
                <error message="failed on setup with &quot;RuntimeError: fixture
                       exploded&quot;">@pytest.fixture
    def broken():
        raise RuntimeError("fixture exploded")
E       RuntimeError: fixture exploded

conftest.py:5: RuntimeError</error>
            </testcase>
        </testsuite>
        """,
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].kind == EXCEPTION
    assert evidence[0].source == "junit_error"
    assert evidence[0].message is not None
    assert "fixture exploded" in evidence[0].message


def test_teardown_error_is_exception(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="1" failures="0" skipped="0" tests="1">
            <testcase classname="tests.mod" name="test_teardown" time="0.001">
                <error message="failed on teardown with &quot;RuntimeError: teardown
                       exploded&quot;">conftest.py:10: RuntimeError</error>
            </testcase>
        </testsuite>
        """,
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].kind == EXCEPTION
    assert evidence[0].source == "junit_error"


def test_multiple_failing_tests_sorted_and_complete(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="1" failures="2" skipped="0" tests="4">
            <testcase classname="tests.mod" name="test_zeta" time="0.001">
                <failure message="assert 1 == 2">E       assert 1 == 2

tests/test_mod.py:10: AssertionError</failure>
            </testcase>
            <testcase classname="tests.mod" name="test_alpha" time="0.001">
                <failure message="RuntimeError: boom">E       RuntimeError: boom

tests/test_mod.py:20: RuntimeError</failure>
            </testcase>
            <testcase classname="tests.mod" name="test_beta" time="0.001">
                <error message="failed on setup">setup exploded</error>
            </testcase>
            <testcase classname="tests.mod" name="test_ok" time="0.001" />
        </testsuite>
        """,
    )
    evidence = junit_failure_evidence(junit)

    assert [item.test_node_id for item in evidence] == [
        "tests.mod::test_alpha",
        "tests.mod::test_beta",
        "tests.mod::test_zeta",
    ]
    kinds = {item.test_node_id: item.kind for item in evidence}
    assert kinds["tests.mod::test_zeta"] == ASSERTION_FAILURE
    assert kinds["tests.mod::test_alpha"] == EXCEPTION
    assert kinds["tests.mod::test_beta"] == EXCEPTION
    assert junit_failing_tests(junit) == (
        "tests.mod::test_alpha",
        "tests.mod::test_beta",
        "tests.mod::test_zeta",
    )


def test_missing_message_yields_unknown(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">
            <testcase classname="tests.mod" name="test_no_message" time="0.001">
                <failure></failure>
            </testcase>
        </testsuite>
        """,
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].kind == UNKNOWN
    assert evidence[0].message is None


def test_whitespace_only_message_yields_unknown(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit("   ", "   \n   "),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].kind == UNKNOWN
    assert evidence[0].message is None


def test_corrupt_junit_yields_empty_never_raises(tmp_path: Path) -> None:
    path = _write_junit(tmp_path, "<testsuite><testcase")
    assert junit_failure_evidence(path) == ()
    assert junit_failing_tests(path) == ()


def test_missing_junit_yields_empty_never_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.xml"
    assert junit_failure_evidence(missing) == ()
    assert junit_failing_tests(missing) == ()


def test_secret_in_message_is_redacted(tmp_path: Path) -> None:
    secret = "ghp_" + "x" * 40
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(
            f"assert token == {secret}",
            f"E       AssertionError: assert token == {secret}",
        ),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].message is not None
    assert secret not in evidence[0].message
    assert "[REDACTED]" in evidence[0].message


def test_labeled_secret_in_message_is_redacted(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(
            "password: hunter2supersecret",
            "E       AssertionError: password: hunter2supersecret",
        ),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].message is not None
    assert "hunter2supersecret" not in evidence[0].message


def test_message_longer_than_200_chars_is_truncated(tmp_path: Path) -> None:
    long_message = "assert " + "a" * 400
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(long_message, f"E       AssertionError: {long_message}"),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].message is not None
    assert len(evidence[0].message) <= 200


def test_absolute_paths_in_message_are_stripped(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit(
            "AssertionError: /home/alice/secret-project/app.py not equal",
            "E       AssertionError: /home/alice/secret-project/app.py not equal",
        ),
    )
    evidence = junit_failure_evidence(junit)

    assert evidence[0].message is not None
    assert "/home/alice" not in evidence[0].message
    assert "<path>" in evidence[0].message


def test_passed_testcases_produce_no_evidence(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="0" failures="0" skipped="0" tests="1">
            <testcase classname="tests.mod" name="test_ok" time="0.001" />
        </testsuite>
        """,
    )
    assert junit_failure_evidence(junit) == ()


def test_skipped_testcases_produce_no_evidence(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        """\
        <?xml version="1.0"?>
        <testsuite name="pytest" errors="0" failures="0" skipped="1" tests="1">
            <testcase classname="tests.mod" name="test_skip" time="0.001">
                <skipped message="need X">not run</skipped>
            </testcase>
        </testsuite>
        """,
    )
    assert junit_failure_evidence(junit) == ()


def test_evidence_roundtrip_dict(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _single_failure_junit("RuntimeError: boom", "E       RuntimeError: boom"),
    )
    evidence = junit_failure_evidence(junit)
    data = [item.to_dict() for item in evidence]

    parsed = failure_evidence_from_dict(data[0])
    assert parsed == evidence[0]
    assert failure_evidence_list_from_json(data) == evidence


def test_evidence_from_dict_tolerates_garbage() -> None:
    assert failure_evidence_from_dict(None) is None
    assert failure_evidence_from_dict({}) is None
    assert failure_evidence_from_dict({"test_node_id": 1, "kind": "EXCEPTION"}) is None
    assert (
        failure_evidence_from_dict(
            {"test_node_id": "t", "kind": "WHATEVER", "source": "junit_failure", "message": None}
        )
        is None
    )
    assert failure_evidence_list_from_json("not a list") == ()
    assert failure_evidence_list_from_json([{"broken": True}, None]) == ()


# --- SQLite persistence and compatibility (Stage 3.6 matrix) -----------------


@pytest.fixture()
def evidence_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "mutvera.db"))
    storage.init_db()
    return tmp_path / "mutvera.db"


def _evidence_payload():
    return [
        {
            "test_node_id": "tests.test_x::test_y",
            "kind": "ASSERTION_FAILURE",
            "message": "E   AssertionError: assert 1 == 2",
            "source": "junit_failure",
        }
    ]


def _complete_run(run_id, evidence):
    payload = {
        "baseline_status": "PASS",
        "baseline_cases": 1,
        "total_candidates": 1,
        "real_applicable": 1,
        "real_killed": 1,
        "real_survived": 0,
        "invalid": 0,
        "ambiguous": 0,
        "timeout": 0,
        "error": 0,
        "mutation_score": "100.0",
        "completeness": True,
        "control_status": "CONTROL_SURVIVED",
        "original_unchanged": True,
        "outcomes": [
            {
                "operator_id": "DEDUPE_DISABLE",
                "role": "dedupe_claim",
                "file": "app/store.py",
                "function": "claim_event",
                "kind": "KILLED",
                "failing_tests": ["tests.test_x::test_y"],
                "duration_seconds": 0.1,
                "error_type": "assertion_failure",
                "note": "mutation",
                "unified_diff": "",
                "line": 73,
                "failure_evidence": evidence,
            }
        ],
    }
    assert storage.finish_run_completed(run_id, payload) is True


def test_roundtrip_evidence_survives_persistence(evidence_db):
    storage.create_run("run-ev-1", "/proj", "/scope.yaml", ["tests"])
    _complete_run("run-ev-1", _evidence_payload())

    outcomes = storage.get_outcomes("run-ev-1")

    assert outcomes is not None
    assert outcomes[0]["failure_evidence"] == _evidence_payload()
    assert outcomes[0]["failing_tests"] == ["tests.test_x::test_y"]
    assert outcomes[0]["kind"] == "KILLED"


def test_roundtrip_old_record_without_evidence_reads_as_empty_list(evidence_db):
    storage.create_run("run-ev-2", "/proj", "/scope.yaml", ["tests"])
    _complete_run("run-ev-2", None)
    with sqlite3.connect(evidence_db) as conn:
        conn.execute("UPDATE outcomes SET failure_evidence_json = NULL")

    outcomes = storage.get_outcomes("run-ev-2")

    assert outcomes is not None
    assert outcomes[0]["failure_evidence"] == []


def test_corrupt_evidence_json_reads_as_empty_list(evidence_db):
    storage.create_run("run-ev-3", "/proj", "/scope.yaml", ["tests"])
    _complete_run("run-ev-3", _evidence_payload())
    with sqlite3.connect(evidence_db) as conn:
        conn.execute("UPDATE outcomes SET failure_evidence_json = '{broken'")

    outcomes = storage.get_outcomes("run-ev-3")

    assert outcomes is not None
    assert outcomes[0]["failure_evidence"] == []


def test_pre_evidence_database_is_upgraded_and_read_back(tmp_path, monkeypatch):
    old_db = tmp_path / "old-mutvera.db"
    monkeypatch.setenv("MUTVERA_DB_PATH", str(old_db))
    # Build a database with the pre-evidence outcomes schema by hand.
    with sqlite3.connect(old_db) as conn:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE projects (
                project_id TEXT PRIMARY KEY,
                project_path TEXT NOT NULL,
                scope_path TEXT NOT NULL,
                roles_json TEXT NOT NULL,
                timeout_seconds INTEGER NOT NULL,
                max_copy_mb INTEGER NOT NULL,
                project_ref TEXT,
                added_at TEXT NOT NULL
            );
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                project_path TEXT NOT NULL,
                scope_file TEXT NOT NULL,
                tests_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                baseline_status TEXT,
                baseline_cases INTEGER,
                total_candidates INTEGER,
                real_applicable INTEGER,
                real_killed INTEGER,
                real_survived INTEGER,
                invalid INTEGER,
                ambiguous INTEGER,
                timeout_count INTEGER,
                error_count INTEGER,
                mutation_score TEXT,
                completeness INTEGER,
                control_status TEXT,
                original_unchanged INTEGER,
                started_at TEXT NOT NULL,
                finished_at TEXT
            );
            CREATE TABLE outcomes (
                outcome_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                operator_id TEXT NOT NULL,
                role TEXT,
                file TEXT,
                function TEXT,
                line INTEGER,
                kind TEXT NOT NULL,
                failing_tests_json TEXT NOT NULL DEFAULT '[]',
                duration_seconds REAL NOT NULL DEFAULT 0,
                error_type TEXT,
                note TEXT NOT NULL DEFAULT '',
                unified_diff TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE triage (
                finding_key TEXT PRIMARY KEY,
                triage_status TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            INSERT INTO meta(key, value) VALUES ('schema_version', '1');
            INSERT INTO runs(run_id, project_path, scope_file, status, progress, started_at)
            VALUES ('run-old', '/proj', '/scope.yaml', 'completed', 100, '2026-01-01T00:00:00Z');
            INSERT INTO outcomes(run_id, operator_id, kind, failing_tests_json, note)
            VALUES ('run-old', 'DEDUPE_DISABLE', 'KILLED', '["tests.test_old::test_legacy"]', '');
            """
        )

    storage.init_db()

    outcomes = storage.get_outcomes("run-old")
    assert outcomes is not None
    assert outcomes[0]["failing_tests"] == ["tests.test_old::test_legacy"]
    assert outcomes[0]["failure_evidence"] == []

    # Second init must not fail or duplicate the column.
    storage.init_db()
    with sqlite3.connect(old_db) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(outcomes)")]
    assert columns.count("failure_evidence_json") == 1


# --- Reports: JSON, Markdown, HTML ------------------------------------------


def _outcome_report(evidence=(), kind="KILLED"):
    return CampaignOutcomeReport(
        id="DEDUPE_DISABLE:app/store.py::claim_event:73",
        operator_id="DEDUPE_DISABLE",
        role="dedupe_claim",
        file="app/store.py",
        function="claim_event",
        line=73,
        kind=kind,
        failing_tests=("tests.test_x::test_y",) if kind == "KILLED" else (),
        error_type="assertion_failure" if kind == "KILLED" else None,
        note="mutation note",
        unified_diff="",
        is_control=False,
        failure_evidence=tuple(evidence),
    )


def _audit_report(outcomes):
    return AuditSuiteReport(
        timestamp="2026-11-11T00:00:00Z",
        project=ProjectRef(identifier="demo"),
        scope=ScopeSummary(
            owner="demo",
            timeout_seconds=60,
            max_copy_mb=50,
            roles={"dedupe_claim": "app/store.py::claim_event"},
        ),
        baseline_status="PASS",
        baseline_tests_collected=3,
        baseline_failing_tests=(),
        total_candidates=1,
        real_applicable=1,
        mutation_results=tuple(outcomes),
        invalid=0,
        ambiguous=0,
        timeout=0,
        error=0,
        mutation_score="100.0",
        completeness="complete",
        control_status="CONTROL_SURVIVED",
        original_tree_unchanged=True,
        integrity={"source_before_sha256": "a" * 64, "source_after_sha256": "a" * 64},
    )


def test_json_outcome_dict_adds_evidence_additively():
    evidence = (
        FailureEvidence(
            "tests.test_x::test_y", "ASSERTION_FAILURE", "assert 1 == 2", "junit_failure"
        ),
    )
    with_evidence = _outcome_dict(_outcome_report(evidence))
    without_evidence = _outcome_dict(_outcome_report(()))

    assert with_evidence["failure_evidence"][0]["kind"] == "ASSERTION_FAILURE"
    assert with_evidence["failing_tests"] == ["tests.test_x::test_y"]
    assert "failure_evidence" not in without_evidence
    assert without_evidence["failing_tests"] == ["tests.test_x::test_y"]
    for key in (
        "operator_id",
        "role",
        "file",
        "function",
        "line",
        "kind",
        "error_type",
        "note",
        "unified_diff",
        "is_control",
    ):
        assert key in without_evidence


def test_markdown_renders_evidence_section_and_escapes():
    evidence = (
        FailureEvidence(
            "tests.test_x::test_y",
            "ASSERTION_FAILURE",
            "E   AssertionError: assert 1 == 2",
            "junit_failure",
        ),
    )
    md = render_markdown(_audit_report([_outcome_report(evidence)]))

    assert "## Evidence" in md
    assert "ASSERTION_FAILURE" in md
    assert "assert 1 == 2" in md

    md_empty = render_markdown(_audit_report([_outcome_report(())]))
    assert "## Evidence" not in md_empty


def test_markdown_redacts_failing_tests_in_both_leak_spots():
    leaked = "ghp_" + "x" * 40
    outcome = CampaignOutcomeReport(
        id="DEDUPE_DISABLE:app/store.py::claim_event:73",
        operator_id="DEDUPE_DISABLE",
        role="dedupe_claim",
        file="app/store.py",
        function="claim_event",
        line=73,
        kind="KILLED",
        failing_tests=(leaked,),
        error_type="assertion_failure",
        note="",
        unified_diff="",
        is_control=False,
    )
    report = _audit_report([outcome])
    report = AuditSuiteReport(
        **{**report.__dict__, "baseline_failing_tests": (leaked,)},
    )

    md = render_markdown(report)

    assert leaked not in md
    assert "[REDACTED]" in md


def test_html_escapes_evidence_message_and_node_id():
    evidence = (
        FailureEvidence(
            'tests.test_x::test_<script>alert("x")</script>',
            "ASSERTION_FAILURE",
            '<script>alert("y")</script>',
            "junit_failure",
        ),
    )
    html_out = render_html(_audit_report([_outcome_report(evidence)]))

    assert '<script>alert("y")</script>' not in html_out
    assert "&lt;script&gt;" in html_out


def test_markdown_and_html_render_without_evidence():
    report = _audit_report([_outcome_report(())])
    assert "## Evidence" not in render_markdown(report)
    assert "<h2>Evidence</h2>" not in render_html(report)


# --- Campaign integration (verdicts and score unchanged) ---------------------


def test_campaign_killed_outcome_carries_assertion_evidence(tmp_path):
    project = _make_project(
        tmp_path,
        __import__("pathlib").Path(__file__).resolve().parents[1] / "examples" / "protected",
        "evidence-project",
    )
    tests_dir = project / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_strong.py").write_text(STRONG_SUITE, encoding="utf-8")
    scope = load_scope(_write_scope(tmp_path, project))

    result = run_campaign(scope, ["tests/test_strong.py"])

    killed = [o for o in result.outcomes if o.kind is CampaignOutcomeKind.KILLED]
    assert killed
    for outcome in killed:
        assert outcome.failure_evidence, outcome.operator_id
        assert len(outcome.failure_evidence) == len(outcome.failing_tests)
        for item in outcome.failure_evidence:
            assert item.kind in ("ASSERTION_FAILURE", "EXCEPTION", "UNKNOWN")
            assert item.source in ("junit_failure", "junit_error")
    dedup = next(o for o in killed if o.operator_id == "DEDUPE_DISABLE")
    assert any(item.kind == "ASSERTION_FAILURE" for item in dedup.failure_evidence)


# --- Positional Assertion marker (Stage 3.6.2, M3/M10) -------------------------
# XML fixtures below mirror actual pytest 9.2.0 --junitxml output captured from
# the false-positive cases demonstrated during review.


def _junit_case(testcase: str) -> str:
    return (
        '<?xml version="1.0"?>'
        '<testsuites name="pytest tests">'
        '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">'
        f'<testcase classname="tests.mod" name="test_case" time="0.001">'
        f"{testcase}</testcase>"
        "</testsuite></testsuites>"
    )


_JUNIT_RUNTIME_ERROR_MENTIONS_AE = _junit_case(
    '<failure message="RuntimeError: AssertionError: cannot proceed with upload">'
    "def test_runtime_error_mentions_assertion_error():\n"
    '&gt;       raise RuntimeError("AssertionError: cannot proceed with upload")\n'
    "E       RuntimeError: AssertionError: cannot proceed with upload\n\n"
    "test_fp1.py:2: RuntimeError</failure>"
)

_JUNIT_VALUE_ERROR_MENTIONS_AE = _junit_case(
    '<failure message="ValueError: bad config: AssertionError was expected but absent">'
    "def test_value_error_mentions_assertion_error():\n"
    '&gt;       raise ValueError("bad config: AssertionError was expected but absent")\n'
    "E       ValueError: bad config: AssertionError was expected but absent\n\n"
    "test_fp1.py:5: ValueError</failure>"
)

_JUNIT_PYTEST_FAIL_MENTIONS_AE = _junit_case(
    '<failure message="Failed: expected AssertionError from upstream">'
    "def test_fail_mentions_assertion_error():\n"
    "        import pytest\n"
    '&gt;       pytest.fail("expected AssertionError from upstream")\n'
    "E       Failed: expected AssertionError from upstream\n\n"
    "test_fp2.py:5: Failed</failure>"
)

_JUNIT_UNITTTEST_ASSERT = _junit_case(
    '<failure message="AssertionError: 1 != 2">'
    "self = &lt;test_fp2.TestUnit testMethod=test_unittest_equality&gt;\n\n"
    "    def test_unittest_equality(self):\n"
    "&gt;       self.assertEqual(1, 2)\n"
    "E       AssertionError: 1 != 2\n\n"
    "test_fp2.py:9: AssertionError</failure>"
)

_JUNIT_ASSERT_PLAIN_MODE = _junit_case(
    # --assert=plain: message is the bare exception class, text confirms it
    '<failure message="AssertionError">'
    "def test_plain_assert_failure():\n"
    "&gt;       assert 2 + 2 == 5\n"
    "               ^^^^^^^^^^\n"
    "E       AssertionError\n\n"
    "test_fp1.py:8: AssertionError</failure>"
)

_JUNIT_REWRITE_ASSERT = _junit_case(
    '<failure message="assert (2 + 2) == 5">'
    "def test_plain_assert_failure():\n"
    "&gt;       assert (2 + 2) == 5\n"
    "E       assert (2 + 2) == 5\n\n"
    "test_fp1.py:8: AssertionError</failure>"
)

_JUNIT_KEY_ERROR = _junit_case(
    "<failure message=\"KeyError: 'missing'\">"
    "def test_key_error():\n"
    '&gt;       data["missing"]\n'
    "E       KeyError: 'missing'\n\n"
    "tests/test_key.py:4: KeyError</failure>"
)


def test_m3_runtime_error_mentioning_assertion_error_is_exception(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_RUNTIME_ERROR_MENTIONS_AE)
    assert [item.kind for item in junit_failure_evidence(junit)] == [EXCEPTION]


def test_m3_value_error_mentioning_assertion_error_is_exception(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_VALUE_ERROR_MENTIONS_AE)
    assert [item.kind for item in junit_failure_evidence(junit)] == [EXCEPTION]


def test_m3_pytest_fail_mentioning_assertion_error_is_exception(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_PYTEST_FAIL_MENTIONS_AE)
    assert [item.kind for item in junit_failure_evidence(junit)] == [EXCEPTION]


def test_m3_unittest_assert_is_assertion_failure(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_UNITTTEST_ASSERT)
    assert [item.kind for item in junit_failure_evidence(junit)] == [ASSERTION_FAILURE]


def test_m3_assert_rewriting_off_plain_assert_is_assertion_failure(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_ASSERT_PLAIN_MODE)
    assert [item.kind for item in junit_failure_evidence(junit)] == [ASSERTION_FAILURE]


def test_m3_rewritten_assert_is_assertion_failure(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_REWRITE_ASSERT)
    assert [item.kind for item in junit_failure_evidence(junit)] == [ASSERTION_FAILURE]


def test_m3_key_error_is_exception(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _JUNIT_KEY_ERROR)
    assert [item.kind for item in junit_failure_evidence(junit)] == [EXCEPTION]


def test_m3_empty_failure_is_unknown(tmp_path: Path) -> None:
    junit = _write_junit(tmp_path, _junit_case("<failure></failure>"))
    assert [item.kind for item in junit_failure_evidence(junit)] == [UNKNOWN]


def test_m3_multiline_failure_with_marker_on_last_line(tmp_path: Path) -> None:
    junit = _write_junit(
        tmp_path,
        _junit_case(
            '<failure message="AssertionError: 123 != 456">'
            "def test_multiline():\n"
            "&gt;       self.assertEqual(123, 456)\n"
            "E       AssertionError: 123 != 456\n\n"
            "tests/test_multi.py:7: AssertionError</failure>"
        ),
    )
    assert [item.kind for item in junit_failure_evidence(junit)] == [ASSERTION_FAILURE]


# --- API serialization: additive failure_evidence (Stage 3.6.2, M9) -------------


def test_api_serialize_outcome_carries_evidence_additively() -> None:
    from mutvera.api.runs import _serialize_outcome
    from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind

    outcome = CampaignOutcome(
        operator_id="DEDUPE_DISABLE",
        role="dedupe_claim",
        file="app/store.py",
        function="claim_event",
        kind=CampaignOutcomeKind.KILLED,
        failing_tests=("tests.test_a::test_a1", "tests.test_b::test_b1"),
        duration_seconds=0.5,
        error_type="assertion_failure",
        note="mutation",
        unified_diff="diff",
        line=73,
        failure_evidence=(
            FailureEvidence(
                "tests.test_a::test_a1", "ASSERTION_FAILURE", "assert 2 == 1", "junit_failure"
            ),
            FailureEvidence(
                "tests.test_b::test_b1", "EXCEPTION", "RuntimeError: boom", "junit_failure"
            ),
        ),
    )

    data = _serialize_outcome(outcome)

    assert data["failure_evidence"] == [
        {
            "test_node_id": "tests.test_a::test_a1",
            "kind": "ASSERTION_FAILURE",
            "message": "assert 2 == 1",
            "source": "junit_failure",
        },
        {
            "test_node_id": "tests.test_b::test_b1",
            "kind": "EXCEPTION",
            "message": "RuntimeError: boom",
            "source": "junit_failure",
        },
    ]
    for key in (
        "operator_id",
        "role",
        "file",
        "function",
        "kind",
        "failing_tests",
        "duration_seconds",
        "error_type",
        "note",
        "unified_diff",
        "line",
    ):
        assert key in data
    assert data["failing_tests"] == ["tests.test_a::test_a1", "tests.test_b::test_b1"]
    assert data["operator_id"] == "DEDUPE_DISABLE"

    surviving = CampaignOutcome(
        operator_id="SIG_BYPASS",
        role="signature_verifier",
        file="app/security.py",
        function="verify_signature",
        kind=CampaignOutcomeKind.SURVIVED,
    )
    assert _serialize_outcome(surviving)["failure_evidence"] == []

    from mutvera.reporting.models import SCHEMA_VERSION

    assert SCHEMA_VERSION == 1
