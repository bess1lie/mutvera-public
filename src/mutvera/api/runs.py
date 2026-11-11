"""API routes for mutation campaigns (real engine integration).

All campaign execution delegates to the existing Mutvera engine
(``mutvera.campaign.run_campaign``). Long-running campaign work is executed in
a worker thread via ``asyncio.to_thread`` so the FastAPI event loop is never
blocked. No results are fabricated; every status and number comes from the
engine. Runs are persisted in the local SQLite database
(``$XDG_DATA_HOME/mutvera/mutvera.db``) and survive server restarts.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from mutvera import storage
from mutvera.campaign import (
    CampaignBaselineError,
    CampaignCancelled,
    CampaignResult,
    run_campaign,
)
from mutvera.errors import ProofixError
from mutvera.scope import ValidatedScope, load_scope

router = APIRouter(prefix="/runs", tags=["runs"])

_logger = logging.getLogger("mutvera.api.runs")

# In-memory registry of cancellation events, one per active campaign. It is
# NOT the source of truth for a run's status — SQLite is. The registry only
# delivers the "user cancelled" signal to the thread running the campaign; a
# missing entry never proves anything about the run's state.
_ACTIVE_CAMPAIGNS: dict[str, threading.Event] = {}
_ACTIVE_CAMPAIGNS_LOCK = threading.Lock()


class CampaignStart(BaseModel):
    project_path: str
    tests: list[str] = []
    scope_file: str


class CampaignOut(BaseModel):
    id: str
    project_path: str
    status: str  # "running", "cancelling", "completed", "failed", "interrupted", "cancelled"
    progress: int = 0
    error: str | None = None
    results: dict[str, Any] | None = None
    created_at: str | None = None
    finished_at: str | None = None
    duration_seconds_total: float | None = None


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _serialize_outcome(outcome: Any) -> dict[str, Any]:
    """Convert a CampaignOutcome to a plain JSON-serializable dict."""
    return {
        "operator_id": outcome.operator_id,
        "role": outcome.role,
        "file": outcome.file,
        "function": outcome.function,
        "kind": outcome.kind.value,
        "failing_tests": list(outcome.failing_tests),
        "duration_seconds": outcome.duration_seconds,
        "error_type": outcome.error_type,
        "note": outcome.note,
        "unified_diff": outcome.unified_diff,
        "line": outcome.line,
        "failure_evidence": [item.to_dict() for item in outcome.failure_evidence],
    }


def _serialize_result(result: CampaignResult) -> dict[str, Any]:
    """Convert a CampaignResult to a plain JSON-serializable dict."""
    score = result.mutation_score
    return {
        "baseline_status": result.baseline.status.value,
        "baseline_cases": result.baseline_cases,
        "total_candidates": len(result.outcomes),
        "real_applicable": result.real_applicable,
        "real_killed": result.real_killed,
        "real_survived": result.real_survived,
        "invalid": result.invalid,
        "ambiguous": result.ambiguous,
        "timeout": result.timed_out,
        "error": result.errored,
        "mutation_score": str(score) if score is not None else None,
        "completeness": result.completeness,
        "control_status": result.control_status,
        "original_unchanged": result.original_unchanged,
        "outcomes": [_serialize_outcome(o) for o in result.outcomes],
    }


# ---------------------------------------------------------------------------
# Background campaign execution
# ---------------------------------------------------------------------------


def _campaign_out(run: dict[str, Any]) -> CampaignOut:
    return CampaignOut(
        id=run["id"],
        project_path=run["project_path"],
        status=run["status"],
        progress=run["progress"],
        error=run["error"],
        results=run["results"],
        created_at=run["created_at"],
        finished_at=run["finished_at"],
        duration_seconds_total=run["duration_seconds_total"],
    )


def _confirm_cancel_or_log(run_id: str) -> None:
    """Finalize a confirmed cancellation: ``cancelling`` -> ``cancelled``.

    Never raises and never claims success: on a storage failure the run is
    left in ``'cancelling'`` and simply logged — the next server start moves
    it to ``'interrupted'``.
    """
    try:
        confirmed = storage.finish_run_cancelled(run_id)
    except Exception:
        _logger.exception(
            "failed to persist 'cancelled' status for run %s; it remains 'cancelling' "
            "and will become 'interrupted' after a restart",
            run_id,
        )
        return
    if not confirmed:
        _logger.warning(
            "run %s was not in 'cancelling' when cancellation was being confirmed; "
            "its terminal status is left untouched",
            run_id,
        )


def _fail_with_cancel_fallback(run_id: str, message: str) -> None:
    """Persist a failure, losing to an earlier-wins cancellation instead.

    ``finish_run_failed`` only accepts ``'running'``. When a cancellation
    won the race while the campaign was failing, the run is finalized as
    ``'cancelled'`` instead of ``'failed'``.
    """
    try:
        failed = storage.finish_run_failed(run_id, message)
    except Exception:
        _logger.exception(
            "failed to persist failure status for run %s; it may remain 'running' or "
            "'cancelling' until a restart",
            run_id,
        )
        return
    if not failed:
        _confirm_cancel_or_log(run_id)


def _registry_get_event(run_id: str) -> threading.Event | None:
    with _ACTIVE_CAMPAIGNS_LOCK:
        return _ACTIVE_CAMPAIGNS.get(run_id)


async def _run_campaign_background(
    run_id: str,
    scope: ValidatedScope,
    test_paths: list[str],
    cancel_event: threading.Event | None = None,
) -> None:
    """Run ``run_campaign`` in a worker thread and persist the outcome."""
    # cancel_event may stay None for direct test invocations without a registry;
    # the engine then never sees a cancellation signal (previous behaviour).
    try:
        # Bootstrap: a cancellation may have been requested (and accepted by the
        # storage layer) before the worker started. SQLite is the source of
        # truth; honor a persisted cancellation before doing any work.
        try:
            row = storage.get_run(run_id)
        except Exception:
            _logger.exception(
                "could not read run %s before starting the campaign; leaving it as-is",
                run_id,
            )
            return
        if row is None:
            _logger.error("run %s disappeared before the worker started", run_id)
            return
        if row["status"] == "cancelling":
            _logger.info("run %s was cancelled before the campaign started; finalizing", run_id)
            _confirm_cancel_or_log(run_id)
            return

        try:
            result = await asyncio.to_thread(
                run_campaign, scope, test_paths, cancel_event=cancel_event
            )
        except CampaignCancelled:
            _confirm_cancel_or_log(run_id)
            return
        except CampaignBaselineError as exc:
            _fail_with_cancel_fallback(run_id, f"baseline suite did not pass: {exc}")
            return
        except ProofixError as exc:
            _fail_with_cancel_fallback(run_id, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - report unexpected engine errors
            _fail_with_cancel_fallback(
                run_id, f"unexpected engine error: {type(exc).__name__}: {exc}"
            )
            return

        try:
            completed = storage.finish_run_completed(run_id, _serialize_result(result))
        except Exception:
            _logger.exception(
                "failed to persist completed campaign result for run %s; "
                "the run will remain 'running' or 'cancelling'",
                run_id,
            )
            _fail_with_cancel_fallback(
                run_id, "campaign completed but its result could not be persisted"
            )
            return
        if not completed:
            # A cancellation won the race while the engine was finishing. The
            # result is discarded; the run ends as cancelled.
            _confirm_cancel_or_log(run_id)
    finally:
        # ASGI shutdown delivers CancelledError to the coroutine; the engine
        # thread is NOT stopped by it. Either way the event must be removed
        # so the registry never leaks finished workers.
        with _ACTIVE_CAMPAIGNS_LOCK:
            _ACTIVE_CAMPAIGNS.pop(run_id, None)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("", response_model=CampaignOut)
async def start_campaign(payload: CampaignStart) -> CampaignOut:
    """Start a real mutation campaign against an authorized local project."""
    scope_path = Path(payload.scope_file)
    if not scope_path.is_absolute():
        scope_path = Path.cwd() / scope_path
    scope_path = scope_path.resolve()

    if not scope_path.is_file():
        raise HTTPException(status_code=400, detail=f"Scope-file does not exist: {scope_path}")

    try:
        scope = load_scope(scope_path)
    except ProofixError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid scope: {exc}") from exc

    project_path = Path(payload.project_path) if payload.project_path else scope.project_root
    if not project_path.is_absolute():
        project_path = Path.cwd() / project_path
    project_path = project_path.resolve()

    if project_path != scope.project_root and not project_path.is_relative_to(scope.project_root):
        raise HTTPException(
            status_code=400,
            detail="project_path must remain inside the scope project_root",
        )

    run_id = f"run-{uuid.uuid4().hex[:8]}"
    storage.create_run(run_id, str(project_path), payload.scope_file, list(payload.tests))

    cancel_event = threading.Event()
    try:
        with _ACTIVE_CAMPAIGNS_LOCK:
            _ACTIVE_CAMPAIGNS[run_id] = cancel_event
    except BaseException as exc:
        # The run exists but no worker will ever see it; do not leave it 'running'.
        _fail_with_cancel_fallback(
            run_id, f"campaign worker could not be registered: {type(exc).__name__}: {exc}"
        )
        raise HTTPException(
            status_code=500, detail="campaign worker could not be registered"
        ) from exc

    try:
        asyncio.create_task(
            _run_campaign_background(run_id, scope, list(payload.tests), cancel_event)
        )
    except BaseException as exc:
        with _ACTIVE_CAMPAIGNS_LOCK:
            _ACTIVE_CAMPAIGNS.pop(run_id, None)
        _fail_with_cancel_fallback(
            run_id, f"campaign worker could not be started: {type(exc).__name__}: {exc}"
        )
        raise HTTPException(status_code=500, detail="campaign worker could not be started") from exc

    created = storage.get_run(run_id)
    return CampaignOut(
        id=run_id,
        project_path=str(project_path),
        status="running",
        progress=0,
        created_at=created["created_at"] if created else None,
    )


@router.get("", response_model=list[CampaignOut])
async def list_campaigns() -> list[CampaignOut]:
    """List all campaigns (persisted in the local database)."""
    return [
        CampaignOut(
            id=r["id"],
            project_path=r["project_path"],
            status=r["status"],
            progress=r["progress"],
            error=r["error"],
            results=r["results"],
            created_at=r["created_at"],
            finished_at=r["finished_at"],
            duration_seconds_total=r["duration_seconds_total"],
        )
        for r in storage.list_runs()
    ]


@router.get("/{run_id}", response_model=CampaignOut)
async def get_campaign(run_id: str) -> CampaignOut:
    """Get a specific campaign run."""
    r = storage.get_run(run_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return CampaignOut(
        id=r["id"],
        project_path=r["project_path"],
        status=r["status"],
        progress=r["progress"],
        error=r["error"],
        results=r["results"],
        created_at=r["created_at"],
        finished_at=r["finished_at"],
        duration_seconds_total=r["duration_seconds_total"],
    )


@router.post("/{run_id}/cancel", response_model=CampaignOut)
async def cancel_campaign(run_id: str, response: Response) -> CampaignOut:
    """Request cancellation of a running campaign.

    SQLite is the source of truth; the in-memory event registry is used only
    to deliver the signal to the worker thread. A cancellation is reported
    as accepted (202) only after the run moved ``running → cancelling`` and
    the signal was actually set on the worker's event. The run becomes
    ``'cancelled'`` only when the worker confirms the stop.
    """
    try:
        status, transitioned = storage.request_cancel(run_id)
    except storage.StorageError as exc:
        _logger.exception("cancel of run %s failed at the storage layer", run_id)
        raise HTTPException(status_code=500, detail="database error during cancellation") from exc

    if status is None:
        raise HTTPException(status_code=404, detail="Campaign not found")

    if status in ("completed", "failed", "cancelled", "interrupted"):
        # Terminal state: idempotent no-op, report the factual status.
        response.status_code = 200
        return _cancel_out(run_id)

    if status == "cancelling":
        event = _registry_get_event(run_id)
        if event is None:
            # The transition to 'cancelling' is persisted, but this process
            # has no event for the run: delivery is not possible, so do NOT
            # claim acceptance. Do not force 'cancelled' either; the next
            # server start moves it to 'interrupted' via recovery.
            _logger.warning(
                "cancel of run %s: no active campaign event; run remains 'cancelling'",
                run_id,
            )
            raise HTTPException(
                status_code=503,
                detail=(
                    "cancellation could not be delivered to the campaign worker; "
                    "the run remains 'cancelling'"
                ),
            )
        event.set()
        response.status_code = 202 if transitioned else 200
        return _cancel_out(run_id)

    # Defensive: request_cancel cannot return 'running' here.
    _logger.error("cancel of run %s: unexpected status %r after guarded transition", run_id, status)
    raise HTTPException(status_code=500, detail="unexpected cancellation state")


def _cancel_out(run_id: str) -> CampaignOut:
    """Build the CampaignOut for a cancel response from SQLite."""
    try:
        row = storage.get_run(run_id)
    except storage.StorageError as exc:
        _logger.exception("cancel of run %s: failed to read the run", run_id)
        raise HTTPException(status_code=500, detail="database error during cancellation") from exc
    if row is None:  # cannot happen: request_cancel already observed the row
        raise HTTPException(status_code=404, detail="Campaign not found")
    return _campaign_out(row)


@router.get("/{run_id}/outcomes", response_model=list[dict[str, Any]])
async def get_campaign_outcomes(run_id: str) -> list[dict[str, Any]]:
    """Get mutation outcomes for a completed campaign run."""
    outcomes = storage.get_outcomes(run_id)
    if outcomes is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if not outcomes and storage.get_run(run_id)["status"] != "completed":
        raise HTTPException(status_code=404, detail="No outcomes available yet")
    return outcomes


# Alias router: frontend TestRuns page posts to POST /campaigns. Keep the same
# contract as POST /runs so both paths start a real campaign.
campaigns_router = APIRouter(prefix="/campaigns", tags=["campaigns"])


@campaigns_router.post("", response_model=CampaignOut)
async def start_campaign_via_campaigns(payload: CampaignStart) -> CampaignOut:
    """Alias for POST /runs; starts a real mutation campaign."""
    return await start_campaign(payload)
