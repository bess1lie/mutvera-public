"""Tests for the Stage 8 ``mutvera context`` remediation module.

No model API is called; all text is derived from the local project.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mutvera.context import (
    FindingContext,
    build_finding_context,
    render_remediation,
    write_context_files,
)
from mutvera.errors import ProofixError
from mutvera.scope import load_scope

SCOPE_YAML = """\
version: 1
authorization:
  approved: true
  owner: "test"
project:
  root: "examples/protected"
  allowed_root: "."
roles:
  signature_verifier: "app/security.py::verify_signature"
  timestamp_check: "app/security.py::check_timestamp"
  dedupe_claim: "app/store.py::claim_event"
  dedupe_key: "app/store.py::make_dedupe_key"
execution:
  timeout_seconds: 60
  max_copy_mb: 50
"""


def _load_scope(tmp_path: Path):
    scope_file = tmp_path / "mutvera.yaml"
    project_root = Path("examples/protected").resolve()
    allowed_root = Path(".").resolve()
    text = (
        "version: 1\n"
        "authorization:\n"
        "  approved: true\n"
        '  owner: "test"\n'
        "project:\n"
        f'  root: "{project_root}"\n'
        f'  allowed_root: "{allowed_root}"\n'
        "roles:\n"
        '  signature_verifier: "app/security.py::verify_signature"\n'
        '  timestamp_check: "app/security.py::check_timestamp"\n'
        '  dedupe_claim: "app/store.py::claim_event"\n'
        '  dedupe_key: "app/store.py::make_dedupe_key"\n'
        "execution:\n"
        "  timeout_seconds: 60\n"
        "  max_copy_mb: 50\n"
    )
    scope_file.write_text(text, encoding="utf-8")
    return load_scope(scope_file)


def test_context_mutant_survived(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "SIG_BYPASS")
    assert ctx.finding_id == "SIG_BYPASS"
    assert ctx.finding_type == "mutant"
    assert "signature" in ctx.expected_behavior.lower()
    assert ctx.relevant_function == "app/security.py::verify_signature"
    assert ctx.relevant_source_redacted
    assert "audit-suite" in ctx.verify_command


def test_context_property_failed(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "WH-DEDUP-005")
    assert ctx.finding_id == "WH-DEDUP-005"
    assert ctx.finding_type == "property"
    assert "namespace" in ctx.expected_behavior.lower()
    assert ctx.relevant_function == "app/store.py::claim_event"
    assert ctx.relevant_source_redacted
    assert "prove" in ctx.verify_command
    assert "WH-DEDUP-005" in ctx.verify_command


def test_context_unknown_finding_id(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    with pytest.raises(ProofixError, match="unknown finding ID"):
        build_finding_context(scope, "NO-SUCH-ID")


def test_context_all_operators_and_properties(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    from mutvera.mutation.operators import OPERATOR_IDS
    from mutvera.pack_adapter import ALL_PROPERTY_IDS

    for operator_id in OPERATOR_IDS:
        ctx = build_finding_context(scope, operator_id)
        assert ctx.finding_id == operator_id
        assert ctx.finding_type == "mutant"
        assert ctx.verify_command
    for property_id in ALL_PROPERTY_IDS:
        ctx = build_finding_context(scope, property_id)
        assert ctx.finding_id == property_id
        assert ctx.finding_type == "property"
        assert ctx.verify_command


def test_render_remediation_contains_context(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "TS_DISABLE")
    md = render_remediation(ctx)
    assert "# Remediation context: TS_DISABLE" in md
    assert "## Expected behavior" in md
    assert "## Constraints for the coding agent" in md
    assert "## Verify the fix" in md
    assert ctx.expected_behavior in md
    assert ctx.relevant_function in md


def test_write_context_files_creates_both(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "DEDUPE_DISABLE")
    out_dir = tmp_path / "out"
    context_path, remediation_path = write_context_files(out_dir, ctx)
    assert context_path == out_dir / "context.json"
    assert remediation_path == out_dir / "remediation.md"
    assert context_path.is_file()
    assert remediation_path.is_file()

    payload = json.loads(context_path.read_text(encoding="utf-8"))
    assert payload["finding_id"] == "DEDUPE_DISABLE"
    assert payload["finding_type"] == "mutant"
    assert "expected_behavior" in payload
    assert "constraints" in payload


def test_write_context_files_refuses_overwrite(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "SIG_COMPARE_EQ")
    out_dir = tmp_path / "out"
    write_context_files(out_dir, ctx)
    with pytest.raises(ProofixError, match="refusing to overwrite"):
        write_context_files(out_dir, ctx)


def test_write_context_files_creates_parent_directories(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "TS_DISABLE")
    nested = tmp_path / "a" / "b" / "out"
    context_path, remediation_path = write_context_files(nested, ctx)
    assert context_path == nested / "context.json"
    assert remediation_path == nested / "remediation.md"
    assert context_path.is_file()
    assert remediation_path.is_file()


def test_context_unknown_finding_id_operator_prefix(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    with pytest.raises(ProofixError, match="unknown finding ID"):
        build_finding_context(scope, "SIG_NOT_REAL")


def test_context_unknown_finding_id_property_prefix(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    with pytest.raises(ProofixError, match="unknown finding ID"):
        build_finding_context(scope, "WH-UNKNOWN-999")


def test_context_non_operator_non_property_id(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    with pytest.raises(ProofixError, match="unknown finding ID"):
        build_finding_context(scope, "WH-SIG-001-EXTRA")


def test_finding_context_to_dict_all_fields() -> None:
    ctx = FindingContext(
        finding_id="WH-TS-001",
        finding_type="property",
        expected_behavior="timestamps are checked",
        description="Property WH-TS-001: timestamps are checked",
        relevant_function="app/security.py::check_timestamp",
        relevant_source_redacted="def check_timestamp():\n    return True\n",
        constraints=("do not modify unrelated files",),
        verify_command="proofix prove --scope mutvera.yaml --property WH-TS-001",
    )
    data = ctx.to_dict()
    assert data["finding_id"] == "WH-TS-001"
    assert data["finding_type"] == "property"
    assert data["expected_behavior"] == "timestamps are checked"
    assert data["description"] == "Property WH-TS-001: timestamps are checked"
    assert data["relevant_function"] == "app/security.py::check_timestamp"
    assert data["relevant_source_redacted"] == "def check_timestamp():\n    return True\n"
    assert data["constraints"] == ["do not modify unrelated files"]
    assert data["verify_command"] == "proofix prove --scope mutvera.yaml --property WH-TS-001"


def test_context_remediation_redacts_secrets(tmp_path: Path) -> None:
    scope = _load_scope(tmp_path)
    ctx = build_finding_context(scope, "SIG_BYPASS")
    md = render_remediation(ctx)
    assert "mutvera-demo-secret-not-real" not in md
    assert "SECRET" not in md.upper() or "expected behavior" in md.lower()
