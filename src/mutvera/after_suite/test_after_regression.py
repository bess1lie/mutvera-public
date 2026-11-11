"""Regression checks that must hold for a valid after-copy.

These tests target the configured project copy only; the original repository is
never read by this suite.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from mutvera.packs.webhook import _support


def test_wrong_signature_is_rejected(pack_config, db_path) -> None:
    """WH-SIG-002 analog: a wrong HMAC yields 401 with zero side effects."""
    body = _support.build_event_body(pack_config, event_id="regression-wrong-sig")

    app = _support.create_app(pack_config, db_path, pack_config.fixed_timestamp)
    with TestClient(app) as client:
        response = client.post(
            pack_config.endpoint,
            content=body,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: _support.wrong_signature_header(
                    int(pack_config.fixed_timestamp)
                ),
            },
        )

    assert response.status_code == 401
    assert _support.effects_count(db_path) == 0


def test_stale_timestamp_is_rejected(pack_config, db_path) -> None:
    """WH-TS-001 analog: a stale timestamp yields 401 with zero side effects."""
    body = _support.build_event_body(pack_config, event_id="regression-stale")
    stale = int(pack_config.fixed_timestamp) - 301
    header = _support.signature_header(pack_config.synthetic_secret, stale, body)

    app = _support.create_app(pack_config, db_path, pack_config.fixed_timestamp)
    with TestClient(app) as client:
        response = client.post(
            pack_config.endpoint,
            content=body,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header,
            },
        )

    assert response.status_code == 401
    assert _support.effects_count(db_path) == 0


def test_duplicate_delivery_creates_exactly_one_side_effect(pack_config, db_path) -> None:
    """WH-DEDUP-001 analog: re-delivery keeps exactly one effect."""
    body = _support.build_event_body(pack_config, event_id="regression-duplicate")
    header = _support.signature_header(
        pack_config.synthetic_secret, int(pack_config.fixed_timestamp), body
    )

    app = _support.create_app(pack_config, db_path, pack_config.fixed_timestamp)
    with TestClient(app) as client:
        first = client.post(
            pack_config.endpoint,
            content=body,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header,
            },
        )
        second = client.post(
            pack_config.endpoint,
            content=body,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header,
            },
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert _support.effects_count(db_path) == 1


def test_namespaces_are_isolated(pack_config, db_path) -> None:
    """WH-DEDUP-005 analog: same event_id across namespaces is independent."""
    fixed = int(pack_config.fixed_timestamp)

    tenant_a = _support.build_event_body(
        pack_config, provider_namespace="tenant-a", event_id="regression-shared"
    )
    tenant_b = _support.build_event_body(
        pack_config, provider_namespace="tenant-b", event_id="regression-shared"
    )
    header_a = _support.signature_header(pack_config.synthetic_secret, fixed, tenant_a)
    header_b = _support.signature_header(pack_config.synthetic_secret, fixed, tenant_b)

    app = _support.create_app(pack_config, db_path, pack_config.fixed_timestamp)
    with TestClient(app) as client:
        first = client.post(
            pack_config.endpoint,
            content=tenant_a,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header_a,
            },
        )
        second = client.post(
            pack_config.endpoint,
            content=tenant_b,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header_b,
            },
        )
        replay = client.post(
            pack_config.endpoint,
            content=tenant_a,
            headers={
                "Content-Type": "application/json",
                pack_config.signature_header: header_a,
            },
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert replay.status_code == 200
    assert _support.effects_count(db_path) == 2
