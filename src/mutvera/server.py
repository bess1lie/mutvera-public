"""Mutvera UI backend — FastAPI сервер для локального браузерного интерфейса.

Запуск: `mutvera ui`
Сервер привязан только к 127.0.0.1, не принимает внешних подключений.
Все операции делегируют существующей бизнес-логике mutvera (scope, campaign, prove, reporting).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from mutvera import PROJECT_NAME, __version__, storage


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialise the database, acquire the instance lock, recover.

    Startup failure is loud: either the process exits before the app serves
    traffic, or the lock is released on shutdown. The lock is always released
    in a finally block, even if startup or shutdown raises an unexpected error.
    """
    try:
        storage.init_db()
    except storage.StorageError as exc:
        print(f"mutvera: {exc}", flush=True)
        raise SystemExit(2) from None
    try:
        storage.lock_instance()
    except storage.SingletonError as exc:
        print(f"mutvera: {exc}", flush=True)
        raise SystemExit(1) from None
    try:
        storage.mark_interrupted_runs()
    except Exception as exc:
        storage.unlock_instance()
        print(f"mutvera: recovery failed: {exc}", flush=True)
        raise SystemExit(3) from None
    try:
        yield
    finally:
        storage.unlock_instance()


# --- Приложение FastAPI ---
app = FastAPI(
    title="Mutvera Local UI",
    version=__version__,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

# CORS — только локальный доступ
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1", "http://localhost"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Директория frontend (относительно этого файла)
FRONTEND_DIR = Path(__file__).resolve().parent / "ui_frontend"


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    """Проверка здоровья сервера."""
    return {"status": "ok", "version": __version__, "tool": PROJECT_NAME}


@app.get("/api/version", tags=["system"])
async def version() -> dict[str, str]:
    """Версия приложения."""
    return {"version": __version__, "tool": PROJECT_NAME}


@app.get("/", include_in_schema=False)
async def root() -> FileResponse:
    """Главная страница — отдаёт index.html фронтенда."""
    index = FRONTEND_DIR / "dist" / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"error": "Frontend not built"}, status_code=404)


# Подключение статических файлов frontend (только если фронтенд собран;
# свежий checkout без dist/ тоже должен импортировать модуль без ошибок)
_assets_dir = FRONTEND_DIR / "dist" / "assets"
if _assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="assets")


# Импорт API роутеров (отложенный импорт, чтобы избежать циклических импортов)
def _register_routers() -> None:
    """Регистрация всех API роутеров."""
    from mutvera.api.findings import router as findings_router
    from mutvera.api.projects import router as projects_router
    from mutvera.api.reports import router as reports_router
    from mutvera.api.runs import campaigns_router
    from mutvera.api.runs import router as runs_router

    app.include_router(projects_router, prefix="/api")
    app.include_router(runs_router, prefix="/api")
    app.include_router(campaigns_router, prefix="/api")
    app.include_router(findings_router, prefix="/api")
    app.include_router(reports_router, prefix="/api")


# Регистрируем роутеры при импорте модуля
_register_routers()


def run_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: bool = False,
) -> None:
    """Запуск FastAPI сервера.

    Args:
        host: Адрес привязки (только 127.0.0.1 разрешён).
        port: Порт для прослушивания.
        reload: Автоматическая перезагрузка при изменении кода.
    """
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Mutvera UI может работать только на localhost, получен: {host}")

    uvicorn.run(app, host=host, port=port, reload=reload, log_level="info")


if __name__ == "__main__":
    run_server()
