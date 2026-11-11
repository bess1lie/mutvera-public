# Mutation campaigns and fix proof (mutvera)

This document describes Stage 5: `mutvera audit-suite` and `mutvera prove`.
They operate on trusted local projects, reuse the Stage 3 scope/copy/runner and
the Stage 4 mutation engine, and never modify the original project.

## Trust Model A

- Trusted local projects only; no remote targets.
- A temporary copy is **not** a security sandbox.
- No network-isolation guarantee; the core makes no outbound requests.
- Authorization in the scope file is a self-declaration, not proof of ownership.
- No `shell=True`; absolute interpreter path from `sys.executable` (venv
  context preserved); absolute child environment allowlist; bounded timeout;
  process-group termination where supported; redacted output.

## audit-suite

```text
mutvera audit-suite --scope mutvera.yaml --tests tests/security
```

Workflow:

1. Validate the scope (`load_scope`).
2. Validate that every test path resolves inside the authorized project.
3. Copy the project to a fresh temporary directory.
4. Run the baseline suite with the fixed pytest runner.
5. **Abort** unless the baseline passes (`PASS`); a score from a broken
   baseline is invalid.
6. Apply each Stage 4 real operator to its own fresh copy.
7. Run the same suite against each mutant.
8. Classify the outcome using structured JUnit XML.
9. Print a summary table and the mutation score.
10. Clean every temporary directory.

Only the fixed pytest workflow is used; no commands from the scope file or the
CLI are executed.

### Outcomes

| Outcome | Meaning |
|---|---|
| `KILLED` | The runner saw `<failure>` elements in JUnit (any exception raised in a test body, including assertions) with no import/collection/error ambiguity, or — only when JUnit was unreadable — exit code 1 with no import-like/collection markers (heuristic, treated as assertion failure). `failure_evidence` on the outcome reports what JUnit showed (`ASSERTION_FAILURE` / `EXCEPTION` / `UNKNOWN`); it does not prove which property the failing test guards |
| `SURVIVED` | suite completes; no failures |
| `INVALID` | Stage 4 could not produce a safe mutant (compile/span failure) |
| `AMBIGUOUS` | Stage 4 found multiple valid targets |
| `TIMEOUT` | execution exceeded the validated timeout |
| `ERROR` | runner-level failure; ambiguous; never counted as KILLED |
| `CONTROL_SURVIVED` | control behaved (expected) |
| `CONTROL_KILLED` | control was detected — serious runner/test integrity warning |

JUnit XML is parsed before any temporary directory is removed. `CONTROL_NOOP`
is never counted as a killed mutation. `INVALID`, `AMBIGUOUS`, `TIMEOUT`,
`ERROR` and control outcomes are all excluded from the score denominator.

### Mutation score

```text
real_mutation_score = KILLED / (KILLED + SURVIVED)   # Decimal, 4+ significant digits
complete_campaign   = every applicable real mutant has KILLED or SURVIVED
                      and CONTROL_NOOP survived
```

- `N/A` when the denominator is zero.
- `TIMEOUT`, `ERROR`, `INVALID`, `AMBIGUOUS` are excluded from the denominator.
- If any real mutant does not reach a conclusive outcome, the campaign is
  `INCOMPLETE` and only a *partial observation* is shown, never a final score.
- `CONTROL_NOOP` killed ⇒ integrity failure, campaign incomplete.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | complete campaign, 100% mutation score, control survived |
| 1 | execution OK but at least one real mutant survived (weak suite) |
| 2 | configuration/scope/test-path error (including baseline abort) |
| 3 | incomplete campaign (timeouts, errors, invalid/ambiguous mutants) |
| 4 | control failure (`CONTROL_NOOP` detected) |

The original project tree is digested before and after the campaign; a change
always aborts with exit code 3.

## prove

```text
mutvera prove --scope mutvera.yaml --before examples/vuln_nodedup \
  --after examples/protected --property WH-DEDUP-005
```

P1–P4:

| Step | Expected on the selected property |
|---|---|
| P1 — before fails | The claimed test (or the property pack filtered by `--property`) fails on the vulnerable copy strictly via assertion. Passing the test on before ⇒ FAILED; inconclusive execution ⇒ INCONCLUSIVE. |
| P2 — after passes | The same test passes on the fixed copy. Assertion failure ⇒ FAILED; infra failure ⇒ INCONCLUSIVE. |
| P3 — mutation caught | Every mutation relevant to `--property` is killed by the test (assertion failure). Survivor ⇒ FAILED; INVALID/AMBIGUOUS/TIMEOUT/ERROR ⇒ INCONCLUSIVE. |
| P4 — suite green | The bundled after-copy regression suite (`mutvera.after_suite`) passes on the fixed copy; `--suite` substitutes a custom, self-contained suite — see below. NOT_RUN is not emitted anymore. |

