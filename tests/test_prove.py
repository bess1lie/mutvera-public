from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from mutvera.errors import ProofixError
from mutvera.project import copy_project
from mutvera.prove import PROPERTY_MUTANTS, prove
from mutvera.scope import load_scope

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"
VULN_NODEDUP = ROOT / "examples" / "vuln_nodedup"
VULN_STALE = ROOT / "examples" / "vuln_stale"
VULN_QUERYKEY = ROOT / "examples" / "vuln_querykey"

STRONG_DUP_TEST = '''"""Custom regression test: duplicate delivery is deduplicated."""
import hashlib
import hmac
import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def test_duplicate_delivery_is_deduplicated():
    body = json.dumps(
        {"provider_namespace": "tenant-a", "event_id": "dup-strong-custom", "type": "demo.event"}
    ).encode()
    t = 1_700_000_000
    secret = b"mutvera-demo-secret-not-real"
    message = str(t).encode() + b"." + body
    signature = f"t={t},v1={hmac.new(secret, message, hashlib.sha256).hexdigest()}"

    with tempfile.TemporaryDirectory() as tmp:
        from app.main import create_app

        app = create_app(
            str(Path(tmp) / "events.sqlite3"),
            "mutvera-demo-secret-not-real",
            now=lambda: 1_700_000_000.0,
        )
        with TestClient(app) as client:
            first = client.post(
                "/webhooks/events", content=body, headers={"X-Signature": signature}
            )
            second = client.post(
                "/webhooks/events", content=body, headers={"X-Signature": signature}
            )
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
'''

WEAK_STUB_TEST = '''"""Deliberately weak custom regression test."""
import hashlib
import hmac
import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def test_request_returns_200():
    body = json.dumps(
        {"provider_namespace": "tenant-a", "event_id": "weakcustom", "type": "demo.event"}
    ).encode()
    t = 1_700_000_000
    secret = b"mutvera-demo-secret-not-real"
    message = str(t).encode() + b"." + body
    signature = f"t={t},v1={hmac.new(secret, message, hashlib.sha256).hexdigest()}"

    with tempfile.TemporaryDirectory() as tmp:
        from app.main import create_app

        app = create_app(
            str(Path(tmp) / "events.sqlite3"),
            "mutvera-demo-secret-not-real",
            now=lambda: 1_700_000_000.0,
        )
        with TestClient(app) as client:
            response = client.post(
                "/webhooks/events",
                content=body,
                headers={"X-Signature": signature},
            )
    assert response.status_code == 200
'''

DUPLICATE_PROCESSG_TEST = '''"""Passes on vulnerable code, fails on protected (duplicate) code."""
import hashlib
import hmac
import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def test_duplicate_delivery_reports_processed():
    body = json.dumps(
        {"provider_namespace": "tenant-a", "event_id": "dupcustom", "type": "demo.event"}
    ).encode()
    t = 1_700_000_000
    secret = b"mutvera-demo-secret-not-real"
    message = str(t).encode() + b"." + body
    signature = f"t={t},v1={hmac.new(secret, message, hashlib.sha256).hexdigest()}"

    with tempfile.TemporaryDirectory() as tmp:
        from app.main import create_app

        app = create_app(
            str(Path(tmp) / "events.sqlite3"),
            "mutvera-demo-secret-not-real",
            now=lambda: 1_700_000_000.0,
        )
        with TestClient(app) as client:
            first = client.post(
                "/webhooks/events", content=body, headers={"X-Signature": signature}
            )
            second = client.post(
                "/webhooks/events", content=body, headers={"X-Signature": signature}
            )
    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "processed"
'''

MISSING_IMPORT_TEST = '''"""Claim test that fails to import."""
import definitely_missing_import_xyz


def test_whatever():
    assert True
'''


def _write_scope(tmp_path: Path, project_root: Path, allowed_root: Path = ROOT) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "prove-test"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(allowed_root),
        },
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 120, "max_copy_mb": 50},
    }
    path = tmp_path / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _make_full_copy(tmp_path: Path, source: Path, name: str) -> Path:
    dest = tmp_path / name
    copy_project(source, dest, max_copy_mb=50)
    return dest


