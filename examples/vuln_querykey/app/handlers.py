"""DEMO FIXTURE, NEVER DEPLOY.

Request handling for the synthetic mutvera-demo-v1 protocol.

Intended defect: the raw query string is added to the event identity.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse

from . import security, store


async def handle_webhook(
    request: Request,
    *,
    db_path: str,
    secret: str,
    now: Callable[[], float],
) -> JSONResponse:
    raw_body = await request.body()
    signature_header = request.headers.get(security.SIGNATURE_HEADER)

    if not security.verify_signature(secret, signature_header, raw_body):
        return JSONResponse({"detail": "invalid signature"}, status_code=401)

    if not security.check_timestamp(signature_header, now):
        return JSONResponse({"detail": "invalid timestamp"}, status_code=401)

    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JSONResponse({"detail": "invalid json"}, status_code=400)

    if not isinstance(payload, dict):
        return JSONResponse({"detail": "invalid payload"}, status_code=400)

    provider_namespace = payload.get("provider_namespace")
    event_id = payload.get("event_id")
    event_type = payload.get("type")

    if not isinstance(provider_namespace, str) or not provider_namespace:
        return JSONResponse({"detail": "invalid provider_namespace"}, status_code=400)

    if not isinstance(event_id, str) or not event_id:
        return JSONResponse({"detail": "invalid event_id"}, status_code=400)

    if not isinstance(event_type, str) or not event_type:
        return JSONResponse({"detail": "invalid type"}, status_code=400)

    inserted = store.claim_event(
        db_path,
        provider_namespace=provider_namespace,
        event_id=event_id,
        event_type=event_type,
        created_at=now(),
        raw_query=request.url.query,
    )

    return JSONResponse(
        {"status": "processed" if inserted else "duplicate"},
        status_code=200,
    )
