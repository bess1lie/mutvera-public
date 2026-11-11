from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fixtures_behavior.helpers import (
    NOW,
    SECRET,
    encode_event,
    event_payload,
    signature_header,
)

CONCURRENT_DELIVERIES = 20


def _deliver_concurrently(app: FastAPI, body: bytes, header: str, count: int) -> list[int]:
    barrier = Barrier(count)

    def deliver() -> int:
        with TestClient(app) as client:
            barrier.wait(timeout=10)
            response = client.post(
                "/webhooks/events",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Signature": header,
                },
            )
            return response.status_code

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(lambda _: deliver(), range(count)))


def test_protected_concurrent_duplicate_delivery_creates_one_effect(
    make_fixture_app,
) -> None:
    variant, app, db_path = make_fixture_app("protected")
    body = encode_event(event_payload(event_id="concurrent-protected"))
    header = signature_header(SECRET, int(NOW), body)

    statuses = _deliver_concurrently(app, body, header, CONCURRENT_DELIVERIES)

    assert statuses == [200] * CONCURRENT_DELIVERIES
    assert variant.store.effects_count(str(db_path)) == 1


def test_vuln_nodedup_concurrent_duplicate_delivery_creates_many_effects(
    make_fixture_app,
) -> None:
    variant, app, db_path = make_fixture_app("vuln_nodedup")
    body = encode_event(event_payload(event_id="concurrent-nodedup"))
    header = signature_header(SECRET, int(NOW), body)

    statuses = _deliver_concurrently(app, body, header, CONCURRENT_DELIVERIES)

    assert statuses == [200] * CONCURRENT_DELIVERIES
    assert variant.store.effects_count(str(db_path)) == CONCURRENT_DELIVERIES
