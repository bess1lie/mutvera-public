"""Smoke test for the bundled synthetic receiver."""

from pathlib import Path

from app.main import create_app


def test_fixture_registers_webhook(tmp_path: Path) -> None:
    app = create_app(str(tmp_path / "events.sqlite3"), "mutvera-demo-secret-not-real")
    operation = app.openapi()["paths"]["/webhooks/events"]
    assert "post" in operation
