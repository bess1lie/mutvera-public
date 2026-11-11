"""Fixed subprocess invocation of the bundled property pack.

Used by ``proofix prove`` for P1/P2/P3 when no custom --test is supplied. The
command is fixed: the absolute interpreter, ``-m pytest -o addopts= -q
-p no:cacheprovider --junitxml <internal path> -k <property test name>``.
No user-controlled arguments are ever forwarded.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from mutvera.errors import RunnerError
from mutvera.runner import (
    DEFAULT_TIMEOUT_SECONDS,
    RunnerStatus,
    _child_environment,
    _classify,
    _kill_process_group,
    _resolve_executable,
)
from mutvera.tempdir import TempDirToken

PACK_DIR = Path(__file__).resolve().parent / "packs" / "webhook"
SYNTHETIC_SECRET = "mutvera-demo-secret-not-real"

PROPERTY_PATTERN = re.compile(r"^WH-(SIG|TS|DEDUP|CMP)-\d{3}$")
ALL_PROPERTY_IDS: tuple[str, ...] = (
    "WH-SIG-001",
    "WH-SIG-002",
    "WH-SIG-003",
    "WH-TS-001",
    "WH-DEDUP-001",
    "WH-DEDUP-002",
    "WH-DEDUP-003",
    "WH-DEDUP-004",
    "WH-DEDUP-005",
    "WH-CMP-001",
)


def normalize_property_id(property_id: str) -> str:
    value = property_id.strip().upper()
    if PROPERTY_PATTERN.match(value) is None or value not in ALL_PROPERTY_IDS:
        raise RunnerError(
            f"unknown property ID {property_id!r}; expected one of: " + ", ".join(ALL_PROPERTY_IDS)
        )
    return value


def property_test_name(property_id: str) -> str:
    return normalize_property_id(property_id).lower().replace("-", "_")


def _testcase_node_id(testcase: ET.Element) -> str:
    classname = testcase.get("classname", "")
    name = testcase.get("name", "")
    return f"{classname}::{name}" if classname else name


def junit_failing_tests(junit_path: Path) -> tuple[str, ...]:
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        return ()
    failing: list[str] = []
    for testcase in tree.iter("testcase"):
        if testcase.find("failure") is not None or testcase.find("error") is not None:
            failing.append(_testcase_node_id(testcase))
    return tuple(sorted(failing))


# --- Failure evidence (observable facts only; never a verdict) --------------

ASSERTION_FAILURE = "ASSERTION_FAILURE"
EXCEPTION = "EXCEPTION"
UNKNOWN = "UNKNOWN"

EVIDENCE_SOURCE_FAILURE = "junit_failure"
EVIDENCE_SOURCE_ERROR = "junit_error"

_MAX_EVIDENCE_MESSAGE = 200
_MAX_PARSE_BYTES = 8192
# Absolute, rooted paths in tool or traceback output; URLs (https://…) are untouched.
_ABSOLUTE_PATH_RE = re.compile(
    r"(/(?:home|root|tmp|var|opt|usr|etc|mnt|workspace|Users|private|srv|run|snap|Library)[^\s\"'<>]*)",
)


@dataclass(frozen=True)
class FailureEvidence:
    """Observable facts about a failing test, taken from JUnit XML.

    This is test-level evidence, not a mutation-testing verdict. It does not
    assert that the test discovered the targeted defect.
    """

    test_node_id: str
    kind: str
    message: str | None
    source: str

    def to_dict(self) -> dict[str, str | None]:
        return {
            "test_node_id": self.test_node_id,
            "kind": self.kind,
            "message": self.message,
            "source": self.source,
        }


def failure_evidence_from_dict(value: object) -> FailureEvidence | None:
    if not isinstance(value, dict):
        return None
    test_node_id = value.get("test_node_id")
    kind = value.get("kind")
    message = value.get("message")
    source = value.get("source")
    if not isinstance(test_node_id, str) or not isinstance(kind, str):
        return None
    if kind not in (ASSERTION_FAILURE, EXCEPTION, UNKNOWN):
        return None
    if source not in (EVIDENCE_SOURCE_FAILURE, EVIDENCE_SOURCE_ERROR):
        return None
    if message is not None and not isinstance(message, str):
        return None
    return FailureEvidence(test_node_id=test_node_id, kind=kind, message=message, source=source)


def failure_evidence_list_from_json(value: object) -> tuple[FailureEvidence, ...]:
    if not isinstance(value, list):
        return ()
    evidence = [failure_evidence_from_dict(item) for item in value]
    return tuple(item for item in evidence if item is not None)


def failure_evidence_list_to_json(
    evidence: tuple[FailureEvidence, ...],
) -> list[dict[str, str | None]]:
    return [item.to_dict() for item in evidence]


def _first_content_line(text: str) -> str:
    head = text[:_MAX_PARSE_BYTES]
    e_line = next((line.strip() for line in head.splitlines() if line.strip().startswith("E ")), "")
    if e_line:
        return e_line
    non_empty = next((line.strip() for line in head.splitlines() if line.strip()), "")
    return non_empty


def _clean_message(message: str | None, text: str | None) -> str | None:
    # Lazy import: mutvera.reporting.__init__ pulls in models/campaign, which
    # would otherwise make pack_adapter -> reporting -> campaign -> pack_adapter
    # import-circular.
    from mutvera.reporting.redaction import redact_text

    raw = (message or "").strip()
    if not raw and text:
        raw = _first_content_line(text)
    if not raw.strip():
        return None
    one_line = re.sub(r"\s+", " ", raw).strip()
    redacted = redact_text(one_line)
    stripped = _ABSOLUTE_PATH_RE.sub("<path>", redacted)
    stripped = stripped.strip()
    if not stripped:
        return None
    return stripped[:_MAX_EVIDENCE_MESSAGE]


def _failure_kind(message: str | None, text: str | None) -> str:
    # Positional marker, never a free-text search. Assertion is confirmed by
    # the unittest-style "AssertionError: ..." at the start of the failure
    # message, or by the final traceback line "file.py:LINE: AssertionError"
    # (pytest always prints the exception class there). Mentioning the word
    # AssertionError anywhere else is not proof of assert.
    message_text = (message or "").strip()
    if message_text.startswith("AssertionError"):
        return ASSERTION_FAILURE
    if text:
        head = text[:_MAX_PARSE_BYTES]
        last = next((line.strip() for line in reversed(head.splitlines()) if line.strip()), "")
        if last.endswith("AssertionError"):
            return ASSERTION_FAILURE
    if not message_text and not (text or "").strip():
        return UNKNOWN
    return EXCEPTION


def junit_failure_evidence(junit_path: Path) -> tuple[FailureEvidence, ...]:
    """Extract observable evidence for each failing testcase in a JUnit file.

    Never raises: unreadable, corrupt or missing XML yields ``()``. The
    evidence does not imply that the targeted defect was caught.
    """
    try:
        tree = ET.parse(junit_path)
    except (ET.ParseError, OSError):
        return ()
    evidence: list[FailureEvidence] = []
    for testcase in tree.iter("testcase"):
        failure = testcase.find("failure")
        if failure is not None:
            item = FailureEvidence(
                test_node_id=_testcase_node_id(testcase),
                kind=_failure_kind(failure.get("message"), failure.text),
                message=_clean_message(failure.get("message"), failure.text),
                source=EVIDENCE_SOURCE_FAILURE,
            )
        elif (error := testcase.find("error")) is not None:
            item = FailureEvidence(
                test_node_id=_testcase_node_id(testcase),
                kind=EXCEPTION,
                message=_clean_message(error.get("message"), error.text),
                source=EVIDENCE_SOURCE_ERROR,
            )
        else:
            continue
        evidence.append(item)
    return tuple(sorted(evidence, key=lambda item: item.test_node_id))


@dataclass(frozen=True)
class PackRunResult:
    status: RunnerStatus
    exit_code: int | None
    duration_seconds: float
    stdout: str
    stderr: str
    junit_path: Path
    timed_out: bool
    failing_tests: tuple[str, ...]
    error_type: str | None
    exec_dir: TempDirToken

    def cleanup(self) -> None:
        self.exec_dir.cleanup()


def _write_config(exec_dir: Path, project_dir: Path, db_dir: Path) -> Path:
    config = {
        "project_root": str(project_dir),
        "create_app_import": "app.main:create_app",
        "signature_verifier_import": "app.security:verify_signature",
        "endpoint": "/webhooks/events",
        "signature_header": "X-Signature",
        "synthetic_secret": SYNTHETIC_SECRET,
        "fixed_timestamp": 1_700_000_000.0,
        "database_path": str(db_dir),
        "provider_namespace": "tenant-a",
        "event_id": "evt-1",
    }
    config_path = exec_dir / "pack-config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path


def run_property_pack(
    project_dir: str | Path,
    property_id: str,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_output_chars: int = 64_000,
) -> PackRunResult:
    """Run the bundled property pack filtered to one property."""
    pd = Path(project_dir).resolve(strict=True)
    if not pd.is_dir():
        raise RunnerError(f"project directory must be a directory: {pd}")

    k_filter = property_test_name(property_id)
    exec_dir = TempDirToken("proofix-pack-")
    db_dir = exec_dir.directory / "db"
    db_dir.mkdir()
    config_path = _write_config(exec_dir.directory, pd, db_dir)
    junit_path = exec_dir.directory / "junit.xml"
    env = _child_environment(exec_dir.directory, pd, config_path)

    command = [
        str(_resolve_executable()),
        "-m",
        "pytest",
        str(PACK_DIR),
        "-o",
        "addopts=",
        "-q",
        "-p",
        "no:cacheprovider",
        "--junitxml",
        str(junit_path),
        "-k",
        k_filter,
    ]

    start = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, allowlist env
        command,
        cwd=pd,
        env=env,
        shell=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        stdout, stderr = proc.communicate()
        timed_out = True
    duration = time.monotonic() - start

    if timed_out:
        status, error_type = RunnerStatus.TIMEOUT, "timeout"
        exit_code = None
    elif proc.returncode == 0:
        status, error_type = RunnerStatus.PASS, None
        exit_code = 0
    else:
        status, error_type = _classify(junit_path, stdout or "", stderr or "", proc.returncode)
        exit_code = proc.returncode

    return PackRunResult(
        status=status,
        exit_code=exit_code,
        duration_seconds=duration,
        stdout=stdout or "",
        stderr=stderr or "",
        junit_path=junit_path,
        timed_out=timed_out,
        failing_tests=junit_failing_tests(junit_path),
        error_type=error_type,
        exec_dir=exec_dir,
    )


__all__ = [
    "ALL_PROPERTY_IDS",
    "ASSERTION_FAILURE",
    "EXCEPTION",
    "EVIDENCE_SOURCE_ERROR",
    "EVIDENCE_SOURCE_FAILURE",
    "UNKNOWN",
    "PACK_DIR",
    "PackRunResult",
    "normalize_property_id",
    "run_property_pack",
    "property_test_name",
    "junit_failing_tests",
    "FailureEvidence",
    "failure_evidence_from_dict",
    "failure_evidence_list_from_json",
    "failure_evidence_list_to_json",
    "junit_failure_evidence",
]
