"""Fixed pytest runner for trusted local projects.

The runner does not accept arbitrary commands from configuration. It builds a
single, fixed command: the absolute Python executable resolved from
``sys.executable`` plus ``-m pytest -q -p no:cacheprovider --junitxml <internal
path>`` followed only by validated test paths. It never uses the shell and
never inherits the parent environment.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from mutvera.errors import RunnerCancelled, RunnerError
from mutvera.tempdir import TempDirToken

DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_OUTPUT_CHARS = 64_000
CANCEL_POLL_SECONDS = 0.1
CANCEL_GRACE_SECONDS = 2.0
CANCEL_REAP_SECONDS = 1.0
CANCEL_GRACE_POLL_SECONDS = 0.05
SYNTHETIC_SECRET = "mutvera-demo-secret-not-real"


class RunnerStatus(StrEnum):
    PASS = "PASS"
    TEST_FAILURE = "TEST_FAILURE"
    TIMEOUT = "TIMEOUT"
    RUNNER_ERROR = "RUNNER_ERROR"
    COLLECTION_ERROR = "COLLECTION_ERROR"
    IMPORT_ERROR = "IMPORT_ERROR"


@dataclass(frozen=True)
class RunnerResult:
    """Structured outcome of a fixed pytest run."""

    status: RunnerStatus
    exit_code: int | None
    duration_seconds: float
    stdout: str
    stderr: str
    junit_path: Path
    timed_out: bool
    error_type: str | None = None
    exec_dir: TempDirToken | None = None

    def cleanup(self) -> None:
        """Remove the owned temporary execution directory, if any."""
        if self.exec_dir is not None:
            self.exec_dir.cleanup()


_SYNTHETIC_SECRET_RE = re.compile(re.escape(SYNTHETIC_SECRET))
_HEX64_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64,}(?![0-9a-fA-F])")
_TOKEN_RE = re.compile(r"\b(?:sk|ghp|github_pat|xox[abprs]|AKIA)[A-Za-z0-9_\-]{10,}")
_SHORT_TOKEN_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
_LABELED_SECRET_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|bearer)"
    r"(\s*[:=]\s*|\s+)"
    r"([^\s,;]{4,})"
)
_TRUNCATION_MARK = "[truncated to the last {limit} characters]\n"


def redact_secrets(text: str) -> str:
    """Mask known synthetic and credential-like values in captured output."""
    redacted = _SYNTHETIC_SECRET_RE.sub("[REDACTED]", text)
    redacted = _HEX64_RE.sub("[REDACTED]", redacted)
    redacted = _TOKEN_RE.sub("[REDACTED]", redacted)
    redacted = _SHORT_TOKEN_RE.sub("[REDACTED]", redacted)
    return _LABELED_SECRET_RE.sub(r"\1\2[REDACTED]", redacted)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return _TRUNCATION_MARK.format(limit=limit) + text[-limit:]


def _capture(text: str | None, limit: int) -> str:
    return _truncate(redact_secrets(text or ""), limit)


def _resolve_executable() -> Path:
    """Absolute path to the interpreter without resolving venv symlinks.

    Resolving the symlink would strip the venv context (pyvenv.cfg lives next
    to the venv interpreter, not next to the base executable).
    """
    executable = sys.executable
    if not executable:
        raise RunnerError("sys.executable is not set; cannot resolve the Python interpreter")
    return Path(os.path.abspath(executable))


def _validate_test_paths(project_dir: Path, test_paths: Sequence[str | Path]) -> list[Path]:
    if not test_paths:
        raise RunnerError("at least one test path is required")

    resolved: list[Path] = []
    for raw in test_paths:
        value = str(raw)
        if value.startswith("-"):
            raise RunnerError(f"test path must not start with '-': {value!r}")
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = project_dir / candidate
        try:
            path = candidate.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise RunnerError(
                f"test path does not exist: {candidate} ({exc.strerror or exc})"
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise RunnerError(f"test path cannot be resolved safely: {candidate} ({exc})") from exc

        if path != project_dir and not path.is_relative_to(project_dir):
            raise RunnerError(f"test path must remain inside the authorized project: {value!r}")
        if path.is_dir():
            resolved.append(path)
            continue
        if path.suffix == ".py" and path.is_file():
            resolved.append(path)
            continue
        raise RunnerError(f"test path must be a .py file or a directory: {value!r}")
    return resolved


def _child_environment(
    exec_dir: Path,
    project_dir: Path,
    pack_config_json: str | Path | None,
) -> dict[str, str]:
    bin_dir = str(_resolve_executable().parent)
    search_path = os.pathsep.join([bin_dir, "/usr/local/bin", "/usr/bin", "/bin"])
    tmp_dir = exec_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    env = {
        "PATH": search_path,
        "HOME": str(exec_dir),
        "TMPDIR": str(tmp_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(project_dir),
    }
    if pack_config_json is not None:
        config_path = Path(pack_config_json)
        if not config_path.is_file():
            raise RunnerError(f"pack configuration file does not exist: {config_path}")
        env["PROOFIX_CONFIG_JSON"] = str(config_path.resolve())
    return env


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    if hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass
    proc.kill()


def _group_alive(pgid: int) -> bool:
    """POSIX only: True while any process still exists in the group ``pgid``.

    Signal 0 probes without delivering a signal. A zombie direct child still
    counts as alive until it is reaped, so callers reap via ``proc.poll()``
    before relying on this result.
    """
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_process_group(
    proc: subprocess.Popen[str],
    grace_seconds: float = CANCEL_GRACE_SECONDS,
) -> None:
    """Stop the *owned* process group for a cancellation request.

    POSIX (``start_new_session=True`` gives the child its own group, so
    ``pgid == proc.pid``):

    1. ``SIGTERM`` is sent to the whole group, not just the direct child.
    2. The group is polled (with ``proc.poll()`` to reap the direct child and
       ``killpg(pgid, 0)`` for the rest) for up to ``grace_seconds``.
    3. Whatever is still alive after the grace period receives ``SIGKILL``
       — regardless of whether the direct pytest process has already exited.
       This is what stops a SIGTERM-ignoring grandchild whose parent was
       already terminated by the SIGTERM.
    4. A short bounded wait follows the ``SIGKILL`` so the managed processes
       are reaped/dead before the temporary directory is removed.

    Only the owned group is signalled; other process groups are never
    touched. ``ProcessLookupError``/``PermissionError`` are treated as
    "already gone" and never escape. Windows has no safe group semantics
    available without new dependencies: ``terminate()`` then ``kill()`` on the
    direct child only — best effort, the process tree is NOT guaranteed to
    stop.
    """
    is_posix_group = hasattr(os, "killpg")

    if is_posix_group:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
    else:
        with suppress(ProcessLookupError, PermissionError, OSError):
            proc.terminate()

    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        with suppress(AttributeError, OSError):
            proc.poll()  # reap the direct child if it already exited
        if is_posix_group:
            if not _group_alive(proc.pid):
                break
        else:
            try:
                if proc.poll() is not None:
                    break
            except (AttributeError, OSError):
                break
        time.sleep(CANCEL_GRACE_POLL_SECONDS)

    # Escalate to SIGKILL for whatever of the group is still alive — even if
    # the direct pytest process already exited (early parent exit must not
    # strand a SIGTERM-ignoring grandchild).
    if is_posix_group:
        if _group_alive(proc.pid):
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
        # Bounded wait so managed processes are dead before temp-dir removal.
        reap_deadline = time.monotonic() + CANCEL_REAP_SECONDS
        while time.monotonic() < reap_deadline:
            with suppress(AttributeError, OSError):
                proc.poll()
            if not _group_alive(proc.pid):
                break
            time.sleep(CANCEL_GRACE_POLL_SECONDS)
    else:
        try:
            dead = proc.poll() is not None
        except (AttributeError, OSError):
            dead = True
        if not dead:
            with suppress(ProcessLookupError, PermissionError, OSError):
                proc.kill()
            with suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=CANCEL_REAP_SECONDS)


def _import_like(text: str) -> bool:
    return bool(re.search(r"(ImportError|ModuleNotFoundError)", text))


def _classify(
    junit_path: Path,
    stdout: str,
    stderr: str,
    exit_code: int | None,
) -> tuple[RunnerStatus, str | None]:
    combined = f"{stdout}\n{stderr}"

    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        if _import_like(combined):
            return RunnerStatus.IMPORT_ERROR, "import_error"
        if re.search(r"ERROR collecting|collected 0 items|no tests ran", combined):
            return RunnerStatus.COLLECTION_ERROR, "collection_error"
        if exit_code == 1:
            return RunnerStatus.TEST_FAILURE, "assertion_failure"
        if exit_code == 2 or exit_code == 5:
            return RunnerStatus.COLLECTION_ERROR, "collection_error"
        return RunnerStatus.RUNNER_ERROR, f"junit_unreadable_exit_{exit_code}"

    failures = 0
    errors = 0
    import_like_error = False
    cases = 0
    for testcase in tree.iter("testcase"):
        cases += 1
        if testcase.find("failure") is not None:
            failures += 1
        error = testcase.find("error")
        if error is not None:
            errors += 1
            error_text = "".join(error.itertext())
            if _import_like(error_text):
                import_like_error = True

    if import_like_error or (_import_like(combined) and errors):
        return RunnerStatus.IMPORT_ERROR, "import_error"
    if failures:
        return RunnerStatus.TEST_FAILURE, "assertion_failure"
    if errors:
        if re.search(r"ERROR collecting|collected 0 items", combined):
            return RunnerStatus.COLLECTION_ERROR, "collection_error"
        return RunnerStatus.RUNNER_ERROR, "collection_or_fixture_error"
    if cases == 0:
        return RunnerStatus.COLLECTION_ERROR, "no_tests_collected"
    return RunnerStatus.RUNNER_ERROR, f"exit_code_{exit_code}"


def run_fixed_pytest(
    project_dir: str | Path,
    test_paths: Sequence[str | Path],
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    *,
    pack_config_json: str | Path | None = None,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    cwd: str | Path | None = None,
    cancel_event: threading.Event | None = None,
) -> RunnerResult:
    """Run the fixed proofix pytest workflow inside an authorized project.

    Command executed (no shell): ``sys.executable -m pytest -q
    -p no:cacheprovider --junitxml <internal path> <validated test paths>``.

    ``cwd`` defaults to the project directory. When a caller supplies its own
    execution directory, test paths are validated against that directory
    instead; the child environment allowlist and pytest arguments stay the
    same. Never used by the default CLI path.

    ``cancel_event`` is an optional :class:`threading.Event` set when a user
    cancellation is requested. When it is set, the managed process group is
    terminated (SIGTERM, a bounded grace period, then SIGKILL) and
    :class:`RunnerCancelled` is raised — a cancellation is never reported as
    a timeout or an error. The ordinary ``timeout_seconds`` behaviour is
    unchanged.
    """
    if timeout_seconds < 1 or timeout_seconds > 3_600:
        raise RunnerError(f"timeout_seconds must be between 1 and 3600, got {timeout_seconds}")

    base = Path(project_dir)
    try:
        pd = base.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise RunnerError(f"project directory does not exist: {base}") from exc
    except (OSError, RuntimeError) as exc:
        raise RunnerError(f"project directory cannot be resolved safely: {base} ({exc})") from exc
    if not pd.is_dir():
        raise RunnerError(f"project directory must be a directory: {pd}")

    if cwd is None:
        run_dir = pd
    else:
        cwd_base = Path(cwd)
        try:
            run_dir = cwd_base.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise RunnerError(f"cwd does not exist: {cwd_base}") from exc
        except (OSError, RuntimeError) as exc:
            raise RunnerError(f"cwd cannot be resolved safely: {cwd_base} ({exc})") from exc
        if not run_dir.is_dir():
            raise RunnerError(f"cwd must be a directory: {run_dir}")

    resolved_tests = _validate_test_paths(run_dir, test_paths)

    exec_dir = TempDirToken("mutvera-runner-")
    owned = True
    try:
        junit_path = exec_dir.directory / "junit.xml"
        env = _child_environment(exec_dir.directory, pd, pack_config_json)

        command = [
            str(_resolve_executable()),
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--junitxml",
            str(junit_path),
            *(str(path) for path in resolved_tests),
        ]

        start = time.monotonic()
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, allowlist env
                command,
                cwd=run_dir,
                env=env,
                shell=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
        except BaseException as exc:
            raise RunnerError(f"unable to start the runner: {exc}") from exc

        deadline = start + timeout_seconds
        timed_out = False
        cancelled = False
        stdout = ""
        stderr = ""
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _terminate_process_group(proc)
                    stdout, stderr = proc.communicate()
                    cancelled = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _kill_process_group(proc)
                    stdout, stderr = proc.communicate()
                    timed_out = True
                    break
                try:
                    stdout, stderr = proc.communicate(timeout=min(CANCEL_POLL_SECONDS, remaining))
                    break
                except subprocess.TimeoutExpired:
                    # Unblocks every CANCEL_POLL_SECONDS; safe to call again.
                    continue
        except BaseException as exc:
            _terminate_process_group(proc)
            raise RunnerError(f"runner failed with an unexpected error: {exc}") from exc
        duration = time.monotonic() - start

        if cancelled:
            raise RunnerCancelled(
                "pytest was terminated because a campaign cancellation was requested"
            )

        out = _capture(stdout, max_output_chars)
        err = _capture(stderr, max_output_chars)

        if timed_out:
            status, error_type = RunnerStatus.TIMEOUT, "timeout"
            exit_code = None
        elif proc.returncode == 0:
            status, error_type = RunnerStatus.PASS, None
            exit_code = 0
        else:
            status, error_type = _classify(junit_path, out, err, proc.returncode)
            exit_code = proc.returncode

        owned = False  # ownership of exec_dir passes to the caller via RunnerResult
        return RunnerResult(
            status=status,
            exit_code=exit_code,
            duration_seconds=duration,
            stdout=out,
            stderr=err,
            junit_path=junit_path,
            timed_out=timed_out,
            error_type=error_type,
            exec_dir=exec_dir,
        )
    finally:
        if owned:
            # Any exit path that did not hand exec_dir to the caller removes it
            # here — but only after the managed processes have been stopped.
            exec_dir.cleanup()


__all__ = [
    "CANCEL_GRACE_SECONDS",
    "CANCEL_POLL_SECONDS",
    "DEFAULT_MAX_OUTPUT_CHARS",
    "DEFAULT_TIMEOUT_SECONDS",
    "RunnerCancelled",
    "RunnerResult",
    "RunnerStatus",
    "redact_secrets",
    "run_fixed_pytest",
]
