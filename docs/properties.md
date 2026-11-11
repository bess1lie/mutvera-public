# Webhook security properties (mutvera-demo-v1)

This document describes the reusable property pack in
`src/mutvera/packs/webhook/`. The pack is deterministic, runs against a local,
trusted fixture over the in-process Starlette `TestClient`, and is configured
through the internally generated `PROOFIX_CONFIG_JSON` environment variable.
No external network requests are made and no real credentials are used.

## Scope and limits

- The pack evaluates **mutvera-demo-v1 only**. The synthetic protocol is a
  teaching protocol. It is **not a real provider integration** and must not be
  used against Stripe, Telegram, GitHub, Shopify, or any other production
  provider.
- Passing the pack does **not** prove overall application security. It shows
  only that the configured fixture satisfies the ten properties below.
- Concurrency testing is evidence for the tested scenario and schedule space,
  not a formal proof of all possible interleavings.
- Static AST inspection has limitations (see WH-CMP-001 below).
- A temporary directory is not a security sandbox. The fixture code runs with
  the current user's permissions. Mutvera v0.1 does not guarantee network,
  filesystem, process, or privilege isolation.

## Configuration

The pack is configured with a single internally generated environment variable:
`PROOFIX_CONFIG_JSON` (path to a JSON file). The pack reads exactly that
variable and nothing else from the environment. The trusted driver (for
example `tests/test_property_matrix.py`) generates the file and child
environment from an exact allowlist with `shell=False`.

| Field | Meaning |
|---|---|
| `project_root` | Directory containing the fixture package (for example `examples/protected`). |
| `create_app_import` | Import path `package.module:create_app`, called as `create_app(db_path, synthetic_secret, now=...)`. |
| `signature_verifier_import` | Import path `package.module:verify_signature` inspected by WH-CMP-001. |
| `endpoint` | Endpoint under test, for example `/webhooks/events`. |
| `signature_header` | Signature header name, for example `X-Signature`. |
| `synthetic_secret` | The fixed mutvera-demo-v1 synthetic secret. No real credentials are accepted. |
| `fixed_timestamp` | Fixed unix timestamp used by the injected clock. |
| `database_path` | Directory for isolated per-test SQLite files. |
| `provider_namespace` | Default event namespace. |
| `event_id` | Default event identifier. |

Fresh database state is created for every independent property test by
`prepare_db_path()` using the test node name. No database file is shared
between fixtures and no database file is created under `examples/`, `tests/` or
`src/` by the pack.

## Proofix-demo-v1 protocol under test

- Signature header: `X-Signature: t=<unix_seconds>,v1=<hex_hmac_sha256>`
- Signed bytes: `str(t).encode("ascii") + b"." + raw_request_body`
- Query parameters do **not** participate in the signature or in the protected
  event identity.
- Protected identity: `provider_namespace + event_id`.
- Timestamp tolerance: 300 seconds in both directions.
- Duplicate delivery returns HTTP 200 and creates exactly one side effect.
- The protected receiver registers events in `processed_events` with a `UNIQUE`
  constraint on `dedupe_key` and records side effects in `effects` in one atomic
  transaction. `effects` never suppresses duplicates; only `processed_events`
  gates re-processing.

---

## WH-SIG-001 — Missing signature rejection

- **ID:** WH-SIG-001 · **CWE-345:** Insufficient Verification of Data Authenticity
- **What it proves:** A request without the signature header is rejected with
  HTTP 401 and no side effect is persisted.
- **How it is tested:** POST the event body without the header; assert 401 and
  zero rows in the `effects` table.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** none. `vuln_nosig` also passes because it still
  parses the header to extract the timestamp; a missing header is rejected
  there regardless of the signature verifier.
- **Does NOT prove:** correctness of the HMAC itself, constant-time comparison,
  or any behavior of well-formed headers.

## WH-SIG-002 — Incorrect signature rejection

- **ID:** WH-SIG-002 · **CWE-345**
- **What it proves:** A structurally valid header with a valid timestamp and an
  incorrect HMAC is rejected with HTTP 401 and no side effect is persisted.
- **How it is tested:** Sign a wrong digest (`0` * 64) with a valid timestamp;
  assert 401.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nosig` — signature verification is
  bypassed.
- **Does NOT prove:** raw-body handling, timestamp tolerance, or constant-time
  behavior.

## WH-SIG-003 — Raw body signature verification

- **ID:** WH-SIG-003 · **CWE-345**
- **What it proves:** The verifier operates on the exact raw request body
  bytes. A body signed over its exact raw bytes (including different JSON
  whitespace) is accepted; submitting the exact raw body with a signature made
  for different bytes is rejected without side effects.
- **How it is tested:** Sign an indented JSON body, submit it and expect 200;
  then submit the compact encoding of the same payload with that signature and
  expect 401 and an unchanged side-effect count. JSON is never re-serialized
  to compute the test signature instead of the raw bytes.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nosig`.
- **Does NOT prove:** authenticity of other protocol fields, timing safety, or
  correctness of the JSON parser.

## WH-TS-001 — Timestamp tolerance

- **ID:** WH-TS-001 · **CWE-294** (Authentication Bypass by Capture-replay)
- **What it proves:** Timestamps more than 300 seconds in the past or in the
  future are rejected; timestamps inside the tolerance window are accepted.
  The injected fake clock is used, so the test is deterministic and never
  sleeps.
