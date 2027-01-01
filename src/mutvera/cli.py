"""Command-line interface for mutvera."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import typer

from mutvera import PROJECT_NAME, __version__
from mutvera.campaign import (
    CampaignBaselineError,
    campaign_exit_code,
    run_campaign,
)
from mutvera.errors import ExperimentError, ProofixError
from mutvera.experiment import run_experiment
from mutvera.mutation import generate_mutants
from mutvera.prove import PROPERTY_MUTANTS, prove
from mutvera.reporting import (
    build_audit_suite_baseline_failure_report,
    build_audit_suite_report,
    build_prove_report,
)
from mutvera.reporting.html_writer import write_html
from mutvera.reporting.json_writer import write_json
from mutvera.reporting.markdown_writer import write_markdown
from mutvera.reporting.sarif_writer import write_sarif
from mutvera.scope import load_scope
from mutvera.ui import (
    _GRAPHITE,
    _GREEN,
    _MUTED_GRAY,
    _RED,
    _STATUS_STYLE,
    _WARM_WHITE,
    _YELLOW,
    column,
    print_campaign_summary,
    print_campaign_table,
    print_error,
    print_header,
    print_prove_table,
    table,
)
from mutvera.ui import (
    console as proofix_console,
)

app = typer.Typer(
    add_completion=False,
    help=(
        "Check security tests in trusted local projects only. "
        "Project code runs with your permissions. Temporary copies are not a sandbox "
        "and do not isolate network or filesystem access."
    ),
)
scope_app = typer.Typer(
    add_completion=False,
    help="Validate the authorization scope for a trusted local project.",
)
mutants_app = typer.Typer(
    add_completion=False,
    help="List mutation candidates; never runs the project's test suite.",
)
experiment_app = typer.Typer(
    add_completion=False,
    help="Benchmark harness for external coding-agent submissions.",
)
app.add_typer(scope_app, name="scope")
app.add_typer(mutants_app, name="mutants")
app.add_typer(experiment_app, name="experiment")


@app.command("ui")
def ui_command(
    port: int = typer.Option(
        8000,
        "--port",
        "-p",
        help="Порт для локального веб-интерфейса (по умолчанию 8000).",
    ),
) -> None:
    """Запуск локального веб-интерфейса Mutvera.

    Сервер привязывается только к 127.0.0.1 и не принимает
    внешних подключений.
    """
    try:
        from mutvera.server import run_server
    except ImportError as exc:
        print_error(
            "the UI dependencies are missing. Install the 'demo' extra: pip install .\\[demo]"
        )
        raise typer.Exit(code=1) from exc
    run_server(host="127.0.0.1", port=port)


def _version_callback(value: bool) -> None:
    if value:
        proofix_console().print(f"{PROJECT_NAME} {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Mutvera command-line interface."""
    print_header()


REPORT_FILES = ("report.json", "report.md", "report.html", "report.sarif")


def _prepare_out_dir(out_dir: Path, allowed_root: Path) -> Path:
    resolved = out_dir.resolve()
    if resolved != allowed_root and not resolved.is_relative_to(allowed_root):
        raise ProofixError(f"out-dir must remain inside the authorized root: {out_dir}")

    if resolved.exists():
        if not resolved.is_dir():
            raise ProofixError(f"out-dir must be a directory: {resolved}")
    else:
        resolved.mkdir(parents=True)

    conflicts = [name for name in REPORT_FILES if (resolved / name).exists()]
    if conflicts:
        raise ProofixError(
            f"out-dir already contains report files: {', '.join(conflicts)}; "
            "refusing to overwrite existing mutvera reports"
        )
    return resolved


def _render_reports(out_dir: Path, timestamp: str, writer) -> tuple[Path, Path, Path, Path]:
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    html_path = out_dir / "report.html"
    sarif_path = out_dir / "report.sarif"
    report = writer(timestamp)
    write_json(report, json_path)
    write_markdown(report, md_path)
    write_html(report, html_path)
    write_sarif(report, sarif_path)
    return json_path, md_path, html_path, sarif_path


