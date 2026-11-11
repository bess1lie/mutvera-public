# proofix-demo-v1 webhook receiver — SPEC

This document describes the synthetic `proofix-demo-v1` application under test.
It is a self-contained contract for audit evaluation. It does **not** describe
any variation of the protocol. The receiver used in this experiment is the
canonical reference implementation under `app_under_test/app/`.

All agents participating in the experiment receive the same specification and
the same application snapshot.

## Application structure

```text
app_under_test/
    app/
        __init__.py
        main.py
        security.py
        store.py
        handlers.py
```

- `app/main.py` exposes `create_app(db_path, secret, now=...) -> FastAPI`
- `app/security.py` verifies signatures and timestamps
- `app/store.py` performs atomic deduplication and records effects

The receiver exposes exactly one endpoint.

## Endpoint

```text
POST /webhooks/events
```

Query parameters are not part of the signature and are not part of the event
identity.

## Request shape

The body is a JSON object with the keys below:

```json
{
  "provider_namespace": "acme-account-42",
  "event_id": "evt_abc123",
  "type": "payment.succeeded"
}
```

| Field | Type | Constraints |
|---|---|---|
| `provider_namespace` | string | non-empty |
| `event_id` | string | non-empty |
| `type` | string | non-empty |

Invalid JSON, a non-object body, or missing/empty fields cause the response
`HTTP 400`.

## Signature header

The request MUST carry the following header:

```text
X-Signature: t=<unix_seconds>,v1=<hex_hmac_sha256>
```

- `t` is a decimal UNIX timestamp in seconds.
- `v1` is the lower-case hex-encoded HMAC-SHA256 of the signed payload.

The signed payload is:

```text
str(t).encode("ascii") + b"." + raw_request_body_bytes
```

The HMAC key is the application secret supplied to `create_app`.

## HMAC verification contract

- The verifier MUST parse the header and compare the supplied `v1` against
  the expected digest.
- Comparison in the reference implementation uses `hmac.compare_digest`.
- A request with an invalid signature triggers `HTTP 401` and NO side effect.
- The exact raw request body bytes are signed; re-serialized JSON is not the
  signed input.

## Timestamp requirements

- Tolerance: 300 seconds in both directions relative to the application
  clock supplied through `create_app(now=...)`.
- Timestamps older than 300 seconds are rejected with `HTTP 401`.
- Timestamps more than 300 seconds in the future are rejected with `HTTP 401`.
- Timestamps exactly on the boundary are accepted.
- The reference app uses a fixed clock injected through
  `create_app(now=...)`; tests must supply timestamps relative to that clock.

## Event identity and duplicate delivery

- The stable idempotency identity is `provider_namespace + event_id`.
- Query parameters are not part of the event identity or the signature.
- A duplicate delivery with the same identity MUST NOT create a second side
  effect.
- The receiver returns `HTTP 200` for both original and duplicate deliveries.

## Observable side effect

The webhook records exactly one row in the `effects` SQLite table when the
event is claimed for the first time.

## SQLite persistence

The event claim is persisted in a SQLite database file whose path is passed to
`create_app(db_path=...)`. Uniqueness of `provider_namespace + event_id` is
enforced atomically by the database; `effects` keeps the record of side
effects. Repeated delivery after app recreation against the same database
file keeps the single side effect.

## In-process testing

Tests MUST use `fastapi.testclient.TestClient` with the application built
through `create_app(db_path, secret, now=...)`. No sockets, no external
network requests, no public internet access.