Final verdicts: **VERIFIED** (all applicable steps pass and no step is
inconclusive), **FAILED** (a required check genuinely failed), **INCONCLUSIVE**
(errors, invalid or ambiguous mutations, unsupported mutant mapping).

**VERIFIED applies only to the selected property on these project copies. It
is not proof of overall application security.**

### P4 and the after-copy suite

`P4` must tell us whether the **selected after copy** behaves correctly, not
whether the repository's committed fixtures do. The previously supported
`tests/fixtures_behavior` suite is unusable for this: its helpers resolve
`examples/` through an absolute path relative to their own `__file__`, which
always points at the original repository, regardless of the after-copy.
Loading fixtures from there would report success even if the after-copy had
been secretly replaced or broken.

For this reason the default P4 is the bundled regression suite
`mutvera.after_suite`. It:

- is configured only through the internally generated `PROOFIX_CONFIG_JSON`
  environment variable and reads nothing from the repository;
- loads the configured `create_app` from the after-copy, imports nothing from
  the repository;
- performs four regression checks against the after-copy only — wrong
  signature rejected, stale timestamp rejected, duplicate delivery yields
  exactly one side effect, namespace isolation yields exactly two effects;
- checks **actual effects**, not response labels;
- uses its own temporary SQLite database per test and never touches the
  repository or its fixtures.

The suite is skipped with an explicit reason when `PROOFIX_CONFIG_JSON` is not
set, and is not collected by the default root pytest.

`mutvera prove` without `--suite` runs the bundled suite. `--suite PATH`
substitutes a custom suite. A custom suite is only safe as an after-copy
regression when it is self-contained with respect to the after copy; one that
resolves fixtures through repository-absolute paths (such as
`tests/fixtures_behavior`) is not supported for P4 and would produce a
passes-always or passes-never outcome that means nothing about the selected
after copy.

### Property → mutant mapping

| Property | Relevant mutation(s) |
|---|---|
| WH-SIG-001 | _none_ |
| WH-SIG-002 | SIG_BYPASS |
| WH-SIG-003 | SIG_BYPASS |
| WH-CMP-001 | SIG_BYPASS, SIG_COMPARE_EQ |
| WH-TS-001 | TS_DISABLE, TS_WIDEN |
| WH-DEDUP-001 | DEDUPE_DISABLE |
| WH-DEDUP-002 | _none_ |
| WH-DEDUP-003 | DEDUPE_DISABLE |
| WH-DEDUP-004 | DEDUPE_DISABLE |
| WH-DEDUP-005 | DEDUPE_NAMESPACE_OMIT |

When a property has **no** directly relevant mutation operator, P3 is
`INCONCLUSIVE` with the reason `No directly relevant mutation operator exists.`
The runner does not pretend a different operator detection proves the property.

### Custom (AI-generated) tests

`--test FILE.py` is intended for independently written regression tests,
including those written by coding agents.

- The file must be inside the authorized root.
- The file is copied into both before and after copies; the original is never
  modified.
- Imports resolve against the copied project (`PYTHONPATH` = project copy).
- `--property` is required with `--test`; the property selects the pack
  property and the P3 relevance mapping.
- No extra operators may be substituted; a claim test cannot claim unrelated
  properties.
- Custom tests must be self-contained with respect to the copied project (the
  project root lands on `PYTHONPATH`).

### Exit codes

| Code | Verdict |
|---|---|
| 0 | VERIFIED |
| 1 | FAILED |
| 2 | usage/configuration error (e.g. unknown property, bad paths) |
| 3 | INCONCLUSIVE |

## Notes and limitations

- No assembly commands from YAML; only fixed pytest arguments.
- Exit code 0 short-circuits before JUnit is parsed (a suite reporting JUnit failures with exit 0 is classified as SURVIVED); JUnit XML is authoritative only when exit code is non-zero.
- Mutation score is a narrow, test-suite-specific metric, not a universal
  security score; a score of 100% covers only the tested mutants on the
  tested copy.
- Trust Model A assumptions hold: trusted local projects, no sandbox,
  no network isolation guarantee.
