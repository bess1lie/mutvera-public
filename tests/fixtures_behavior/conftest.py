from __future__ import annotations

import sys
from collections.abc import Callable
from itertools import count
from pathlib import Path

import pytest
from fastapi import FastAPI

sys.dont_write_bytecode = True

from tests.fixtures_behavior.helpers import (  # noqa: E402
    NOW,
    SECRET,
    FixtureVariant,
    load_variant,
)


@pytest.fixture
def load_fixture() -> Callable[[str], FixtureVariant]:
    return load_variant


@pytest.fixture
def make_fixture_app(
    tmp_path: Path,
    load_fixture: Callable[[str], FixtureVariant],
) -> Callable[..., tuple[FixtureVariant, FastAPI, Path]]:
    counter = count()

    def _make(
        name: str,
        *,
        now: float = NOW,
        db_name: str | None = None,
    ) -> tuple[FixtureVariant, FastAPI, Path]:
        variant = load_fixture(name)
        filename = db_name or f"{name}-{next(counter)}.sqlite3"
        db_path = tmp_path / filename
        app = variant.create_app(str(db_path), SECRET, now=lambda: now)
        return variant, app, db_path

    return _make
