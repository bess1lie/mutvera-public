"""Redaction tests for the mutvera reporting layer."""

from __future__ import annotations

import json
from pathlib import Path

from mutvera.campaign import CampaignOutcome, CampaignOutcomeKind, CampaignResult
from mutvera.reporting.json_writer import render_json
from mutvera.reporting.markdown_writer import render_markdown
from mutvera.reporting.models import (
    ScopeSummary,
    build_audit_suite_report,
)
from mutvera.reporting.redaction import redact_string_maybe, redact_text
from mutvera.reporting.sarif_writer import render_sarif
from mutvera.runner import RunnerResult, RunnerStatus


def _scope_summary():
    return ScopeSummary(
        owner="test-owner",
        timeout_seconds=30,
        max_copy_mb=10,
        roles={"signature_verifier": "app/security.py::verify_signature"},
    )


def _campaign_result_with_secret(tmp_path: Path, filler: str):
    outcomes = (
        CampaignOutcome(
            operator_id="SIG_BYPASS",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.SURVIVED,
            failing_tests=("test_signature",),
            note=filler,
            unified_diff=filler + "\n" + "+FAKE_API_KEY_123456789",
        ),
        CampaignOutcome(
            operator_id="CONTROL_NOOP",
            role="signature_verifier",
            file="app/security.py",
            function="verify_signature",
            line=54,
            kind=CampaignOutcomeKind.CONTROL_SURVIVED,
            note=filler,
            unified_diff="",
        ),
    )
    return CampaignResult(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        baseline=RunnerResult(
            status=RunnerStatus.PASS,
            exit_code=0,
            duration_seconds=0.1,
            stdout=filler,
            stderr="Authorization: Bearer synthetic-secret-value\n" + filler,
            junit_path=tmp_path / "junit.xml",
            timed_out=False,
        ),
        baseline_cases=5,
        outcomes=outcomes,
        original_digest_before="abc",
        original_digest_after="abc",
    )


def test_redacts_synthetic_secret():
    assert "mutvera-demo-secret-not-real" not in redact_text(
        "mutvera-demo-secret-not-real in prose"
    )


def test_redacts_authorization_header():
    assert "synthetic-secret-value" not in redact_text(
        "Authorization: Bearer synthetic-secret-value\n"
    )


def test_redacts_bearer_token():
    assert "abc123token" not in redact_text("authorization: Bearer abc123token extra")


def test_redacts_telegram_like_bot_token():
    assert "1234567890" not in redact_text("bot 1234567890:AAExmpl_TOKEN_value123456Nzg90Ab")


def test_redacts_long_hex_like_secret():
    assert "a" * 64 not in redact_text("apikey=" + "a" * 64)


def test_preserve_hashes_when_requested():
    sha = "a" * 64
    assert redact_string_maybe(sha, preserve_hashes=True) == sha
    assert redact_string_maybe(sha) != sha


def test_all_renderers_redact_secrets(tmp_path):
    filler = "FAKE_API_KEY_123456789"
    result = _campaign_result_with_secret(tmp_path, filler)
    from mutvera.scope import ValidatedScope

    scope = ValidatedScope(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        allowed_root=tmp_path,
        owner="owner",
        roles={"signature_verifier": "app/security.py::verify_signature"},
        timeout_seconds=30,
        max_copy_mb=10,
    )
    report = build_audit_suite_report(result, scope, "2026-01-01T00:00:00Z")

    rendered = {
        "json": render_json(report).decode(),
        "md": render_markdown(report),
        "sarif": json.dumps(render_sarif(report)),
    }

    for name, body in rendered.items():
        assert "FAKE_API_KEY_123456789" not in body, name
        assert "mutvera-demo-secret-not-real" not in body, name
        assert "synthetic-secret-value" not in body, name


def test_markdown_does_not_leak_secrets(tmp_path):
    filler = "FAKE_API_KEY_123456789"
    result = _campaign_result_with_secret(tmp_path, filler)
    from mutvera.scope import ValidatedScope

    scope = ValidatedScope(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        allowed_root=tmp_path,
        owner="mutvera-demo-secret-not-real",
        roles={"signature_verifier": "app/security.py::verify_signature"},
        timeout_seconds=30,
        max_copy_mb=10,
    )
    report = build_audit_suite_report(result, scope, "2026-01-01T00:00:00Z")
    body = render_markdown(report)
    assert "FAKE_API_KEY_123456789" not in body
    assert "mutvera-demo-secret-not-real" not in body


def test_json_includes_no_secret_in_diff(tmp_path):
    filler = "mutvera-demo-secret-not-real"
    result = _campaign_result_with_secret(tmp_path, filler)
    from mutvera.scope import ValidatedScope

    scope = ValidatedScope(
        scope_path=tmp_path / "scope.yaml",
        project_root=tmp_path / "project",
        allowed_root=tmp_path,
        owner="owner",
        roles={"signature_verifier": "app/security.py::verify_signature"},
        timeout_seconds=30,
        max_copy_mb=10,
    )
    report = build_audit_suite_report(result, scope, "2026-01-01T00:00:00Z")
    body = render_json(report).decode()
    assert "mutvera-demo-secret-not-real" not in body
    assert "FAKE_API_KEY" not in body
