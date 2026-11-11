"""Five-fixture property matrix for the webhook property pack.

Runs the reusable property pack against every Stage 1 fixture in an isolated
subprocess and asserts the exact set of failed property IDs. Expected failures
of deliberately vulnerable fixtures are successful matrix assertions.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACK_DIR = ROOT / "src" / "mutvera" / "packs" / "webhook"

PROPERTY_IDS: tuple[str, ...] = (
    "WH-SIG-001",
    "WH-SIG-002",
    "WH-SIG-003",
    "WH-TS-001",
    "WH-DEDUP-001",
    "WH-DEDUP-002",
    "WH-DEDUP-003",
    "WH-DEDUP-004",
    "WH-DEDUP-005",
    "WH-CMP-001",
)

EXPECTED_FAILURES: dict[str, frozenset[str]] = {
    "protected": frozenset(),
    "vuln_nosig": frozenset({"WH-SIG-002", "WH-SIG-003", "WH-CMP-001"}),
    "vuln_stale": frozenset({"WH-TS-001"}),
    "vuln_querykey": frozenset({"WH-DEDUP-002"}),
    "vuln_nodedup": frozenset(
        {"WH-DEDUP-001", "WH-DEDUP-002", "WH-DEDUP-003", "WH-DEDUP-004", "WH-DEDUP-005"}
    ),
}

VARIANTS = tuple(EXPECTED_FAILURES)
CHILD_TIMEOUT_SECONDS = 180


def _write_config(tmp_path: Path, variant: str) -> tuple[Path, Path]:
    database_dir = tmp_path / f"{variant}-db"
    database_dir.mkdir(parents=True, exist_ok=True)

    config = {
        "project_root": str(ROOT / "examples" / variant),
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
    config_path = tmp_path / f"{variant}-config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path, database_dir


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


def _parse_junit(junit_path: Path) -> dict[str, str]:
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError) as exc:
        raise AssertionError(f"could not parse JUnit XML at {junit_path}: {exc}") from exc

    outcomes: dict[str, str] = {}
    unknown: list[str] = []
    for testcase in tree.iter("testcase"):
        name = testcase.get("name", "")
        property_id = _property_id(name)
        if property_id is None:
            unknown.append(name)
            continue

        if testcase.find("failure") is not None or testcase.find("error") is not None:
            status = "fail"
        elif testcase.find("skipped") is not None:
            status = "skip"
        else:
            status = "pass"

        if property_id in outcomes:
            raise AssertionError(f"duplicate testcase for {property_id}")
        outcomes[property_id] = status

    if unknown:
        raise AssertionError(f"unrecognized property test names: {unknown}")
    return outcomes


def _summary_row(variant: str, outcomes: dict[str, str]) -> str:
    cells = " | ".join(
        f"{property_id}={outcomes.get(property_id, 'missing')}" for property_id in PROPERTY_IDS
    )
    failed = sorted(pid for pid, status in outcomes.items() if status == "fail")
    return f"{variant:12} | {cells} | failed={','.join(failed) or 'none'}"


def _run_pack(variant: str, tmp_path: Path) -> dict[str, str]:
    config_path, _ = _write_config(tmp_path, variant)
    junit_path = tmp_path / f"{variant}-results.xml"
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
        raise AssertionError(
            f"property pack run for {variant!r} timed out after {CHILD_TIMEOUT_SECONDS}s"
        ) from exc

    if result.returncode not in (0, 1):
        raise AssertionError(
            f"property pack run for {variant!r} exited with {result.returncode}\n"
            f"stdout:\n{result.stdout[-4000:]}\nstderr:\n{result.stderr[-4000:]}"
        )
    if not junit_path.is_file():
        raise AssertionError(
            f"property pack run for {variant!r} did not create {junit_path}\n"
            f"stdout:\n{result.stdout[-4000:]}\nstderr:\n{result.stderr[-4000:]}"
        )

    outcomes = _parse_junit(junit_path)
    print(_summary_row(variant, outcomes))
    return outcomes


def _mismatch_message(
    variant: str,
    observed: frozenset[str],
    expected: frozenset[str],
) -> str:
    missing = sorted(expected - observed)
    additional = sorted(observed - expected)
    lines = [
        f"property matrix mismatch for {variant!r}",
        f"  expected failures: {sorted(expected) or 'none'}",
        f"  observed failures: {sorted(observed) or 'none'}",
    ]
    if missing:
        lines.append(f"  expected but not failing: {missing}")
    if additional:
        lines.append(f"  unexpectedly failing: {additional}")
    return "\n".join(lines)


@pytest.mark.parametrize("variant", VARIANTS)
def test_property_matrix(variant: str, tmp_path: Path) -> None:
    outcomes = _run_pack(variant, tmp_path)

    assert set(outcomes) == set(PROPERTY_IDS), (
        f"property pack for {variant!r} reported {sorted(outcomes)}, expected {list(PROPERTY_IDS)}"
    )
    skipped = sorted(pid for pid, status in outcomes.items() if status == "skip")
    assert not skipped, f"property pack for {variant!r} skipped {skipped}"

    observed = frozenset(pid for pid, status in outcomes.items() if status == "fail")
    expected = EXPECTED_FAILURES[variant]
    assert observed == expected, _mismatch_message(variant, observed, expected)


def test_property_matrix_full_table_header() -> None:
    """Keep the expected matrix and the collected property IDs in one place."""
    assert len(PROPERTY_IDS) == 10
    assert tuple(dict.fromkeys(PROPERTY_IDS)) == PROPERTY_IDS
    for variant, expected in EXPECTED_FAILURES.items():
        if variant != "protected":
            assert expected, f"{variant} must have at least one expected failure"
    assert EXPECTED_FAILURES["protected"] == frozenset()
    assert EXPECTED_FAILURES["vuln_nosig"] == frozenset({"WH-SIG-002", "WH-SIG-003", "WH-CMP-001"})
    assert EXPECTED_FAILURES["vuln_stale"] == frozenset({"WH-TS-001"})
    assert EXPECTED_FAILURES["vuln_querykey"] == frozenset({"WH-DEDUP-002"})
    assert EXPECTED_FAILURES["vuln_nodedup"] == frozenset(
        {"WH-DEDUP-001", "WH-DEDUP-002", "WH-DEDUP-003", "WH-DEDUP-004", "WH-DEDUP-005"}
    )
