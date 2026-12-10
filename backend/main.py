import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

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


def create_app(settings=None, *, start_worker=True):
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        app.state.db = Database(settings.database_url)
        app.state.db.pool.open()
        try:
            app.state.db.initialize()
            app.state.instagram = Instagram(settings)
            app.state.wake = threading.Event()
            stop = threading.Event()
            worker = threading.Thread(target=run, args=(app.state, stop), daemon=True)
            if start_worker:
                worker.start()
            try:
                yield
            finally:
                if start_worker:
                    stop.set()
                    app.state.wake.set()
                    worker.join(20)
        finally:
            app.state.db.pool.close()

    app = FastAPI(title="GVK InstaFlow", lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)
    app.state.settings = settings

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        return JSONResponse({"detail": "Check the supplied fields."}, status_code=422)

    @app.middleware("http")
    async def protect_response(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception:
            logger.error("Request processing failed")
            response = JSONResponse({"detail": "Service temporarily unavailable"}, status_code=503)
        if request.url.path.startswith(("/api/", "/oauth/", "/webhook", "/health")):
            response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    app.add_middleware(
        CORSMiddleware, allow_origins=[settings.dashboard], allow_credentials=True,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "X-InstaFlow"],
    )
    app.include_router(webhook.router)
    app.include_router(admin.router)

    @app.get("/health")
    def health(request: Request):
        with request.app.state.db.transaction() as con:
            con.execute("SELECT 1 FROM instaflow.accounts LIMIT 1")
        return {"status": "healthy"}

    public = Path(__file__).with_name("dashboard")
    if public.is_dir():
        app.mount("/", StaticFiles(directory=public, html=True), name="dashboard")

    return app
