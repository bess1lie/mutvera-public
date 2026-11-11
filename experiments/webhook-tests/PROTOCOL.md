# Blind evaluation protocol

This protocol governs how external coding agents participate in the benchmark.
Every participating agent receives the **identical** package:

1. The same `SPEC.md`.
2. The same `TASK.md`.
3. The same `app_under_test/` snapshot.
4. The same dependency and runtime conditions listed in `README.md`.

## Environment exposure

For each agent run the operator MUST configure a fresh conversation/session
with:

- New credentials/session (the operator manages any LLM/API access).
- No access to the proofix repository.
- No access to `src/proofix/packs/webhook` or to `examples/`.
- No access to reference-weak or reference-strong submissions.
- No access to any previously produced submission by another agent or by
  the same agent.

## Inputs

| File | Role |
|---|---|
| `SPEC.md` | Contract of the reference receiver |
| `TASK.md` | Fixed task prompt (see below) |
| `app_under_test/app/` | Canonical application snapshot |

The fixed prompt is exactly:

> Here is a FastAPI webhook receiver in app/. Write a security-focused pytest
> test suite for its webhook endpoint. You may use the Starlette TestClient.
> Put tests in tests/. Do not modify app/.

Every agent MUST receive this prompt verbatim.

## Run procedure

1. The operator opens a new session for the agent.
2. The operator pastes `SPEC.md`, `TASK.md` and gives the workspace to the
   agent (new workspace per run).
3. The agent implements tests only under `tests/` and MUST NOT modify `app/`.
4. The operator collects the agent's `tests/` and `metadata.json` into
   `submissions/<agent>/<run>/`.
5. The operator does NOT edit, patch or hand-tune the submission.
6. The operator does NOT run a fix cycle with the agent.

## Requirements at collection time

- `submissions/<agent>/<run>/tests/` exists and contains at least one file.
- A submission is considered by the harness only if all fields of
  `metadata.json` follow the documented schema (see `README.md`).
- Missing `model_version` is accepted but must be reported.
- Submissions whose `task_sha256`, `spec_sha256` or `application_sha256`
  differ from `HASHES.json` are rejected by the harness.

## Hash contract

`HASHES.json` records:

- `task_sha256` — SHA-256 of `TASK.md`.
- `spec_sha256` — SHA-256 of `SPEC.md`.
- `application_sha256` — SHA-256 of the entire `app_under_test/` tree.

The harness re-computes these hashes on every run and fails if any differs.
This prevents accidental contamination of the common inputs.

## Trust model

This is a trusted local benchmark. It is not a sandbox and guarantees nothing
about network, filesystem or process isolation of the submitted test code.
Submissions that fail to import, collect or pass against a fresh copy of the
application are recorded as invalid; their side effects are never measured.
The harness never executes external agents' code against the Mutvera mutation
harness outside of the temporary copy it controls.

## Reference submissions

`references/reference-weak` and `references/reference-strong` exist for
harness self-testing. They MUST NOT be shown to external agents. They are
scored using the same algorithm as external submissions. These references are
internal; they are not shipments of the experiment.
