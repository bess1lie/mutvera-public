from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from mutvera.errors import RunnerError
from mutvera.runner import RunnerStatus, run_fixed_pytest

ALLOWED_CHILD_ENV = {
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "TZ",
    "PYTHONNOUSERSITE",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONIOENCODING",
    "PYTHONPATH",
    # set by pytest itself inside the child process, not inherited from parent
    "PYTEST_VERSION",
    "PYTEST_CURRENT_TEST",
}


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    return project


def _write(project: Path, name: str, body: str) -> Path:
    path = project / name
    path.write_text(body, encoding="utf-8")
    return path


def test_passing_suite(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_ok.py", "def test_ok():\n    assert True\n")

    result = run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
        assert result.exit_code == 0
        assert result.timed_out is False
        assert result.junit_path.exists()
    finally:
        result.cleanup()
    assert not result.junit_path.parent.exists()


def test_assertion_failure(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_fail.py", "def test_fail():\n    assert False, 'boom'\n")

    result = run_fixed_pytest(project, ["test_fail.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.TEST_FAILURE
        assert result.exit_code == 1
        assert result.error_type == "assertion_failure"
    finally:
        result.cleanup()


def test_import_error(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_import.py",
        "import definitely_missing_module_zzz\n\ndef test_x():\n    assert True\n",
    )

    result = run_fixed_pytest(project, ["test_import.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.IMPORT_ERROR
        assert result.error_type == "import_error"
    finally:
        result.cleanup()


def test_collection_error(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_bad.py", "def broken(:\n    pass\n")

    result = run_fixed_pytest(project, ["test_bad.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.COLLECTION_ERROR
    finally:
        result.cleanup()


def test_no_tests(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_nothing.py", "x = 1\n")

    result = run_fixed_pytest(project, ["test_nothing.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.COLLECTION_ERROR
    finally:
        result.cleanup()


def test_timeout(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_hang.py",
        "import time\n\ndef test_hang():\n    time.sleep(60)\n",
    )

    result = run_fixed_pytest(project, ["test_hang.py"], timeout_seconds=3)
    try:
        assert result.status == RunnerStatus.TIMEOUT
        assert result.exit_code is None
        assert result.timed_out is True
        assert result.duration_seconds < 30
    finally:
        result.cleanup()


def test_timeout_kills_child_processes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    marker = project / "still-running.flag"
    _write(
        project,
        "test_marker.py",
        "import pathlib, time\n"
        "def test_marker():\n"
        "    pathlib.Path('still-running.flag').write_text('started')\n"
        "    time.sleep(60)\n",
    )

    result = run_fixed_pytest(project, ["test_marker.py"], timeout_seconds=3)
    try:
        assert result.status == RunnerStatus.TIMEOUT
    finally:
        result.cleanup()

    assert marker.exists()
    mtime = marker.stat().st_mtime
    import time as _time

    _time.sleep(1)
    assert marker.stat().st_mtime == mtime


def test_test_path_must_not_start_with_dash(tmp_path: Path) -> None:
    project = _project(tmp_path)
    with pytest.raises(RunnerError, match="must not start with '-'"):
        run_fixed_pytest(project, ["-q"])


def test_test_path_cannot_inject_arguments(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_ok.py", "def test_ok():\n    assert True\n")
    with pytest.raises(RunnerError, match="must not start with '-'"):
        run_fixed_pytest(project, ["--junitxml=/tmp/pwn.xml"])


def test_nonexistent_test_path(tmp_path: Path) -> None:
    project = _project(tmp_path)
    with pytest.raises(RunnerError, match="does not exist"):
        run_fixed_pytest(project, ["missing.py"])


def test_test_path_traversal_outside_project(tmp_path: Path) -> None:
    project = _project(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    _write(outside, "test_outside.py", "def test_outside():\n    assert True\n")

    with pytest.raises(RunnerError, match="inside the authorized project"):
        run_fixed_pytest(project, ["../outside/test_outside.py"])


def test_absolute_test_path_outside_project(tmp_path: Path) -> None:
    project = _project(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    _write(outside, "test_outside.py", "def test_outside():\n    assert True\n")

    with pytest.raises(RunnerError, match="inside the authorized project"):
        run_fixed_pytest(project, [str(outside / "test_outside.py")])


def test_symlink_escape_test_path(tmp_path: Path) -> None:
    project = _project(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = _write(outside, "test_outside.py", "def test_outside():\n    assert True\n")
    try:
        (project / "link.py").symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    with pytest.raises(RunnerError, match="inside the authorized project"):
        run_fixed_pytest(project, ["link.py"])


def test_non_python_test_path(tmp_path: Path) -> None:
    project = _project(tmp_path)
    data = project / "data.json"
    data.write_text("{}", encoding="utf-8")
    with pytest.raises(RunnerError, match=".py"):
        run_fixed_pytest(project, ["data.json"])


def test_requires_at_least_one_test_path(tmp_path: Path) -> None:
    project = _project(tmp_path)
    with pytest.raises(RunnerError, match="at least one"):
        run_fixed_pytest(project, [])


def test_child_environment_is_allowlisted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_env_dump.py",
        "import json, os, pathlib\n"
        "def test_env_dump():\n"
        "    pathlib.Path('child-env.json').write_text(json.dumps(sorted(os.environ)))\n",
    )
    monkeypatch.setenv("FAKE_SECRET", "fake-secret-value-should-not-leak")
    monkeypatch.setenv("PROOFIX_BOGUS_VARIABLE", "bogus-value")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLEKEY0001")

    result = run_fixed_pytest(project, ["test_env_dump.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()

    child_env = json.loads((project / "child-env.json").read_text(encoding="utf-8"))
    assert "FAKE_SECRET" not in child_env
    assert "PROOFIX_BOGUS_VARIABLE" not in child_env
    assert "AWS_ACCESS_KEY_ID" not in child_env
    assert set(child_env) <= ALLOWED_CHILD_ENV


def test_child_does_not_inherit_parent_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_env_path.py",
        "import os, pathlib\n"
        "def test_env_path():\n"
        "    pathlib.Path('child-path.txt').write_text(os.environ['PATH'])\n",
    )
    monkeypatch.setenv("PATH", "/opt/hostile/bin:/usr/bin")

    result = run_fixed_pytest(project, ["test_env_path.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()

    child_path = (project / "child-path.txt").read_text(encoding="utf-8")
    assert "/opt/hostile/bin" not in child_path
    assert str(Path(sys.executable).resolve().parent) in child_path


def test_working_directory_is_project(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_cwd.py",
        "import os, pathlib\n"
        "def test_cwd():\n"
        "    pathlib.Path('cwd.txt').write_text(os.getcwd())\n",
    )

    result = run_fixed_pytest(project, ["test_cwd.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()

    assert (project / "cwd.txt").read_text(encoding="utf-8") == str(project.resolve())


def test_absolute_python_executable(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_exe.py",
        "import pathlib, sys\n"
        "def test_exe():\n"
        "    pathlib.Path('exe.txt').write_text(sys.executable)\n",
    )

    result = run_fixed_pytest(project, ["test_exe.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()

    import os

    assert Path((project / "exe.txt").read_text(encoding="utf-8")) == Path(
        os.path.abspath(sys.executable)
    )


def test_output_redaction(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_redact.py",
        "def test_redact():\n"
        "    import os\n"
        "    print('FAKE_SECRET=origin-super-secret-value')\n"
        "    print('token: origin-token-value-1234')\n"
        "    print('header ' + 'a' * 80)\n"
        "    assert False, 'redact me'\n",
    )

    result = run_fixed_pytest(project, ["test_redact.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.TEST_FAILURE
        combined = result.stdout + result.stderr
        assert "origin-super-secret-value" not in combined
        assert "origin-token-value-1234" not in combined
        assert "a" * 64 not in combined
        assert "[REDACTED]" in combined
    finally:
        result.cleanup()


def test_output_truncation(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(
        project,
        "test_big_output.py",
        "def test_big_output():\n    print('X' * 200000)\n    assert False\n",
    )

    result = run_fixed_pytest(
        project, ["test_big_output.py"], timeout_seconds=30, max_output_chars=1_000
    )
    try:
        assert len(result.stdout) <= 1_100
        assert "[truncated to the last 1000 characters]" in result.stdout
    finally:
        result.cleanup()


def test_original_project_unchanged(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write(project, "test_ok.py", "def test_ok():\n    assert True\n")
    before = _tree_digest(project)

    result = run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()

    assert _tree_digest(project) == before


def test_runner_does_not_accept_missing_project(tmp_path: Path) -> None:
    with pytest.raises(RunnerError, match="does not exist"):
        run_fixed_pytest(tmp_path / "missing", ["test_ok.py"], timeout_seconds=10)


def test_pack_config_json_is_forwarded_exactly(tmp_path: Path) -> None:
    project = _project(tmp_path)
    config = tmp_path / "pack.json"
    config.write_text("{}\n", encoding="utf-8")
    _write(project, "test_ok.py", "def test_ok():\n    assert True\n")

    result = run_fixed_pytest(project, ["test_ok.py"], timeout_seconds=30, pack_config_json=config)
    try:
        assert result.status == RunnerStatus.PASS
    finally:
        result.cleanup()


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part == "__pycache__" for part in relative.parts):
            continue
        if not path.is_file():
            continue
        digest.update(relative.as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
