"""Fixtures for the bundled after-copy regression suite."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mutvera.packs.webhook import _support


def pytest_collection_modifyitems(config, items) -> None:  # noqa: ARG001
    # This suite requires the exact after-copy configuration; outside of that
    # context it is skipped rather than run against an unintended target.
    if _support.CONFIG_ENV_VAR not in os.environ:
        skip = pytest.mark.skip(
            reason=f"set {_support.CONFIG_ENV_VAR} to run the after-copy suite",
        )
        for item in items:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def pack_config():
    raw = os.environ.get(_support.CONFIG_ENV_VAR)
    if not raw:
        pytest.skip(f"{_support.CONFIG_ENV_VAR} is not set")
    return _support.load_config(raw)


@pytest.fixture
def db_path(pack_config, request: pytest.FixtureRequest) -> Path:
    slug = request.node.name
    slug = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in slug)
    return _support.prepare_db_path(pack_config, slug)
