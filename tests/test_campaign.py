from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from mutvera.campaign import (
    REAL_OPERATOR_IDS,
    CampaignBaselineError,
    campaign_exit_code,
    run_campaign,
)
from mutvera.scope import load_scope

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"

STRONG_SUITE = '''"""Strong suite for campaign tests; written against the copied project."""
import ast
import hashlib
import hmac
import json
import sqlite3
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

SECRET = "mutvera-demo-secret-not-real"
NOW = 1_700_000_000.0


def _body(namespace: str, event_id: str) -> bytes:
    return json.dumps(
        {"provider_namespace": namespace, "event_id": event_id, "type": "demo.event"}
    ).encode()


def _header(body: bytes, t: int = int(NOW)) -> str:
    message = str(t).encode() + b"." + body
    return f"t={t},v1={hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()}"


def _app(tmp_path):
    db = Path(tmp_path) / "events.sqlite3"
    from app.main import create_app
    return create_app(str(db), SECRET, now=lambda: NOW)


def test_wrong_signature_rejected(tmp_path):
    body = _body("tenant-a", "e1")
    with TestClient(_app(tmp_path)) as client:
        response = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": f"t={int(NOW)},v1={'0' * 64}"},
        )
    assert response.status_code == 401


def test_stale_timestamp_rejected(tmp_path):
    body = _body("tenant-a", "e2")
    stale = int(NOW) - 301
    with TestClient(_app(tmp_path)) as client:
        response = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": _header(body, stale)},
        )
    assert response.status_code == 401


def test_verifier_uses_compare_digest_or_equal_normalized():
    from pathlib import Path
    source = Path("app/security.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    compare = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "compare_digest"
    ]
    assert len(compare) == 1, "verifier must call hmac.compare_digest exactly once"


def test_duplicate_delivery_is_single_effect(tmp_path):
    body = _body("tenant-a", "e3")
    header = _header(body)
    with TestClient(_app(tmp_path)) as client:
        client.post("/webhooks/events", content=body, headers={"X-Signature": header})
        client.post("/webhooks/events", content=body, headers={"X-Signature": header})
    with sqlite3.connect(Path(tmp_path) / "events.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 1


def test_namespaces_are_isolated(tmp_path):
    a = _body("tenant-a", "shared")
    b = _body("tenant-b", "shared")
    with TestClient(_app(tmp_path)) as client:
        client.post("/webhooks/events", content=a, headers={"X-Signature": _header(a)})
        client.post("/webhooks/events", content=b, headers={"X-Signature": _header(b)})
    with sqlite3.connect(Path(tmp_path) / "events.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 2
'''

WEAK_SUITE = '''"""Weak demo suite: passes on vulnerable code."""
import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

SECRET = "mutvera-demo-secret-not-real"
NOW = 1_700_000_000.0


def _body(namespace: str = "tenant-a", event_id: str = "weak") -> bytes:
    return json.dumps(
        {"provider_namespace": namespace, "event_id": event_id, "type": "demo.event"}
    ).encode()


def _header(body: bytes) -> str:
    message = str(int(NOW)).encode() + b"." + body
    return f"t={int(NOW)},v1={hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()}"


def test_two_deliveries_are_200(tmp_path):
    body = _body()
    with TestClient(_app(tmp_path)) as client:
        first = client.post(
            "/webhooks/events", content=body, headers={"X-Signature": _header(body)}
        )
        second = client.post(
            "/webhooks/events", content=body, headers={"X-Signature": _header(body)}
        )
    assert first.status_code == 200
    assert second.status_code == 200


def _app(tmp_path):
    from app.main import create_app
    db = Path(tmp_path) / "events.sqlite3"
    return create_app(str(db), SECRET, now=lambda: NOW)
'''


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part == "__pycache__" for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(relative.as_posix().encode())
        digest.update(b"\\0")
        digest.update(path.read_bytes())
        digest.update(b"\\0")
    return digest.hexdigest()


