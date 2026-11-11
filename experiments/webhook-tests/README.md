# proofix webhook-tests benchmark

Local, reproducible research harness for evaluating security-focused pytest test
suites written by external AI coding agents against a synthetic FastAPI webhook
receiver (`proofix-demo-v1`).

This is an **exploratory case study**, not a universal ranking of AI models. It
uses one application, a small mutation set, and up to three runs per agent.

## Directory layout

```text
experiments/webhook-tests/
    SPEC.md            Common application contract (identical for every agent)
    TASK.md            Fixed task prompt (identical for every agent)
    PROTOCOL.md        Blind experiment protocol
    HASHES.json        SHA-256 of TASK.md, SPEC.md and app_under_test/
    README.md          This file

    app_under_test/    Protected application snapshot (neutral, no Mutvera code)
        app/
            __init__.py
            main.py
            security.py
            store.py
            handlers.py

    submissions/       External agent submissions: <agent>/<run>/{metadata.json,tests/}
        README.md

    references/        Internal self-test fixtures — NOT shown to external agents
        reference-weak/1/
            metadata.json
            tests/test_weak.py
        reference-strong/1/
            metadata.json
            tests/test_reference_security.py
        README.md

    results/           Harness output: results.json and RESULTS.md
        RESULTS.md
        results.json
```

## Objective

Measure how well independently operating AI coding agents produce valid,
security-focused pytest suites that detect known security regressions in a
synthetic webhook receiver. For each submission the harness records:

1. Test-suite validity (baseline passes on an untouched application copy).
2. Mutation detection (which real mutants are killed).
3. Mutation score (killed / applicable real mutants × 100).
4. Surviving real mutations.
5. Test count.
6. Invalid / incomplete submissions.

`CONTROL_NOOP` (a no-op mutation) is tracked separately and never enters the
mutation score.

## How to prepare a clean workspace

1. Start from this repository checkout.
2. `app_under_test/` must contain only the application package copied from
   `examples/protected/app`. No tests, no property pack, no mutation code, no
   operator names, no Git history.
3. `SPEC.md`, `TASK.md` and `HASHES.json` describe the fixed contract. Do not
   edit them between agents.
4. `references/` holds internal self-test fixtures only. External agents must
   never see `reference-strong/`.

## How to give the task to each AI agent

Give the agent exactly these inputs, verbatim, in a fresh conversation/session:

1. `SPEC.md`
2. `TASK.md` — the fixed prompt:
   > Here is a FastAPI webhook receiver in app/. Write a security-focused pytest
   > test suite for its webhook endpoint. You may use the Starlette TestClient.
   > Put tests in tests/. Do not modify app/.
3. The `app_under_test/app/` snapshot.

The operator must not give the agent access to the proofix repository, the
property pack, the mutation implementation, or `reference-strong/`.

## How to save submissions

Each agent run is saved as:

```text
submissions/<agent>/<run>/
    metadata.json
    tests/
        test_*.py
```

Example:

```text
submissions/opencode/1/
    metadata.json
    tests/test_webhook_security.py
```

## How to fill metadata

`metadata.json` must be a JSON object:

| Field | Required | Notes |
|---|---|---|
| `agent` | yes | Non-empty string; must match the parent directory name |
| `model` | yes | Model identifier; `"unknown"` allowed |
| `model_version` | no | String or `null`; missing version must be reported |
| `run` | yes | Integer >= 1; must match the run directory name |
| `date` | yes | `YYYY-MM-DD`; `"unknown"` allowed |
| `interface` | yes | CLI or application name; `"unknown"` allowed |
| `python_version` | yes | `"unknown"` allowed |
| `operating_system` | yes | `"unknown"` allowed |
| `task_sha256` | yes | 64-char lower hex; must equal `HASHES.json` |
| `spec_sha256` | yes | 64-char lower hex; must equal `HASHES.json` |
| `application_sha256` | yes | 64-char lower hex; must equal `HASHES.json` |
| `notes` | no | Optional free text |