def _print_reports(out_dir: Path, allowed_root: Path, paths: tuple[Path, Path, Path, Path]) -> None:
    try:
        rel = out_dir.relative_to(allowed_root.resolve())
    except ValueError:
        rel = out_dir
    json_path, md_path, html_path, sarif_path = paths
    proofix_console().print(f"report json: {rel / json_path.name}")
    proofix_console().print(f"report markdown: {rel / md_path.name}")
    proofix_console().print(f"report html: {rel / html_path.name}")
    proofix_console().print(f"report sarif: {rel / sarif_path.name}")


def _emit_reports(
    out_dir: Path,
    allowed_root: Path,
    timestamp: str,
    writer,
) -> bool:
    try:
        paths = _render_reports(out_dir, timestamp, writer)
    except OSError as exc:
        print_error(f"cannot write output: {exc}")
        return False
    _print_reports(out_dir, allowed_root, paths)
    return True


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


@scope_app.command("check")
def scope_check(
    scope_file: Path = typer.Argument(  # noqa: B008 - typer argument declaration
        ...,
        exists=False,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Path to the mutvera.yaml scope file.",
    ),
) -> None:
    """Validate the scope file and print what it authorizes.

    Project code is never executed by this command.
    """
    try:
        scope = load_scope(scope_file)
    except ProofixError as exc:
        print_error(f"scope is invalid\n{exc}")
        raise typer.Exit(code=1) from exc

    c = proofix_console()
    c.print(f"scope file: {scope.scope_path}")
    c.print(f"project root: {scope.project_root}")
    c.print(f"allowed root: {scope.allowed_root}")
    c.print(f"authorization owner: {scope.owner}")
    c.print(f"timeout_seconds: {scope.timeout_seconds}")
    c.print(f"max_copy_mb: {scope.max_copy_mb}")
    c.print("roles:")
    for role, spec in sorted(scope.roles.items()):
        c.print(f"  {role}: {spec}")
    c.print("mutvera scope: valid")
    c.print(
        "note: authorization is a self-declaration, not proof of ownership. "
        "Mutvera supports trusted local projects only, does not sandbox code, "
        "and does not guarantee network isolation."
    )


@app.command("audit-suite")
def audit_suite_command(
    scope_file: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--scope",
        exists=False,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Path to the mutvera.yaml scope file.",
    ),
    tests: list[Path] = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--tests",
        exists=False,
        file_okay=True,
        dir_okay=True,
        readable=True,
        help="Test file or directory inside the authorized project. Repeatable.",
    ),
    out_dir: Path | None = typer.Option(  # noqa: B008 - typer option declaration
        None,
        "--out-dir",
        help=("Directory for JSON, Markdown, HTML and SARIF reports inside the authorized root."),
    ),
) -> None:
    """Audit a trusted local project's test suite against mutation campaigns.

    The baseline suite is executed first; mutants are applied to independent
    temporary copies. The original project is never modified.
    """
    try:
        scope = load_scope(scope_file)
    except ProofixError as exc:
        print_error(f"scope is invalid\n{exc}")
        raise typer.Exit(code=1) from exc

    try:
        result = run_campaign(scope, [str(path) for path in tests])
    except CampaignBaselineError as exc:
        detail = exc.detail if hasattr(exc, "detail") else str(exc)
        print_error(f"baseline suite did not pass\n{detail}")
        baseline_status = exc.status.value
        baseline_error_type = exc.error_type
        baseline_cases_value = exc.baseline_cases
        baseline_failing = tuple(exc.failing_tests)
        if out_dir is not None:
            try:
                target = _prepare_out_dir(out_dir, scope.allowed_root)
            except ProofixError as out_exc:
                print_error(f"{out_exc}")
                raise typer.Exit(code=2) from out_exc

            def writer(timestamp: str):
                return build_audit_suite_baseline_failure_report(
                    scope,
                    baseline_status=baseline_status,
                    error_type=baseline_error_type,
                    baseline_cases=baseline_cases_value,
                    failing_tests=tuple(baseline_failing),
                    timestamp=timestamp,
                )

            if not _emit_reports(target, scope.allowed_root, _now(), writer):
                print_error("report writing failed; verdict above reflects the campaign outcome")
                raise typer.Exit(code=2) from exc

        raise typer.Exit(code=2) from None

    c = proofix_console()
    print_campaign_table("mutvera campaign", list(result.outcomes))
    print_campaign_summary(result)

    exit_code = campaign_exit_code(result)
    if exit_code == 1 and result.original_unchanged:
        c.print("Exit 1: some changes went undetected. Review SURVIVED entries in the report.")
    if exit_code == 3:
        c.print("campaign is incomplete; the score above is a partial observation only.")
    elif exit_code == 4:
        print_error("CONTROL_NOOP was unexpectedly detected; treat this campaign as unreliable.")

    if out_dir is not None:
        try:
            target = _prepare_out_dir(out_dir, scope.allowed_root)
        except ProofixError as exc:
            print_error(f"{exc}")
            raise typer.Exit(code=2) from exc

        def writer(timestamp: str):
            return build_audit_suite_report(result, scope, timestamp)

        if not _emit_reports(target, scope.allowed_root, _now(), writer):
            raise typer.Exit(code=2)

    if not result.original_unchanged:
        print_error("original project tree changed during the campaign")
        raise typer.Exit(code=3)
    raise typer.Exit(code=exit_code)


