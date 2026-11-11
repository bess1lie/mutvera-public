from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
import yaml

from mutvera.cli import app
from mutvera.errors import ScopeError
from mutvera.scope import MAX_COPY_MB, MAX_TIMEOUT_SECONDS, load_scope


def _make_project(root: Path) -> Path:
    app_dir = root / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "security.py").write_text(
        textwrap.dedent(
            """
            def verify_signature(secret, header, raw_body):
                return True

            def check_timestamp(header, now):
                return True
            """
        ).strip()
    )
    (app_dir / "store.py").write_text(
        textwrap.dedent(
            """
            def claim_event(db_path, **kwargs):
                return True

            def make_dedupe_key(provider_namespace, event_id, raw_query=""):
                return "key"
            """
        ).strip()
    )
    return root


def _scope_payload(
    *,
    project_root="proj",
    allowed_root=".",
    version=1,
    approved=True,
    owner="Example Project",
    timeout_seconds=120,
    max_copy_mb=50,
    roles=None,
    extra=None,
) -> dict:
    payload = {
        "version": version,
        "authorization": {"approved": approved, "owner": owner},
        "project": {"root": project_root, "allowed_root": allowed_root},
        "roles": roles
        or {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {
            "timeout_seconds": timeout_seconds,
            "max_copy_mb": max_copy_mb,
        },
    }
    if extra:
        payload.update(extra)
    return payload


def _write_scope(base: Path, payload: dict, name: str = "mutvera.yaml") -> Path:
    path = base / name
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _make_project(tmp_path / "proj")


def _install(tmp_path: Path) -> tuple[Path, Path]:
    project = _make_project(tmp_path / "proj")
    return project, tmp_path


def test_valid_scope_loads(tmp_path: Path, project: Path) -> None:
    scope_path = _write_scope(tmp_path, _scope_payload())
    scope = load_scope(scope_path)

    assert scope.project_root == project.resolve()
    assert scope.allowed_root == tmp_path.resolve()
    assert scope.owner == "Example Project"
    assert scope.timeout_seconds == 120
    assert scope.max_copy_mb == 50
    assert scope.roles == {
        "signature_verifier": "app/security.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }


def test_paths_resolve_relative_to_scope_file_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "conf"
    base.mkdir()
    _make_project(base / "proj")
    scope_path = _write_scope(base, _scope_payload())

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    scope = load_scope(scope_path)
    assert scope.project_root == (base / "proj").resolve()
    assert scope.allowed_root == base.resolve()


def test_missing_scope_file(tmp_path: Path) -> None:
    with pytest.raises(ScopeError, match="does not exist"):
        load_scope(tmp_path / "nope.yaml")


def test_invalid_yaml(tmp_path: Path) -> None:
    path = tmp_path / "mutvera.yaml"
    path.write_text("version: [1, 2\n", encoding="utf-8")
    with pytest.raises(ScopeError, match="not valid YAML"):
        load_scope(path)


def test_top_level_not_mapping(tmp_path: Path) -> None:
    path = tmp_path / "mutvera.yaml"
    path.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ScopeError, match="mapping"):
        load_scope(path)


def test_unsupported_version(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(version=2))
    with pytest.raises(ScopeError, match="version"):
        load_scope(path)


def test_version_must_not_be_string(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(version="1"))  # type: ignore[arg-type]
    with pytest.raises(ScopeError, match="version"):
        load_scope(path)


def test_version_must_not_be_bool(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(version=True))  # type: ignore[arg-type]
    with pytest.raises(ScopeError, match="version"):
        load_scope(path)


def test_authorization_must_be_true(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(approved=False))
    with pytest.raises(ScopeError, match="approved"):
        load_scope(path)


def test_approved_must_not_be_int(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(approved=1))  # type: ignore[arg-type]
    with pytest.raises(ScopeError, match="approved"):
        load_scope(path)


def test_empty_owner(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(owner=""))
    with pytest.raises(ScopeError, match="owner"):
        load_scope(path)


def test_blank_owner(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(owner="   "))
    with pytest.raises(ScopeError, match="owner"):
        load_scope(path)


def test_project_root_outside_allowed_root(tmp_path: Path, project: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    path = _write_scope(tmp_path, _scope_payload(project_root="proj", allowed_root="allowed"))
    with pytest.raises(ScopeError, match="must remain inside"):
        load_scope(path)


def test_project_root_traversal(tmp_path: Path, project: Path) -> None:
    outside = tmp_path / "outside"
    _make_project(outside)
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    path = _write_scope(
        tmp_path,
        _scope_payload(project_root="allowed/../outside", allowed_root="allowed"),
    )
    with pytest.raises(ScopeError, match="must remain inside"):
        load_scope(path)


def test_absolute_root_outside_allowed_root(tmp_path: Path, project: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    path = _write_scope(
        tmp_path,
        _scope_payload(project_root=str(project), allowed_root=str(allowed)),
    )
    with pytest.raises(ScopeError, match="must remain inside"):
        load_scope(path)


def test_project_root_equals_filesystem_root(tmp_path: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(project_root="/", allowed_root="/"))
    with pytest.raises(ScopeError, match="filesystem root"):
        load_scope(path)


def test_project_root_equals_home(tmp_path: Path) -> None:
    home = str(Path.home())
    path = _write_scope(tmp_path, _scope_payload(project_root=home, allowed_root=home))
    with pytest.raises(ScopeError, match="home"):
        load_scope(path)


def test_nonexistent_project_root(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(project_root="missing"))
    with pytest.raises(ScopeError, match="does not exist"):
        load_scope(path)


def test_project_root_is_a_file(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.write_text("not a directory", encoding="utf-8")
    path = _write_scope(tmp_path, _scope_payload(project_root="proj"))
    with pytest.raises(ScopeError, match="must be a directory"):
        load_scope(path)


def test_symlink_escaping_allowed_root(tmp_path: Path, project: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    target = tmp_path / "target"
    _make_project(target)
    try:
        (allowed / "link").symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    path = _write_scope(
        tmp_path, _scope_payload(project_root="allowed/link", allowed_root="allowed")
    )
    with pytest.raises(ScopeError):
        load_scope(path)


def test_malformed_role_missing_separator(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app.security.verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError, match="path/to/file.py::function"):
        load_scope(path)


def test_role_with_traversal(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app/../proj/security.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError, match="must remain inside|traver"):
        load_scope(path)


def test_role_with_absolute_path(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": f"{project}/app/security.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError, match="relative"):
        load_scope(path)


def test_role_with_nonexistent_file(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app/missing.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError, match="does not exist"):
        load_scope(path)


def test_role_with_unknown_function(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app/security.py::no_such_function",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError, match="not defined"):
        load_scope(path)


def test_timeout_below_limit(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(timeout_seconds=0))
    with pytest.raises(ScopeError, match="timeout_seconds"):
        load_scope(path)


def test_timeout_above_limit(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(timeout_seconds=MAX_TIMEOUT_SECONDS + 1))
    with pytest.raises(ScopeError, match="timeout_seconds"):
        load_scope(path)


def test_copy_size_below_limit(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(max_copy_mb=0))
    with pytest.raises(ScopeError, match="max_copy_mb"):
        load_scope(path)


def test_copy_size_above_limit(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(max_copy_mb=MAX_COPY_MB + 1024))
    with pytest.raises(ScopeError, match="max_copy_mb"):
        load_scope(path)


def test_unexpected_top_level_field(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(extra={"bogus": "value"}))
    with pytest.raises(ScopeError, match="bogus"):
        load_scope(path)


def test_unexpected_roles_field(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app/security.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
        "dedupe_key": "app/store.py::make_dedupe_key",
        "dedupe_extra": "app/store.py::make_dedupe_key",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError):
        load_scope(path)


def test_missing_role(tmp_path: Path, project: Path) -> None:
    roles = {
        "signature_verifier": "app/security.py::verify_signature",
        "timestamp_check": "app/security.py::check_timestamp",
        "dedupe_claim": "app/store.py::claim_event",
    }
    path = _write_scope(tmp_path, _scope_payload(roles=roles))
    with pytest.raises(ScopeError):
        load_scope(path)


def _invoke_scope_check(scope_file: Path):
    from typer.testing import CliRunner

    runner = CliRunner()
    return runner.invoke(app, ["scope", "check", str(scope_file)])


def test_cli_valid_scope(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload())
    result = _invoke_scope_check(path)

    assert result.exit_code == 0
    assert "mutvera scope: valid" in result.output
    assert "authorization owner: Example Project" in result.output
    assert "signature_verifier: app/security.py::verify_signature" in result.output
    assert "timeout_seconds: 120" in result.output
    assert "self-declaration" in result.output


def test_cli_invalid_scope(tmp_path: Path, project: Path) -> None:
    path = _write_scope(tmp_path, _scope_payload(approved=False))
    result = _invoke_scope_check(path)

    assert result.exit_code == 1
    assert "invalid" in result.output.lower()
    assert "approved" in result.output


def test_cli_missing_scope_file(tmp_path: Path) -> None:
    result = _invoke_scope_check(tmp_path / "missing.yaml")
    assert result.exit_code == 1
    assert "invalid" in result.output.lower()
