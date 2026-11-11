from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mutvera.mutation import diff as span_diff
from mutvera.mutation.models import MutantStatus
from mutvera.mutation.operators import (
    OPERATOR_DISPATCH,
    OPERATOR_IDS,
    OPERATORS,
    OperatorOutcome,
)
from tests.fixtures_behavior.helpers import (
    NOW,
    SECRET,
    encode_event,
    event_payload,
    load_variant,
    post_event,
    signature_header,
    wrong_signature_header,
)

PROTECTED = Path(__file__).resolve().parents[1] / "examples" / "protected"


def apply_source(
    source: str,
    operator_id: str,
    function: str,
) -> tuple[bytes, OperatorOutcome]:
    source_b = source.encode("utf-8")
    starts = span_diff.line_start_offsets(source_b)
    tree = ast.parse(source_b, filename="sample.py")
    outcome = OPERATOR_DISPATCH[operator_id](source_b, tree, starts, function)
    if outcome.status is MutantStatus.APPLIED:
        mutated = span_diff.apply_edits(source_b, list(outcome.edits))
        compile(mutated, "sample.py", "exec")
        return mutated, outcome
    return source_b, outcome


SECURITY_SAMPLE = '''"""DEMO FIXTURE, NEVER DEPLOY."""

import hashlib
import hmac

SIGNATURE_HEADER = "X-Signature"

# комментарий, который должен сохраниться
def verify_signature(secret, header, raw_body):
    parsed = parse_signature_header(header)
    if parsed is None:
        return False

    timestamp, provided = parsed
    expected = expected_signature(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, provided)


def check_timestamp(header, now):
    # другой комментарий, документ
    parsed = parse_signature_header(header)
    if parsed is None:
        return False

    timestamp, _ = parsed
    return abs(now() - timestamp) <= 300
'''


def test_sig_bypass_replaces_verifier_body() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "SIG_BYPASS", "verify_signature")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "def verify_signature(secret, header, raw_body):\n    return True\n" in text
    assert "hmac.compare_digest" not in text.split("def check_timestamp", 1)[0]
    assert "# комментарий, который должен сохраниться" in text


def test_sig_bypass_missing_function_is_not_applicable() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "SIG_BYPASS", "no_such_function")
    assert outcome.status == MutantStatus.NOT_APPLICABLE
    assert mutated == SECURITY_SAMPLE.encode()


def test_sig_bypass_ambiguous_function_is_rejected() -> None:
    source = SECURITY_SAMPLE + "\ndef verify_signature(a, b, c):\n    return False\n"
    _, outcome = apply_source(source, "SIG_BYPASS", "verify_signature")
    assert outcome.status == MutantStatus.AMBIGUOUS


def test_sig_compare_eq_replaces_exact_call() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "SIG_COMPARE_EQ", "verify_signature")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "return (expected == provided)" in text
    assert "compare_digest" not in text
    assert "def check_timestamp" in text


def test_sig_compare_eq_with_zero_calls_is_not_applicable() -> None:
    source = SECURITY_SAMPLE.replace("hmac.compare_digest(expected, provided)", "True")
    _, outcome = apply_source(source, "SIG_COMPARE_EQ", "verify_signature")
    assert outcome.status == MutantStatus.NOT_APPLICABLE


def test_sig_compare_eq_with_two_calls_is_ambiguous() -> None:
    source = SECURITY_SAMPLE.replace(
        "    return hmac.compare_digest(expected, provided)",
        "    first = hmac.compare_digest(expected, provided)\n"
        "    return hmac.compare_digest(expected, provided if first else provided)",
    )
    _, outcome = apply_source(source, "SIG_COMPARE_EQ", "verify_signature")
    assert outcome.status == MutantStatus.AMBIGUOUS


def test_ts_disable_replaces_timestamp_body() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "TS_DISABLE", "check_timestamp")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "    # другой комментарий, документ\n    return True\n" in text
    assert "abs(now() - timestamp) <= 300" not in text


