# Reports (mutvera)

This document describes Stage 6: JSON, Markdown and SARIF 2.1.0 reports for

- `mutvera audit-suite`
- `mutvera prove`

All output is generated from structured models in
`src/mutvera/reporting/models.py`. Human-readable terminal output is never
parsed back into reports.

## Usage

```text
mutvera audit-suite --scope mutvera.yaml --tests tests/security --out-dir reports/security
mutvera prove --scope mutvera.yaml --before examples/vuln_nodedup \
  --after examples/protected --property WH-DEDUP-005 --out-dir reports/proof
```

`--out-dir` is optional. When it is omitted, nothing changes compared to
Stage 5 behavior. When it is supplied:

- the directory is created if it does not exist;
- the resolved directory must remain inside the authorized root;
- four files are written: `report.json`, `report.md`, `report.html`,
  `report.sarif`;
- the four paths are printed relative to the authorized root;
- pre-existing `report.json`, `report.md`, `report.html` or `report.sarif`
  files in the out-dir are preserved (the command refuses to overwrite them);
- any other file in the out-dir is left untouched.

A resolved `--out-dir` outside the authorized root is rejected
(`mutvera audit-suite: out-dir must remain inside the authorized root`).
Existing files in the directory are never overwritten and unrelated files
there are not modified or removed. Four report formats are produced:
JSON, Markdown, HTML and SARIF.

## Relative paths

All paths emitted in reports are relative POSIX paths with forward slashes,
normalized against the authorized root. Absolute local paths, temporary-copy
paths and process-specific locations never appear in report content. Paths
are redacted to the extent possible.

## JSON report

`report.json` is UTF-8 encoded with stable key ordering (`sort_keys=True`),
newlines separating records and no mandatory trailing newline beyond the
standard one. The top-level object always contains:

| Key | Meaning |
|---|---|
| `schema_version` | Report schema version (currently `1`) |
| `tool_name` | Always `mutvera` |
| `tool_version` | Version of mutvera that generated the report |
| `report_type` | `audit_suite` or `prove` |
| `timestamp` | UTC timestamp in ISO 8601 `YYYY-MM-DDTHH:MM:SSZ` |
| `project` | Project identifier (relative POSIX) |
| `scope` | Owner, `timeout_seconds`, `max_copy_mb`, role specs |

### audit_suite shape

```json
{
  "baseline": { "status": "PASS", "tests_collected": 5 },
  "candidates": { "total": 7, "real_applicable": 6 },
  "summary": {
    "killed": 6,
    "survived": 0,
    "invalid": 0,
    "ambiguous": 0,
    "timeout": 0,
    "error": 0,
    "observed_mutation_score": "100.0",
    "completeness": "complete",
    "control_status": "CONTROL_SURVIVED",
    "original_tree_unchanged": true
  },
  "results": [ /* one entry per non-control candidate */ ]
}
```

Each `results[]` entry contains `id`, `operator_id`, `role`, `file`,
`function`, `line`, `kind`, `failing_tests`, `error_type`, `note`,
`unified_diff`, `is_control`. `CONTROL_NOOP` is excluded from `results[]`
altogether (it appears only in `summary.control_status`).

An optional `failure_evidence` key may be present on entries with failing
tests: a list of `{ "test_node_id", "kind", "message", "source" }`
objects, one per entry in `failing_tests`, in the same (sorted) order.
`kind` is one of `ASSERTION_FAILURE`, `EXCEPTION`, `UNKNOWN`; `source` is
`junit_failure` (test body) or `junit_error` (fixture/setup/teardown or
collection). `message` is a single redacted line, at most 200 characters,
or `null`. `failure_evidence` is additive: entries without failing tests do
not carry it, and consumers that do not know the key are unaffected. It
describes observable test-level evidence only; it does not prove that the
mutated defect was discovered.

### prove shape

```json
{
  "project": { "before": "before", "after": "after" },
  "property": "WH-DEDUP-005",
  "relevant_mutants": [ "DEDUPE_NAMESPACE_OMIT" ],
  "steps": [
    { "name": "P1", "status": "PASS", "detail": "...", "failing_tests": ["..."] },
    { "name": "P2", "status": "PASS", "detail": "...", "failing_tests": [] },
    { "name": "P3:DEDUPE_NAMESPACE_OMIT", "status": "PASS", "detail": "...", "failing_tests": ["..."] },
    { "name": "P4", "status": "PASS", "detail": "...", "failing_tests": [] }
  ],
  "verdict": "VERIFIED"
}
```

Baseline-abort reports (campaign could not run or did not pass) include
`baseline.failing_tests` — JSON field `baseline` with `tests_collected`,
`status`, `failing_tests` (e.g. `"TEST_FAILURE"` with
`["tests.test_weak_suite::test_failure"]`).

Integrity hashing (when the campaign completed): JSON field `integrity` carries
`source_before_sha256` and `source_after_sha256`.

### Key ordering and byte-identity

Given the same effective inputs (same project tree, same roles, same scope,
same test suite) and a fixed timestamp, the JSON, Markdown and SARIF files

- are byte-identical across runs, regardless of temporary directories;
- are stable in ordering: results are sorted by `kind` then by `operator_id`
  then `file` then `line`; prove steps are emitted in the fixed P1–P4 order;
- use stable logical identifiers: ordinary audit-suite projects are reported by
  their basename (or by the `project.project_id` from scope YAML), before/after
  prove projects are reported as the literals `before` and `after`;
- source integrity hashes are preserved in the designated `integrity` section
  and are never redacted.

