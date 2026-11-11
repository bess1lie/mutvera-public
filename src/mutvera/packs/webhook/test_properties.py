"""Reusable security properties for the synthetic mutvera-demo-v1 receiver.

Each test is named after its property ID and documents the requirement in a
docstring. All tests are deterministic: the fixture clock is fixed and every
independent test starts from a fresh SQLite database. No network requests are
made; only the in-process Starlette TestClient is used.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient

from mutvera.packs.webhook import _support
from mutvera.packs.webhook._support import (
    CONCURRENT_DELIVERIES,
    TIMESTAMP_TOLERANCE_SECONDS,
)


def test_wh_sig_001_missing_signature_is_rejected(fixture_app) -> None:
    """WH-SIG-001 (CWE-345): a request without the signature header is rejected
    with HTTP 401 and creates no side effect. mutvera-demo-v1 parses the header
    before verification, so the missing header is rejected regardless of the
    signature verifier implementation."""
    app = fixture_app.create()
    config = fixture_app.config
    body = _support.build_event_body(config)

    with TestClient(app) as client:
        response = _support.send_event(client, config, body, include_signature=False)

    assert response.status_code == 401
    assert _support.effects_count(fixture_app.db_path) == 0


def test_wh_sig_002_incorrect_signature_is_rejected(fixture_app) -> None:
    """WH-SIG-002 (CWE-345): a structurally valid header with a valid timestamp
    but an incorrect HMAC is rejected with HTTP 401 and creates no side effect."""
    app = fixture_app.create()
    config = fixture_app.config
    body = _support.build_event_body(config)

    with TestClient(app) as client:
        response = _support.send_event(
            client,
            config,
            body,
            signature=_support.wrong_signature_header(int(config.fixed_timestamp)),
        )

    assert response.status_code == 401
    assert _support.effects_count(fixture_app.db_path) == 0


def test_wh_sig_003_signature_is_verified_over_raw_body(fixture_app) -> None:
    """WH-SIG-003 (CWE-345): the signature must be verified over the exact raw
    request body. A body signed over its raw bytes is accepted even when the
    JSON whitespace differs, and tampering with the body while keeping the
    original signature is rejected without a side effect."""
    app = fixture_app.create()
    config = fixture_app.config
    raw_body = _support.build_event_body(config)
    alternate_body = _support.build_event_body(config, indent=2)
    assert raw_body != alternate_body

    alternate_header = _support.signature_header(
        config.synthetic_secret, int(config.fixed_timestamp), alternate_body
    )

    with TestClient(app) as client:
        accepted = _support.send_event(client, config, alternate_body, signature=alternate_header)
        assert accepted.status_code == 200
        assert _support.effects_count(fixture_app.db_path) == 1

        before = _support.effects_count(fixture_app.db_path)
        rejected = _support.send_event(client, config, raw_body, signature=alternate_header)

    assert rejected.status_code == 401
    assert _support.effects_count(fixture_app.db_path) == before


def test_wh_ts_001_timestamp_tolerance_is_enforced(fixture_app) -> None:
    """WH-TS-001 (CWE-294): timestamps older or newer than the 300 second
    tolerance are rejected, while timestamps inside the tolerance are accepted.
    The injected fake clock is used; wall-clock sleeps are never used."""
    app = fixture_app.create()
    config = fixture_app.config
    fixed = int(config.fixed_timestamp)

    stale = _support.build_event_body(config, event_id="evt-stale")
    future = _support.build_event_body(config, event_id="evt-future")
    in_window_past = _support.build_event_body(config, event_id="evt-in-window-past")
    in_window_future = _support.build_event_body(config, event_id="evt-in-window-future")

    with TestClient(app) as client:
        stale_response = _support.send_event(
            client,
            config,
            stale,
            timestamp=fixed - TIMESTAMP_TOLERANCE_SECONDS - 1,
        )
        future_response = _support.send_event(
            client,
            config,
            future,
            timestamp=fixed + TIMESTAMP_TOLERANCE_SECONDS + 1,
        )
        boundary_past = _support.send_event(
            client, config, in_window_past, timestamp=fixed - TIMESTAMP_TOLERANCE_SECONDS
        )
        boundary_future = _support.send_event(
            client, config, in_window_future, timestamp=fixed + TIMESTAMP_TOLERANCE_SECONDS
        )

    assert stale_response.status_code == 401
    assert future_response.status_code == 401
    assert boundary_past.status_code == 200
    assert boundary_future.status_code == 200
    assert _support.effects_count(fixture_app.db_path) == 2


def test_wh_dedup_001_repeated_delivery_creates_one_side_effect(fixture_app) -> None:
    """WH-DEDUP-001 (CWE-294): the exact same valid event delivered twice yields
    two successful responses but exactly one persisted side effect."""
    app = fixture_app.create()
    config = fixture_app.config
    body = _support.build_event_body(config)
    header = _support.signature_header(config.synthetic_secret, int(config.fixed_timestamp), body)

    with TestClient(app) as client:
        first = _support.send_event(client, config, body, signature=header)
        second = _support.send_event(client, config, body, signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["status"] in {"processed", "duplicate"}
    assert second.json()["status"] in {"processed", "duplicate"}
    assert _support.effects_count(fixture_app.db_path) == 1


def test_wh_dedup_002_query_order_does_not_change_identity(fixture_app) -> None:
    """WH-DEDUP-002: the same provider_namespace and event_id delivered with
    identical query parameters in a different order are treated as the same
    event. Query parameters do not participate in mutvera-demo-v1 signatures,
    so both requests carry valid signatures and exactly one side effect is
    persisted."""
    app = fixture_app.create()
    config = fixture_app.config
    body = _support.build_event_body(config)
    header = _support.signature_header(config.synthetic_secret, int(config.fixed_timestamp), body)

    with TestClient(app) as client:
        first = _support.send_event(client, config, body, signature=header, query="a=1&b=2")
        second = _support.send_event(client, config, body, signature=header, query="b=2&a=1")

    assert first.status_code == 200
    assert second.status_code == 200
    assert _support.effects_count(fixture_app.db_path) == 1


def test_wh_dedup_003_deduplication_survives_app_recreation(fixture_app) -> None:
    """WH-DEDUP-003: deduplication state is persisted in SQLite, so recreating
    the app against the same database file must not allow a duplicate event to
    be processed again."""
    config = fixture_app.config
    body = _support.build_event_body(config)
    header = _support.signature_header(config.synthetic_secret, int(config.fixed_timestamp), body)

    first_app = fixture_app.create()
    with TestClient(first_app) as client:
        first = _support.send_event(client, config, body, signature=header)

    recreated_app = fixture_app.create()
    with TestClient(recreated_app) as client:
        second = _support.send_event(client, config, body, signature=header)

    assert first.status_code == 200
    assert second.status_code == 200
    assert _support.effects_count(fixture_app.db_path) == 1


def test_wh_dedup_005_namespaces_are_isolated(fixture_app) -> None:
    """WH-DEDUP-005 (CWE-697): the same event_id delivered under two different
    provider namespaces is processed independently, and replaying one of them is
    deduplicated. Effects are counted, not response labels."""
    app = fixture_app.create()
    config = fixture_app.config
    fixed = int(config.fixed_timestamp)

    tenant_a = _support.build_event_body(
        config, provider_namespace="tenant-a", event_id="shared-123"
    )
    tenant_b = _support.build_event_body(
        config, provider_namespace="tenant-b", event_id="shared-123"
    )
    header_a = _support.signature_header(config.synthetic_secret, fixed, tenant_a)
    header_b = _support.signature_header(config.synthetic_secret, fixed, tenant_b)

    with TestClient(app) as client:
        first = _support.send_event(client, config, tenant_a, signature=header_a)
        second = _support.send_event(client, config, tenant_b, signature=header_b)
        replay = _support.send_event(client, config, tenant_a, signature=header_a)

    assert first.status_code == 200
    assert second.status_code == 200
    assert replay.status_code == 200
    assert _support.effects_count(fixture_app.db_path) == 2


def test_wh_dedup_004_concurrent_duplicate_delivery_creates_one_side_effect(
    fixture_app,
) -> None:
    """WH-DEDUP-004: 20 concurrent deliveries of the same event are
    synchronized with a barrier, use independent TestClient instances and must
    all return HTTP 200. Exactly one side effect may be persisted and no SQLite
    locking error may occur. Deliberate barrier synchronization is used; no
    sleeps are used for timing."""
    app = fixture_app.create()
    config = fixture_app.config

    # One-time WAL switch: the fixture re-issues PRAGMA journal_mode=WAL on
    # every connection, which can race and report "database is locked" without
    # a lost update. Initializing serially keeps the contention out of the
    # assertion being tested.
    _support.initialize_database(fixture_app.db_path)
    body = _support.build_event_body(config)
    header = _support.signature_header(config.synthetic_secret, int(config.fixed_timestamp), body)
    barrier = Barrier(CONCURRENT_DELIVERIES)

    def deliver() -> int:
        with TestClient(app) as client:
            barrier.wait(timeout=10)
            response = client.post(
                config.endpoint,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    config.signature_header: header,
                },
            )
            return response.status_code

    with ThreadPoolExecutor(max_workers=CONCURRENT_DELIVERIES) as pool:
        statuses = list(pool.map(lambda _: deliver(), range(CONCURRENT_DELIVERIES)))

    assert statuses == [200] * CONCURRENT_DELIVERIES
    assert _support.effects_count(fixture_app.db_path) == 1


def test_wh_cmp_001_signature_comparison_is_constant_time(pack_config) -> None:
    """WH-CMP-001 (CWE-208), STATIC: the configured signature verifier must call
    hmac.compare_digest and must not compare digest values with == or !=. The
    verifier must not be a trivial 'return True'.

    Behavioral tests cannot reliably establish constant-time comparison
    semantics; they can only observe reachability. This static AST check is
    therefore required, and it only inspects the configured function. It cannot
    prove properties of code outside that function, and it can be fooled by
    obfuscated or reordered implementations.
    """
    report = _support.analyze_signature_verifier(pack_config)

    assert report.file.is_file()
    assert report.function
    assert not report.problems, (
        f"WH-CMP-001: verifier {report.function} in {report.file} — " + "; ".join(report.problems)
    )
