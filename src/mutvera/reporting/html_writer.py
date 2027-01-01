"""Deterministic HTML writer for proofix reports.

Produces a single self-contained HTML file with inline CSS. No external
resources, no CDN, no JavaScript required. All user-supplied data is HTML
escaped and passed through the report redactor before rendering.
"""

from __future__ import annotations

import html
from typing import Any

from mutvera.reporting.models import AuditSuiteReport, ProveReport
from mutvera.reporting.redaction import redact_string_maybe, redact_text

# Minimal, self-contained CSS. No external dependencies.
_CSS = """
:root {
  --graphite: #2a2a3f;
  --muted-gray: #8a8a9a;
  --terracotta: #b5563e;
  --green: #4caf50;
  --yellow: #f0a202;
  --red: #d32f2f;
  --warm-white: #e8e8ea;
  --bg: #ffffff;
  --panel: #f7f7f9;
  --border: #d0d0d5;
}
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
    Helvetica, Arial, sans-serif;
  font-size: 14px;
  line-height: 1.5;
  color: var(--graphite);
  margin: 0;
  padding: 24px;
  background: var(--bg);
}
h1 {
  font-size: 22px;
  margin: 0 0 8px 0;
  color: var(--terracotta);
}
h2 {
  font-size: 18px;
  margin: 24px 0 12px 0;
  color: var(--graphite);
  border-bottom: 1px solid var(--border);
  padding-bottom: 4px;
}
h3 {
  font-size: 15px;
  margin: 16px 0 8px 0;
  color: var(--graphite);
}
p { margin: 0 0 10px 0; }
ul { margin: 0 0 10px 0; padding-left: 20px; }
code {
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Consolas,
    monospace;
  font-size: 13px;
  background: var(--panel);
  padding: 1px 4px;
  border-radius: 3px;
}
pre {
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Consolas,
    monospace;
  font-size: 12px;
  background: var(--panel);
  padding: 12px;
  border-radius: 6px;
  overflow-x: auto;
  margin: 10px 0;
}
table {
  border-collapse: collapse;
  width: 100%;
  margin: 12px 0;
  font-size: 13px;
}
th, td {
  border: 1px solid var(--border);
  padding: 6px 8px;
  text-align: left;
  vertical-align: top;
}
th { background: var(--panel); font-weight: 600; }
tr:nth-child(even) td { background: #fafafa; }
.meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin: 16px 0;
  font-size: 13px;
}
.meta-item { flex: 1 1 200px; }
.status-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.4px;
}
.status-killed { background: #e8f5e9; color: var(--green); }
.status-survived { background: #ffebee; color: var(--red); }
.status-invalid { background: #f3f4f6; color: var(--muted-gray); }
.status-ambiguous { background: #fff3e0; color: var(--yellow); }
.status-timeout { background: #fff3e0; color: var(--yellow); }
.status-error { background: #ffebee; color: var(--red); }
.section { margin: 24px 0; }
.limitations {
  background: var(--panel);
  border-left: 3px solid var(--terracotta);
  padding: 12px 16px;
  margin: 16px 0;
  font-size: 13px;
}
.limitations p { margin: 6px 0; }
.verdict { font-size: 18px; font-weight: 700; margin: 16px 0; }
.verdict-verified { color: var(--green); }
.verdict-failed { color: var(--red); }
.verdict-inconclusive { color: var(--yellow); }
.diff { background: #1e1e1e; color: #d4d4d4; padding: 12px;
  border-radius: 6px; overflow-x: auto; font-size: 12px; }
.diff .added { color: #6a9955; }
.diff .removed { color: #f48771; }
.tag { font-weight: 600; color: var(--graphite); }
"""


def _evidence_summary(evidence) -> str:
    counts: dict[str, int] = {}
    for item in evidence:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    if not counts:
        return "-"
    order = ("ASSERTION_FAILURE", "EXCEPTION", "UNKNOWN")
    return " ".join(f"{kind}×{counts[kind]}" for kind in order if kind in counts)


def _esc(value: str, *, preserve_hashes: bool = False) -> str:
    """Redact then HTML-escape a string."""
    return html.escape(
        redact_string_maybe(value, preserve_hashes=preserve_hashes),
        quote=True,
    )


def _status_badge(kind: str) -> str:
    cls = f"status-{html.escape(kind.lower(), quote=False)}"
    return f'<span class="status-badge {cls}">{html.escape(kind)}</span>'


