# Changelog

All notable changes to Mutvera are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this project does not
yet publish tagged releases.

## [Unreleased]

## 0.1.0rc1 · Local release candidate

- Bundle the React UI in both release archives. Show the active host and port
  in the UI and correct the audit command on the Reports page.

- Run the synthetic FastAPI smoke test from a source distribution or the wheel's
  bundled example. The demo extra now includes the fixed pytest runner.
- Read the exit-code explanation in HTML and Markdown. The route-only test
  intentionally leaves behavioral changes undetected.
- CLI help describes the local trust model. Temporary copies do not isolate
  project code. This prototype covers a synthetic protocol and a limited
  set of mutations.

### Added

- Failure evidence on campaign outcomes (`failure_evidence`): one observable `FailureEvidence` per failing test — `kind` (`ASSERTION_FAILURE` | `EXCEPTION` | `UNKNOWN`), `test_node_id`, `source` (`junit_failure` | `junit_error`), and a redacted single-line message (≤200 chars, no traceback). Evidence describes what JUnit showed; verdicts, mutation score and exit codes are unchanged. Stored in the new nullable `failure_evidence_json` column (additive; `SCHEMA_VERSION` stays 1; existing databases upgrade in place on first run), surfaced as an optional key in JSON reports and rendered conditionally in Markdown/HTML.
- Local SQLite persistence for projects, runs and triage state (`~/.local/share/mutvera/mutvera.db`).
- Run cancellation (`POST /api/runs/{run_id}/cancel`): guarded `running → cancelling → cancelled` transitions in SQLite, subprocess process-group termination (SIGTERM, bounded grace, SIGKILL), engine checkpoints, `cancelling`/`cancelled` UI states in RU and EN.
- Local singleton instance lock for the UI database and interrupted-run recovery on startup (`running`/`cancelling` → `interrupted`).
- RU and EN locales; report formats (report.json, report.md, report.html, report.sarif).
- GitHub Actions CI workflow (Python 3.11 and 3.12: Ruff, pytest, demo matrix).

### Changed

- `mutvera.ui` now persists state in SQLite across restarts instead of keeping it in memory.
- Guarded completion of runs: `finish_run_completed` / `finish_run_failed` only transition runs still in `running`; a cancellation request always wins the final race and leaves no fake outcomes.

### Fixed

- Markdown reports printed `failing_tests` without redaction in the baseline summary and the KILLED list; both now pass through the report redactor.
- CI collection errors on a fresh checkout caused by mounting `/assets` without the frontend build (`dist/assets` is not committed): the mount is now conditional on the directory existing.
- CLI importability without UI dependencies: the `ui` command imports the server lazily and reports a clean "install the demo extra" error instead of `ModuleNotFoundError`.

### Security

- Mutual-exclusive completion vs cancellation transitions (single SQL statement guards), preventing torn writes of runs/outcomes.
