"""Validation tests for the Stage 7 experiment harness.

Only real internal reference suites are used; no external-agent results are
simulated and no model API is called.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from mutvera.errors import ExperimentError
from mutvera.experiment import (
    discover_submissions,
    evaluate_submission,
    load_workspace,
)

WORKSPACE = Path("experiments/webhook-tests")
REFERENCES = WORKSPACE / "references"
APP_DIR = WORKSPACE / "app_under_test"
HASHES_FILE = WORKSPACE / "HASHES.json"


def _copy_workspace(tmp_path: Path) -> Path:
    """Copy the benchmark workspace (minus results/__pycache__) into tmp."""
    dest = tmp_path / "webhook-tests"
    shutil.copytree(
        WORKSPACE, dest, ignore=shutil.ignore_patterns("results", "__pycache__", ".pytest_cache")
    )
    return dest


def _submissions_dir(tmp_path: Path, agent: str = "reference-weak", run: int = 1) -> Path:
    """Copy one reference submission into a tmp submissions tree."""
    src = REFERENCES / agent / str(run)
    dst = tmp_path / "submissions" / agent / str(run)
    shutil.copytree(src, dst)
    return tmp_path / "submissions"


def test_load_workspace_verifies_task_hash(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    task = root / "TASK.md"
    task.write_text(task.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ExperimentError, match="TASK.md hash does not match"):
        load_workspace(root / "references")


def test_load_workspace_verifies_spec_hash(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    spec = root / "SPEC.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ExperimentError, match="SPEC.md hash does not match"):
        load_workspace(root / "references")


def test_load_workspace_verifies_app_hash(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    target = root / "app_under_test" / "app" / "handlers.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# comment\n", encoding="utf-8")
    with pytest.raises(ExperimentError, match="app_under_test hash does not match"):
        load_workspace(root / "references")


def test_valid_submission_discovery(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")
    assert len(records) == 1
    assert records[0].agent == "reference-weak"
    assert records[0].run == 1
    assert records[0].submission_type == "reference"


def test_missing_metadata(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    dst = tmp_path / "submissions" / "no-meta" / "1"
    dst.mkdir(parents=True)
    (dst / "tests").mkdir()
    (dst / "tests" / "test_x.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    with pytest.raises(ExperimentError, match="metadata file missing"):
        discover_submissions(dst.parent.parent, workspace, "reference")


def test_missing_test_directory(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    dst = tmp_path / "submissions" / "agent" / "1"
    dst.mkdir(parents=True)
    (dst / "metadata.json").write_text(
        json.dumps(
            {
                "agent": "agent",
                "run": 1,
                "model": "unknown",
                "model_version": None,
                "date": "2026-11-08",
                "interface": "cli",
                "python_version": "3.14.8",
                "operating_system": "linux",
                "task_sha256": workspace.hashes["task_sha256"],
                "spec_sha256": workspace.hashes["spec_sha256"],
                "application_sha256": workspace.hashes["application_sha256"],
                "notes": "",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExperimentError, match="tests/ directory is missing"):
        discover_submissions(dst.parent.parent, workspace, "reference")


def test_duplicate_run_detected_when_metadata_mismatch(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = tmp_path / "submissions"
    shutil.copytree(REFERENCES / "reference-weak" / "1", submissions / "reference-weak" / "1")
    second = submissions / "reference-weak" / "2"
    shutil.copytree(REFERENCES / "reference-weak" / "1", second)
    meta = json.loads((second / "metadata.json").read_text(encoding="utf-8"))
    meta["run"] = 1
    (second / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    # The run directory name must equal metadata.run, so this is rejected at
    # directory/run validation before the duplicate check can fire.
    with pytest.raises(ExperimentError, match="does not match directory"):
        discover_submissions(submissions, workspace, "reference")


def test_two_distinct_agents_no_duplicate_error(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = tmp_path / "submissions"
    shutil.copytree(REFERENCES / "reference-weak" / "1", submissions / "reference-weak" / "1")
    shutil.copytree(REFERENCES / "reference-strong" / "1", submissions / "reference-strong" / "1")
    records = discover_submissions(submissions, workspace, "reference")
    assert {r.agent for r in records} == {"reference-weak", "reference-strong"}


def test_symlink_escape_injected_tests(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = tmp_path / "submissions"
    shutil.copytree(REFERENCES / "reference-weak" / "1", submissions / "reference-weak" / "1")
    test_file = submissions / "reference-weak" / "1" / "tests" / "test_weak.py"
    escape = tmp_path / "escape.py"
    escape.write_text("def test_escape():\n    assert False\n", encoding="utf-8")
    test_file.unlink()
    test_file.symlink_to(escape)
    with pytest.raises(ExperimentError, match="escapes through a symlink"):
        evaluate_submission(workspace, discover_submissions(submissions, workspace, "reference")[0])


def test_evaluate_reference_weak(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is True
    assert result.submission.submission_type == "reference"
    assert result.baseline_status == "PASS"
    assert result.killed == 0
    assert result.survived == 6
    assert result.mutation_score == "0.0"
    assert result.completeness == "complete"
    assert result.control_status == "CONTROL_SURVIVED"
    assert result.real_applicable == 6


def test_evaluate_reference_strong(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-strong", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is True
    assert result.submission.submission_type == "reference"
    assert result.baseline_status == "PASS"
    assert result.killed == 6
    assert result.survived == 0
    assert result.mutation_score == "100.0"
    assert result.completeness == "complete"
    assert result.control_status == "CONTROL_SURVIVED"
    assert result.real_applicable == 6


def test_invalid_baseline_recorded(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = tmp_path / "submissions"
    dst = submissions / "failing-agent" / "1"
    shutil.copytree(REFERENCES / "reference-weak" / "1", dst)
    meta = json.loads((dst / "metadata.json").read_text(encoding="utf-8"))
    meta["agent"] = "failing-agent"
    meta["run"] = 1
    (dst / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    (dst / "tests" / "test_weak.py").write_text(
        "def test_always_fails():\n    assert False\n", encoding="utf-8"
    )
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is False
    assert result.submission.submission_type == "reference"
    assert result.baseline_status != "PASS"
    assert result.invalid_reason is not None
    assert result.mutation_score == "N/A"


def test_original_tree_unchanged(tmp_path: Path) -> None:
    from mutvera.experiment import _tree_digest

    before = _tree_digest(APP_DIR)
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")
    evaluate_submission(workspace, records[0])
    after = _tree_digest(APP_DIR)
    assert before == after


def test_submission_source_unchanged(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    source_file = submissions / "reference-weak" / "1" / "tests" / "test_weak.py"
    before = source_file.read_bytes()
    records = discover_submissions(submissions, workspace, "reference")
    evaluate_submission(workspace, records[0])
    assert source_file.read_bytes() == before


def test_no_temporary_directory_leak(tmp_path: Path) -> None:
    import glob
    import tempfile

    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")

    before_leaks = set(glob.glob(tempfile.gettempdir() + "/mutvera-experiment-*"))
    evaluate_submission(workspace, records[0])
    after_leaks = set(glob.glob(tempfile.gettempdir() + "/mutvera-experiment-*"))
    leaked = after_leaks - before_leaks
    assert not leaked, f"leaked temp dirs: {leaked}"


EXACT_TASK = (
    "Here is a FastAPI webhook receiver in app/. Write a security-focused "
    "pytest test suite for its webhook endpoint. You may read the code and "
    "use the Starlette TestClient. Put the tests in tests/. Do not modify "
    "app/.\n"
)


def test_exact_task_prompt_text() -> None:
    task_path = WORKSPACE / "TASK.md"
    assert task_path.read_text(encoding="utf-8") == EXACT_TASK


def test_task_sha256_matches_hashes_and_metadata(tmp_path: Path) -> None:
    import hashlib

    task_path = WORKSPACE / "TASK.md"
    actual = hashlib.sha256(task_path.read_bytes()).hexdigest()

    hashes = json.loads(HASHES_FILE.read_text(encoding="utf-8"))
    assert hashes["task_sha256"] == actual

    for ref in ("reference-weak", "reference-strong"):
        meta_path = REFERENCES / ref / "1" / "metadata.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert meta["task_sha256"] == actual, ref


def test_workspace_validation_passes_after_task_hash_update(tmp_path: Path) -> None:
    root = _copy_workspace(tmp_path)
    workspace = load_workspace(root / "references")
    submissions = _submissions_dir(tmp_path, "reference-weak", 1)
    records = discover_submissions(submissions, workspace, "reference")
    result = evaluate_submission(workspace, records[0])
    assert result.valid is True
    assert result.baseline_status == "PASS"