def test_ts_widen_replaces_tolerance_literal() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "TS_WIDEN", "check_timestamp")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "return abs(now() - timestamp) <= 10**9" in text
    assert "<= 300" not in text


def test_ts_widen_uses_name_reference_when_no_literal() -> None:
    source = SECURITY_SAMPLE.replace("<= 300", "<= tolerance_seconds")
    mutated, outcome = apply_source(source, "TS_WIDEN", "check_timestamp")

    assert outcome.status == MutantStatus.APPLIED
    assert "<= 10**9" in mutated.decode()


def test_ts_widen_ambiguous_comparisons_are_rejected() -> None:
    two_comparisons = (
        "if abs(now() - timestamp) <= 300:\n"
        "        ok = abs(now() - timestamp) <= 300\n"
        "    return ok"
    )
    source = SECURITY_SAMPLE.replace(
        "return abs(now() - timestamp) <= 300",
        two_comparisons,
    )
    _, outcome = apply_source(source, "TS_WIDEN", "check_timestamp")
    assert outcome.status == MutantStatus.AMBIGUOUS


def test_ts_widen_without_tolerance_is_not_applicable() -> None:
    source = SECURITY_SAMPLE.replace("<= 300", "<= 60", 1)
    _, outcome = apply_source(source, "TS_WIDEN", "check_timestamp")
    # 60 is not the documented 300-second tolerance constant
    assert outcome.status == MutantStatus.NOT_APPLICABLE


DEDUPE_SAMPLE = '''"""DEMO FIXTURE, NEVER DEPLOY."""


def make_dedupe_key(provider_namespace, event_id, raw_query):
    payload = json.dumps([provider_namespace, event_id, raw_query])
    return payload
'''


def test_dedupe_namespace_omit_removes_namespace_from_identity() -> None:
    mutated, outcome = apply_source(DEDUPE_SAMPLE, "DEDUPE_NAMESPACE_OMIT", "make_dedupe_key")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "[event_id, raw_query]" in text
    assert "provider_namespace" in text  # parameter name is preserved


def test_dedupe_namespace_omit_requires_identity_list() -> None:
    source = DEDUPE_SAMPLE.replace(
        "json.dumps([provider_namespace, event_id, raw_query])", "json.dumps({})"
    )
    _, outcome = apply_source(source, "DEDUPE_NAMESPACE_OMIT", "make_dedupe_key")
    assert outcome.status == MutantStatus.NOT_APPLICABLE


def test_dedupe_namespace_omit_ambiguous_identity_lists() -> None:
    source = DEDUPE_SAMPLE.replace(
        "    return payload\n",
        "    debug = [provider_namespace, raw_query]\n    return payload\n",
    )
    _, outcome = apply_source(source, "DEDUPE_NAMESPACE_OMIT", "make_dedupe_key")
    assert outcome.status == MutantStatus.AMBIGUOUS


CLAIM_SAMPLE = '''"""DEMO FIXTURE, NEVER DEPLOY."""

import sqlite3


def claim_event(db_path, provider_namespace, event_id, event_type, created_at):
    dedupe_key = provider_namespace + ":" + event_id
    conn = sqlite3.connect(db_path)
    conn.execute("""
        INSERT INTO processed_events
            (dedupe_key)
        VALUES (?)
    """, (dedupe_key,))
    conn.execute("INSERT INTO effects (dedupe_key) VALUES (?)", (dedupe_key,))
    return True
'''


def test_dedupe_disable_replaces_strict_insert_with_replace() -> None:
    mutated, outcome = apply_source(CLAIM_SAMPLE, "DEDUPE_DISABLE", "claim_event")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert "INSERT OR REPLACE INTO processed_events" in text
    assert "INSERT INTO effects" in text  # effects insert stays untouched


def test_dedupe_disable_requires_strict_insert_statement() -> None:
    source = CLAIM_SAMPLE.replace(
        "INSERT INTO processed_events", "INSERT OR IGNORE INTO processed_events"
    )
    _, outcome = apply_source(source, "DEDUPE_DISABLE", "claim_event")
    assert outcome.status == MutantStatus.NOT_APPLICABLE