def _scope_table(scope: Any) -> str:
    rows = [
        ("Owner", _esc(scope.owner)),
        ("Timeout", f"{scope.timeout_seconds}s"),
        ("Max copy size", f"{scope.max_copy_mb} MB"),
    ]
    for name, spec in sorted(scope.roles.items()):
        rows.append((f"Role: {html.escape(name)}", _esc(spec)))
    return _render_table(rows)


def _render_table(rows: list[tuple[str, str]]) -> str:
    parts = [
        "<table>",
        "<thead><tr><th>Field</th><th>Value</th></tr></thead>",
        "<tbody>",
    ]
    for field, value in rows:
        parts.append(f'<tr><td class="tag">{html.escape(field)}</td><td>{value}</td></tr>')
    parts.append("</tbody></table>")
    return "".join(parts)


def _audit_suite_meta_parts(report: AuditSuiteReport) -> list[str]:
    return [
        f'<div class="meta-item"><span class="tag">Tool</span> '
        f"{html.escape(report.tool_name)} {html.escape(report.tool_version)}</div>",
        f'<div class="meta-item"><span class="tag">Schema</span> {report.schema_version}</div>',
        f'<div class="meta-item"><span class="tag">Timestamp</span> {_esc(report.timestamp)}</div>',
        f'<div class="meta-item"><span class="tag">Project</span> '
        f"{_esc(report.project.identifier)}</div>",
        f'<div class="meta-item"><span class="tag">Owner</span> {_esc(report.scope.owner)}</div>',
        f'<div class="meta-item"><span class="tag">Timeout</span> '
        f"{report.scope.timeout_seconds}s</div>",
        f'<div class="meta-item"><span class="tag">Max copy</span> '
        f"{report.scope.max_copy_mb} MB</div>",
    ]


def _prove_meta_parts(report: ProveReport) -> list[str]:
    parts = [
        f'<div class="meta-item"><span class="tag">Tool</span> '
        f"{html.escape(report.tool_name)} {html.escape(report.tool_version)}</div>",
        f'<div class="meta-item"><span class="tag">Schema</span> {report.schema_version}</div>',
        f'<div class="meta-item"><span class="tag">Timestamp</span> {_esc(report.timestamp)}</div>',
        f'<div class="meta-item"><span class="tag">Before</span> '
        f"{_esc(report.before.identifier)}</div>",
        f'<div class="meta-item"><span class="tag">After</span> '
        f"{_esc(report.after.identifier)}</div>",
        f'<div class="meta-item"><span class="tag">Property</span> '
        f"{_esc(report.property_id)}</div>",
    ]
    if report.relevant_mutants:
        mutants = ", ".join(html.escape(m) for m in report.relevant_mutants)
        parts.append(
            f'<div class="meta-item"><span class="tag">Relevant mutations</span> {mutants}</div>'
        )
    return parts


