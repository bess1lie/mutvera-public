"""DEMO FIXTURE, NEVER DEPLOY.

FastAPI app factory for the synthetic mutvera-demo-v1 protocol.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import handlers


def create_app(
    db_path: str,
    secret: str,
    now: Callable[[], float] = time.time,
) -> FastAPI:
    app = FastAPI(title="mutvera-demo-v1 fixture")

    @app.post("/webhooks/events")
    async def receive_webhook(request: Request) -> JSONResponse:
        return await handlers.handle_webhook(
            request,
            db_path=db_path,
            secret=secret,
            now=now,
        )

    return app
