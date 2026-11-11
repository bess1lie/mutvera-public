"""API для управления проектами.

Проекты персистентны и хранятся в локальной SQLite-базе Mutvera
(``$XDG_DATA_HOME/mutvera/mutvera.db``). Restart сервера не теряет проекты.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from mutvera import storage
from mutvera.errors import ProofixError
from mutvera.scope import load_scope

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    scope_path: str = Field(..., description="Путь к mutvera.yaml scope-файлу")


class ProjectInfo(BaseModel):
    name: str
    path: str
    scope_valid: bool
    roles: dict[str, str]
    timeout_seconds: int
    max_copy_mb: int
    project_id: str | None = None


def _info_from_stored(row: dict) -> ProjectInfo:
    return ProjectInfo(
        name=row["name"],
        path=row["path"],
        scope_valid=True,
        roles=dict(row["roles"]),
        timeout_seconds=row["timeout_seconds"],
        max_copy_mb=row["max_copy_mb"],
        project_id=row.get("project_ref"),
    )


@router.post("", response_model=ProjectInfo)
async def add_project(payload: ProjectCreate) -> ProjectInfo:
    """Добавить проект и валидировать его scope.

    Принимает путь к mutvera.yaml scope-файлу (поле ``scope_path``), загружает
    и валидирует его через существующий engine (``load_scope``), после чего
    сохраняет проект в локальной SQLite-базе Mutvera.
    """
    scope_path = Path(payload.scope_path)
    if not scope_path.is_absolute():
        scope_path = Path.cwd() / scope_path
    scope_path = scope_path.resolve()

    if not scope_path.is_file():
        raise HTTPException(status_code=400, detail=f"Scope-файл не найден: {scope_path}")

    try:
        scope = load_scope(scope_path)
    except ProofixError as exc:
        raise HTTPException(status_code=400, detail=f"Невалидный scope файл: {exc}") from exc

    project_id = scope.project_id or scope.project_root.name

    storage.upsert_project(
        project_id=project_id,
        project_path=str(scope.project_root),
        scope_path=str(scope.scope_path),
        roles=dict(scope.roles),
        timeout_seconds=scope.timeout_seconds,
        max_copy_mb=scope.max_copy_mb,
        project_ref=scope.project_id,
    )

    return ProjectInfo(
        name=project_id,
        path=str(scope.project_root),
        scope_valid=True,
        roles=dict(scope.roles),
        timeout_seconds=scope.timeout_seconds,
        max_copy_mb=scope.max_copy_mb,
        project_id=scope.project_id,
    )


@router.get("", response_model=list[ProjectInfo])
async def list_projects() -> list[ProjectInfo]:
    """Список всех добавленных проектов (персистентно)."""
    return [_info_from_stored(row) for row in storage.list_projects()]


@router.get("/{project_id}", response_model=ProjectInfo)
async def get_project(project_id: str) -> ProjectInfo:
    """Получить информацию о конкретном проекте."""
    stored = storage.get_project(project_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Проект не найден")
    return _info_from_stored(stored)


@router.delete("/{project_id}")
async def delete_project(project_id: str) -> dict[str, str]:
    """Удалить проект из списка (не удаляет файлы проекта)."""
    deleted = storage.delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Проект не найден")
    return {"status": "deleted"}