def _render_audit_suite(report: AuditSuiteReport) -> str:
    parts: list[str] = []

    parts.append('<div class="section">')
    parts.append("<h1>Mutvera — audit-suite report</h1>")
    parts.append('<div class="meta">')
    parts.extend(_audit_suite_meta_parts(report))
    parts.append("</div>")

    parts.append("<h2>Executive summary</h2>")
    parts.append(f"<p>{html.escape(report.interpretation)}</p>")
    parts.append(
        _render_table(
            [
                ("Baseline status", report.baseline_status),
                ("Baseline tests collected", str(report.baseline_tests_collected)),
                ("Mutation score", report.mutation_score),
                ("Completeness", report.completeness),
                ("Control (CONTROL_NOOP)", report.control_status),
                ("Total candidates", str(report.total_candidates)),
                ("Applicable real mutants", str(report.real_applicable)),
                (
                    "Original tree unchanged",
                    "yes" if report.original_tree_unchanged else "NO",
                ),
            ]
        )
    )

    real = [o for o in report.mutation_results if not o.is_control]
    killed = sum(1 for o in real if o.kind == "KILLED")
    survived = sum(1 for o in real if o.kind == "SURVIVED")
    parts.append(
        f"<p><strong>Counts —</strong> "
        f"killed: {killed}, survived: {survived}, "
        f"invalid: {report.invalid}, ambiguous: {report.ambiguous}, "
        f"timeout: {report.timeout}, error: {report.error}</p>"
    )

    if report.baseline_failing_tests:
        parts.append("<h3>Baseline failing tests</h3>")
        parts.append("<ul>")
        for t in report.baseline_failing_tests:
            parts.append(f"<li>{_esc(t)}</li>")
        parts.append("</ul>")

    if report.integrity:
        parts.append("<h3>Integrity</h3>")
        parts.append("<ul>")
        for key, value in sorted(report.integrity.items()):
            parts.append(
                f"<li><code>{html.escape(key)}</code>: "
                f"<code>{_esc(value, preserve_hashes=True)}</code></li>"
            )
        parts.append("</ul>")

    parts.append("</div>")

    # Mutation results table
    parts.append('<div class="section">')
    parts.append("<h2>Mutation results</h2>")
    parts.append(
        "<table><thead><tr><th>Operator</th><th>Kind</th>"
        "<th>File</th><th>Function</th><th>Line</th>"
        "<th>Failing tests</th><th>Evidence</th></tr></thead><tbody>"
    )
    for outcome in report.mutation_results:
        if outcome.is_control:
            continue
        failing = (
            ", ".join(_esc(t) for t in outcome.failing_tests) if outcome.failing_tests else "-"
        )
        parts.append(
            f"<tr>"
            f"<td><code>{html.escape(outcome.operator_id)}</code></td>"
            f"<td>{_status_badge(outcome.kind)}</td>"
            f"<td><code>{html.escape(outcome.file)}</code></td>"
            f"<td><code>{html.escape(outcome.function)}</code></td>"
            f"<td>{outcome.line}</td>"
            f"<td>{failing}</td>"
            f"<td>{html.escape(_evidence_summary(outcome.failure_evidence))}</td>"
            f"</tr>"
        )
    parts.append("</tbody></table>")
    parts.append("</div>")

    # Evidence (observable facts only — never a verdict)
    evidence_outcomes = [o for o in real if o.failure_evidence]
    if evidence_outcomes:
        parts.append('<div class="section"><h2>Evidence</h2>')
        parts.append(
            "<p>What the failing tests reported. This is test-level evidence, "
            "not proof that the mutated defect was discovered.</p>"
        )
        parts.append("<ul>")
        for o in evidence_outcomes:
            for item in o.failure_evidence:
                message = redact_text(item.message) if item.message else "(no message)"
                parts.append(
                    f"<li><code>{html.escape(o.operator_id)}</code> — "
                    f"<code>{html.escape(item.test_node_id)}</code> — "
                    f"{html.escape(item.kind)} ({html.escape(item.source)}): "
                    f"{html.escape(message)}</li>"
                )
        parts.append("</ul></div>")

    # KILLED
    killed_outcomes = [o for o in real if o.kind == "KILLED"]
    parts.append(f'<div class="section"><h2>KILLED ({len(killed_outcomes)})</h2>')
    if killed_outcomes:
        parts.append("<ul>")
        for o in killed_outcomes:
            failing = (
                f" — failing: {', '.join(_esc(t) for t in o.failing_tests)}"
                if o.failing_tests
                else ""
            )
            parts.append(
                f"<li><code>{html.escape(o.operator_id)}</code> — "
                f"{html.escape(o.file)}::{html.escape(o.function)}"
                f"{failing}</li>"
            )
        parts.append("</ul>")
    else:
        parts.append("<p>(none)</p>")
    parts.append("</div>")

    # SURVIVED
    survived_outcomes = [o for o in real if o.kind == "SURVIVED"]
    parts.append(f'<div class="section"><h2>SURVIVED ({len(survived_outcomes)})</h2>')
    if survived_outcomes:
        for o in survived_outcomes:
            parts.append(f"<h3>{html.escape(o.operator_id)}</h3>")
            parts.append(
                f"<p><strong>File:</strong> <code>{html.escape(o.file)}:{o.line}</code></p>"
            )
            parts.append(
                f"<p><strong>Function:</strong> <code>{html.escape(o.function)}</code></p>"
            )
            parts.append(f"<p><strong>Role:</strong> <code>{html.escape(o.role)}</code></p>")
            parts.append(f"<p><strong>Detail:</strong> {_esc(o.note)}</p>")
            if o.unified_diff:
                parts.append("<p><strong>Unified diff:</strong></p>")
                parts.append(f'<pre class="diff">{_esc(o.unified_diff)}</pre>')
    else:
        parts.append("<p>(none)</p>")
    parts.append("</div>")

    # INVALID / AMBIGUOUS / TIMEOUT / ERROR
    invalid = [o for o in real if o.kind == "INVALID"]
    ambiguous = [o for o in real if o.kind == "AMBIGUOUS"]
    timed_out = [o for o in real if o.kind == "TIMEOUT"]
    errored = [o for o in real if o.kind == "ERROR"]

    parts.append(
        f'<div class="section"><h2>INVALID ({len(invalid)}) and AMBIGUOUS ({len(ambiguous)})</h2>'
    )
    if invalid or ambiguous:
        parts.append("<ul>")
        for o in invalid + ambiguous:
            parts.append(
                f"<li><code>{html.escape(o.operator_id)}</code> — "
                f"{html.escape(o.kind)} — {_esc(o.note)}</li>"
            )
        parts.append("</ul>")
    else:
        parts.append("<p>(none)</p>")
    parts.append("</div>")

    parts.append(
        f'<div class="section"><h2>TIMEOUT ({len(timed_out)}) and ERROR ({len(errored)})</h2>'
    )
    if timed_out or errored:
        parts.append("<ul>")
        for o in timed_out + errored:
            parts.append(
                f"<li><code>{html.escape(o.operator_id)}</code> — "
                f"{html.escape(o.kind)} — {_esc(o.note)}</li>"
            )
        parts.append("</ul>")
    else:
        parts.append("<p>(none)</p>")
    parts.append("</div>")

    # Limitations
    parts.append('<div class="section limitations">')
    parts.append("<h2>Limitations</h2>")
    parts.append(
        "<p>Verified means these specific properties held and these "
        "specific mutations were detected on this project. It does not "
        "prove overall application security.</p>"
    )
    parts.append("<ul>")
    parts.append("<li>Trust Model A: trusted local projects only.</li>")
    parts.append(
        "<li>A temporary copy is not a sandbox; execution uses the current user's permissions.</li>"
    )
    parts.append("<li>No network isolation is guaranteed.</li>")
    parts.append("<li>Mutation score depends on the implemented operator set.</li>")
    parts.append("<li>Passing this report does not establish formal security.</li>")
    parts.append("</ul>")
    parts.append("</div>")

    return "".join(parts)