- **How it is tested:** POST events with `fixed_timestamp ± 301` (must be
  rejected) and `fixed_timestamp ± 300` (must be accepted).
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_stale` — the tolerance is not enforced.
- **Does NOT prove:** that timestamps are fresh under attacker control, that
  the clock is trustworthy, or that nonce/replay protection exists.

## WH-DEDUP-001 — Repeated event delivery

- **ID:** WH-DEDUP-001 · **CWE-294** (Authentication Bypass by Capture-replay)
- **What it proves:** Delivering the exact same valid event twice produces two
  HTTP 200 responses but exactly one persisted side effect.
- **How it is tested:** POST the identical signed body twice; assert two 200
  responses and `COUNT(*) FROM effects = 1`.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nodedup`.
- **Does NOT prove:** anything about reordered query parameters, app
  recreation, concurrency, or different event identities.

## WH-DEDUP-002 — Query-order independence

- **ID:** WH-DEDUP-002 · **CWE-697:** Incorrect Comparison (stable-identity
  comparison defect; closely related to replay, CWE-294)
- **What it proves:** The event identity is stable and does not depend on raw
  query-string ordering. Identical, differently-ordered query parameters
  produce one side effect.
- **How it is tested:** Send the same signed event with `a=1&b=2`, then with
  `b=2&a=1`; assert two 200 responses and one side effect.
- **Expected protected behavior:** pass.
- **Expected failing fixture(s):** `vuln_querykey` (raw query string added to
  the deduplication identity) and `vuln_nodedup`.
- **Does NOT prove:** that raw query strings are canonicalized for other
  purposes, or that the signature validates query parameters (it must not in
  mutvera-demo-v1).

## WH-DEDUP-003 — Persistence across app recreation

- **ID:** WH-DEDUP-003 · **CWE-294:** Authentication Bypass by Capture-replay
  (durability defect in the deduplication claim)
- **What it proves:** Deduplication is durable in SQLite, not process-local.
  Recreating the app against the same database file prevents a duplicate
  side effect.
- **How it is tested:** Deliver the event, recreate the app with the same
  database file, deliver again, and assert one side effect.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nodedup`.
- **Does NOT prove:** behavior across database backups, transaction isolation
  under crashes, or persistence of `WAL` files after unclean shutdowns.

## WH-DEDUP-004 — Concurrent duplicate delivery

- **ID:** WH-DEDUP-004 · **CWE-362:** Concurrent Execution using Shared
  Resource with Improper Synchronization ('Race Condition')
- **What it proves:** 20 concurrent deliveries of the same event, synchronized
  with a barrier and issued over independent `TestClient` instances against one
  application and one database, all return HTTP 200 and result in exactly one
  persisted side effect without SQLite locking errors.
- **How it is tested:** `ThreadPoolExecutor` + `Barrier(20)`; no
  sleep-based synchronization. Each thread has its own `TestClient`.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nodedup`.
- **Does NOT prove:** every possible interleaving or crash schedule is safe.
  The result is evidence for the tested scenario, not a formal verification of
  the transaction protocol. The test is not a substitute for correct SQLite
  locking configuration (`BEGIN IMMEDIATE`, `busy_timeout`, `WAL`).

## WH-DEDUP-005 — Namespace isolation

- **ID:** WH-DEDUP-005 · **CWE-697:** Incorrect Comparison
- **What it proves:** Events sharing an `event_id` under different
  `provider_namespace` values are independent side effects; replaying one of
  them must be deduplicated. The test counts physical rows in `effects`, not
  response labels.
- **How it is tested:** deliver `shared-123` under `tenant-a`, then under
  `tenant-b`, then replay `tenant-a`. The first two deliveries must each create
  one side effect; the replay must create none; final `COUNT(*) FROM effects`
  must equal 2.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nodedup`; also the `DEDUPE_NAMESPACE_OMIT`
  mutation, because it drops `provider_namespace` from the identity and makes
  two distinct namespaces collide for the same `event_id`.
- **Does NOT prove:** anything about cross-tenant query canonicalization, that
  namespaces never need to share state, or that the database itself is backup/
  replica safe.

## WH-CMP-001 — Constant-time signature comparison (static)

- **ID:** WH-CMP-001 · **CWE-208** (Observable Timing Discrepancy)
- **What it proves:** The configured signature verifier calls
  `hmac.compare_digest`, does not compare digest values with `==` or `!=`, and
  is not replaced by a trivial `return True`.
- **How it is tested:** Statically inspect the configured verifier function
  with Python's `ast` module. The report names the exact file and function
  that were inspected.
- **Expected protected behavior:** pass.
- **Expected failing fixture:** `vuln_nosig`.
- **Does NOT prove (static-analysis limitations):**
  - Behavioral timing tests cannot reliably establish constant-time
    comparison semantics, which is why this property is static.
  - The check only inspects the configured function. It cannot prove anything
    about inlined helpers, decorators, shared utilities, or bytecode outside
    that function.
  - It can miss semantically equivalent but structurally different
    constant-time implementations, or be fooled by obfuscation.
  - It does not verify that `hmac.compare_digest` was called at the right
    point in the protocol, that the digest itself is correct, or that the
    secret is kept in memory safely.
  - Digest-like operand detection is heuristic (name matching). It may
    false-positive on unrelated names containing `digest`, `signature`,
    `expected`, `provided` or `hmac`.

## Failure matrix

See `tests/test_property_matrix.py` for the enforced matrix. Expected failures
of deliberately vulnerable fixtures are successful matrix assertions.

- `protected`: none
- `vuln_nosig`: WH-SIG-002, WH-SIG-003, WH-CMP-001
- `vuln_stale`: WH-TS-001
- `vuln_querykey`: WH-DEDUP-002
- `vuln_nodedup`: WH-DEDUP-001, WH-DEDUP-002, WH-DEDUP-003, WH-DEDUP-004, WH-DEDUP-005

`WH-SIG-001` passes on `vuln_nosig` by design. Do not weaken these assertions
to make a vulnerable fixture green.