`Tool version`, project identifier and `owner` are genuine parts of the report
identity; differing values legitimately change output. Temporary directories
and arbitrary local absolute paths never appear in reports.

## Markdown report

`report.md` is aligned with Markdown consumers (IDEs, GitHub, static sites).

### Audit-suite sections

- Executive summary (baseline, score, completeness, control, counts)
- Mutation results (table: operator, kind, file, function, line, failing tests, evidence summary)
- Evidence (one line per failing test: operator, test node, kind, source, redacted message); printed only when evidence was recorded. It is test-level evidence, not a proof that the mutated defect was discovered
- KILLED (one line per killed mutant)
- SURVIVED (one section per survived mutant, including its unified diff)
- INVALID and AMBIGUOUS, TIMEOUT and ERROR
- Limitations

The HTML report mirrors the same content: the Mutation results table carries
an `Evidence` column (kind counts) and a conditional `Evidence` section with
redacted messages. All `failing_tests` values and evidence messages printed
in Markdown and HTML are passed through the report redactor and then
HTML/Markdown escaping; test evidence never contains a full traceback.

### Prove sections

- Before / after / property / relevant mutations
- P1–P4 table (Step, Status, Evidence, Failing tests)
- Verdict + inconclusive reasons (when any)
- Limitations

### Limitations text

> Verified means these specific properties held and these specific mutations
> were detected on this project. It does not prove overall application
> security.

plus Trust Model A, temporary copies are not sandboxes, no network isolation
guarantee, mutation score is operator-set dependent, passing the report does
not establish formal security.

## SARIF 2.1.0

`report.sarif` is a `2.1.0` SARIF document.

- `version` is `2.1.0`;
- `$schema` is the canonical string
  `https://json.schemastore.org/sarif-2.1.0.json` (never fetched);
- `runs[0].tool.driver` carries `name`, `version`, `semanticVersion` and
  `rules[]` (all rule IDs used are defined);
- `results[]` contains exactly one result per security finding or
  campaign-diagnostic event.

### Rule IDs

`PROOFIX-SURVIVED-<OPERATOR>` — survived real mutant (level `warning`).
RuleIds are `PROOFIX-SURVIVED-SIG-BYPASS`, `PROOFIX-SURVIVED-SIG-COMPARE-EQ`,
`PROOFIX-SURVIVED-TS-DISABLE`, `PROOFIX-SURVIVED-TS-WIDEN`,
`PROOFIX-SURVIVED-DEDUPE-DISABLE`, `PROOFIX-SURVIVED-DEDUPE-NAMESPACE-OMIT`.

`PROOFIX-DIAGNOSTIC-INVALID`, `PROOFIX-DIAGNOSTIC-AMBIGUOUS`,
`PROOFIX-DIAGNOSTIC-TIMEOUT`, `PROOFIX-DIAGNOSTIC-ERROR`,
`PROOFIX-DIAGNOSTIC-INCOMPLETE` — campaign diagnostics (level `note`).

`PROOFIX-FAILED` — a prove verify failed for the selected property
(level `error`).

CONTROL_NOOP never produces a result: it is treated as a campaign-integrity
control, not a security finding.

### Prove mapping

| Verdict | SARIF results |
|---|---|
| VERIFIED | no results |
| FAILED | one `PROOFIX-FAILED` result (level `error`) with the failing step details in `message` |
| INCONCLUSIVE | one `PROOFIX-DIAGNOSTIC-INCOMPLETE` result (level `note`) |

All SARIF `artifactLocation.uri` fields are relative POSIX URIs under
`uriBaseId = "%SRCROOT%"`. No absolute paths appear.

## Redaction

Every string emitted in JSON, Markdown and SARIF is passed through a
field-aware redactor (`src/mutvera/reporting/redaction.py`). Known patterns
are replaced with `[REDACTED]`:

- synthetic mutvera-demo-v1 secret (`mutvera-demo-secret-not-real`);
- `Authorization: ...` header values, including `Bearer ...`;
- labeled secrets (`password=...`, `token: ...`, `api_key=...`, …);
- standard AWS/GitHub/Slack/Google-style keys;
- Telegram-bot-like tokens;
- JWT tokens;
- private-key PEM blocks;
- long hex-like credential strings (32+ hex);
- synthetic fake-API-key markers (`FAKE_API_KEY_*`).

The redactor never rewrites:

- stable mutation identifiers and role specs;
- `original_sha256`/`mutated_sha256`-style integrity values (preserved as
  evidence metadata when `preserve_hashes=True` is set, used internally for
  hash fields);
- score fields (`observed_mutation_score`);
- property IDs;
- project identifiers;
- report file ordering;
- aggregate counts.

Secrets are never emitted. Command-line examples in this repository use only
synthetic test secrets.

## Determinism

- `timestamp` is injected, never read from the system clock.
- Stable ordering of report results is enforced.
- Temporary directory names never appear in report content.
- Encoding is ASCII with explicit UTF-8 fallback semantics via `ensure_ascii`.
- Byte-identical reports for equivalent inputs; SHA-256 of source trees is
  included in diagnostics, not in generated hash fields.
- Run-time details (durations, thread IDs, environment captures) are
  deliberately excluded.

The timestamp is the only documented variable component; changing it (or the
tool version, or any input path) legitimately changes the report bytes.

## Trust limitations

Reports describe trusted local projects you own or are explicitly authorized to
test. They are not sandboxed evidence. A passing report is not proof of overall
application security. See [docs/scope-and-execution.md](scope-and-execution.md)
and [docs/properties.md](properties.md) for full trust-model restrictions.
