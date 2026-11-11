"""Pytest fixtures for the mutvera-demo-v1 property pack.

The pack is configured exclusively through the internally generated
``PROOFIX_CONFIG_JSON`` environment variable. The default root collection does
not export that variable, so collection of the pack is skipped with a clear
reason instead of running against an unintended fixture.
"""

from __future__ import annotations

import os

import pytest

from mutvera.packs.webhook import _support
from mutvera.packs.webhook._support import CONFIG_ENV_VAR, FixtureApp, PackConfig


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(CONFIG_ENV_VAR):
        return
    skip = pytest.mark.skip(
        reason=(f"set {CONFIG_ENV_VAR} to a pack configuration JSON file to run the property pack")
    )
    for item in items:
        item.add_marker(skip)


@pytest.fixture(scope="session")
def pack_config() -> PackConfig:
    raw = os.environ.get(CONFIG_ENV_VAR)
    if not raw:
        pytest.skip(f"{CONFIG_ENV_VAR} is not set")
    return _support.load_config(raw)


@pytest.fixture
def fixture_app(pack_config: PackConfig, request: pytest.FixtureRequest) -> FixtureApp:
    db_path = _support.prepare_db_path(pack_config, request.node.name)
    return FixtureApp(config=pack_config, db_path=db_path)
