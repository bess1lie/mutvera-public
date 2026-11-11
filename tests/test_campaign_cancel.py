"""Engine cancellation tests (Stage 2.2).

The fixed pytest runner is replaced by a deterministic spy so the campaign
reaches exact checkpoints without running real subprocesses — the subprocess
contract is covered by ``test_runner_cancel.py`` and ``test_api_cancel.py``.

On a pristine ``examples/protected`` copy every operator APPLIES
(verified: SIG_BYPASS, SIG_COMPARE_EQ, TS_DISABLE, TS_WIDEN,
DEDUPE_DISABLE, DEDUPE_NAMESPACE_OMIT, CONTROL_NOOP). Pytest-invocation order
is therefore: baseline + 7 mutants = 8 calls.
"""

from __future__ import annotations

import glob
import os
import shutil
import tempfile
import threading
from pathlib import Path

import pytest
import yaml

from mutvera.campaign import (
    CampaignCancelled,
    run_campaign_on_project,
)
from mutvera.errors import RunnerCancelled
from mutvera.runner import RunnerResult, RunnerStatus
from mutvera.scope import load_scope

ROOT = Path(__file__).resolve().parents[1]
PROTECTED = ROOT / "examples" / "protected"

EXPECTED_PYTEST_CALLS = 8  # baseline + 7 APPLIED operators


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    """A pristine copy of the demo project with a trivial test suite."""
    proj = tmp_path / "project"
    shutil.copytree(PROTECTED, proj, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    tests = proj / "tests"
    tests.mkdir()
    (tests / "test_strong.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return proj


@pytest.fixture()
def scope(tmp_path: Path, project: Path):
    scope_path = tmp_path / "scope.yaml"
    scope_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "authorization": {"approved": True, "owner": "test"},
                "project": {"root": str(project), "allowed_root": str(tmp_path)},
                "roles": {
                    "signature_verifier": "app/security.py::verify_signature",
                    "timestamp_check": "app/security.py::check_timestamp",
                    "dedupe_claim": "app/store.py::claim_event",
                    "dedupe_key": "app/store.py::make_dedupe_key",
                },
                "execution": {"timeout_seconds": 30, "max_copy_mb": 50},
            }
        )
    )
    return load_scope(scope_path)


def _write_junit(tmp_path: Path, name: str) -> Path:
    junit = tmp_path / name
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<testsuite tests=\"6\" failures=\"0\" errors=\"0\">\n"
        + "".join(f'<testcase classname="t.T{i}" name="test_{i}"/>\n' for i in range(6))
        + "</testsuite>\n"
    )
    return junit


class _SpyRunner:
    """Deterministic stand-in for ``run_fixed_pytest``.

    ``cancel_after_call=N`` sets the cancel event on invocation N and returns a
    normal result (the engine may still notice the cancellation at its next
    checkpoint). ``cancel_raise_call=N`` simulates the runner honoring the
    cancellation *during* the subprocess — it raises ``RunnerCancelled``.
    """

    def __init__(self, junit_path: Path, *, cancel_after_call: int | None = None,
                 cancel_raise_call: int | None = None) -> None:
        self.calls = 0
        self._junit_path = junit_path
        self._cancel_after_call = cancel_after_call
        self._cancel_raise_call = cancel_raise_call

    def __call__(self, *args, **kwargs) -> RunnerResult:
        self.calls += 1
        if self._cancel_raise_call is not None and self.calls == self._cancel_raise_call:
            raise RunnerCancelled("spy: cancellation honoured inside the runner")
        cancel_event = kwargs.get("cancel_event")
        if self._cancel_after_call is not None and self.calls == self._cancel_after_call:
            assert cancel_event is not None
            cancel_event.set()
        return RunnerResult(
            status=RunnerStatus.PASS,
            exit_code=0,
            duration_seconds=0.01,
            stdout="",
            stderr="",
            junit_path=self._junit_path,
            timed_out=False,
            error_type=None,
            exec_dir=None,
        )


def _install_spy(monkeypatch: pytest.MonkeyPatch, spy: _SpyRunner) -> None:
    monkeypatch.setattr("mutvera.campaign.run_fixed_pytest", spy)


def _temp_dirs() -> set[str]:
    # See _leftover_runner_dirs in test_runner_cancel.py — filter stale globs.
    return {p for p in glob.glob(f"{tempfile.gettempdir()}/mutvera-project-*") if os.path.isdir(p)}


def test_cancel_before_baseline(
    scope, project, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"))
    _install_spy(monkeypatch, spy)
    event = threading.Event()
    event.set()

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"], cancel_event=event)
    assert spy.calls == 0


def test_cancel_during_baseline_via_runner(scope, project, monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_raise_call=1)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == 1


def test_cancel_between_baseline_and_first_mutant(scope, project, monkeypatch: pytest.MonkeyPatch,
                                                  tmp_path: Path) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=1)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == 1  # baseline ran; no mutant pytest was started


def test_cancel_during_first_mutant(scope, project, monkeypatch: pytest.MonkeyPatch,
                                    tmp_path: Path) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=2)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == 2


def test_cancel_during_mutant_translates_runner_cancelled(
    scope, project, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_raise_call=3)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == 3


def test_cancel_between_mutants(
    scope, project, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=4)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == 4  # TS_WIDEN was attempted; later mutants were not started


def test_cancel_after_last_mutant_before_result(scope, project, monkeypatch: pytest.MonkeyPatch,
                                                tmp_path: Path) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=EXPECTED_PYTEST_CALLS)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    assert spy.calls == EXPECTED_PYTEST_CALLS


def test_cancel_never_returns_campaign_result(scope, project, monkeypatch: pytest.MonkeyPatch,
                                              tmp_path: Path) -> None:
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=1)
    _install_spy(monkeypatch, spy)

    try:
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())
    except CampaignCancelled:
        pass
    else:  # pragma: no cover - defensive; cancel must never surface a result
        pytest.fail("a cancelled campaign returned a CampaignResult")


def test_project_copies_are_removed_after_cancel(scope, project, monkeypatch: pytest.MonkeyPatch,
                                                 tmp_path: Path) -> None:
    before = _temp_dirs()
    spy = _SpyRunner(_write_junit(tmp_path, "junit.xml"), cancel_after_call=3)
    _install_spy(monkeypatch, spy)

    with pytest.raises(CampaignCancelled):
        run_campaign_on_project(scope, project, ["tests/test_strong.py"],
                                cancel_event=threading.Event())

    assert _temp_dirs() - before == set()
