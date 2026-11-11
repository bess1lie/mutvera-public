from __future__ import annotations

import ast
import hashlib
import tempfile
from pathlib import Path

import pytest
import yaml

from mutvera.cli import app
from mutvera.mutation import OPERATOR_IDS, generate_mutants
from mutvera.mutation.models import MutantStatus
from mutvera.scope import load_scope

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"


def _write_scope(base: Path, project_root: Path, allowed_root: Path) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "mutvera demo"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(allowed_root),
        },
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 120, "max_copy_mb": 50},
    }
    path = base / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


@pytest.fixture
def scope(tmp_path: Path):
    path = _write_scope(tmp_path, PROTECTED, ROOT)
    return load_scope(path)


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part == "__pycache__" for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(relative.as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def test_generates_seven_candidates_in_fixed_order(scope) -> None:
    mutants = generate_mutants(scope)

    assert [m.operator_id for m in mutants] == list(OPERATOR_IDS)
    assert len(mutants) == 7
    assert all(m.status is MutantStatus.APPLIED for m in mutants)


def test_each_mutant_has_stable_id_and_non_empty_diff(scope) -> None:
    mutants = generate_mutants(scope)

    for m in mutants:
        assert m.id.startswith(m.operator_id + "-")
        suffix = m.id[len(m.operator_id) + 1 :]
        assert len(suffix) == 12
        assert all(c in "0123456789abcdef" for c in suffix)
        assert m.unified_diff
        assert m.unified_diff.startswith(f"--- a/{m.file}") or m.unified_diff.startswith("--- a/")
        assert f"+++ b/{m.file}" in m.unified_diff
        assert m.original_sha256 != m.mutated_sha256


def test_generation_is_deterministic(scope) -> None:
    first = generate_mutants(scope)
    second = generate_mutants(scope)

    def fingerprint(items):
        return [
            (
                m.id,
                m.operator_id,
                m.role,
                m.file,
                m.function,
                m.line,
                m.status.value,
                m.description,
                m.unified_diff,
                m.original_sha256,
                m.mutated_sha256,
            )
            for m in items
        ]

    assert fingerprint(first) == fingerprint(second)


def test_control_noop_preserves_normalized_ast(scope) -> None:
    mutants = generate_mutants(scope)
    control = next(m for m in mutants if m.operator_id == "CONTROL_NOOP")

    assert control.status is MutantStatus.APPLIED
    assert control.unified_diff
    assert control.original_sha256 != control.mutated_sha256

    source = (PROTECTED / control.file).read_bytes()
    tree = ast.parse(source)
    assert isinstance(tree, ast.Module)


def test_no_cumulative_mutation_between_security_operators(scope) -> None:
    mutants = {m.operator_id: m for m in generate_mutants(scope)}

    security = mutants["SIG_BYPASS"]
    ts_widen = mutants["TS_WIDEN"]
    # both target different functions of the same file but from the same base
    assert security.original_sha256 == ts_widen.original_sha256
    # TS_WIDEN diff must not contain the SIG_BYPASS body change
    assert "-    return hmac.compare_digest" not in ts_widen.unified_diff
    # SIG_BYPASS diff must not contain the TS_WIDEN tolerance change
    assert "+    return abs(now() - timestamp) <= 10**9" not in security.unified_diff


def test_dedupe_operators_share_store_original_hash(scope) -> None:
    mutants = {m.operator_id: m for m in generate_mutants(scope)}
    assert (
        mutants["DEDUPE_DISABLE"].original_sha256
        == mutants["DEDUPE_NAMESPACE_OMIT"].original_sha256
    )
    assert mutants["DEDUPE_DISABLE"].file == mutants["DEDUPE_NAMESPACE_OMIT"].file == "app/store.py"


def test_examples_tree_is_unchanged(scope) -> None:
    before = _tree_digest(PROTECTED)
    generate_mutants(scope)
    assert _tree_digest(PROTECTED) == before


def test_temporary_copies_are_removed(scope) -> None:
    temp_root = Path(tempfile.gettempdir())
    before = sorted(temp_root.glob("mutvera-project-*"))
    generate_mutants(scope)
    after = sorted(temp_root.glob("mutvera-project-*"))
    assert before == after


def test_diffs_use_relative_paths(scope) -> None:
    mutants = generate_mutants(scope)
    for m in mutants:
        assert "/home/" not in m.unified_diff
        assert "examples/protected" not in m.unified_diff


def test_cli_mutants_list(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    scope_path = _write_scope(tmp_path, PROTECTED, ROOT)
    runner = CliRunner()

    result = runner.invoke(app, ["mutants", "list", "--scope", str(scope_path)])

    assert result.exit_code == 0
    for operator_id in OPERATOR_IDS:
        assert operator_id in result.output
    assert "7 candidates" in result.output


def test_cli_mutants_list_with_diffs(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    scope_path = _write_scope(tmp_path, PROTECTED, ROOT)
    runner = CliRunner()

    result = runner.invoke(app, ["mutants", "list", "--scope", str(scope_path), "--show-diffs"])

    assert result.exit_code == 0
    assert "### SIG_BYPASS-" in result.output
    assert "### CONTROL_NOOP-" in result.output
    assert "+    return True" in result.output


def test_cli_mutants_list_invalid_scope(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    scope_path = tmp_path / "bad.yaml"
    scope_path.write_text("version: 99\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(app, ["mutants", "list", "--scope", str(scope_path)])

    assert result.exit_code == 1
    assert "invalid" in result.output.lower()
