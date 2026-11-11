"""Support code for the mutvera-demo-v1 webhook property pack.

This module holds the fixture configuration model, the dynamic fixture loader,
the mutvera-demo-v1 request builders and the static verifier analysis used by
the property tests.

The pack is reusable against any trusted local fixture that implements the
mutvera-demo-v1 contract. It never performs network access and it never reads
credentials from the environment. The only configuration channel is the
``PROOFIX_CONFIG_JSON`` environment variable, which points to a JSON file that
a caller (for example the property-matrix harness) generates internally. The
pack reads exactly that one variable and nothing else from the environment.
"""

from __future__ import annotations

import ast
import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

from fastapi import FastAPI
from httpx import Response

from mutvera.errors import ProofixError

CONFIG_ENV_VAR = "PROOFIX_CONFIG_JSON"
SYNTHETIC_SECRET = "mutvera-demo-secret-not-real"
DEFAULT_ENDPOINT = "/webhooks/events"
DEFAULT_SIGNATURE_HEADER = "X-Signature"
DEFAULT_FIXED_TIMESTAMP = 1_700_000_000.0
DEFAULT_PROVIDER_NAMESPACE = "tenant-a"
DEFAULT_EVENT_ID = "evt-1"
DEFAULT_EVENT_TYPE = "payment.succeeded"
TIMESTAMP_TOLERANCE_SECONDS = 300
CONCURRENT_DELIVERIES = 20

PROPERTY_IDS: tuple[str, ...] = (
    "WH-SIG-001",
    "WH-SIG-002",
    "WH-SIG-003",
    "WH-TS-001",
    "WH-DEDUP-001",
    "WH-DEDUP-002",
    "WH-DEDUP-003",
    "WH-DEDUP-004",
    "WH-DEDUP-005",
    "WH-CMP-001",
)

_IMPORT_RE = re.compile(r"^(?P<module>[A-Za-z_]\w*(\.[A-Za-z_]\w*)*):(?P<attr>[A-Za-z_]\w*)$")
_NODE_SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")
_DIGEST_TOKENS = ("digest", "signature", "expected", "provided", "hmac")


class PackError(ProofixError):
    """Base class for property-pack errors."""


class PackConfigError(PackError):
    """The pack configuration file is missing, unreadable or invalid."""


class PackLoadError(PackError):
    """The configured fixture cannot be imported or called."""


@dataclass(frozen=True)
class PackConfig:
    """Configuration describing the local trusted fixture under test."""

    project_root: Path
    create_app_import: str
    signature_verifier_import: str
    endpoint: str
    signature_header: str
    synthetic_secret: str
    fixed_timestamp: float
    database_path: Path
    provider_namespace: str
    event_id: str


def _resolve_path(raw: str | Path, base: Path) -> Path:
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = base / candidate
    return candidate.resolve()


def _parse_import_path(raw: str, field: str) -> tuple[str, str]:
    match = _IMPORT_RE.match(raw.strip())
    if match is None:
        raise PackConfigError(
            f"{field} must use the 'package[.module]:attribute' form, got {raw!r}"
        )
    return match.group("module"), match.group("attr")


