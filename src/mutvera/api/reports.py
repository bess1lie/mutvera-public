"""API для управления отчётами."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(prefix="/reports", tags=["reports"])

# Временное хранилище отчётов
_reports: dict[str, str] = {}  # report_id -> путь к файлу


@router.get("")
async def list_reports() -> list[dict]:
    """Список всех отчётов."""
    return [
        {"report_id": rid, "path": path, "type": path.split(".")[-1] if "." in path else "unknown"}
        for rid, path in _reports.items()
    ]


@router.get("/{report_id}")
async def get_report(report_id: str):
    """Получить отчёт по ID."""
    if report_id not in _reports:
        raise HTTPException(status_code=404, detail="Отчёт не найден")
    path = Path(_reports[report_id])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл отчёта не найден")
    return FileResponse(path)


@router.post("/{report_id}/export")
async def export_report(report_id: str) -> dict[str, str]:
    """Экспортировать отчёт."""
    if report_id not in _reports:
        raise HTTPException(status_code=404, detail="Отчёт не найден")
    return {"report_id": report_id, "path": _reports[report_id], "status": "exported"}