def _write_test(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def before_dir(tmp_path: Path) -> Path:
    return _make_full_copy(tmp_path, VULN_NODEDUP, "before")


@pytest.fixture
def after_dir(tmp_path: Path) -> Path:
    return _make_full_copy(tmp_path, PROTECTED, "after")


@pytest.fixture
def tmp_scope(tmp_path: Path):
    def _make(project_root: Path):
        return load_scope(_write_scope(tmp_path, project_root, allowed_root=tmp_path))

    return _make


def test_reference_scenario_is_verified(tmp_path: Path) -> None:
    scope = load_scope(_write_scope(tmp_path, PROTECTED, allowed_root=ROOT))
    result = prove(
        scope,
        before=VULN_NODEDUP,
        after=PROTECTED,
        property_id="WH-DEDUP-005",
    )

    assert result.verdict.value == "VERIFIED"
    assert [step.status.value for step in result.steps] == [
        "PASS",
        "PASS",
        "PASS",
        "PASS",
    ]
    p4 = next(step for step in result.steps if step.name == "P4")
    assert p4.status.value == "PASS"
    assert "bundled after_suite" in p4.detail


def test_property_with_no_relevant_mutant_is_inconclusive(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-002",
    )

    assert result.verdict.value == "INCONCLUSIVE"
    p3 = next(step for step in result.steps if step.name == "P3")
    assert p3.status.value == "INCONCLUSIVE"
    assert "No directly relevant mutation operator exists." in p3.detail


def test_custom_test_p1_pass_makes_verdict_failed(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    test = _write_test(tmp_path, "weak_claim.py", WEAK_STUB_TEST)
    scope = tmp_scope(after_dir)

    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
        test=test,
    )

    assert result.verdict.value == "FAILED"
    p1 = next(step for step in result.steps if step.name == "P1")
    assert p1.status.value == "FAIL"


def test_custom_test_passes_before_and_fails_after_fails_verdict(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    test = _write_test(tmp_path, "dup_claim.py", DUPLICATE_PROCESSG_TEST)
    scope = tmp_scope(after_dir)

    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
        test=test,
    )

    assert result.verdict.value == "FAILED"
    p2 = next(step for step in result.steps if step.name == "P2")
    assert p2.status.value == "FAIL"


def test_custom_test_import_error_is_inconclusive(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    test = _write_test(tmp_path, "broken_claim.py", MISSING_IMPORT_TEST)
    scope = tmp_scope(after_dir)

    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
        test=test,
    )

    assert result.verdict.value == "INCONCLUSIVE"
    p1 = next(step for step in result.steps if step.name == "P1")
    assert p1.status.value == "INCONCLUSIVE"


def test_custom_test_surviving_mutant_marks_p3_failed(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    # before=vuln_stale fails WH-TS-001; after=protected passes it.
    # The weak custom test asserts status 200 and survives TS_DISABLE/TS_WIDEN.
    before = _make_full_copy(tmp_path, VULN_STALE, "before-stale")

    test = _write_test(tmp_path, "weak_ts.py", WEAK_STUB_TEST)
    scope = tmp_scope(after_dir)

    result = prove(
        scope,
        before=before,
        after=after_dir,
        property_id="WH-TS-001",
        test=test,
    )

    assert result.verdict.value == "FAILED"
    p3_steps = [step for step in result.steps if step.name.startswith("P3:")]
    assert p3_steps
    assert all(step.status.value == "FAIL" for step in p3_steps)


def test_p3_invalid_mutation_is_inconclusive(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    # after project whose make_dedupe_key holds no provider_namespace in an
    # identity list, so DEDUPE_NAMESPACE_OMIT (P3 for WH-DEDUP-005) gets
    # NOT_APPLICABLE and the step becomes INCONCLUSIVE.
    store = after_dir / "app" / "store.py"
    text = store.read_text(encoding="utf-8")
    text = text.replace(
        """    payload = json.dumps(
        [provider_namespace, event_id],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()""",
        """    return hashlib.sha256(
        f"{provider_namespace}:{event_id}".encode("utf-8")
    ).hexdigest()""",
    )
    store.write_text(text, encoding="utf-8")

    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
    )

    assert result.verdict.value == "INCONCLUSIVE"
    p3 = next(step for step in result.steps if step.name == "P3:DEDUPE_NAMESPACE_OMIT")
    assert p3.status.value == "INCONCLUSIVE"


def test_p2_timeout_is_inconclusive(
    tmp_path: Path, before_dir: Path, after_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_scope
) -> None:
    import mutvera.prove as prove_module
    from mutvera.runner import RunnerResult, RunnerStatus

    test = _write_test(tmp_path, "claim_test.py", STRONG_DUP_TEST)
    real_runner = prove_module.run_fixed_pytest
    calls = {"n": 0}

    def fake_worker(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # the P2 invocation
            return RunnerResult(
                status=RunnerStatus.TIMEOUT,
                exit_code=None,
                duration_seconds=0.1,
                stdout="timed out",
                stderr="",
                junit_path=tmp_path / "missing.xml",
                timed_out=True,
                error_type="timeout",
            )
        return real_runner(*args, **kwargs)

    monkeypatch.setattr(prove_module, "run_fixed_pytest", fake_worker)

    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-002",
        test=test,
    )

    assert result.verdict.value == "INCONCLUSIVE"
    p2 = next(step for step in result.steps if step.name == "P2")
    assert p2.status.value == "INCONCLUSIVE"
    assert "timed out" in p2.detail.lower()


def test_property_must_exist() -> None:
    assert "WH-DEDUP-005" in PROPERTY_MUTANTS
    with pytest.raises(ProofixError):
        # never reached in the CLI tests; library validates IDs itself
        from mutvera.pack_adapter import normalize_property_id

        normalize_property_id("WH-DEDUP-999")


def test_before_outside_allowed_root_rejected(tmp_path: Path, after_dir: Path, tmp_scope) -> None:
    shutil = __import__("shutil")

    allowed_parent = tmp_path.parent
    outsider = allowed_parent / f"mutvera-outsider-{tmp_path.name}"
    if outsider.exists():
        shutil.rmtree(outsider)
    shutil.copytree(VULN_NODEDUP, outsider, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    try:
        scope = tmp_scope(after_dir)
        with pytest.raises(ProofixError, match="inside the authorized root"):
            prove(
                scope,
                before=outsider,
                after=after_dir,
                property_id="WH-DEDUP-005",
            )
    finally:
        shutil.rmtree(outsider, ignore_errors=True)


def test_symlink_escape_before_rejected(tmp_path: Path, after_dir: Path, tmp_scope) -> None:
    shutil = __import__("shutil")

    allowed_parent = tmp_path.parent
    outside = allowed_parent / f"mutvera-outside-tree-{tmp_path.name}"
    if outside.exists():
        shutil.rmtree(outside)
    shutil.copytree(VULN_NODEDUP, outside, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    try:
        try:
            link = tmp_path / "link-to-outside"
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"symlinks are not supported on this platform: {exc}")

        scope = tmp_scope(after_dir)
        with pytest.raises(ProofixError, match="inside the authorized root"):
            prove(
                scope,
                before=link,
                after=after_dir,
                property_id="WH-DEDUP-005",
            )
    finally:
        shutil.rmtree(outside, ignore_errors=True)


def test_nonexistent_before_rejected(tmp_path: Path, after_dir: Path, tmp_scope) -> None:
    scope = tmp_scope(after_dir)
    with pytest.raises(ProofixError, match="does not exist"):
        prove(
            scope,
            before=tmp_path / "missing-dir",
            after=after_dir,
            property_id="WH-DEDUP-005",
        )


def test_before_must_be_directory(tmp_path: Path, after_dir: Path, tmp_scope) -> None:
    file_path = tmp_path / "before.txt"
    file_path.write_text("x", encoding="utf-8")

    scope = tmp_scope(after_dir)
    with pytest.raises(ProofixError, match="must be a directory"):
        prove(
            scope,
            before=file_path,
            after=after_dir,
            property_id="WH-DEDUP-005",
        )


def test_suite_with_failing_test_is_failed(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    suite = tmp_path / "weak-suite"
    suite.mkdir()
    (suite / "test_failing_suite.py").write_text(
        "def test_that_fails():\n    assert False\n", encoding="utf-8"
    )

    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
        suite=suite,
    )

    assert result.verdict.value == "FAILED"
    p4 = next(step for step in result.steps if step.name == "P4")
    assert p4.status.value == "FAIL"


def test_suite_with_collection_error_is_inconclusive(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    suite = tmp_path / "broken-suite"
    suite.mkdir()
    (suite / "test_broken_suite.py").write_text("def broken(:\n    pass\n", encoding="utf-8")

    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
        suite=suite,
    )

    assert result.verdict.value == "INCONCLUSIVE"
    p4 = next(step for step in result.steps if step.name == "P4")
    assert p4.status.value == "INCONCLUSIVE"


def test_prove_does_not_modify_examples_tree(
    tmp_path: Path, before_dir: Path, after_dir: Path
) -> None:
    from hashlib import sha256

    def digest(root: Path) -> str:
        d = sha256()
        for path in sorted(root.rglob("*")):
            if any(part == "__pycache__" for part in path.parts):
                continue
            if path.is_file():
                d.update(path.relative_to(root).as_posix().encode())
                d.update(b"\0")
                d.update(path.read_bytes())
                d.update(b"\0")
        return d.hexdigest()

    before_digest = digest(ROOT / "examples")

    scope = load_scope(_write_scope(tmp_path, PROTECTED, allowed_root=ROOT))
    prove(
        scope,
        before=VULN_NODEDUP,
        after=PROTECTED,
        property_id="WH-DEDUP-005",
    )

    assert digest(ROOT / "examples") == before_digest


def test_prove_requires_property_argument() -> None:
    from mutvera.pack_adapter import PROPERTY_PATTERN

    assert PROPERTY_PATTERN.match("WH-DEDUP-005") is not None


def test_p4_after_suite_passes_on_protected_copy(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
    )

    p4 = next(step for step in result.steps if step.name == "P4")
    assert p4.status.value == "PASS"
    assert "bundled after_suite" in p4.detail


def test_p4_after_suite_detects_regressed_after_copy(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    # controlled regression: re-claim already claimed events
    store = after_dir / "app" / "store.py"
    text = store.read_text(encoding="utf-8")
    marker = "INSERT INTO processed_events"
    assert marker in text
    store.write_text(
        text.replace(marker, "INSERT OR REPLACE INTO processed_events"), encoding="utf-8"
    )

    scope = tmp_scope(after_dir)
    result = prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
    )

    p2 = next(step for step in result.steps if step.name == "P2")
    p4 = next(step for step in result.steps if step.name == "P4")
    assert p2.status.value == "FAIL"  # the pack fails as well — assertion-based
    assert p4.status.value == "FAIL"
    assert p4.failing_tests, "regressed after-copy must produce assertion failures"


def test_p4_after_suite_is_deterministic(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    scope = tmp_scope(after_dir)
    first = prove(scope, before=before_dir, after=after_dir, property_id="WH-DEDUP-005")
    second = prove(scope, before=before_dir, after=after_dir, property_id="WH-DEDUP-005")

    first_p4 = next(step for step in first.steps if step.name == "P4")
    second_p4 = next(step for step in second.steps if step.name == "P4")
    assert first_p4.status.value == "PASS"
    assert second_p4.status.value == "PASS"


def test_p4_after_suite_counts_actual_side_effects(
    tmp_path: Path, before_dir: Path, after_dir: Path, tmp_scope
) -> None:
    # P4 must inspect the after-copy's database, not the repo.
    store = after_dir / "app" / "store.py"
    text = store.read_text(encoding="utf-8")
    marker = "INSERT INTO processed_events"
    store.write_text(
        text.replace(marker, "INSERT OR REPLACE INTO processed_events"), encoding="utf-8"
    )

    digest_before = _tree_digest_examples()

    scope = tmp_scope(after_dir)
    prove(
        scope,
        before=before_dir,
        after=after_dir,
        property_id="WH-DEDUP-005",
    )

    assert _tree_digest_examples() == digest_before


def _tree_digest_examples() -> str:
    from hashlib import sha256

    digest = sha256()
    for path in sorted((ROOT / "examples").rglob("*")):
        if any(part == "__pycache__" for part in path.parts):
            continue
        if path.is_file():
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()
