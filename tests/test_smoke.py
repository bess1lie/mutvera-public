from typer.testing import CliRunner

from mutvera import PROJECT_NAME, __version__
from mutvera.cli import app


def test_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0
    assert f"{PROJECT_NAME} {__version__}" in result.output
