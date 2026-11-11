"""Scope validation for proofix.

The scope file is a **self-declaration** of authorization. It does not prove
ownership of the project or permission to test it; it only authorizes proofix
to operate on the declared local paths. Proofix supports trusted local
projects owned by the user or explicitly authorized for testing. A temporary
copy is not a security sandbox, subprocess is not a sandbox, and proofix does
not guarantee network isolation.

Paths in the scope file are resolved relative to the scope file's directory,
never relative to the current working directory. Paths are canonicalized with
`Path.resolve(strict=True)`; traversal outside the allowed root and symlink
escapes are rejected.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from mutvera.errors import ScopeError

SCOPE_VERSION = 1
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 600
MIN_COPY_MB = 1
MAX_COPY_MB = 1024
REQUIRED_ROLES: tuple[str, ...] = (
    "signature_verifier",
    "timestamp_check",
    "dedupe_claim",
    "dedupe_key",
)

_ROLE_SPEC_RE = re.compile(r"^(?P<file>[^:\s]+)::(?P<function>[A-Za-z_]\w*)$")


class Authorization(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    approved: bool
    owner: str

    @field_validator("approved", mode="before")
    @classmethod
    def _approved_exact(cls, value: object) -> bool:
        if not isinstance(value, bool):
            raise ValueError("approved must be exactly true or false")
        return value

    @field_validator("owner")
    @classmethod
    def _owner_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("owner must be a non-empty string")
        return stripped


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root: Path
    allowed_root: Path
    project_id: str | None = None

    @field_validator("project_id")
    @classmethod
    def _project_id_format(cls, value: str | None) -> str | None:
        if value is None:
            return None
        import re as _re

        candidate = value.strip()
        if not candidate:
            return None
        if candidate.startswith(("/", "\\", ".")) or "//" in candidate or "\\" in candidate:
            raise ValueError(
                "project_id must be a relative, safe identifier "
                "(no traversal, no leading dots, no backslashes)"
            )
        if ".." in candidate.split("/"):
            raise ValueError("project_id must not contain '..'")
        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", candidate):
            raise ValueError(
                "project_id must start with a letter or digit and contain "
                "only letters, digits, '.', '-', '_', or '/'"
            )
        return candidate


class Roles(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    signature_verifier: str
    timestamp_check: str
    dedupe_claim: str
    dedupe_key: str


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timeout_seconds: int = Field(ge=MIN_TIMEOUT_SECONDS, le=MAX_TIMEOUT_SECONDS)
    max_copy_mb: int = Field(ge=MIN_COPY_MB, le=MAX_COPY_MB)


class ScopeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    authorization: Authorization
    project: Project
    roles: Roles
    execution: Execution

    @field_validator("version", mode="before")
    @classmethod
    def _version_exact(cls, value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("version must be exactly 1")
        return value


@dataclass(frozen=True)
class ValidatedScope:
    """A scope file after path, role and limit validation."""

    scope_path: Path
    project_root: Path
    allowed_root: Path
    owner: str
    roles: dict[str, str]
    timeout_seconds: int
    max_copy_mb: int
    project_id: str | None = None

    @property
    def role_map(self) -> dict[str, str]:
        return dict(self.roles)


def _format_validation_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        loc = ".".join(str(item) for item in error["loc"]) or "<root>"
        parts.append(f"{loc}: {error['msg']}")
    return "; ".join(parts)


def _resolve_path(raw: Path, base: Path, field: str) -> Path:
    candidate = raw if raw.is_absolute() else base / raw
    try:
        return candidate.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ScopeError(f"{field} does not exist: {candidate} ({exc.strerror or exc})") from exc
    except (OSError, RuntimeError) as exc:
        raise ScopeError(f"{field} cannot be resolved safely: {candidate} ({exc})") from exc


def _reject_forbidden_root(field: str, path: Path) -> None:
    anchor = Path(path.anchor)
    if path == anchor:
        raise ScopeError(f"{field} must not be the filesystem root: {path}")

    try:
        home = Path.home()
    except (RuntimeError, OSError):
        home = None
    if home is not None and path == home:
        raise ScopeError(f"{field} must not be the current user's home directory itself: {path}")


def _resolve_project_roots(config: ScopeConfig, base: Path) -> tuple[Path, Path]:
    project_root = _resolve_path(config.project.root, base, "project.root")
    allowed_root = _resolve_path(config.project.allowed_root, base, "project.allowed_root")

    if not project_root.is_dir():
        raise ScopeError(f"project.root must be a directory: {project_root}")
    if not allowed_root.is_dir():
        raise ScopeError(f"project.allowed_root must be a directory: {allowed_root}")

    _reject_forbidden_root("project.root", project_root)
    _reject_forbidden_root("project.allowed_root", allowed_root)

    if project_root != allowed_root and not project_root.is_relative_to(allowed_root):
        raise ScopeError(
            f"project.root must remain inside project.allowed_root: "
            f"{project_root} is outside {allowed_root}"
        )
    return project_root, allowed_root


def _validate_role(
    project_root: Path,
    role: str,
    spec: str,
) -> str:
    match = _ROLE_SPEC_RE.match(spec)
    if match is None:
        raise ScopeError(
            f"roles.{role} must use the 'path/to/file.py::function' format, got {spec!r}"
        )

    relative = Path(match.group("file"))
    function = match.group("function")
    if relative.is_absolute():
        raise ScopeError(f"roles.{role} must use a path relative to project.root, got {spec!r}")
    if ".." in relative.parts:
        raise ScopeError(f"roles.{role} must not traverse outside project.root: {spec!r}")
    if relative.suffix != ".py":
        raise ScopeError(f"roles.{role} must reference a .py file, got {spec!r}")

    candidate = project_root / relative
    try:
        resolved = candidate.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ScopeError(
            f"roles.{role}: file does not exist: {candidate} ({exc.strerror or exc})"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise ScopeError(
            f"roles.{role}: file cannot be resolved safely: {candidate} ({exc})"
        ) from exc

    if resolved != project_root and not resolved.is_relative_to(project_root):
        raise ScopeError(f"roles.{role}: file must remain inside project.root: {spec!r}")
    if resolved == project_root:
        raise ScopeError(f"roles.{role}: expected a file, got the project root directory")

    try:
        source = resolved.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ScopeError(f"roles.{role}: file is not valid UTF-8 Python: {resolved}") from exc
    except OSError as exc:
        raise ScopeError(f"roles.{role}: file cannot be read: {resolved} ({exc})") from exc

    try:
        tree = ast.parse(source, filename=str(resolved))
    except SyntaxError as exc:
        raise ScopeError(f"roles.{role}: file does not parse: {resolved} ({exc})") from exc

    found = any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function
        for node in ast.walk(tree)
    )
    if not found:
        raise ScopeError(f"roles.{role}: function {function} is not defined in {resolved}")
    return f"{relative.as_posix()}::{function}"


def load_scope(scope_path: str | Path) -> ValidatedScope:
    """Load and validate a proofix scope file.

    Raises ScopeError with an actionable message identifying the invalid
    field. Project code is never executed by this function.
    """
    path = Path(scope_path)
    if not path.is_file():
        raise ScopeError(f"scope file does not exist or is not a file: {path}")

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ScopeError(f"scope file cannot be read: {path} ({exc})") from exc

    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ScopeError(f"scope file is not valid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise ScopeError("scope file must contain a YAML mapping at the top level")

    try:
        config = ScopeConfig.model_validate(data)
    except ValidationError as exc:
        raise ScopeError(f"invalid scope file: {_format_validation_errors(exc)}") from exc

    if config.version != SCOPE_VERSION:
        raise ScopeError(f"version must be exactly {SCOPE_VERSION}, got {config.version!r}")
    if config.authorization.approved is not True:
        raise ScopeError("authorization.approved must be exactly true")

    base = path.resolve().parent
    project_root, allowed_root = _resolve_project_roots(config, base)

    role_map: dict[str, str] = {
        role: _validate_role(project_root, role, spec)
        for role, spec in config.roles.model_dump().items()
    }

    return ValidatedScope(
        scope_path=path.resolve(),
        project_root=project_root,
        allowed_root=allowed_root,
        owner=config.authorization.owner,
        roles=role_map,
        timeout_seconds=config.execution.timeout_seconds,
        max_copy_mb=config.execution.max_copy_mb,
        project_id=config.project.project_id,
    )
