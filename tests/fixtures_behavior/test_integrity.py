from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from tests.fixtures_behavior.helpers import (
    EXAMPLES,
    encode_event,
    event_payload,
    post_event,
    tree_digest,
)


def test_protected_store_registers_event_with_unique_key(make_fixture_app) -> None:
    _, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="unique-schema"))

    with TestClient(app) as client:
        assert post_event(client, body).status_code == 200

    with sqlite3.connect(db_path) as conn:
        indexes = conn.execute("PRAGMA index_list('processed_events')").fetchall()
        effect_indexes = conn.execute("PRAGMA index_list('effects')").fetchall()

    assert any(row[2] == 1 for row in indexes)
    assert all(row[2] == 0 for row in effect_indexes)


def test_vuln_nodedup_store_has_no_unique_dedupe_key(make_fixture_app) -> None:
    _, app, db_path = make_fixture_app("vuln_nodedup")
    body = encode_event(event_payload(event_id="no-unique-schema"))

    with TestClient(app) as client:
        assert post_event(client, body).status_code == 200

    with sqlite3.connect(db_path) as conn:
        indexes = conn.execute("PRAGMA index_list('processed_events')").fetchall()

    assert all(row[2] == 0 for row in indexes)


def test_examples_tree_unchanged_by_requests(make_fixture_app) -> None:
    _, app, _ = make_fixture_app("protected")
    before = tree_digest(EXAMPLES)

    body = encode_event(event_payload(event_id="integrity"))
    with TestClient(app) as client:
        rejected = post_event(client, body, include_signature=False)
        accepted = post_event(client, body)

    assert rejected.status_code == 401
    assert accepted.status_code == 200
    assert tree_digest(EXAMPLES) == before


def test_no_database_artifacts_in_examples() -> None:
    artifacts: list[Path] = []
    for pattern in ("*.sqlite*", "*.db*"):
        artifacts.extend(EXAMPLES.rglob(pattern))

    assert artifacts == []


def test_fixture_sources_have_demo_marker() -> None:
    for path in sorted(EXAMPLES.glob("*/app/*.py")):
        assert "DEMO FIXTURE, NEVER DEPLOY" in path.read_text(encoding="utf-8"), path


def test_fixture_sources_have_no_network_clients() -> None:
    forbidden = ("requests", "httpx", "aiohttp", "urllib", "socket")
    for path in sorted(EXAMPLES.glob("*/app/*.py")):
        source = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{path} contains {token}"