def _render_prove(report: ProveReport) -> str:
    parts: list[str] = []

    parts.append('<div class="section">')
    parts.append("<h1>Mutvera — prove report</h1>")
    parts.append('<div class="meta">')
    parts.extend(_prove_meta_parts(report))
    parts.append("</div>")

    parts.append("<h2>Steps</h2>")
    parts.append(
        "<table><thead><tr><th>Step</th><th>Status</th>"
        "<th>Evidence</th><th>Failing tests</th></tr></thead><tbody>"
    )
    for step in report.steps:
        failing = ", ".join(_esc(t) for t in step.failing_tests) if step.failing_tests else "-"
        parts.append(
            f"<tr>"
            f"<td><code>{html.escape(step.name)}</code></td>"
            f"<td>{_status_badge(step.status)}</td>"
            f"<td>{_esc(step.detail)}</td>"
            f"<td>{failing}</td>"
            f"</tr>"
        )
    parts.append("</tbody></table>")

    verdict_cls = f"verdict-{html.escape(report.verdict.lower(), quote=False)}"
    parts.append(f'<p class="verdict {verdict_cls}">Verdict: {html.escape(report.verdict)}</p>')

    inconclusive = [s for s in report.steps if s.status == "INCONCLUSIVE"]
    if inconclusive:
        parts.append("<h3>Inconclusive reasons</h3>")
        parts.append("<ul>")
        for step in inconclusive:
            parts.append(f"<li>{html.escape(step.name)}: {_esc(step.detail)}</li>")
        parts.append("</ul>")

    parts.append('<div class="limitations">')
    parts.append("<h2>Limitations</h2>")
    parts.append(
        "<p>VERIFIED applies only to the selected property on these "
        "project copies. It is not proof of overall application "
        "security.</p>"
    )
    parts.append("<ul>")
    parts.append("<li>Trust Model A: trusted local projects only.</li>")
    parts.append(
        "<li>A temporary copy is not a sandbox; execution uses the current user's permissions.</li>"
    )
    parts.append("<li>No network isolation is guaranteed.</li>")
    parts.append("<li>Mutation score depends on the implemented operator set.</li>")
    parts.append("<li>Passing this report does not establish formal security.</li>")
    parts.append("</ul>")
    parts.append("</div>")

    parts.append("</div>")
    return "".join(parts)


def render_html(report) -> str:
    if isinstance(report, AuditSuiteReport):
        body = _render_audit_suite(report)
    elif isinstance(report, ProveReport):
        body = _render_prove(report)
    else:  # pragma: no cover - defensive
        raise TypeError(f"unsupported report type: {type(report)!r}")

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>Mutvera — {html.escape(report.report_type)} report</title>\n"
        f"  <style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def write_html(report, path) -> None:
    path.write_text(render_html(report), encoding="utf-8")