Do not invent missing metadata; use `null` or `"unknown"`.

## How to run local benchmark evaluation

From the repository root:

```bash
.venv/bin/proofix experiment run \
    --submissions experiments/webhook-tests/submissions \
    --scope proofix.yaml \
    --out-dir experiments/webhook-tests/results
```

`--submissions` points at the directory containing `<agent>/<run>/` submissions.
For self-testing with the internal references:

```bash
.venv/bin/proofix experiment run \
    --submissions experiments/webhook-tests/references \
    --scope proofix.yaml \
    --out-dir experiments/webhook-tests/results
```

The scope file is a normal proofix scope YAML (`version`, `authorization`,
`project.root`/`allowed_root`, `roles.*`, `execution.timeout_seconds`). The
harness never calls any model API and never uses `shell=True`.

The harness writes `results.json` and `RESULTS.md` into `--out-dir`.

## How to understand mutation scores

- Score = killed real mutants / applicable real mutants × 100.
- `CONTROL_NOOP` is excluded from the denominator.
- `100.0` means every applicable real mutant was killed.
- `0.0` means no applicable real mutant was killed.
- `N/A` means no applicable real mutants (baseline did not pass or campaign
  incomplete).
- An incomplete campaign shows a partial score in a separately labelled field;
  it is **not** presented as a final score.

## How to interpret invalid submissions

A submission is invalid when its tests do not collect, do not run against the
unmodified application, or the baseline does not pass. Invalid submissions:

- Still appear in `results.json` and `RESULTS.md`.
- Report a failure reason and (when available) the number of tests collected.
- Are not assigned a fabricated mutation score.
- Count toward total submissions but not toward valid runs.

## How to interpret incomplete N

Each agent should run three independent sessions (N=3). If fewer than three
runs exist:

- The available results are shown.
- The agent group is marked `(INCOMPLETE)`.
- The harness does **not** imply N=3 was completed.
- No mean is computed by silently treating invalid runs as zero.

## Reference vs external agent separation

The harness assigns an explicit `submission_type` to every discovered
submission:

- `reference` — internal self-test fixtures (`references/reference-weak` and
  `references/reference-strong`). These are **never** shown to external agents.
- `external_agent` — real submissions from participating AI coding agents
  placed under `submissions/<agent>/<run>/`.

Results are written to `results.json` and `RESULTS.md` with two dedicated
sections:

- `## Reference Calibration` — validity, baseline status, mutation score,
  KILLED/SURVIVED, CONTROL_NOOP and completeness for the internal references.
- `## External AI Agent Results` — only external agent submissions. When no
  external submissions exist, this section states that none have been
  evaluated yet.

Reference submissions are **excluded** from:

- external agent aggregates,
- agent rankings,
- external sample-size calculations,
- external statistical summaries.

External agent groups contain only actual external submissions. Invalid
external submissions remain visible in submission counts but are not converted
to zero scores.

## Threats to validity

- Single application: one synthetic receiver only.
- Synthetic webhook protocol: not a real provider (Stripe, Telegram, etc.).
- Small mutation set: seven Stage 5 candidates (six real + one control).
- Mutation operators written by the same author as the property pack.
- Only three runs per agent.
- Coding agent versions and tools change over time.
- Prompt wording influences outputs.
- Invalid test suites reduce usable sample size.
- Mutation score does not prove overall security.
- Tests may detect one mutation for reasons other than intended security
  coverage.

This is an exploratory case study. It does not establish a universally superior
AI coding agent.

## Trust Model A limitations

This is a trusted local benchmark. It is **not a sandbox** and guarantees
nothing about network, filesystem or process isolation of submitted test code.
Submitted tests run with the current user's permissions inside a temporary
copy that mutvera controls. Mutvera does not initiate outbound network
requests, but project code may use the network. Review submissions before
running them. Do not treat arbitrary submissions as safely contained.