def load_config(config_path: str | Path) -> PackConfig:
    """Load and validate the pack configuration JSON file.

    The secret is never echoed in error messages. Only the synthetic
    mutvera-demo-v1 secret is accepted.
    """
    path = Path(config_path)
    if not path.is_file():
        raise PackConfigError(f"pack configuration file does not exist: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackConfigError(f"pack configuration file is not valid JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise PackConfigError("pack configuration root must be a JSON object")

    base = path.resolve().parent
    for field in (
        "create_app_import",
        "signature_verifier_import",
        "endpoint",
        "signature_header",
        "synthetic_secret",
        "provider_namespace",
        "event_id",
        "project_root",
        "database_path",
    ):
        if not isinstance(raw.get(field), str):
            raise PackConfigError(f"{field} must be a string path or value")
    if not isinstance(raw.get("fixed_timestamp"), (int, float)) or isinstance(
        raw.get("fixed_timestamp"), bool
    ):
        raise PackConfigError("fixed_timestamp must be a number")

    project_root = _resolve_path(raw["project_root"], base)
    database_path = _resolve_path(raw["database_path"], base)
    if not project_root.is_dir():
        raise PackConfigError(f"project_root is not a directory: {project_root}")

    if database_path.exists() and not database_path.is_dir():
        raise PackConfigError(f"database_path must be a directory: {database_path}")
    database_path.mkdir(parents=True, exist_ok=True)

    fixed_timestamp = float(raw["fixed_timestamp"])
    if fixed_timestamp <= 0:
        raise PackConfigError("fixed_timestamp must be a positive unix timestamp")

    endpoint = raw["endpoint"]
    if not endpoint.startswith("/"):
        raise PackConfigError("endpoint must start with '/'")
    if not raw["signature_header"].strip():
        raise PackConfigError("signature_header must not be empty")
    if not raw["provider_namespace"] or not raw["event_id"]:
        raise PackConfigError("provider_namespace and event_id must not be empty")

    create_app_import = raw["create_app_import"]
    _parse_import_path(create_app_import, "create_app_import")
    signature_verifier_import = raw["signature_verifier_import"]
    _parse_import_path(signature_verifier_import, "signature_verifier_import")

    if raw["synthetic_secret"] != SYNTHETIC_SECRET:
        raise PackConfigError(
            "synthetic_secret must be the mutvera-demo-v1 synthetic test secret; "
            "no real credentials are supported"
        )

    return PackConfig(
        project_root=project_root,
        create_app_import=create_app_import,
        signature_verifier_import=signature_verifier_import,
        endpoint=endpoint,
        signature_header=raw["signature_header"],
        synthetic_secret=raw["synthetic_secret"],
        fixed_timestamp=fixed_timestamp,
        database_path=database_path,
        provider_namespace=raw["provider_namespace"],
        event_id=raw["event_id"],
    )


def load_config_from_env(env_var: str = CONFIG_ENV_VAR) -> PackConfig:
    """Load the pack configuration from the internally generated variable only."""
    raw = os.environ.get(env_var)
    if not raw:
        raise PackConfigError(f"{env_var} is not set; point it at a pack configuration JSON file")
    return load_config(raw)


def _unique_package_name(project_root: Path, top_level: str) -> str:
    digest = hashlib.sha256(f"{project_root.resolve()}:{top_level}".encode()).hexdigest()[:12]
    return f"proofix_pack_{digest}_{top_level}"


@cache
def _import_module(project_root_key: str, module: str) -> ModuleType:
    project_root = Path(project_root_key)
    parts = module.split(".")
    top = parts[0]

    package_dir = project_root / top
    package_init = package_dir / "__init__.py"

    if package_dir.is_dir():
        if not package_init.is_file():
            raise PackLoadError(
                f"cannot load {module!r} from {project_root}: {package_dir} has no __init__.py"
            )
        unique = _unique_package_name(project_root, top)
        spec = importlib.util.spec_from_file_location(
            unique,
            package_init,
            submodule_search_locations=[str(package_dir)],
        )
        if spec is None or spec.loader is None:
            raise PackLoadError(f"cannot create import spec for {package_dir}")
        package = importlib.util.module_from_spec(spec)
        sys.modules[unique] = package
        try:
            spec.loader.exec_module(package)
        except Exception as exc:
            sys.modules.pop(unique, None)
            raise PackLoadError(f"cannot import {unique}: {exc}") from exc
    else:
        module_file = project_root / f"{top}.py"
        if not module_file.is_file():
            raise PackLoadError(
                f"cannot load {module!r} from {project_root}: "
                f"expected {package_init} or {module_file}"
            )
        unique = _unique_package_name(project_root, f"{top}.py")
        spec = importlib.util.spec_from_file_location(unique, module_file)
        if spec is None or spec.loader is None:
            raise PackLoadError(f"cannot create import spec for {module_file}")
        package = importlib.util.module_from_spec(spec)
        sys.modules[unique] = package
        try:
            spec.loader.exec_module(package)
        except Exception as exc:
            sys.modules.pop(unique, None)
            raise PackLoadError(f"cannot import {unique}: {exc}") from exc

    current = package
    for part in parts[1:]:
        full_name = f"{current.__name__}.{part}"
        try:
            current = importlib.import_module(full_name)
        except Exception as exc:
            raise PackLoadError(f"cannot import {full_name!r} from {project_root}: {exc}") from exc
    return current


def load_symbol(project_root: Path, import_path: str) -> tuple[ModuleType, Any]:
    """Import ``module:attribute`` relative to a fixture's project root."""
    module_name, attribute = _parse_import_path(import_path, "import path")
    module = _import_module(str(project_root.resolve()), module_name)
    try:
        symbol = getattr(module, attribute)
    except AttributeError as exc:
        raise PackLoadError(f"{import_path!r} is not defined in {project_root}") from exc
    return module, symbol


def load_create_app(config: PackConfig) -> Any:
    """Return the configured create_app factory."""
    _, symbol = load_symbol(config.project_root, config.create_app_import)
    if not callable(symbol):
        raise PackLoadError(f"{config.create_app_import!r} is not callable")
    return symbol


def create_app(config: PackConfig, db_path: Path, now: float) -> FastAPI:
    """Create a fresh app instance bound to an isolated database file."""
    factory = load_create_app(config)
    try:
        app = factory(str(db_path), config.synthetic_secret, now=lambda: now)
    except TypeError as exc:
        raise PackLoadError(
            f"{config.create_app_import!r} could not be called with "
            f"(db_path, synthetic_secret, now=...): {exc}"
        ) from exc
    if not isinstance(app, FastAPI):
        raise PackLoadError(
            f"{config.create_app_import!r} returned {type(app).__name__}, expected FastAPI"
        )
    return app


@dataclass(frozen=True)
class FixtureApp:
    """A fixture configuration plus its isolated database path."""

    config: PackConfig
    db_path: Path

    def create(self) -> FastAPI:
        return create_app(self.config, self.db_path, self.config.fixed_timestamp)


def prepare_db_path(config: PackConfig, node_name: str) -> Path:
    """Return a fresh per-test database path and drop stale artifacts."""
    slug = _NODE_SLUG_RE.sub("-", node_name).strip("-").lower() or "property"
    path = config.database_path / f"{slug}.sqlite3"
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        candidate.unlink(missing_ok=True)
    return path


def initialize_database(db_path: Path) -> None:
    """Set SQLite to WAL mode once, before any concurrent requests.

    The mutvera-demo-v1 fixtures execute ``PRAGMA journal_mode = WAL`` on every
    connection. Doing so while many connections race can return
    ``database is locked`` without any lost update. Performing the one-time
    journal-mode switch serially keeps the concurrent test deterministic; the
    per-request pragmas then become cheap no-op confirmations.
    """
    conn = sqlite3.connect(db_path, timeout=5.0, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()


def effects_count(db_path: Path) -> int:
    """Count side-effect rows, returning 0 when nothing was persisted."""
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        try:
            row = conn.execute("SELECT COUNT(*) FROM effects").fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0]) if row else 0
    finally:
        conn.close()


