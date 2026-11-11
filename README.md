# Mutvera — mutation testing and evidence for security tests of FastAPI webhook receivers

[![CI](https://img.shields.io/github/actions/workflow/status/bess1lie/mutvera-public/ci.yml?branch=main&label=CI)](https://github.com/bess1lie/mutvera-public/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-%3E%3D3.11-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Status](https://img.shields.io/badge/status-early%20prototype-orange)

Mutvera is a local, defensive mutation testing CLI for the security tests of
Python + FastAPI webhook receivers. It injects controlled defects into isolated
copies of a project, runs the project's existing test suite against every
mutant, and reports which violations the tests actually detected and which they
silently missed.

It is an early prototype for **trusted local projects** and is built around the
synthetic demo protocol `mutvera-demo-v1`. It is not a production security tool,
not a substitute for a professional audit, and not proof of application-level
security.

[English · Русский](README.ru.md)

---

## What it does

Mutvera answers one engineering question: **do your security tests actually
detect the defects they are supposed to catch?**

The engine mutates security-relevant functions in independent temporary copies
of the project (never the original tree), executes the same baseline suite
against every mutant with a fixed pytest runner, parses the JUnit XML output,
and classifies each candidate as `KILLED`, `SURVIVED`, `INVALID`, `AMBIGUOUS`,
`TIMEOUT`, or `ERROR`. `INVALID`, `TIMEOUT` and `ERROR` results are excluded
from the mutation-score denominator; the `CONTROL_NOOP` integrity control is
reported separately and is also excluded from the score.

Mutvera is a mutation **evidence** tool: its output is about your test suite,
not a verdict about your application or an external provider.

## Why mutation testing matters

A green test run only says that the suite passes on this version of the code —
nothing about whether the suite would fail if a protection silently broke.
Mutation testing probes exactly that: if a mutant that disables a protection
survives your suite, the protection is effectively unverified by your tests on
this codebase.

A narrow demonstration from the Stage 3.4 validation, not a general claim: on
the bundled synthetic fixture (`mutvera-demo-v1`), a two-test suite asserting
only HTTP 200 did not detect the `DEDUPE_DISABLE` mutation (observed score
`0.0`, every mutant `SURVIVED`), while a two-test suite asserting the persisted
`effects` count did detect it (score `33.3` — the suite caught the dedupe
mutants and only those). A single-namespace variant of that suite still
missed `DEDUPE_NAMESPACE_OMIT`. Results depend on the operator set and on the
fixture — a 100% score covers only the tested mutants on the tested copy.

## Features

| Feature | What it does |
|---|---|
| `mutvera scope check` | Validates the `mutvera.yaml` authorization file: project root, allowed root, roles, timeouts, copy size limit. Does not execute project code |
| `mutvera mutants list` | Previews mutation candidates for the configured roles (read-only) |
| `mutvera audit-suite` | Runs the baseline suite, applies each mutation to an independent copy, re-runs the suite, classifies outcomes and scores the result |
| `mutvera prove` | P1–P4 before/after verification of a fix (`VERIFIED` / `FAILED` / `INCONCLUSIVE`) |
| `mutvera experiment run` | Evaluates AI-agent-written test suites against the fixed mutation set (Stage 7 benchmark harness) |
| Local Web UI (`mutvera ui`) | Browser interface for the same engine, loopback-only, RU/EN; runs, outcomes, triage |
| SQLite persistence | Projects, runs, outcomes, triage persisted in a local database; runs interrupted by a crash are recovered as `interrupted` on restart; run cancellation with process-group termination |
| Reports | `report.json`, `report.md`, `report.html`, `report.sarif` (SARIF 2.1.0) |
| `failure_evidence` | Per failing test: `kind`, `test_node_id`, `source`, redacted one-line `message` — test-level evidence, not causation |
| Synthetic property pack | Bundled `mutvera-demo-v1` properties (WH-SIG-*, WH-TS-*, WH-DEDUP-*, WH-CMP-001) used by `prove` |

## Quick Start

`mutvera` is not on PyPI yet. Until the first public release is tagged, install
from a local clone:

```bash
pip install -e ".[demo]"
```

`pip install -e .` installs the CLI only; `.[demo]` pulls in FastAPI, httpx and
uvicorn for the local web UI. Create a `mutvera.yaml` scope file authorizing
the project (or use the bundled demo example):

```yaml
version: 1
authorization:
  approved: true
  owner: "your name"
project:
  root: "./examples/protected"
  allowed_root: "."
roles:
  signature_verifier: "app/security.py::verify_signature"
  timestamp_check: "app/security.py::check_timestamp"
  dedupe_claim: "app/store.py::claim_event"
  dedupe_key: "app/store.py::make_dedupe_key"
execution:
  timeout_seconds: 60
  max_copy_mb: 50
```

### Verify the scope, preview mutants, run a campaign

```bash
mutvera scope check mutvera.yaml
mutvera mutants list --scope mutvera.yaml
mutvera audit-suite --scope mutvera.yaml --tests tests/
```

### Verify a fix (P1–P4)

```bash
mutvera prove \
  --scope mutvera.yaml \
  --before examples/vuln_nodedup \
  --after examples/protected \
  --property WH-DEDUP-001
```

Trimmed output (illustrative; stable per tool version):

```
mutvera prove — WH-DEDUP-001
 Step               Status  Evidence
 P1                 PASS    property WH-DEDUP-001 fails on before (assertion)
 P2                 PASS    property WH-DEDUP-001 passes on after
 P3:DEDUPE_DISABLE  PASS    DEDUPE_DISABLE: property fails on the mutant
 P4                 PASS    after-copy suite passes on after
verdict: VERIFIED
```

`VERIFIED` means only that this property was checked on these project copies —
it is not a proof of overall application security.

## CLI

| Command | Purpose |
|---|---|
| `mutvera --version` / `--help` | Version and help |
| `mutvera scope check <scope.yaml>` | Validate scope |
| `mutvera mutants list --scope <s>` | Preview mutation candidates (read-only) |
| `mutvera audit-suite --scope <s> --tests <t> [--out-dir <d>]` | Run the mutation campaign |
| `mutvera prove --scope <s> --before <b> --after <a> --property <id> [--out-dir <d>]` | P1–P4 before/after verification |
| `mutvera experiment run --submissions <dir> --scope <s> --out-dir <d>` | Stage 7 benchmark harness for AI-agent test suites |
| `mutvera ui [--port 8000]` | Local web UI (requires `.[demo]`) |

Exit codes: `0` — VERIFIED/clean, `1` — FAILED/surviving mutants, `2` — invalid
usage or configuration, `3` — INCONCLUSIVE/incomplete, `4` — CONTROL failure.

## Architecture

```mermaid
flowchart LR
    S[mutvera.yaml] --> V[scope validation]
    V --> E[mutation engine]
    E -->|candidates| C[isolated project copy]
    C --> R[fixed pytest runner]
    R --> J[JUnit XML + failure evidence]
    J --> K[outcome classification]
    K --> W[reports: JSON / Markdown / HTML / SARIF]
    K --> Q[(SQLite persistence)]
    Q --> UI[local Web UI / API]
```

Scope → mutation candidates → isolated copies → fixed pytest runner → JUnit
evidence → classification → reports and persistence. The original project tree
is never modified; nested copies and the runner operate in temporary
directories. Mutators themselves are catalogued per operator under
`src/mutvera/mutation/`.

## Reports and evidence

| Format | Purpose |
|---|---|
| `report.json` | Machine-readable JSON; stable key ordering; suitable for CI |
| `report.md` | Human-readable Markdown: mutation tables, KILLED/SURVIVED, limitations |
| `report.html` | Self-contained HTML, no external resources or CDN |
| `report.sarif` | SARIF 2.1.0 for code-scanning tools |

When `--out-dir` is used, reports are written inside the authorized root and
pre-existing files are never overwritten.

`failure_evidence` is recorded per failing test with four fields:

| Field | Meaning |
|---|---|
| `test_node_id` | Node id of the failing test (as in `failing_tests`) |
| `kind` | `ASSERTION_FAILURE` (assert-style failure confirmed by the JUnit marker), `EXCEPTION` (error outside or other exception in the test), `UNKNOWN` (not determinable from JUnit) |
| `source` | `junit_failure` (test-phase) or `junit_error` (fixture/setup/collection) |
| `message` | Single redacted line, at most 200 characters; no full tracebacks |

`evidence` is an observation about what JUnit showed. It is **not** a proof
that the test detected the targeted defect, and it never feeds scoring,
verdicts or control-integrity checks. `ASSERTION_FAILURE` uses a positional
marker (leading `AssertionError` in the message, or final traceback line
ending in `AssertionError`); a bare mention elsewhere does not classify.

## Web UI

```bash
mutvera ui          # http://127.0.0.1:8000 (loopback only)
```

The UI is the same engine behind `audit-suite`/`prove`, exposed in RU/EN. You
can add local projects (scope validated), start campaigns, follow runs live,
read killed/survived outcomes with diffs, failing tests and failure evidence,
triage findings, and inspect report generation via `prove --out-dir`. State
(projects, runs, outcomes, triage) persists in SQLite across restarts —
crash-interrupted runs reappear as `interrupted`; user-cancelled runs resolve
to `cancelled`. The UI is bound to `127.0.0.1` and does not phone home. SQLite
lives at `$XDG_DATA_HOME/mutvera/mutvera.db` (default
`~/.local/share/mutvera/mutvera.db`).

## Development and testing

```bash
pytest -q
ruff check .
ruff format --check .
```

511 tests as of commit `eabbb22` (CI green on Python 3.11 and 3.12 for the
`test` and `demo-matrix` jobs). Tests use only bundled fixtures and the
in-process Starlette `TestClient` — no network requests.

## Limitations

Mutvera is an early prototype for trusted local projects. The limitations are
design choices; this README does not overstate any of them.

- **Synthetic protocol only.** `mutvera-demo-v1` is a demo protocol for a
  FastAPI webhook receiver, not any real provider integration. Mutvera must not
  be used against Stripe, Telegram, GitHub, Shopify, or other production
  providers.
- **Not a sandbox.** A temporary directory and a subprocess are not a security
  sandbox; project code runs with your permissions, with no network/filesystem
  isolation guarantee. Project code under test may itself use the network.
- **Narrow operator set.** Six real operators plus the `CONTROL_NOOP`
  integrity control, written by the same author as the property pack. They
  encode the synthetic-mutvera fixture shape; results elsewhere do not
  generalize, and operator ↔ oracle coupling may bias detection.
- **Mutation score is narrow.** It measures whether the configured tests
  detect the injected defects on the tested copies — nothing about
  exploitability, deployability, or overall application security.
- **`prove` verdicts are copy-scoped.** `VERIFIED` means this property held on
  a given before/after pair; it is not proof of application-level security.
- **`failure_evidence` is not causation.** It reports what JUnit showed —
  not that the failing test guards the mutated property, not that the failure
  is stable or relevant, not that the mutation was what broke the test.
- **XML semantics of pytest.** `assert` and arbitrary exceptions inside the
  test body both surface as `<failure>`; fixture/setup/teardown errors surface
  as `<error>`. That distinction, not the verdict, is all the evidence carries.
- **Timeouts typically carry no evidence.** On timeout the runner kills the
  process group before pytest can write JUnit; `TIMEOUT` outcomes usually have
  empty evidence and are excluded from scoring.

See [docs/limitations.md](docs/limitations.md) for the complete list.

## Roadmap

| Item | Status |
|---|---|
| Stages 0–8 (engine, CLI, Web UI, persistence, cancellation) | Implemented; CI green |
| Stage 3.6 (`failure_evidence` + corrections) | Delivered |
| Stage 9 (benchmark of AI-agent-written security suites) | Protocol drafted, not executed |

No dates or release promises are made; visibility and packaging are decisions
of the maintainer.

## Documentation

| Document | Contents |
|---|---|
| [docs/properties.md](docs/properties.md) | Security properties, failure matrix |
| [docs/mutations.md](docs/mutations.md) | Mutation engine semantics |
| [docs/campaigns-and-proof.md](docs/campaigns-and-proof.md) | P1–P4 semantics, scoring, exit codes |
| [docs/reporting.md](docs/reporting.md) | JSON/Markdown/HTML/SARIF schemas, determinism, redaction |
| [docs/scope-and-execution.md](docs/scope-and-execution.md) | Scope file format, fixed execution |
| [docs/safety.md](docs/safety.md) | Security model, trust assumptions |
| [docs/limitations.md](docs/limitations.md) | Evaluation limitations |
| [experiments/webhook-tests/README.md](experiments/webhook-tests/README.md) | Stage 7 benchmark harness |
| [SECURITY.md](SECURITY.md) | Security policy |

## License

MIT License. See [LICENSE](LICENSE) for details.
