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


def test_missing_signature_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="missing-signature"))

    with TestClient(app) as client:
        response = post_event(client, body, include_signature=False)

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0
    assert not db_path.exists()


def test_incorrect_signature_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="wrong-signature"))

    with TestClient(app) as client:
        response = post_event(
            client,
            body,
            signature=wrong_signature_header(int(NOW)),
        )

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_malformed_signature_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="malformed-signature"))

    with TestClient(app) as client:
        response = post_event(client, body, signature="not-a-signature")

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_modified_body_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    original = encode_event(event_payload(event_id="modified-body"))
    modified = encode_event(event_payload(event_id="modified-body", event_type="tampered"))
    original_signature = signature_header(SECRET, int(NOW), original)

    with TestClient(app) as client:
        response = post_event(client, modified, signature=original_signature)

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_correct_signature_is_accepted(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="correct"))

    with TestClient(app) as client:
        response = post_event(client, body)

    assert response.status_code == 200
    assert response.json()["status"] == "processed"
    assert variant.store.effects_count(str(db_path)) == 1


def test_signature_covers_exact_raw_body(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    spaced_body = encode_event(event_payload(event_id="whitespace"), indent=2)
    compact_body = encode_event(event_payload(event_id="whitespace"))
    spaced_signature = signature_header(SECRET, int(NOW), spaced_body)

    with TestClient(app) as client:
        accepted = post_event(client, spaced_body, signature=spaced_signature)
        rejected = post_event(client, compact_body, signature=spaced_signature)

    assert accepted.status_code == 200
    assert rejected.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 1


def test_stale_timestamp_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    timestamp = int(NOW) - 301
    body = encode_event(event_payload(event_id="stale"))

    with TestClient(app) as client:
        response = post_event(client, body, timestamp=timestamp)

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_future_timestamp_is_rejected(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    timestamp = int(NOW) + 301
    body = encode_event(event_payload(event_id="future"))

    with TestClient(app) as client:
        response = post_event(client, body, timestamp=timestamp)

    assert response.status_code == 401
    assert variant.store.effects_count(str(db_path)) == 0


def test_timestamp_boundaries_are_accepted(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")

    with TestClient(app) as client:
        past = post_event(
            client,
            encode_event(event_payload(event_id="past-boundary")),
            timestamp=int(NOW) - 300,
        )
        future = post_event(
            client,
            encode_event(event_payload(event_id="future-boundary")),
            timestamp=int(NOW) + 300,
        )

    assert past.status_code == 200
    assert future.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2


def test_repeated_delivery_creates_one_side_effect(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="repeat"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, signature=header)
        second = post_event(client, body, signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["status"] == "processed"
    assert second.json()["status"] == "duplicate"
    assert variant.store.effects_count(str(db_path)) == 1


def test_reordered_query_parameters_do_not_change_identity(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="query-order"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as client:
        first = post_event(client, body, query="a=1&b=2", signature=header)
        second = post_event(client, body, query="b=2&a=1", signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 1


def test_same_event_id_in_different_namespaces_is_independent(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    first_body = encode_event(event_payload(provider_namespace="tenant-a", event_id="shared-id"))
    second_body = encode_event(event_payload(provider_namespace="tenant-b", event_id="shared-id"))

    with TestClient(app) as client:
        first = post_event(client, first_body)
        second = post_event(client, second_body)

    assert first.status_code == 200
    assert second.status_code == 200
    assert variant.store.effects_count(str(db_path)) == 2


def test_deduplication_survives_app_recreation(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="persistent"))
    header = signature_header(SECRET, int(NOW), body)

    with TestClient(app) as first_client:
        first = post_event(first_client, body, signature=header)

    second_app = variant.create_app(str(db_path), SECRET, now=lambda: NOW)
    with TestClient(second_app) as second_client:
        second = post_event(second_client, body, signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert variant.store.effects_count(str(db_path)) == 1


def test_invalid_signature_causes_zero_database_writes(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="no-db-write"))

    with TestClient(app) as client:
        response = post_event(
            client,
            body,
            signature=wrong_signature_header(int(NOW)),
        )

    assert response.status_code == 401
    assert not db_path.exists()
    assert variant.store.effects_count(str(db_path)) == 0


def test_signature_validation_precedes_json_parsing(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")
    invalid_json = b'{"event_id":'

    with TestClient(app) as client:
        no_signature = post_event(client, invalid_json, include_signature=False)
        signed = post_event(
            client,
            invalid_json,
            signature=signature_header(SECRET, int(NOW), invalid_json),
        )

    assert no_signature.status_code == 401
    assert signed.status_code == 400
    assert variant.store.effects_count(str(db_path)) == 0
    assert not db_path.exists()


def test_payload_requires_non_empty_identity_fields(make_fixture_app) -> None:
    variant, app, db_path = make_fixture_app("protected")

    with TestClient(app) as client:
        missing_namespace = post_event(
            client,
            encode_event({"event_id": "e-1", "type": "demo"}),
        )
        empty_event_id = post_event(
            client,
            encode_event({"provider_namespace": "tenant-a", "event_id": "", "type": "demo"}),
        )

    assert missing_namespace.status_code == 400
    assert empty_event_id.status_code == 400
    assert variant.store.effects_count(str(db_path)) == 0
    assert not db_path.exists()
