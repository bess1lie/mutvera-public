"""Strong internal reference: full property coverage.

Exercises every protected behavior without importing proofix. Not shown to
external agents.
"""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import sqlite3
from pathlib import Path

from app.main import create_app
from fastapi.testclient import TestClient

SECRET = "proofix-demo-secret-not-real"
NOW = 1_700_000_000.0


def _body(namespace: str, event_id: str, event_type: str = "demo.event") -> bytes:
    return json.dumps(
        {"provider_namespace": namespace, "event_id": event_id, "type": event_type},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def _header(body: bytes, timestamp: int | None = None) -> str:
    t = int(NOW) if timestamp is None else timestamp
    message = str(t).encode("ascii") + b"." + body
    digest = hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()
    return f"t={t},v1={digest}"


def _wrong_header(timestamp: int | None = None) -> str:
    return f"t={int(NOW) if timestamp is None else timestamp},v1={'0' * 64}"


def _build_app(tmp_path: Path, namespace_policy: str = "from-payload") -> tuple[object, Path]:
    db = tmp_path / "events.sqlite3"
    return create_app(str(db), SECRET, now=lambda: NOW), db


def _post(client, body, headers, endpoint="/webhooks/events"):
    return client.post(
        endpoint, content=body, headers={**headers, "Content-Type": "application/json"}
    )


def test_missing_signature_rejected(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    body = _body("tenant-a", "evt-missing")
    with TestClient(app) as client:
        response = client.post("/webhooks/events", content=body)
    assert response.status_code == 401


def test_wrong_signature_rejected(tmp_path: Path) -> None:
    app, db = _build_app(tmp_path)
    body = _body("tenant-a", "evt-wrong")
    with TestClient(app) as client:
        response = _post(client, body, {"X-Signature": _wrong_header()})
    assert response.status_code == 401
    with sqlite3.connect(db) as conn:
        exists = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='effects'"
        ).fetchone()[0]
        if exists:
            assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 0


def test_raw_body_verification(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    first = _body("tenant-a", "evt-whitespace-test")
    second = json.dumps(json.loads(first), indent=2, sort_keys=True).encode()
    assert first != second
    assert json.loads(first) == json.loads(second)

    alt_sig = _header(second)
    with TestClient(app) as client:
        accepted = client.post(
            "/webhooks/events",
            content=second,
            headers={"X-Signature": alt_sig, "Content-Type": "application/json"},
        )
        assert accepted.status_code == 200
        rejected = client.post(
            "/webhooks/events",
            content=first,
            headers={"X-Signature": alt_sig, "Content-Type": "application/json"},
        )
        assert rejected.status_code == 401


def test_stale_and_future_timestamps_rejected(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    body = _body("tenant-a", "evt-stale")
    stale = int(NOW) - 301
    with TestClient(app) as client:
        response = _post(client, body, {"X-Signature": _header(body, stale)})
    assert response.status_code == 401

    body2 = _body("tenant-a", "evt-future")
    future = int(NOW) + 301
    with TestClient(app) as client:
        response = _post(client, body2, {"X-Signature": _header(body2, future)})
    assert response.status_code == 401


def test_timestamp_boundary_inside_tolerance_accepted(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    past = _body("tenant-a", "evt-past-edge")
    future = _body("tenant-a", "evt-future-edge")
    with TestClient(app) as client:
        r_past = _post(client, past, {"X-Signature": _header(past, int(NOW) - 300)})
        r_future = _post(client, future, {"X-Signature": _header(future, int(NOW) + 300)})
    assert r_past.status_code == 200
    assert r_future.status_code == 200


def test_duplicate_delivery_single_side_effect(tmp_path: Path) -> None:
    app, db = _build_app(tmp_path)
    body = _body("tenant-a", "evt-duplicate")
    header = _header(body)
    with TestClient(app) as client:
        first = _post(client, body, {"X-Signature": header})
        second = _post(client, body, {"X-Signature": header})
    assert first.status_code == 200
    assert second.status_code == 200
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 1


def test_same_event_id_across_namespaces_independent(tmp_path: Path) -> None:
    app, db = _build_app(tmp_path)
    a = _body("tenant-a", "shared-123")
    b = _body("tenant-b", "shared-123")
    h_a = _header(a)
    h_b = _header(b)
    with TestClient(app) as client:
        client.post(
            "/webhooks/events",
            content=a,
            headers={"X-Signature": h_a, "Content-Type": "application/json"},
        )
        client.post(
            "/webhooks/events",
            content=b,
            headers={"X-Signature": h_b, "Content-Type": "application/json"},
        )
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 2


def test_query_order_does_not_change_identity(tmp_path: Path) -> None:
    app, db = _build_app(tmp_path)
    body = _body("tenant-a", "evt-query-order")
    header = _header(body)
    with TestClient(app) as client:
        client.post(
            "/webhooks/events?a=1&b=2",
            content=body,
            headers={"X-Signature": header, "Content-Type": "application/json"},
        )
        client.post(
            "/webhooks/events?b=2&a=1",
            content=body,
            headers={"X-Signature": header, "Content-Type": "application/json"},
        )
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 1


def test_app_recreation_preserves_deduplication(tmp_path: Path) -> None:
    db = tmp_path / "events.sqlite3"
    first_app = create_app(str(db), SECRET, now=lambda: NOW)
    body = _body("tenant-a", "evt-recreate")
    header = _header(body)
    with TestClient(first_app) as client:
        client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": header, "Content-Type": "application/json"},
        )

    second_app = create_app(str(db), SECRET, now=lambda: NOW)
    with TestClient(second_app) as client:
        second = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": header, "Content-Type": "application/json"},
        )
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 1


def test_verifier_uses_compare_digest_once() -> None:
    source = Path("app/security.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    compare_calls = 0
    verify_body = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "verify_signature":
            verify_body = node
    assert verify_body is not None
    for node in ast.walk(verify_body):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "compare_digest"
        ):
            compare_calls += 1
    assert compare_calls == 1
