from __future__ import annotations

import hashlib
import hmac
import importlib
import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
SECRET = "mutvera-demo-secret-not-real"
NOW = 1_700_000_000.0


@dataclass(frozen=True)
class FixtureVariant:
    name: str
    create_app: Callable[..., FastAPI]
    store: ModuleType


def load_variant(name: str) -> FixtureVariant:
    package_name = f"mutvera_fixture_{name}"
    app_dir = EXAMPLES / name / "app"
    if not app_dir.is_dir():
        raise FileNotFoundError(f"fixture not found: {app_dir}")

    if package_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            package_name,
            app_dir / "__init__.py",
            submodule_search_locations=[str(app_dir)],
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load fixture: {name}")

        package = importlib.util.module_from_spec(spec)
        sys.modules[package_name] = package
        spec.loader.exec_module(package)

    main_module = importlib.import_module(f"{package_name}.main")
    store_module = importlib.import_module(f"{package_name}.store")
    return FixtureVariant(
        name=name,
        create_app=main_module.create_app,
        store=store_module,
    )


def event_payload(
    *,
    provider_namespace: str = "tenant-a",
    event_id: str = "evt-1",
    event_type: str = "payment.succeeded",
) -> dict[str, str]:
    return {
        "provider_namespace": provider_namespace,
        "event_id": event_id,
        "type": event_type,
    }


def encode_event(payload: dict[str, Any], *, indent: int | None = None) -> bytes:
    if indent is None:
        return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return json.dumps(payload, indent=indent, sort_keys=True).encode("utf-8")


def signature_header(secret: str, timestamp: int, raw_body: bytes) -> str:
    message = str(timestamp).encode("ascii") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def wrong_signature_header(timestamp: int) -> str:
    return f"t={timestamp},v1={'0' * 64}"


def post_event(
    client: TestClient,
    raw_body: bytes,
    *,
    timestamp: int = int(NOW),
    secret: str = SECRET,
    query: str = "",
    signature: str | None = None,
    include_signature: bool = True,
) -> Response:
    headers = {"Content-Type": "application/json"}
    if include_signature:
        headers["X-Signature"] = (
            signature if signature is not None else signature_header(secret, timestamp, raw_body)
        )

    url = "/webhooks/events"
    if query:
        url = f"{url}?{query}"

    return client.post(url, content=raw_body, headers=headers)


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    ignored = {".git", "__pycache__", ".pytest_cache", ".ruff_cache"}

    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in ignored for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")

    return digest.hexdigest()
