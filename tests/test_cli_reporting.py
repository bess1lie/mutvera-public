"""CLI tests for --out-dir behavior in audit-suite and prove."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from mutvera.cli import app

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"
VULN_NODEDUP = ROOT / "examples" / "vuln_nodedup"


def _write_scope(base: Path, project_root: Path) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "reporting-cli-test"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(base),
        },
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 60, "max_copy_mb": 50},
    }
    path = base / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


@pytest.fixture
def demo_project(tmp_path: Path) -> Path:
    import shutil

    dest = tmp_path / "demo-project"
    shutil.copytree(PROTECTED, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    suites = dest / "tests"
    suites.mkdir()
    (suites / "test_strong.py").write_text(
        """import hashlib
import hmac
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

SECRET = "mutvera-demo-secret-not-real"
NOW = 1_700_000_000.0


def test_sig_happy():
    body = json.dumps({"provider_namespace": "t", "event_id": "x", "type": "demo"}).encode()
    t = int(NOW)
    msg = str(t).encode() + b"." + body
    sig = f"t={t},v1={hmac.new(SECRET.encode(), msg, hashlib.sha256).hexdigest()}"
    from app.main import create_app

    app = create_app(str(Path(__file__).resolve().parent / "t.sqlite3"), SECRET, now=lambda: NOW)
    with TestClient(app) as client:
        resp = client.post("/webhooks/events", content=body, headers={"X-Signature": sig})
    assert resp.status_code == 200
""",
        encoding="utf-8",
    )
    return dest


def test_audit_suite_out_dir_writes_reports(tmp_path: Path, demo_project: Path) -> None:
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "security"
    result = runner.invoke(
        app,
        [
            "audit-suite",
            "--scope",
            str(scope),
            "--tests",
            "tests/test_strong.py",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()
    assert "report json:" in result.output


def test_audit_suite_out_dir_preserves_existing(tmp_path: Path, demo_project: Path) -> None:
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "security"
    out_dir.mkdir(parents=True)
    sentinel = out_dir / "report.json"
    sentinel.write_text("preserve-me\n", encoding="utf-8")
    sibling = out_dir / "unknown.txt"
    sibling.write_text("unrelated\n", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "audit-suite",
            "--scope",
            str(scope),
            "--tests",
            "tests/test_strong.py",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert result.exit_code == 2
    assert sentinel.read_text(encoding="utf-8") == "preserve-me\n"
    assert sibling.read_text(encoding="utf-8") == "unrelated\n"


def test_audit_suite_out_dir_rejects_outside_root(tmp_path: Path, demo_project: Path) -> None:
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    outside = Path("/tmp/mutvera-outside-root-sla")
    result = runner.invoke(
        app,
        [
            "audit-suite",
            "--scope",
            str(scope),
            "--tests",
            "tests/test_strong.py",
            "--out-dir",
            str(outside),
        ],
    )

    assert result.exit_code == 2


def test_prove_out_dir_writes_reports(tmp_path: Path, demo_project: Path) -> None:
    import shutil

    before = tmp_path / "before"
    after = tmp_path / "after"
    shutil.copytree(VULN_NODEDUP, before)
    shutil.copytree(PROTECTED, after)

    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof"
    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-DEDUP-005",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert result.exit_code == 0
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()


def test_prove_out_dir_preserves_existing(tmp_path: Path, demo_project: Path) -> None:
    import shutil

    before = tmp_path / "before"
    after = tmp_path / "after"
    shutil.copytree(VULN_NODEDUP, before)
    shutil.copytree(PROTECTED, after)

    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof"
    out_dir.mkdir(parents=True)
    sentinel = out_dir / "report.sarif"
    sentinel.write_text("preserve-me\n", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-DEDUP-005",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert result.exit_code == 2
    assert sentinel.read_text(encoding="utf-8") == "preserve-me\n"


def _sabotage_after(after: Path) -> None:
    """Make the after-copy fail its WH-DEDUP-005 property."""

    store = after / "app" / "store.py"
    text = store.read_text(encoding="utf-8")
    marker = "INSERT INTO processed_events"
    assert marker in text
    store.write_text(
        text.replace(marker, "INSERT OR REPLACE INTO processed_events"), encoding="utf-8"
    )


def _proof_out_dir(tmp_path: Path) -> tuple[Path, Path]:
    import shutil

    before = tmp_path / "before"
    after = tmp_path / "after"
    shutil.copytree(VULN_NODEDUP, before)
    shutil.copytree(PROTECTED, after)
    return before, after


def test_prove_failed_verdict_writes_reports(tmp_path: Path, demo_project: Path) -> None:

    before, after = _proof_out_dir(tmp_path)
    _sabotage_after(after)

    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof-failed"
    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-DEDUP-005",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()
    assert "verdict: FAILED" in result.output
    assert result.exit_code == 1


def test_prove_inconclusive_writes_reports(tmp_path: Path, demo_project: Path) -> None:

    before, after = _proof_out_dir(tmp_path)
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof-inconclusive"
    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-DEDUP-002",
            "--out-dir",
            str(out_dir),
        ],
    )

    # WH-DEDUP-002 has no relevant mutation operator -> P3 INCONCLUSIVE
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()
    assert "INCONCLUSIVE" in result.output
    assert result.exit_code == 3


def test_prove_verified_writes_reports(tmp_path: Path, demo_project: Path) -> None:
    before, after = _proof_out_dir(tmp_path)
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof-verified"
    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-DEDUP-005",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()
    assert "VERIFIED" in result.output
    assert result.exit_code == 0


def test_audit_suite_incomplete_writes_reports(tmp_path: Path, demo_project: Path) -> None:
    demo_scope = demo_project / "test_failing.py"
    out_dir = demo_project / "reports" / "audit-failed"

    demo_scope.write_text(
        """
def test_fails():
    assert False, "intentional failure"
""",
        encoding="utf-8",
    )

    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    _result = runner.invoke(
        app,
        [
            "audit-suite",
            "--scope",
            str(scope),
            "--tests",
            "test_failing.py",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.sarif").is_file()


def test_invalid_prove_config_does_not_write_reports(tmp_path: Path, demo_project: Path) -> None:

    before, after = _proof_out_dir(tmp_path)
    scope = _write_scope(tmp_path, demo_project)
    runner = CliRunner()

    out_dir = demo_project / "reports" / "proof-invalid"

    result = runner.invoke(
        app,
        [
            "prove",
            "--scope",
            str(scope),
            "--before",
            str(before),
            "--after",
            str(after),
            "--property",
            "WH-NOPE-001",
            "--out-dir",
            str(out_dir),
        ],
    )

    assert result.exit_code != 0
    assert not (out_dir / "report.json").is_file()
