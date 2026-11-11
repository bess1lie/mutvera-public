# Mutation engine (mutvera)

This document describes the deterministic, role-targeted mutation engine. It is
the basis of later evaluation stages; it does **not** run campaigns, compute
mutation scores, or prove fixes. It only produces reviewable mutants.

## What mutation testing means in Mutvera

Mutvera compiles small, surgical defects into a **temporary copy** of an
authorized project and asks whether the configured tests notice. A mutant that
is not noticed is a *surviving mutant* — evidence that the test suite does not
protect that behavior. Mutants that cannot be built safely are reported, not
silently counted.

## Real security mutants vs. CONTROL_NOOP

| Operator | Kind | Purpose |
|---|---|---|
| `SIG_BYPASS` | real security mutant | signature check accepts otherwise well-formed requests |
| `SIG_COMPARE_EQ` | real security mutant | digest compared with direct `==` |
| `TS_DISABLE` | real security mutant | timestamp tolerance not enforced |
| `TS_WIDEN` | real security mutant | tolerance widened to `10**9` seconds |
| `DEDUPE_DISABLE` | real security mutant | strict `INSERT INTO processed_events` replaced with `INSERT OR REPLACE`, so a re-delivered event re-executes its effect |
| `DEDUPE_NAMESPACE_OMIT` | real security mutant | namespace dropped from the deduplication identity |

## Feature fixture model

The protected fixture uses two tables written in one transaction:

- `processed_events`: `UNIQUE(dedupe_key)`, gates re-processing;
- `effects`: one row per recorded side effect; no `UNIQUE` of its own.

`make_dedupe_key` is `[provider_namespace, event_id]`. The protected fixture
has no `raw_query` hook; `vuln_querykey` passes the raw query string itself,
which is its intended defect.
| `CONTROL_NOOP` | control (runner integrity) | visible blank line, no semantic change |

`CONTROL_NOOP` is the only non-security operator. It exists so later stages can
sanity-check the runner: it must survive every valid suite, is excluded from
mutation score denominators, and is reported separately.

## Source-span implementation strategy

- Python `ast` is used only to **locate** functions and expressions.
- The whole file is never rewritten with `ast.unparse()`.
- Edits are byte spans derived from line-start offsets.
- **AST column offsets are UTF-8 byte offsets, not Python string character
  offsets.** All spans in `mutation/diff.py` are byte spans, so non-ASCII text
  before a target does not shift edit positions. Tests cover Cyrillic and
  multibyte text before and inside target functions.
- Overlapping edits are rejected; each edit span is validated against the
  source length; swapped or reversed spans are rejected.
- Comments outside the targeted function are preserved verbatim.

## Temporary copies

Every operator works on an independent fresh temporary copy (Stage 3
`temporary_project_copy`). The original working tree is never written to.
Clean-up happens on success and on failure. The original project's SHA-256 is
recorded per mutant and can be re-verified at any time.

Each mutant starts from the same base snapshot even when several operators
target one file (`SIG_BYPASS` and `SIG_COMPARE_EQ` both touch
`app/security.py`). No cumulative mutation is possible.

## Deterministic IDs

`mutant_id = sha256(f"{operator_id}|{role}|{relative_file}|{function}")[:12]`,
prefixed by the operator ID (`SIG_COMPARE_EQ-815cb052fc3e`). IDs do not contain
timestamps, random temp paths, or host names. Repeated runs produce identical
IDs, ordering, descriptions, diffs, and hashes.

## Statuses

| Status | Meaning |
|---|---|
| `APPLIED` | edited, diff non-empty, compiles |
| `NOT_APPLICABLE` | target structure absent (missing function, missing pattern) — not an error |
| `AMBIGUOUS` | multiple valid targets; nothing applied |
| `INVALID` | mutated source does not compile, or CONTROL_NOOP violated equality or made no change |

An `INVALID`/`AMBIGUOUS`/`NOT_APPLICABLE` mutant is **never** counted as a
killed mutant. Campaign outcomes are Stage 5's concern.

## What each mutation does not prove

- **SIG_BYPASS**: only that a signature check is reachable without verifying.
  It does not prove exploitability, and it does not validate any live provider.
- **SIG_COMPARE_EQ**: `==` on digests is semantically equal for equality
  decisions; only timing behavior differs. Behavioral tests cannot establish
  constant-time semantics — that is why the Stage 2 property pack uses a static
  check.
- **TS_DISABLE / TS_WIDEN**: these demonstrate tolerance enforcement was
  present. They do not prove freshness under all clocks or replay resistance.
- **DEDUPE_DISABLE**: replaces the strict `INSERT INTO processed_events`
  statement with `INSERT OR REPLACE INTO processed_events`. The protected
  fixture registers events first in `processed_events` with a `UNIQUE`
  constraint and records the side effect in `effects` atomically. `INSERT OR
  REPLACE` succeeds for every delivery, so the effect is re-written for every
  re-delivery; the `effects` table has no suppression of its own. The defect
  is a genuine duplicate side effect, observable in `effects_count`.
- **DEDUPE_NAMESPACE_OMIT**: drops `provider_namespace` from the identity. The
  defect manifests as a false collision between namespaces sharing an
  `event_id` (the second delivery is reported `duplicate`).
- **CONTROL_NOOP**: says nothing about security.

## Why a generated mutant is not proof of a real-world vulnerability

These mutants only probe the synthetic `mutvera-demo-v1` fixture of an
untrusted protocol. They measure whether the configured tests detect these
specific defects. They do not prove anything about production providers, about
other defect classes, or about the mutated application being deployable. They
are evidence about the test suite, nothing more.

## Detection against the property pack

Expected failing property sets on the protected fixture when each mutant is
applied individually (`tests/test_mutation_detection.py` enforces these):

| Mutant | Failing properties |
|---|---|
| `SIG_BYPASS` | WH-SIG-002, WH-SIG-003, WH-CMP-001 |
| `SIG_COMPARE_EQ` | WH-CMP-001 |
| `TS_DISABLE` | WH-TS-001 |
| `TS_WIDEN` | WH-TS-001 |
| `DEDUPE_DISABLE` | WH-DEDUP-001, WH-DEDUP-002, WH-DEDUP-003, WH-DEDUP-004, WH-DEDUP-005 |
| `DEDUPE_NAMESPACE_OMIT` | WH-DEDUP-005 |
| `CONTROL_NOOP` | none |

Detection means the listed properties fail and are attributable to the
mutant's defect; a failing property outside the mutant's set would be an
additional, unrelated signal.

## What the engine does not do

- No campaigns, scores, budgets, or verification of fixes — Stage 5.
- No execution of the project's test suite by `mutvera mutants list`.
- No network access. No LLM integration. No CLI commands for campaigns.