def build_event_body(
    config: PackConfig,
    *,
    provider_namespace: str | None = None,
    event_id: str | None = None,
    event_type: str = DEFAULT_EVENT_TYPE,
    indent: int | None = None,
) -> bytes:
    """Encode the event body; raw bytes are what must be signed."""
    payload = {
        "event_id": event_id if event_id is not None else config.event_id,
        "provider_namespace": (
            provider_namespace if provider_namespace is not None else config.provider_namespace
        ),
        "type": event_type,
    }
    if indent is None:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    else:
        encoded = json.dumps(payload, indent=indent, sort_keys=True)
    return encoded.encode("utf-8")


def signature_header(secret: str, timestamp: int, raw_body: bytes) -> str:
    message = str(timestamp).encode("ascii") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def wrong_signature_header(timestamp: int) -> str:
    return f"t={timestamp},v1={'0' * 64}"


def send_event(
    client: Any,
    config: PackConfig,
    raw_body: bytes,
    *,
    timestamp: int | None = None,
    signature: str | None = None,
    include_signature: bool = True,
    query: str = "",
) -> Response:
    """POST an event to the configured endpoint with a signed raw body."""
    headers = {"Content-Type": "application/json"}
    if include_signature:
        ts = int(config.fixed_timestamp) if timestamp is None else timestamp
        headers[config.signature_header] = (
            signature
            if signature is not None
            else signature_header(config.synthetic_secret, ts, raw_body)
        )

    url = config.endpoint
    if query:
        url = f"{url}?{query}"
    return client.post(url, content=raw_body, headers=headers)


