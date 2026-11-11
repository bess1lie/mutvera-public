# Demo fixtures: mutvera-demo-v1

These are intentionally small, local-only FastAPI webhook receivers used as test
fixtures. They are **not** production code and must never be deployed.

The protocol is synthetic and is named `mutvera-demo-v1`. It is not compatible with
Stripe, Telegram, GitHub, Shopify, or any other real provider.

## Protocol summary

- Endpoint: `POST /webhooks/events`
- Signature header: `X-Signature: t=<unix_seconds>,v1=<hex_hmac_sha256>`
- Signed bytes: `str(t).encode("ascii") + b"." + raw_request_body`
- HMAC key: synthetic test secret
- Timestamp tolerance: 300 seconds in both directions
- Event identity for the protected receiver: `provider_namespace + event_id`
- Query parameters are not part of the signature or the protected identity
- Duplicate delivery returns HTTP 200 and creates one side effect

The protected receiver registers each event in `processed_events` with a
`UNIQUE` constraint on `dedupe_key`, and records the side effect in `effects`.
Both are written in one atomic transaction. The `effects` table does not
suppress duplicates; only the `processed_events` uniqueness gates
re-processing. Tests use temporary database files and the in-process Starlette
`TestClient` only.

## Variants

| Variant | Intended defect |
|---|---|
| `protected` | None |
| `vuln_nosig` | Signature authentication is disabled |
| `vuln_stale` | Timestamp tolerance is not enforced |
| `vuln_querykey` | Raw query string is added to the event identity |
| `vuln_nodedup` | SQLite uniqueness is removed, so duplicates are processed |

`vuln_querykey` changes only the identity. Reordering the same query parameters
therefore produces a different deduplication key and a second side effect.

## Trust model

These fixtures are for trusted local development and tests only. A temporary directory
is not a security sandbox. Proofix v0.1 does not guarantee network isolation and does
not support arbitrary hostile or untrusted code.
