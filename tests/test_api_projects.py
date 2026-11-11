"""Tests for the Projects API (mutvera.server / api/projects).

These tests exercise the real ``load_scope`` validation from the engine and
the persistent SQLite store. Each test runs against a fresh database.
No results are fabricated.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from mutvera import storage
from mutvera.server import app

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MUTVERA_DB_PATH", str(tmp_path / "mutvera.db"))
    storage.init_db()
    yield


def _write_scope(base: Path, project_root: Path) -> Path:
    payload = {
        "version": 1,
        "authorization": {"approved": True, "owner": "api-project-test"},
        "project": {
            "root": str(project_root),
            "allowed_root": str(project_root.parent),
        },
        "roles": {
            "signature_verifier": "app/security.py::verify_signature",
            "timestamp_check": "app/security.py::check_timestamp",
            "dedupe_claim": "app/store.py::claim_event",
            "dedupe_key": "app/store.py::make_dedupe_key",
        },
        "execution": {"timeout_seconds": 60, "max_copy_mb": 50},
    }
    path = base / "mutvera.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _client() -> TestClient:
    return TestClient(app)


def test_add_project_valid_scope(tmp_path: Path) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    client = _client()
    response = client.post("/api/projects", json={"scope_path": str(scope_path)})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["name"] == PROTECTED.name
    assert data["path"] == str(PROTECTED.resolve())
    assert data["scope_valid"] is True
    assert data["project_id"] is None
    assert set(data["roles"]) == {
        "signature_verifier",
        "timestamp_check",
        "dedupe_claim",
        "dedupe_key",
    }


def test_add_project_nonexistent_scope(tmp_path: Path) -> None:
    client = _client()
    response = client.post("/api/projects", json={"scope_path": str(tmp_path / "nope.yaml")})
    assert response.status_code == 400, response.text


def test_add_project_invalid_scope_yaml(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: [not, valid]\n", encoding="utf-8")
    client = _client()
    response = client.post("/api/projects", json={"scope_path": str(bad)})
    assert response.status_code == 400, response.text


def test_list_projects_empty(tmp_path: Path) -> None:
    client = _client()
    response = client.get("/api/projects")
    assert response.status_code == 200
    assert response.json() == []


def test_list_projects_after_add(tmp_path: Path) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    client = _client()
    client.post("/api/projects", json={"scope_path": str(scope_path)})
    response = client.get("/api/projects")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["name"] == PROTECTED.name


def test_get_project(tmp_path: Path) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    client = _client()
    client.post("/api/projects", json={"scope_path": str(scope_path)})
    project_id = PROTECTED.name
    response = client.get(f"/api/projects/{project_id}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["name"] == project_id
    assert data["path"] == str(PROTECTED.resolve())


def test_get_project_not_found(tmp_path: Path) -> None:
    client = _client()
    response = client.get("/api/projects/does-not-exist")
    assert response.status_code == 404


def test_delete_project(tmp_path: Path) -> None:
    scope_path = _write_scope(tmp_path, PROTECTED)
    client = _client()
    client.post("/api/projects", json={"scope_path": str(scope_path)})
    project_id = PROTECTED.name
    response = client.delete(f"/api/projects/{project_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "deleted"}
    assert storage.get_project(project_id) is None


def test_delete_project_not_found(tmp_path: Path) -> None:
    client = _client()
    response = client.delete("/api/projects/does-not-exist")
    assert response.status_code == 404
