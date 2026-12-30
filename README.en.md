# Mutvera

[Русский](README.md) · **English**

Mutvera is a local mutation-testing tool for developers who maintain security tests for Python and FastAPI webhook receivers. It measures whether an existing test suite catches deliberately weakened behavior in a trusted local project. It is useful when adding regression tests or reviewing fixes in webhook receivers.

**Status:** early prototype · Python 3.11+ · [MIT](LICENSE)

## Read the results

Mutvera runs the baseline suite, repeats it on separate mutated copies, and records each outcome. A `KILLED` mutant caused the suite to fail. A `SURVIVED` mutant passed and is a candidate for a test gap. Review the associated test or failure before drawing a conclusion.

Reports are available as Markdown, HTML, JSON and SARIF. When available, test-level evidence identifies the failing test and includes a short redacted message. The [reporting reference](docs/reporting.md) explains the fields and the [sample projects](examples/README.md) show the bundled synthetic fixtures.

## Quick start

From the repository root in a Python 3.11+ virtual environment, install the documented demo extras.

```sh
pip install -e ".[demo]"
```

## Work with Mutvera

- Compare the report with the baseline and review surviving mutants individually. Failure evidence helps locate the relevant test and cannot establish causation by itself.
- Review the [scope and execution model](docs/scope-and-execution.md) before a local run.
- Use the CLI or the loopback-only RU/EN web interface. The web interface retains local run history and triage state.
- Read the [campaign and verification guide](docs/campaigns-and-proof.md) for mutation scores and before/after verdicts on a selected property.

## Trust and coverage

Use trusted local code and tests that you own or have permission from the owner to test. Runs execute project code. Temporary copies and subprocesses provide no security isolation.

The score applies to the configured suite and supported mutations. Verification applies to the tested property, copies and inputs. Broader security and coverage remain outside both results. See [safety](docs/safety.md) and [limitations](docs/limitations.md).

[Changelog](CHANGELOG.md) · [CI workflow](.github/workflows/ci.yml) · [Security policy](SECURITY.md)
