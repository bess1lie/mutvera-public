from __future__ import annotations

import hashlib
import stat
from pathlib import Path

import pytest

from mutvera.errors import ProjectCopyError
from mutvera.project import IGNORED_DIRECTORIES, copy_project, temporary_project_copy


def _make_tree(root: Path) -> None:
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (root / "README.md").write_text("demo\n", encoding="utf-8")

    for directory in sorted(IGNORED_DIRECTORIES):
        target = root / directory
        target.mkdir(parents=True, exist_ok=True)
        (target / "junk.txt").write_text("junk", encoding="utf-8")

    (root / "app" / "__pycache__").mkdir(exist_ok=True)
    (root / "app" / "__pycache__" / "main.cpython-311.pyc").write_bytes(b"bytecode")


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def test_copy_project_copies_and_ignores(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    _make_tree(source)
    before = _tree_digest(source)

    dest = tmp_path / "dest"
    result = copy_project(source, dest, max_copy_mb=10)

    assert result.files_copied == 2
    assert result.bytes_copied == (
        (source / "app" / "main.py").stat().st_size + (source / "README.md").stat().st_size
    )
    assert (dest / "app" / "main.py").read_text(encoding="utf-8") == "print('ok')\n"
    assert not (dest / ".git").exists()
    assert not (dest / "__pycache__").exists()
    assert not (dest / "node_modules").exists()
    assert _tree_digest(source) == before


def test_original_tree_unchanged_by_failed_copy(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024 + 10))
    before = _tree_digest(source)

    dest = tmp_path / "dest"
    with pytest.raises(ProjectCopyError, match="max_copy_mb"):
        copy_project(source, dest, max_copy_mb=1)

    assert not dest.exists()
    assert _tree_digest(source) == before


def test_max_copy_mb_exceeded_removes_destination(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024 + 10))

    dest = tmp_path / "dest"
    with pytest.raises(ProjectCopyError, match="max_copy_mb"):
        copy_project(source, dest, max_copy_mb=2)
    assert not dest.exists()


def test_destination_must_be_empty(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    _make_tree(source)
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "existing.txt").write_text("keep me", encoding="utf-8")

    with pytest.raises(ProjectCopyError, match="empty"):
        copy_project(source, dest, max_copy_mb=10)
    assert (dest / "existing.txt").read_text(encoding="utf-8") == "keep me"


def test_in_tree_symlink_is_copied(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "real.py").write_text("print('real')\n", encoding="utf-8")
    try:
        (source / "link.py").symlink_to("real.py")
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    dest = tmp_path / "dest"
    result = copy_project(source, dest, max_copy_mb=10)
    assert (dest / "link.py").read_text(encoding="utf-8") == "print('real')\n"
    assert result.files_copied >= 2


def test_symlink_escaping_source_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret-ish\n", encoding="utf-8")
    try:
        (source / "escape.txt").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    dest = tmp_path / "dest"
    with pytest.raises(ProjectCopyError, match="outside"):
        copy_project(source, dest, max_copy_mb=10)
    assert not dest.exists()


def test_directory_symlink_escaping_source_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    real = tmp_path / "real-dir"
    real.mkdir()
    (real / "payload.txt").write_text("payload", encoding="utf-8")
    try:
        (source / "dirlink").symlink_to(real, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    dest = tmp_path / "dest"
    with pytest.raises(ProjectCopyError, match="outside"):
        copy_project(source, dest, max_copy_mb=10)
    assert not dest.exists()


def test_directory_symlink_inside_source_is_not_descended(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    real = source / "real-subdir"
    real.mkdir()
    (real / "payload.txt").write_text("payload", encoding="utf-8")
    try:
        (source / "dirlink").symlink_to(real, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are not supported on this platform: {exc}")

    dest = tmp_path / "dest"
    result = copy_project(source, dest, max_copy_mb=10)
    assert (dest / "real-subdir" / "payload.txt").is_file()
    assert not (dest / "dirlink").exists()
    assert any("dirlink" in item for item in result.ignored)


def test_temporary_project_copy_cleans_up(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "a.py").write_text("a = 1\n", encoding="utf-8")

    with temporary_project_copy(source, max_copy_mb=10) as result:
        assert result.destination.is_dir()
        assert (result.destination / "a.py").is_file()
        copy_dir = result.destination.parent
    assert not copy_dir.exists()


def test_temporary_project_copy_cleans_up_on_error(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "a.py").write_text("a = 1\n", encoding="utf-8")

    with (
        pytest.raises(RuntimeError, match="boom"),
        temporary_project_copy(source, max_copy_mb=10) as result,
    ):
        copy_dir = result.destination.parent
        assert copy_dir.is_dir()
        raise RuntimeError("boom")

    assert not copy_dir.exists()


def test_copy_preserves_executable_bit(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    script = source / "run.sh"
    script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    script.chmod(0o750)

    dest = tmp_path / "dest"
    copy_project(source, dest, max_copy_mb=10)

    mode = stat.S_IMODE((dest / "run.sh").stat().st_mode)
    assert mode & 0o111, "executable bit must be preserved"