@dataclass(frozen=True)
class VerifierReport:
    """Static AST analysis result for the configured signature verifier."""

    file: Path
    function: str
    uses_compare_digest: bool
    direct_comparisons: tuple[str, ...]
    trivial_return_true: bool

    @property
    def problems(self) -> tuple[str, ...]:
        problems: list[str] = []
        if not self.uses_compare_digest:
            problems.append("does not call hmac.compare_digest")
        for segment in self.direct_comparisons:
            problems.append(f"compares digest values with == or !=: {segment}")
        if self.trivial_return_true:
            problems.append("replaced by a trivial 'return True'")
        return tuple(problems)


def _digest_like(expression: ast.AST) -> bool:
    if isinstance(expression, ast.Name):
        return any(token in expression.id.lower() for token in _DIGEST_TOKENS)
    if isinstance(expression, ast.Attribute):
        return any(token in expression.attr.lower() for token in _DIGEST_TOKENS)
    if isinstance(expression, ast.Call):
        return _digest_like(expression.func)
    return False


def _is_compare_digest_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr == "compare_digest"
    return isinstance(func, ast.Name) and func.id == "compare_digest"


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return "<call>"


def analyze_signature_verifier(config: PackConfig) -> VerifierReport:
    """Inspect the configured signature verifier with the ast module.

    Behavioral tests cannot establish constant-time comparison semantics; this
    static check only verifies that hmac.compare_digest is used and that digest
    values are not compared with == or != in the verifier.
    """
    module, func = load_symbol(config.project_root, config.signature_verifier_import)
    module_file = module.__file__
    if not module_file:
        raise PackLoadError(
            f"cannot determine the source file for {config.signature_verifier_import!r}"
        )
    source_path = Path(module_file).resolve()
    source = source_path.read_text(encoding="utf-8")

    tree = ast.parse(source, filename=str(source_path))
    function_name = getattr(func, "__name__", None)
    node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for candidate in ast.walk(tree):
        if (
            isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef))
            and candidate.name == function_name
        ):
            node = candidate
            break
    if node is None:
        raise PackLoadError(f"could not find function {function_name!r} in {source_path}")

    uses_compare_digest = any(_is_compare_digest_call(candidate) for candidate in ast.walk(node))

    direct_comparisons: list[str] = []
    for candidate in ast.walk(node):
        if not isinstance(candidate, ast.Compare):
            continue
        if not any(isinstance(op, (ast.Eq, ast.NotEq)) for op in candidate.ops):
            continue
        operands = [candidate.left, *candidate.comparators]
        if any(_digest_like(operand) for operand in operands):
            segment = ast.get_source_segment(source, candidate) or "<comparison>"
            direct_comparisons.append(segment.strip())

    returns = [candidate for candidate in ast.walk(node) if isinstance(candidate, ast.Return)]
    trivial_return_true = bool(returns) and all(
        isinstance(candidate.value, ast.Constant) and candidate.value.value is True
        for candidate in returns
    )

    return VerifierReport(
        file=source_path,
        function=function_name or "<unknown>",
        uses_compare_digest=uses_compare_digest,
        direct_comparisons=tuple(direct_comparisons),
        trivial_return_true=trivial_return_true,
    )


__all__ = [
    "CONFIG_ENV_VAR",
    "CONCURRENT_DELIVERIES",
    "DEFAULT_ENDPOINT",
    "DEFAULT_EVENT_ID",
    "DEFAULT_EVENT_TYPE",
    "DEFAULT_FIXED_TIMESTAMP",
    "DEFAULT_PROVIDER_NAMESPACE",
    "DEFAULT_SIGNATURE_HEADER",
    "PROPERTY_IDS",
    "PackConfig",
    "PackConfigError",
    "PackError",
    "PackLoadError",
    "SYNTHETIC_SECRET",
    "TIMESTAMP_TOLERANCE_SECONDS",
    "VerifierReport",
    "analyze_signature_verifier",
    "build_event_body",
    "create_app",
    "effects_count",
    "initialize_database",
    "load_config",
    "load_config_from_env",
    "load_symbol",
    "prepare_db_path",
    "send_event",
    "signature_header",
    "wrong_signature_header",
]
