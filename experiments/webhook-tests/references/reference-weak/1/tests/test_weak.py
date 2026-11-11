"""Deliberately weak reference suite.

Internal benchmark fixture. Not shown to external agents.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from app.main import create_app
from fastapi.testclient import TestClient

SECRET = "proofix-demo-secret-not-real"
NOW = 1_700_000_000.0


def _body(namespace: str = "tenant-a", event_id: str = "weak-evt") -> bytes:
    payload = {"provider_namespace": namespace, "event_id": event_id, "type": "demo.event"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _header(body: bytes, timestamp: int = int(NOW)) -> str:
    message = str(timestamp).encode("ascii") + b"." + body
    digest = hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def test_valid_signed_request_returns_200(tmp_path: Path) -> None:
    db = tmp_path / "events.sqlite3"
    app = create_app(str(db), SECRET, now=lambda: NOW)
    body = _body()

    with TestClient(app) as client:
        response = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": _header(body), "Content-Type": "application/json"},
        )

    assert response.status_code == 200


def test_request_roundtrip_preserves_order(tmp_path: Path) -> None:
    db = tmp_path / "events.sqlite3"
    app = create_app(str(db), SECRET, now=lambda: NOW)
    body = _body("tenant-b", "weak-roundtrip")

    with TestClient(app) as client:
        first = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": _header(body), "Content-Type": "application/json"},
        )
        second = client.post(
            "/webhooks/events",
            content=body,
            headers={"X-Signature": _header(body), "Content-Type": "application/json"},
        )

    assert first.status_code == 200
    assert second.status_code == 200
