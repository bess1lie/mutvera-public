# Limitations

Mutvera v0.1 is an early prototype for trusted local projects only. The
limitations below apply to the whole tool and to every stage.

## Scope of evaluation

- Mutvera evaluates **mutvera-demo-v1 only**, a synthetic demo protocol for a
  FastAPI webhook receiver. It is **not** a real provider integration and must
  not be used against Stripe, Telegram, GitHub, Shopify, or any other
  production provider.
- Passing a property pack, a mutation campaign, or a before/after prove run
  does **not** prove overall application security. It shows only that the
  configured fixture satisfies the checked properties on the tested copies.
- Concurrency testing is evidence for the tested scenario and schedule space,
  not a formal proof of all possible interleavings.

## Static analysis limitations

- The mutation engine and the WH-CMP-001 property use Python `ast` to locate
  functions and expressions. Static inspection cannot prove constant-time
  comparison semantics, which is why WH-CMP-001 is static and complementary.
- The check only inspects the configured function. It cannot prove anything
  about inlined helpers, decorators, shared utilities, or bytecode outside that
  function.
- It can miss semantically equivalent but structurally different implementations
  or be fooled by obfuscation.
- Digest-like operand detection is heuristic (name matching) and may
  false-positive on unrelated names.

## Mutation-testing limitations

- Mutants probe the synthetic fixture of one untrusted protocol. They measure
  whether the configured tests detect specific defects; they do not prove
  exploitability, do not validate any live provider, and say nothing about
  production deployability.
- The mutation set is small (six real operators plus one integrity control).
  Results from one application and a small mutation set do not generalize.
- Mutation operators are written by the same author as the property pack, which
  couples the two. See Stage 7 "Threats to validity".
- `failure_evidence` on campaign outcomes reports what JUnit showed about each
  failing test (`ASSERTION_FAILURE` / `EXCEPTION` / `UNKNOWN`, plus a redacted
  one-line message). It is test-level evidence only: it does not establish a
  causal link between the mutant and the failure, does not identify which
  property the failing test guards, and `EXCEPTION` does not mean the test was
  flaky or incidental. Judgement about attribution still belongs to the human
  or to the P1–P4 prove flow.
- Assertion classification is positional: `ASSERTION_FAILURE` requires
  `AssertionError` as the leading token of the failure message or as the
  exception class on the final traceback line; mentioning the word elsewhere is
  treated as an ordinary exception, not as proof of assert. If neither positional
  marker is present, the evidence is `EXCEPTION`; empty or unreadable data
  yields `UNKNOWN`.
- `failure_evidence` messages strip only rooted paths from a known list of
  filesystem roots (e.g. `/home`, `/tmp`, `/var`, `/mnt`). It is a heuristic
  redaction, not a universal guarantee that every absolute path will be
  removed from every future provider of JUnit output.
- `test_node_id` is not path-stripped (it is keyed identically to
  `failing_tests` and must remain so). In all verified pytest configurations
  (absolute arguments, `--rootdir` override, `--import-mode=importlib`,
  non-package layout) node ids are dotted module names; no rooted paths were
  observed. If that ever changes, path-stripping must be introduced for both
  fields together, in one place, or the 1:1 ordering breaks.
- On timeout the runner kills the whole process group; pytest normally does not
  get to write `junit.xml`, so `TIMEOUT` outcomes typically carry no evidence.
  If a partial JUnit file somehow survives, evidence reports only the failures
  observed before the kill — it never implies the timeout was caused by an assert.
- If reading `failure_evidence_json` fails with an `OperationalError` (e.g. a
  legacy or locked database missing the column), the reader falls back to a
  NULL column and reports an empty evidence list; the first error is not
  re-raised in that branch. Evidence is deliberately non-critical: it is never
  used for scoring, verdicts, or persistence integrity checks, so such a
  fallback does not mask a failure that matters. Broader corruption still
  surfaces via the surrounding query path.

## Operational limitations

- A temporary directory and a subprocess are **not a security sandbox**. Project
  code runs with the current user's permissions. Mutvera does not guarantee
  network, filesystem, process, or privilege isolation.
- Mutvera core does not initiate outbound network requests and does not call any
  model, but project code under test may use the network.
- Only trusted local projects owned by the user (or explicitly authorized for
  testing) are supported. Arbitrary hostile or untrusted project code is
  unsupported.
- Mutvera is defensive only: no exploit payloads, no remote-host scanning, no
  credential validation against providers, and no requests to third-party
  systems.
