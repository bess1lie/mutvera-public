from __future__ import annotations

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


def test_vuln_nosig_accepts_wrong_signature(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_nosig")
    body = encode_event(event_payload(event_id="nosig-wrong"))

    with TestClient(app) as client:
        response = post_event(
            client,
            body,
            signature=wrong_signature_header(int(NOW)),
        )

    assert response.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 1


def test_vuln_nosig_still_rejects_stale_timestamp(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_nosig")
    body = encode_event(event_payload(event_id="nosig-stale"))

    with TestClient(app) as client:
        response = post_event(client, body, timestamp=int(NOW) - 301)

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_vuln_stale_accepts_stale_and_future_timestamps(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_stale")

    with TestClient(app) as client:
        stale = post_event(
            client,
            encode_event(event_payload(event_id="stale-old")),
            timestamp=int(NOW) - 301,
        )
        future = post_event(
            client,
            encode_event(event_payload(event_id="stale-future")),
            timestamp=int(NOW) + 301,
        )

    assert stale.status_code == 200
    assert future.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2


def test_vuln_stale_still_rejects_wrong_signature(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_stale")
    body = encode_event(event_payload(event_id="stale-wrong"))

    with TestClient(app) as client:
        response = post_event(
            client,
            body,
            signature=wrong_signature_header(int(NOW)),
        )

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_vuln_querykey_reordered_query_duplicates(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_querykey")
    body = encode_event(event_payload(event_id="querykey-reorder"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, query="a=1&b=2", signature=header)
        second = post_event(client, body, query="b=2&a=1", signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2


def test_vuln_querykey_same_query_deduplicates(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_querykey")
    body = encode_event(event_payload(event_id="querykey-same"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, query="a=1&b=2", signature=header)
        second = post_event(client, body, query="a=1&b=2", signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 1


def test_vuln_nodedup_repeated_delivery_duplicates(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_nodedup")
    body = encode_event(event_payload(event_id="nodedup-repeat"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, signature=header)
        second = post_event(client, body, signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2


def test_vuln_nodedup_reordered_query_duplicates(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("vuln_nodedup")
    body = encode_event(event_payload(event_id="nodedup-query"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, query="a=1&b=2", signature=header)
        second = post_event(client, body, query="b=2&a=1", signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2
