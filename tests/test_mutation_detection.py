"""Detection of the seven mutation candidates by the property pack.

Each real mutant is applied to a fresh temporary copy of examples/protected
and the reusable property pack is run against that copy. The assertions match
the documented detection table. A mutant is only considered detected when a
specific property in its required set fails; unrelated failures do not count.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mutvera.mutation.diff import apply_edits, line_start_offsets
from mutvera.mutation.models import MutantStatus
from mutvera.mutation.operators import OPERATOR_DISPATCH, OperatorOutcome
from mutvera.project import copy_project

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"
PACK_DIR = ROOT / "src" / "mutvera" / "packs" / "webhook"
CHILD_TIMEOUT_SECONDS = 180

FILE_BY_ROLE = {
    "signature_verifier": "app/security.py",
    "timestamp_check": "app/security.py",
    "dedupe_claim": "app/store.py",
    "dedupe_key": "app/store.py",
}
FUNCTION_BY_OPERATOR = {
    "SIG_BYPASS": ("signature_verifier", "verify_signature"),
    "SIG_COMPARE_EQ": ("signature_verifier", "verify_signature"),
    "TS_DISABLE": ("timestamp_check", "check_timestamp"),
    "TS_WIDEN": ("timestamp_check", "check_timestamp"),
    "DEDUPE_DISABLE": ("dedupe_claim", "claim_event"),
    "DEDUPE_NAMESPACE_OMIT": ("dedupe_key", "make_dedupe_key"),
    "CONTROL_NOOP": ("signature_verifier", "verify_signature"),
}

EXPECTED_FAILURES: dict[str, frozenset[str]] = {
    "SIG_BYPASS": frozenset({"WH-SIG-002", "WH-SIG-003", "WH-CMP-001"}),
    "SIG_COMPARE_EQ": frozenset({"WH-CMP-001"}),
    "TS_DISABLE": frozenset({"WH-TS-001"}),
    "TS_WIDEN": frozenset({"WH-TS-001"}),
    "DEDUPE_DISABLE": frozenset(
        {"WH-DEDUP-001", "WH-DEDUP-002", "WH-DEDUP-003", "WH-DEDUP-004", "WH-DEDUP-005"}
    ),
    "DEDUPE_NAMESPACE_OMIT": frozenset({"WH-DEDUP-005"}),
    "CONTROL_NOOP": frozenset(),
}


def _apply_operator(project_root: Path, operator_id: str) -> None:
    role, function = FUNCTION_BY_OPERATOR[operator_id]
    rel = FILE_BY_ROLE[role]
    path = project_root / rel
    source = path.read_bytes()

    starts = line_start_offsets(source)
    tree = ast.parse(source, filename=rel)
    outcome: OperatorOutcome = OPERATOR_DISPATCH[operator_id](source, tree, starts, function)
    assert outcome.status is MutantStatus.APPLIED, (
        f"{operator_id} did not apply cleanly: {outcome.description}"
    )

    mutated = apply_edits(source, list(outcome.edits))
    compile(mutated, rel, "exec")
    path.write_bytes(mutated)


def _write_config(tmp_path: Path, project_root: Path, tag: str) -> Path:
    database_dir = tmp_path / f"{tag}-db"
    database_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "project_root": str(project_root),
        "create_app_import": "app.main:create_app",
        "signature_verifier_import": "app.security:verify_signature",
        "endpoint": "/webhooks/events",
        "signature_header": "X-Signature",
        "synthetic_secret": "mutvera-demo-secret-not-real",
        "fixed_timestamp": 1_700_000_000.0,
        "database_path": str(database_dir),
        "provider_namespace": "tenant-a",
        "event_id": "evt-1",
    }
    config_path = tmp_path / f"{tag}-config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path


def _child_env(tmp_path: Path, config_path: Path) -> dict[str, str]:
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "TMPDIR": str(temp_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONNOUSERSITE": "1",
        "PROOFIX_CONFIG_JSON": str(config_path),
    }


def _property_id(test_name: str) -> str | None:
    match = re.search(r"wh_(sig|ts|dedup|cmp)_(\d{3})", test_name, re.IGNORECASE)
    if match is None:
        return None
    return f"WH-{match.group(1).upper()}-{match.group(2)}"


def _run_pack(project_root: Path, tmp_path: Path, tag: str) -> dict[str, str]:
    config_path = _write_config(tmp_path, project_root, tag)
    junit_path = tmp_path / f"{tag}-results.xml"
    command = [
        sys.executable,
        "-m",
        "pytest",
        str(PACK_DIR),
        "-o",
        "addopts=",
        "-q",
        "-p",
        "no:cacheprovider",
        "--junitxml",
        str(junit_path),
    ]
    env = _child_env(tmp_path, config_path)

    try:
        result = subprocess.run(
            command,
            cwd=str(ROOT),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            timeout=CHILD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"property pack run for {tag} timed out: {exc}")

    if result.returncode not in (0, 1):
        pytest.fail(
            f"property pack run for {tag} exited {result.returncode}\n"
            f"stdout:\n{result.stdout[-2000:]}\nstderr:\n{result.stderr[-2000:]}"
        )

    outcomes: dict[str, str] = {}
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError) as exc:
        pytest.fail(f"could not parse JUnit XML: {exc}")
    for testcase in tree.iter("testcase"):
        name = testcase.get("name", "")
        property_id = _property_id(name)
        if property_id is None:
            pytest.fail(f"unrecognized property test name: {name}")
        if testcase.find("failure") is not None or testcase.find("error") is not None:
            outcomes[property_id] = "fail"
        else:
            outcomes[property_id] = "pass"
    return outcomes


def _detect(tmp_path: Path, operator_id: str, name: str) -> frozenset[str]:
    destination = tmp_path / name
    copy_project(PROTECTED, destination, max_copy_mb=50)
    _apply_operator(destination, operator_id)
    outcomes = _run_pack(destination, tmp_path, name)
    failed = frozenset(pid for pid, status in outcomes.items() if status == "fail")
    return failed


@pytest.mark.parametrize("operator_id", sorted(EXPECTED_FAILURES))
def test_mutant_detection(operator_id: str, tmp_path: Path) -> None:
    failed = _detect(tmp_path, operator_id, f"detect-{operator_id.lower()}")
    expected = EXPECTED_FAILURES[operator_id]
    assert failed == expected, (
        f"{operator_id}: expected detected failures {sorted(expected)}, observed {sorted(failed)}"
    )
