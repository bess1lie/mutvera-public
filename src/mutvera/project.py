"""Controlled temporary copies of authorized projects.

This is data-management functionality, not a security sandbox. Project code
runs with the current user's permissions and a temporary copy does not
contain, isolate or neutralize hostile code. Proofix supports trusted local
projects only, and hostile or arbitrary projects are unsupported.

Path validation is best-effort against concurrent filesystem changes. Trust
Model A assumes a trusted local project on a stable filesystem; it does not
defend against a hostile process racing filesystem operations during the copy.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from mutvera.errors import ProjectCopyError
from mutvera.tempdir import TempDirToken

IGNORED_DIRECTORIES: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        "dist",
        "build",
        ".eggs",
        ".idea",
        ".vscode",
    }
)
IGNORED_FILE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")


def is_ignored_directory(name: str) -> bool:
    return name in IGNORED_DIRECTORIES or name.endswith(".egg-info")


@dataclass(frozen=True)
class CopyResult:
    """Summary of a controlled project copy."""

    source: Path
    destination: Path
    files_copied: int
    bytes_copied: int
    ignored: tuple[str, ...] = ()


def _resolve_source(source: str | Path) -> Path:
    src = Path(source)
    try:
        resolved = src.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ProjectCopyError(
            f"source project does not exist: {src} ({exc.strerror or exc})"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise ProjectCopyError(f"source project cannot be resolved safely: {src} ({exc})") from exc
    if not resolved.is_dir():
        raise ProjectCopyError(f"source project must be a directory: {resolved}")
    return resolved


def _symlink_target_inside(link: Path, source_root: Path) -> Path:
    target = os.path.realpath(link)
    resolved_target = Path(target)
    if resolved_target == source_root or resolved_target.is_relative_to(source_root):
        return resolved_target
    raise ProjectCopyError(
        f"refusing to copy symlink outside the authorized project: {link} -> {resolved_target}"
    )


def copy_project(
    source: str | Path,
    destination: str | Path,
    *,
    max_copy_mb: int,
) -> CopyResult:
    """Copy the authorized project tree into an empty destination directory.

    The destination must be empty (or not exist and be created as such). The
    original tree is never modified. Generated directories listed in the
    module documentation are excluded. Symlinks pointing outside the source
    tree are rejected. The copy is aborted and removed when max_copy_mb is
    exceeded.
    """
    if max_copy_mb < 1:
        raise ProjectCopyError(f"max_copy_mb must be at least 1, got {max_copy_mb}")
    max_bytes = max_copy_mb * 1024 * 1024

    source_root = _resolve_source(source)
    dest = Path(destination)
    if dest.exists():
        if not dest.is_dir() or any(dest.iterdir()):
            raise ProjectCopyError(f"destination must be an empty directory: {dest}")
    else:
        dest.mkdir(parents=True)
    dest = dest.resolve()

    files = 0
    total_bytes = 0
    ignored: list[str] = []

    try:
        for current, dirnames, filenames in os.walk(source_root, followlinks=False):
            current_path = Path(current)
            relative_dir = current_path.relative_to(source_root)

            kept: list[str] = []
            for dirname in list(dirnames):
                if is_ignored_directory(dirname):
                    ignored.append((relative_dir / dirname).as_posix())
                    continue
                child = current_path / dirname
                if child.is_symlink():
                    _symlink_target_inside(child, source_root)
                    dirnames.remove(dirname)
                    ignored.append((relative_dir / dirname).as_posix() + " (in-tree symlink)")
                    continue
                kept.append(dirname)
            dirnames[:] = kept

            for filename in filenames:
                if filename.endswith(IGNORED_FILE_SUFFIXES):
                    ignored.append((relative_dir / filename).as_posix())
                    continue
                file_path = current_path / filename

                if file_path.is_symlink():
                    target = _symlink_target_inside(file_path, source_root)
                    if not target.is_file():
                        ignored.append((relative_dir / filename).as_posix() + " (in-tree symlink)")
                        continue
                    source_file = target
                else:
                    source_file = file_path

                try:
                    size = source_file.stat().st_size
                except OSError as exc:
                    raise ProjectCopyError(f"cannot stat {source_file}: {exc}") from exc
                if total_bytes + size > max_bytes:
                    raise ProjectCopyError(
                        f"project copy exceeds max_copy_mb={max_copy_mb} "
                        f"({max_bytes} bytes allowed)"
                    )

                target_rel = relative_dir / filename
                target_path = dest / target_rel
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, target_path)
                files += 1
                total_bytes += size
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise

    return CopyResult(
        source=source_root,
        destination=dest,
        files_copied=files,
        bytes_copied=total_bytes,
        ignored=tuple(sorted(ignored)),
    )


@contextlib.contextmanager
def temporary_project_copy(
    source: str | Path,
    *,
    max_copy_mb: int,
):
    """Yield a temporary copy that is removed on success and on failure."""
    token = TempDirToken("mutvera-project-")
    try:
        dest = token.directory / "project"
        result = copy_project(source, dest, max_copy_mb=max_copy_mb)
    except BaseException:
        token.cleanup()
        raise

    try:
        yield result
    finally:
        token.cleanup()
