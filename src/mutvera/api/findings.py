"""API для работы с находками (findings)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from mutvera import storage

router = APIRouter(prefix="/findings", tags=["findings"])


class FindingStatusUpdate(BaseModel):
    status: str  # "open", "reviewing", "resolved", "accepted_risk"
    comment: str = ""


@router.get("/")
async def list_findings() -> list[dict]:
    """Список всех находок."""
    # Это заглушка — в реальности найдёмы берутся из результатов запусков
    return []


@router.get("/{finding_id}")
async def get_finding(finding_id: str) -> dict:
    """Получить детали конкретной находки."""
    return {
        "finding_id": finding_id,
        "status": "open",
        "message": "Детали находки загружаются из результатов кампании",
    }


@router.post("/{finding_id}/triage")
async def update_triage(finding_id: str, payload: FindingStatusUpdate) -> dict:
    """Обновить пользовательский триаж для находки (персистентно)."""
    storage.set_triage(finding_id, payload.status, payload.comment)
    return {"finding_id": finding_id, "status": payload.status, "comment": payload.comment}