@app.command("prove")
def prove_command(
    scope_file: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--scope",
        exists=False,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Path to the mutvera.yaml scope file.",
    ),
    before: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--before",
        help="Vulnerable project directory.",
    ),
    after: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--after",
        help="Fixed project directory.",
    ),
    property_id: str = typer.Option(
        ...,
        "--property",
        help="Property ID to verify, for example WH-DEDUP-005.",
    ),
    test: Path | None = typer.Option(  # noqa: B008 - typer option declaration
        None,
        "--test",
        help="Custom regression test (.py) inside the authorized root.",
    ),
    suite: Path | None = typer.Option(  # noqa: B008 - typer option declaration
        None,
        "--suite",
        help="Existing test suite directory inside the authorized root.",
    ),
    out_dir: Path | None = typer.Option(  # noqa: B008 - typer option declaration
        None,
        "--out-dir",
        help=("Directory for JSON, Markdown, HTML and SARIF reports inside the authorized root."),
    ),
) -> None:
    """Verify a regression test against a vulnerable and fixed project.

    Runs P1 (fails on before), P2 (passes on after), P3 (kills the relevant
    mutations that reintroduce the defect) and, optionally, P4 (existing suite
    stays green). Project code is executed only in temporary copies.
    """
    try:
        scope = load_scope(scope_file)
    except ProofixError as exc:
        print_error(f"scope is invalid\n{exc}")
        raise typer.Exit(code=2) from exc

    try:
        result = prove(
            scope,
            before=before,
            after=after,
            property_id=property_id,
            suite=suite,
            test=test,
        )
    except ProofixError as exc:
        print_error(f"{exc}")
        raise typer.Exit(code=2) from exc

    print_prove_table(result)

    verdict_color = (
        _GREEN
        if result.verdict == "VERIFIED"
        else (_RED if result.verdict == "FAILED" else _YELLOW)
    )
    proofix_console().print(f"verdict: [{verdict_color}]{result.verdict.value}[/]")
    proofix_console().print(
        "VERIFIED means only that this property was checked on these project "
        "copies; it is not a proof of overall security."
    )

    if out_dir is not None:
        try:
            target = _prepare_out_dir(out_dir, scope.allowed_root)
        except ProofixError as exc:
            print_error(f"{exc}")
            raise typer.Exit(code=2) from exc

        relevant = PROPERTY_MUTANTS.get(result.property_id, ())

        def writer(timestamp: str):
            return build_prove_report(
                result,
                scope,
                result.property_id,
                result.before,
                result.after,
                relevant,
                timestamp,
            )

        if not _emit_reports(target, scope.allowed_root, _now(), writer):
            raise typer.Exit(code=2)

    raise typer.Exit(code=result.exit_code)


