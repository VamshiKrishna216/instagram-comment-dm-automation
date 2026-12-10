import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from config import Settings
from routers import admin, webhook
from services.db import Database
from services.instagram import Instagram
from services.worker import run

logger = logging.getLogger(__name__)


def runtime(settings, hyperdrive=None, http_fetch=None):
    return SimpleNamespace(settings=settings, db=Database(settings.database_url, hyperdrive),
                           instagram=Instagram(settings, http_fetch), wake=asyncio.Event())


def create_app(settings=None, *, start_worker=True, cloud_runtime=None):
    if cloud_runtime is None:
        settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        if cloud_runtime is not None:
            yield
            return
        app.state.runtime = runtime(settings)
        await app.state.runtime.db.initialize()
        worker = asyncio.create_task(run(app.state.runtime)) if start_worker else None
        try:
            yield
        finally:
            if worker:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    app = FastAPI(title="GVK InstaFlow", lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        return JSONResponse({"detail": "Check the supplied fields."}, status_code=422)

    @app.middleware("http")
    async def protect_response(request: Request, call_next):
        try:
            request.state.runtime = (
                cloud_runtime(request.scope["env"]) if cloud_runtime else app.state.runtime
            )
            response = await call_next(request)
        except Exception:
            logger.error("Request processing failed")
            response = JSONResponse({"detail": "Service temporarily unavailable"}, status_code=503)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    if settings is not None:
        app.add_middleware(
            CORSMiddleware, allow_origins=[settings.dashboard], allow_credentials=True,
            allow_methods=["GET", "POST", "PUT"],
            allow_headers=["Content-Type", "X-InstaFlow"],
        )
    app.include_router(webhook.router)
    app.include_router(admin.router)

    @app.get("/health")
    async def health(request: Request):
        async with request.state.runtime.db.transaction() as con:
            await con.execute("SELECT 1 FROM instaflow.accounts LIMIT 1")
        return {"status": "healthy"}

    public = Path(__file__).with_name("dashboard")
    if cloud_runtime is None and public.is_dir():
        app.mount("/", StaticFiles(directory=public, html=True), name="dashboard")

    return app
