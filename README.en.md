# Mutvera

[Русский](README.md) · **English**

Mutvera is a local mutation-testing tool for developers who maintain security tests for Python and FastAPI webhook receivers. It measures whether an existing test suite catches deliberately weakened behavior in a trusted local project. It is useful when adding regression tests or reviewing fixes in webhook receivers.

**Status:** 0.1.0rc1 · release candidate on main · Python 3.11+ · [MIT](LICENSE)

## Read the results

Mutvera runs the baseline suite, repeats it on separate mutated copies, and records each outcome. A `KILLED` mutant caused the suite to fail. A `SURVIVED` mutant passed and is a candidate for a test gap. Review the associated test or failure before drawing a conclusion.

Reports are available as Markdown, HTML, JSON and SARIF. When available, test-level evidence identifies the failing test and includes a short redacted message. The [reporting reference](docs/reporting.md) explains the fields and the [sample projects](examples/README.md) show the bundled synthetic fixtures.

## Local demo

Use a fresh virtual environment with Python 3.11 or later. The example runs locally with a synthetic FastAPI application. Its scope covers the bundled fixture only.

From the repository root or an extracted source archive, install the demo dependencies.

```sh
python -m pip install ".[demo]"
```

If you have the release wheel, use the following alternative from the directory containing it. Copy the bundled fixture to a new working directory so reports stay outside the installation.

```sh
python -m pip install "./mutvera-0.1.0rc1-py3-none-any.whl[demo]"
demo_dir=$(mktemp -d)
cp -R "$(python -c 'import sys; print(sys.prefix)')/share/mutvera/examples" "$demo_dir/"
cd "$demo_dir"
```

After either installation, validate the scope and run the campaign.

```sh
mkdir -p build
report_dir=$(mktemp -d build/demo.XXXXXX)
mutvera scope check examples/demo-scope.yaml
mutvera audit-suite --scope examples/demo-scope.yaml --tests smoke_tests --out-dir "$report_dir"
```

Open `report.html` in the printed directory. Markdown, JSON and SARIF files are written alongside it.

| Result | Interpretation |
| --- | --- |
| Baseline PASS | The original application exposes the expected POST route. |
| Six SURVIVED, zero KILLED | The smoke test still passed after every selected change. It checks route registration only. |
| CONTROL_SURVIVED | An unchanged copy also passed. This control is excluded from the score. |

**Exit code 1 is expected for this demo** when the report shows a complete campaign and the original tree is unchanged. A score of 0% highlights a gap in this particular test. The result gives no assurance about overall application security. If the baseline or control fails, resolve that issue before interpreting the score.

## Work with Mutvera

- Compare the report with the baseline and review surviving mutants individually. Failure evidence helps locate the relevant test and cannot establish causation by itself.
- Review the [scope and execution model](docs/scope-and-execution.md) before a local run.
- Run `mutvera ui --port 8421` and open `http://127.0.0.1:8421/`. Release archives include the built interface. On the runs page, enter `examples/demo-scope.yaml` and `smoke_tests` for the demo and leave the project path blank. The web interface retains local run history and triage state.
- Read the [campaign and verification guide](docs/campaigns-and-proof.md) for mutation scores and before/after verdicts on a selected property.

## Trust and coverage

Use trusted local code and tests that you own or have permission from the owner to test. Runs execute project code. Temporary copies and subprocesses provide no security isolation.

The score applies to the configured suite and supported mutations. Verification applies to the tested property, copies and inputs. Broader security and coverage remain outside both results. See [safety](docs/safety.md) and [limitations](docs/limitations.md).

[Changelog](CHANGELOG.md) · [CI workflow](https://github.com/bess1lie/mutvera-public/blob/main/.github/workflows/ci.yml) · [Security policy](SECURITY.md)