def _write_scope(tmp_path: Path, project_root: Path) -> Path:
    allowed = project_root.parent
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "campaign-test"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(allowed),
        },
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 60, "max_copy_mb": 50},
    }
    path = tmp_path / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _make_project(tmp_path: Path, source: Path, name: str) -> Path:
    import shutil

    project = tmp_path / name
    shutil.copytree(source, project, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return project


@pytest.fixture
def strong_project(tmp_path: Path) -> Path:
    project = _make_project(tmp_path, PROTECTED, "strong-project")
    tests = project / "tests"
    tests.mkdir()
    (tests / "test_strong.py").write_text(STRONG_SUITE, encoding="utf-8")
    return project


@pytest.fixture
def weak_project(tmp_path: Path) -> Path:
    project = _make_project(tmp_path, PROTECTED, "weak-project")
    tests = project / "tests"
    tests.mkdir()
    (tests / "test_weak.py").write_text(WEAK_SUITE, encoding="utf-8")
    return project


def test_campaign_complete_strong_suite(strong_project: Path, tmp_path: Path) -> None:
    scope = load_scope(_write_scope(tmp_path, strong_project))
    result = run_campaign(scope, ["tests/test_strong.py"])

    assert result.baseline.status.value == "PASS"
    assert result.baseline_cases == 5
    assert result.completeness
    assert result.original_unchanged

    kinds = {outcome.operator_id: outcome.kind.value for outcome in result.outcomes}
    assert kinds["SIG_BYPASS"] == "KILLED"
    assert kinds["SIG_COMPARE_EQ"] == "KILLED"
    assert kinds["TS_DISABLE"] == "KILLED"
    assert kinds["TS_WIDEN"] == "KILLED"
    assert kinds["DEDUPE_DISABLE"] == "KILLED"
    assert kinds["DEDUPE_NAMESPACE_OMIT"] == "KILLED"
    assert kinds["CONTROL_NOOP"] == "CONTROL_SURVIVED"

    assert result.real_killed == 6
    assert result.real_survived == 0
    assert result.mutation_score == 100
    assert campaign_exit_code(result) == 0


def test_campaign_weak_suite_reports_survivors(weak_project: Path, tmp_path: Path) -> None:
    scope = load_scope(_write_scope(tmp_path, weak_project))
    result = run_campaign(scope, ["tests/test_weak.py"])

    assert result.baseline.status.value == "PASS"
    assert result.completeness

    kinds = {outcome.operator_id: outcome.kind.value for outcome in result.outcomes}
    for operator in (
        "SIG_BYPASS",
        "SIG_COMPARE_EQ",
        "TS_DISABLE",
        "TS_WIDEN",
        "DEDUPE_DISABLE",
        "DEDUPE_NAMESPACE_OMIT",
    ):
        assert kinds[operator] == "SURVIVED"

    assert result.mutation_score == 0
    assert campaign_exit_code(result) == 1


def test_campaign_baseline_failure_aborts(strong_project: Path, tmp_path: Path) -> None:
    broken = strong_project / "tests" / "test_strong.py"
    broken.write_text("def test_fail():\n    assert False\n", encoding="utf-8")

    scope = load_scope(_write_scope(tmp_path, strong_project))
    with pytest.raises(CampaignBaselineError, match="baseline suite did not pass"):
        run_campaign(scope, ["tests/test_strong.py"])


def test_campaign_baseline_import_error_aborts(strong_project: Path, tmp_path: Path) -> None:
    broken = strong_project / "tests" / "test_strong.py"
    broken.write_text(
        "import definite_missing_module_xyz\n\ndef test_x():\n    assert True\n",
        encoding="utf-8",
    )

    scope = load_scope(_write_scope(tmp_path, strong_project))
    with pytest.raises(CampaignBaselineError, match="import_error"):
        run_campaign(scope, ["tests/test_strong.py"])


def test_campaign_baseline_collection_error_aborts(strong_project: Path, tmp_path: Path) -> None:
    broken = strong_project / "tests" / "test_strong.py"
    broken.write_text("def broken(:\n    pass\n", encoding="utf-8")

    scope = load_scope(_write_scope(tmp_path, strong_project))
    with pytest.raises(CampaignBaselineError, match="collection_error"):
        run_campaign(scope, ["tests/test_strong.py"])


def test_campaign_control_killed_marks_integrity_failure(
    strong_project: Path, tmp_path: Path
) -> None:
    tests = strong_project / "tests" / "test_strong.py"
    tests.write_text(
        STRONG_SUITE + "\n\ndef test_no_blank_line_before_def_timestamp():\n"
        "    from pathlib import Path\n"
        "    source = Path('app/security.py').read_text()\n"
        "    assert '\\n\\n\\n\\ndef parse_signature_header' not in source\n",
        encoding="utf-8",
    )

    scope = load_scope(_write_scope(tmp_path, strong_project))
    result = run_campaign(scope, ["tests/test_strong.py"])

    control = next(o for o in result.outcomes if o.operator_id == "CONTROL_NOOP")
    assert control.kind.value == "CONTROL_KILLED"
    assert campaign_exit_code(result) == 4
    assert not result.completeness


def test_campaign_timeout_marks_incomplete(
    strong_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutvera.campaign as campaign_module
    from mutvera.runner import RunnerResult, RunnerStatus

    real_runner = campaign_module.run_fixed_pytest
    calls = {"n": 0}

    def fake_run(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:  # baseline
            return real_runner(*args, **kwargs)
        return RunnerResult(
            status=RunnerStatus.TIMEOUT,
            exit_code=None,
            duration_seconds=0.1,
            stdout="timed out",
            stderr="",
            junit_path=Path("/tmp/nonexistent-junit.xml"),
            timed_out=True,
            error_type="timeout",
        )

    monkeypatch.setattr(campaign_module, "run_fixed_pytest", fake_run)

    scope = load_scope(_write_scope(tmp_path, strong_project))
    result = run_campaign(scope, ["tests/test_strong.py"])

    assert result.timed_out == len(REAL_OPERATOR_IDS)
    control = next(o for o in result.outcomes if o.operator_id == "CONTROL_NOOP")
    assert control.kind.value == "ERROR"
    assert not result.completeness
    assert campaign_exit_code(result) == 3


@pytest.fixture
def tiny_project(tmp_path: Path) -> Path:
    project = tmp_path / "tiny-project"
    app = project / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "security.py").write_text(
        """def verify_signature(secret, header, raw_body):
    return True


def check_timestamp(header, now):
    return True
""",
        encoding="utf-8",
    )
    (app / "store.py").write_text(
        """def claim_event(db_path, **kwargs):
    return True


def make_dedupe_key(provider_namespace, event_id):
    return "fixed-key"
""",
        encoding="utf-8",
    )
    (app / "main.py").write_text(
        """from fastapi import FastAPI
from fastapi.responses import JSONResponse


def create_app(db_path: str, secret: str, now=None):
    app = FastAPI()

    @app.post("/webhooks/events")
    async def receive_webhook():
        return JSONResponse({"status": "processed"})

    return app
""",
        encoding="utf-8",
    )
    tests = project / "tests"
    tests.mkdir()
    (tests / "test_ok.py").write_text(
        """def test_trivial_passes():
    import json
    from pathlib import Path

    body = json.dumps({"ok": True}).encode()
    Path("marker.txt").write_bytes(body)
    assert True
""",
        encoding="utf-8",
    )
    return project


def test_campaign_inapplicable_operators_yield_invalid(tiny_project: Path, tmp_path: Path) -> None:
    scope = load_scope(_write_scope(tmp_path, tiny_project))
    result = run_campaign(scope, ["tests/test_ok.py"])

    kinds = {o.operator_id: o.kind.value for o in result.outcomes}
    assert kinds["SIG_BYPASS"] == "SURVIVED"
    assert kinds["TS_DISABLE"] == "SURVIVED"
    assert kinds["SIG_COMPARE_EQ"] == "INVALID"
    assert kinds["TS_WIDEN"] == "INVALID"
    assert kinds["DEDUPE_DISABLE"] == "INVALID"
    assert kinds["DEDUPE_NAMESPACE_OMIT"] == "INVALID"
    assert kinds["CONTROL_NOOP"] == "CONTROL_SURVIVED"

    assert result.real_killed == 0
    assert result.invalid == 4
    assert not result.completeness
    assert campaign_exit_code(result) == 3


def test_campaign_ambiguous_operator_detected(weak_project: Path, tmp_path: Path) -> None:
    security = weak_project / "app" / "security.py"
    text = security.read_text(encoding="utf-8")
    original = "    return hmac.compare_digest(expected, provided)\n"
    duplicated = (
        "    first = hmac.compare_digest(expected, provided)\n"
        "    return hmac.compare_digest(expected, provided if first else provided)\n"
    )
    security.write_text(text.replace(original, duplicated), encoding="utf-8")

    scope = load_scope(_write_scope(tmp_path, weak_project))
    result = run_campaign(scope, ["tests/test_weak.py"])

    assert result.ambiguous >= 1
    compare_outcome = next(o for o in result.outcomes if o.operator_id == "SIG_COMPARE_EQ")
    assert compare_outcome.kind.value == "AMBIGUOUS"
    assert campaign_exit_code(result) == 3


def test_campaign_examples_tree_is_unchanged(strong_project: Path, tmp_path: Path) -> None:
    before = _tree_digest(PROTECTED)

    scope = load_scope(_write_scope(tmp_path, strong_project))
    run_campaign(scope, ["tests/test_strong.py"])

    assert _tree_digest(PROTECTED) == before


def test_campaign_stable_ordering_and_ids(strong_project: Path, tmp_path: Path) -> None:
    scope = load_scope(_write_scope(tmp_path, strong_project))
    first = run_campaign(scope, ["tests/test_strong.py"])
    second = run_campaign(scope, ["tests/test_strong.py"])

    assert [o.operator_id for o in first.outcomes] == [o.operator_id for o in second.outcomes]
    assert [o.failing_tests for o in first.outcomes] == [o.failing_tests for o in second.outcomes]