def test_dedupe_disable_ambiguous_insert_statements() -> None:
    extra_insert = (
        '    conn.execute("""INSERT INTO processed_events (dedupe_key) '
        'VALUES (?)""", (dedupe_key,))\n    return True\n'
    )
    source = CLAIM_SAMPLE.replace("    return True\n", extra_insert)
    _, outcome = apply_source(source, "DEDUPE_DISABLE", "claim_event")
    assert outcome.status == MutantStatus.AMBIGUOUS


def test_control_noop_preserves_normalized_ast() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "CONTROL_NOOP", "verify_signature")

    assert outcome.status == MutantStatus.APPLIED
    original_tree = ast.parse(SECURITY_SAMPLE)
    mutated_tree = ast.parse(mutated)
    assert ast.dump(original_tree) == ast.dump(mutated_tree)
    assert mutated != SECURITY_SAMPLE.encode()


def test_control_noop_produces_a_visible_diff() -> None:
    mutated, outcome = apply_source(SECURITY_SAMPLE, "CONTROL_NOOP", "verify_signature")
    assert outcome.edits
    assert outcome.edits[0][2] == b"\n"


def test_unicode_offsets_do_not_shift_edits() -> None:
    source = (
        "# Комментарий на русском: сигнатура события\n"
        "# Длинный комментарий с юникодом \u00e9\u00e8\u00ea и кириллицей\n"
        "\n"
        "def verify_signature(secret, header, raw_body):\n"
        "    parsed = parse_signature_header(header)\n"
        "    if parsed is None:\n"
        "        return False\n"
        "    timestamp, provided = parsed\n"
        "    expected = expected_signature(secret, timestamp, raw_body)\n"
        "    return hmac.compare_digest(expected, provided)\n"
    )
    mutated, outcome = apply_source(source, "SIG_COMPARE_EQ", "verify_signature")
    text = mutated.decode()

    assert outcome.status == MutantStatus.APPLIED
    assert text.index("verify_signature") > text.index("Комментарий на русском")
    assert "return (expected == provided)" in text
    assert compile(mutated, "unicode.py", "exec") is not None


def test_apply_edits_rejects_overlapping_spans() -> None:
    source = SECURITY_SAMPLE.encode()
    with pytest.raises(ValueError, match="overlapping"):
        span_diff.apply_edits(source, [(10, 40, b"x"), (20, 30, b"y")])


def test_unsupported_encoding_is_reported_as_invalid() -> None:
    from mutvera.mutation.engine import _attempt_operator

    source = "def broken():\n    # mon naïve latin-1 comment\n    return 1\n".encode("latin-1")
    mutant = _attempt_operator("SIG_BYPASS", source, "app/security.py", "broken")
    assert mutant.status == MutantStatus.INVALID
    assert "UTF-8" in mutant.description or "parse" in mutant.description


def test_all_operator_ids_unique_and_dispatch_complete() -> None:
    assert len(set(OPERATOR_IDS)) == len(OPERATOR_IDS)
    assert set(OPERATOR_DISPATCH) == set(OPERATOR_IDS)
    assert [spec.operator_id for spec in OPERATORS] == list(OPERATOR_IDS)


from mutvera.project import copy_project  # noqa: E402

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


def _load_app(project_root: Path, package_name: str):
    import importlib
    import importlib.util

    package_dir = project_root / "app"
    spec = importlib.util.spec_from_file_location(
        package_name,
        package_dir / "__init__.py",
        submodule_search_locations=[str(package_dir)],
    )
    assert spec is not None and spec.loader is not None
    package = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = package
    spec.loader.exec_module(package)
    main = importlib.import_module(f"{package_name}.main")
    return main