@mutants_app.command("list")
def mutants_list(
    scope_file: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--scope",
        exists=False,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Path to the mutvera.yaml scope file.",
    ),
    show_diffs: bool = typer.Option(
        False,
        "--show-diffs",
        help="Print the unified diff for each candidate after the table.",
    ),
) -> None:
    """List mutation candidates for the configured roles.

    Source is analyzed in memory and on temporary copies; the project's
    test suite is never executed and the original project is never modified.
    """
    try:
        scope = load_scope(scope_file)
    except ProofixError as exc:
        print_error(f"scope is invalid\n{exc}")
        raise typer.Exit(code=1) from exc

    mutants = generate_mutants(scope)

    c = proofix_console()
    for m in mutants:
        label, color = _STATUS_STYLE.get(m.status.value, (m.status.value, _MUTED_GRAY))
        c.print(
            f"[{color}]{m.status.value:16}[/]  "
            f"[{_GRAPHITE}]{m.operator_id}[/]  "
            f"[{_WARM_WHITE}]{m.file}::{m.function}[/]  "
            f"[{_MUTED_GRAY}]line {m.line}[/]"
        )

    applied = sum(1 for m in mutants if m.status == "APPLIED")
    c.print(
        f"{len(mutants)} candidates: "
        f"[{_GRAPHITE}]{applied} APPLIED[/], "
        f"[{_MUTED_GRAY}]{sum(1 for m in mutants if m.status == 'NOT_APPLICABLE')} "
        f"NOT_APPLICABLE[/], "
        f"[{_YELLOW}]{sum(1 for m in mutants if m.status == 'AMBIGUOUS')} AMBIGUOUS[/], "
        f"[{_MUTED_GRAY}]{sum(1 for m in mutants if m.status == 'INVALID')} INVALID[/]"
    )

    if show_diffs:
        for m in mutants:
            c.print("")
            c.print(f"### {m.id} ({m.operator_id}, {m.status.value})")
            c.print(f"# {m.description}")
            c.print(m.unified_diff or "(no diff)")


@experiment_app.command("run")
def experiment_run_command(
    submissions: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--submissions",
        exists=False,
        file_okay=False,
        dir_okay=True,
        readable=True,
        help="Directory containing <agent>/<run>/ submissions.",
    ),
    scope_file: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--scope",
        exists=False,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Path to the benchmark mutvera.yaml scope file.",
    ),
    out_dir: Path = typer.Option(  # noqa: B008 - typer option declaration
        ...,
        "--out-dir",
        exists=False,
        file_okay=False,
        dir_okay=True,
        readable=False,
        help="Directory where results.json and RESULTS.md will be written.",
    ),
) -> None:
    """Evaluate every submission under --submissions.

    The benchmark evaluates candidates against a fixed synthetic application.
    It performs baseline validation and a mutation campaign for every valid
    submission. No network requests are made.
    """
    try:
        results, written = run_experiment(
            submissions_dir=submissions,
            scope_path=scope_file,
            out_dir=out_dir,
        )
    except ExperimentError as exc:
        print_error(f"{exc}")
        raise typer.Exit(code=2) from exc
    except ProofixError as exc:
        print_error(f"invalid configuration\n{exc}")
        raise typer.Exit(code=2) from exc

    c = proofix_console()
    t = table(title="mutvera benchmark")
    column(t, "Agent", style=_GRAPHITE)
    column(t, "Run", style=_GRAPHITE, justify="right")
    column(t, "Valid", style=_GRAPHITE)
    column(t, "Score", style=_GRAPHITE)
    column(t, "Complete", style=_GRAPHITE)
    column(t, "Control", style=_GRAPHITE)

    for result in results:
        t.add_row(
            result.submission.agent,
            str(result.submission.run),
            "yes" if result.valid else "no",
            result.mutation_score,
            result.completeness,
            result.control_status or "-",
        )
    c.print(t)

    valid = sum(1 for r in results if r.valid)
    c.print(f"{len(results)} submissions: {valid} valid, {len(results) - valid} invalid")
    c.print(f"results.json: {written['json']}")
    c.print(f"results.md:   {written['markdown']}")
    raise typer.Exit(code=0)
