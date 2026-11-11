"""Regression tests for the frontend mount in ``mutvera.server``.

CI run #7 (test 3.11/3.12) failed at collection time because ``dist/assets``
does not exist on a fresh checkout and the ASGI app mounted the directory
unconditionally. These tests pin the behaviour of both scenarios:

A. Fresh checkout without ``dist/`` — importing the app must succeed, the API
   must work and the UI must answer with a clear 404.
B. Checkout with a built ``dist/`` — UI and hashed assets are served with
   correct HTTP codes, against the real build.

Wheel/sdist packaging and the CI workflow itself are verified by CI steps
(see .github/workflows/ci.yml), not by this test module.
"""

from __future__ import annotations

import importlib
import sys

import pytest
from fastapi.testclient import TestClient

from mutvera import server, storage

ROOT = server.FRONTEND_DIR


def _dist_built() -> bool:
    return (ROOT / "dist" / "index.html").is_file()


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Fresh isolated SQLite database for the tests that hit /api/runs."""
    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "mutvera.db"))
    storage.init_db()


@pytest.fixture()
def client(db: None) -> TestClient:
    return TestClient(server.app)


# ---------------------------------------------------------------------------
# Scenario A: no built frontend (fresh checkout)
# ---------------------------------------------------------------------------


def test_import_of_server_module_does_not_raise_without_dist_assets() -> None:
    """Importing mutvera.server must succeed even with the frontend missing.

    Trivially true when ``dist/`` exists; meaningful on a fresh checkout —
    that is the exact failure mode of CI run #7.
    """
    importlib.reload(server)  # must not raise


def test_health_and_api_work_when_dist_assets_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """With FRONTEND_DIR pointing at a build-less directory the API works and
    the root page answers with a clear 404 (not a 500)."""
    fake_frontend = tmp_path / "ui_frontend"
    fake_frontend.mkdir()
    monkeypatch.setattr(server, "FRONTEND_DIR", fake_frontend)

    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "mutvera.db"))
    storage.init_db()

    client = TestClient(server.app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/runs").status_code == 200

    root = client.get("/")
    assert root.status_code == 404
    assert "Frontend not built" in root.text


def test_importing_cli_module_does_not_import_server() -> None:
    """``mutvera.cli`` must not import ``mutvera.server`` at module import time
    (the UI load path must stay optional and graceful)."""
    saved = {mod: module for mod, module in sys.modules.items() if mod.startswith("mutvera")}
    try:
        for mod in list(saved):
            del sys.modules[mod]
        import mutvera.cli  # noqa: F401

        assert "mutvera.server" not in sys.modules
    finally:
        sys.modules.update(saved)


# ---------------------------------------------------------------------------
# Scenario B: frontend is built
# ---------------------------------------------------------------------------


def test_ui_root_and_api_when_dist_is_built(client: TestClient) -> None:
    if not _dist_built():
        pytest.skip("frontend not built (run: npm --prefix src/mutvera/ui_frontend run build)")

    root = client.get("/")
    assert root.status_code == 200
    assert b"<html" in root.content.lower()

    runs = client.get("/api/runs")
    assert runs.status_code == 200
    assert isinstance(runs.json(), list)


def test_hashed_assets_are_served(client: TestClient) -> None:
    if not _dist_built():
        pytest.skip("frontend not built")

    js = next((ROOT / "dist" / "assets").glob("*.js"), None)
    css = next((ROOT / "dist" / "assets").glob("*.css"), None)
    assert js is not None and css is not None

    for asset in (js, css):
        response = client.get(f"/assets/{asset.name}")
        assert response.status_code == 200
        assert len(response.content) > 500