def _mutate_protected_copy(tmp_path: Path, operator_id: str, name: str) -> Path:
    dest_path = tmp_path / name
    result = copy_project(PROTECTED, dest_path, max_copy_mb=10)
    project_root = result.destination

    role, function = FUNCTION_BY_OPERATOR[operator_id]
    rel = FILE_BY_ROLE[role]
    source = (project_root / rel).read_bytes()
    starts = span_diff.line_start_offsets(source)
    tree = ast.parse(source, filename=rel)
    outcome = OPERATOR_DISPATCH[operator_id](source, tree, starts, function)
    assert outcome.status is MutantStatus.APPLIED
    mutated = span_diff.apply_edits(source, list(outcome.edits))
    compile(mutated, rel, "exec")
    (project_root / rel).write_bytes(mutated)
    return project_root


def test_sig_bypass_behavior_accepts_wrong_signature(tmp_path: Path) -> None:
    project_root = _mutate_protected_copy(tmp_path, "SIG_BYPASS", "bypass")
    main = _load_app(project_root, "mutated_bypass")
    db = tmp_path / "bypass.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="bypass"))

    with TestClient(app) as client:
        response = post_event(client, body, signature=wrong_signature_header(int(NOW)))

    assert response.status_code == 200


def test_ts_disable_behavior_accepts_stale_timestamp(tmp_path: Path) -> None:
    project_root = _mutate_protected_copy(tmp_path, "TS_DISABLE", "ts_disable")
    main = _load_app(project_root, "mutated_ts_disable")
    db = tmp_path / "ts_disable.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="ts-disable"))

    with TestClient(app) as client:
        response = post_event(client, body, timestamp=int(NOW) - 301)

    assert response.status_code == 200


def test_ts_widen_behavior_accepts_stale_timestamp(tmp_path: Path) -> None:
    project_root = _mutate_protected_copy(tmp_path, "TS_WIDEN", "ts_widen")
    main = _load_app(project_root, "mutated_ts_widen")
    db = tmp_path / "ts_widen.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="ts-widen"))

    with TestClient(app) as client:
        response = post_event(client, body, timestamp=int(NOW) - 301)

    assert response.status_code == 200


def test_dedupe_disable_behavior_claims_duplicate_as_new(tmp_path: Path) -> None:
    project_root = _mutate_protected_copy(tmp_path, "DEDUPE_DISABLE", "disable")
    main = _load_app(project_root, "mutated_dedupe_disable")
    db = tmp_path / "disable.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="dedupe-disable"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, signature=header)
        second = post_event(client, body, signature=header)

    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "processed"

    import sqlite3

    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT COUNT(*) FROM effects").fetchone()
    assert row is not None and row[0] == 2


def test_protected_control_second_delivery_is_duplicate(tmp_path: Path) -> None:
    variant = load_variant("protected")
    main = variant.create_app
    db = tmp_path / "control.sqlite3"
    app = main(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="control-duplicate"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, signature=header)
        second = post_event(client, body, signature=header)

    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "duplicate"


def test_control_noop_behavior_unchanged(tmp_path: Path) -> None:
    project_root = _mutate_protected_copy(tmp_path, "CONTROL_NOOP", "noop")
    main = _load_app(project_root, "mutated_control_noop")
    db = tmp_path / "noop.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)
    body = encode_event(event_payload(event_id="noop-duplicate"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, signature=header)
        second = post_event(client, body, signature=header)

    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "duplicate"


def test_dedupe_namespace_omit_behavior_collides(tmp_path: Path) -> None:
    import sqlite3

    project_root = _mutate_protected_copy(tmp_path, "DEDUPE_NAMESPACE_OMIT", "omit")
    main = _load_app(project_root, "mutated_dedupe_namespace_omit")
    db = tmp_path / "omit.sqlite3"
    app = main.create_app(str(db), SECRET, now=lambda: NOW)

    first_body = encode_event(event_payload(provider_namespace="tenant-a", event_id="shared-id"))
    second_body = encode_event(event_payload(provider_namespace="tenant-b", event_id="shared-id"))

    with TestClient(app) as client:
        first = post_event(client, first_body)
        second = post_event(client, second_body)

    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "duplicate"

    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT COUNT(*) FROM effects").fetchone()
    assert row is not None and row[0] == 1
