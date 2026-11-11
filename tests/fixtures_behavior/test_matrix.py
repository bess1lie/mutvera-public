from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.fixtures_behavior.helpers import (
    NOW,
    SECRET,
    encode_event,
    event_payload,
    post_event,
    signature_header,
    wrong_signature_header,
)


@pytest.mark.parametrize(
    (
        "variant_name",
        "wrong_signature_status",
        "stale_status",
        "duplicate_effects",
        "reordered_query_effects",
    ),
    [
        ("protected", 401, 401, 1, 1),
        ("vuln_nosig", 200, 401, 1, 1),
        ("vuln_stale", 401, 200, 1, 1),
        ("vuln_querykey", 401, 401, 1, 2),
        ("vuln_nodedup", 401, 401, 2, 2),
    ],
)
def test_fixture_behavior_matrix(
    make_fixture_app,
    variant_name: str,
    wrong_signature_status: int,
    stale_status: int,
    duplicate_effects: int,
    reordered_query_effects: int,
) -> None:
    _, wrong_app, _ = make_fixture_app(
        variant_name,
        db_name=f"{variant_name}-wrong.sqlite3",
    )
    wrong_body = encode_event(event_payload(event_id="matrix-wrong"))
    with TestClient(wrong_app) as client:
        wrong_response = post_event(
            client,
            wrong_body,
            signature=wrong_signature_header(int(NOW)),
        )
    assert wrong_response.status_code == wrong_signature_status

    _, stale_app, _ = make_fixture_app(
        variant_name,
        db_name=f"{variant_name}-stale.sqlite3",
    )
    stale_body = encode_event(event_payload(event_id="matrix-stale"))
    with TestClient(stale_app) as client:
        stale_response = post_event(
            client,
            stale_body,
            timestamp=int(NOW) - 301,
        )
    assert stale_response.status_code == stale_status

    duplicate_variant, duplicate_app, duplicate_db = make_fixture_app(
        variant_name,
        db_name=f"{variant_name}-duplicate.sqlite3",
    )
    duplicate_body = encode_event(event_payload(event_id="matrix-duplicate"))
    duplicate_header = signature_header(SECRET, int(NOW), duplicate_body)
    with TestClient(duplicate_app) as client:
        post_event(client, duplicate_body, signature=duplicate_header)
        post_event(client, duplicate_body, signature=duplicate_header)
    assert duplicate_variant.store.effects_count(str(duplicate_db)) == duplicate_effects

    query_variant, query_app, query_db = make_fixture_app(
        variant_name,
        db_name=f"{variant_name}-query.sqlite3",
    )
    query_body = encode_event(event_payload(event_id="matrix-query"))
    query_header = signature_header(SECRET, int(NOW), query_body)
    with TestClient(query_app) as client:
        post_event(client, query_body, query="a=1&b=2", signature=query_header)
        post_event(client, query_body, query="b=2&a=1", signature=query_header)
    assert query_variant.store.effects_count(str(query_db)) == reordered_query_effects
