"""Strict ownership for proofix's internal temporary directories.

The runner, prover, pack adapter and project copier all create temporary
directories. Those directories must be removed exactly once, by exactly the
instance that created them, without ever accepting an externally supplied path
as a deletion target.

`TempDirToken` is the ownership handle. It records the created directory and a
unique marker file inside it. Cleanup verifies that the directory is still the
one this token created before deleting it, and refuses to touch anything else.
"""

from __future__ import annotations

import secrets
import shutil
import tempfile
from pathlib import Path

_MARKER_NAME = ".proofix-owned"
_MARKER_CONTENT = b"proofix-owned\n"


class TempDirError(Exception):
    """Owned directory could not be verified for safe removal."""


class TempDirToken:
    """Ownership handle for exactly one temporary directory."""

    def __init__(self, prefix: str = "proofix-") -> None:
        self._directory = Path(tempfile.mkdtemp(prefix=prefix))
        self._marker = self._directory / f"{_MARKER_NAME}-{secrets.token_hex(16)}"
        self._marker.write_bytes(_MARKER_CONTENT)
        self._cleaned = False

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def marker(self) -> Path:
        return self._marker

    def _verify(self) -> bool:
        try:
            return (
                self._directory.is_dir()
                and not self._directory.is_symlink()
                and self._marker.parent == self._directory
                and self._marker.is_file()
                and self._marker.read_bytes() == _MARKER_CONTENT
            )
        except OSError:
            return False

    def cleanup(self) -> None:
        """Verify ownership, then remove exactly the owned directory."""
        if self._cleaned:
            return
        self._cleaned = True  # idempotent even under failure
        if not self._verify():
            return
        shutil.rmtree(self._directory, ignore_errors=True)


def make_project_copy(
    source_root: Path,
    max_copy_mb: int = 50,
) -> tuple[Path, TempDirToken]:
    """Create a disposable copy of ``source_root``; returns (workspace, token).

    The caller MUST call ``token.cleanup()`` when finished.
    """
    from mutvera.project import copy_project

    token = TempDirToken("mutvera-project-")
    destination = token.directory / "project"
    try:
        copy_project(source_root, destination, max_copy_mb=max_copy_mb)
    except BaseException:
        token.cleanup()
        raise
    return destination, token


__all__ = [
    "TempDirError",
    "TempDirToken",
    "make_project_copy",
]
