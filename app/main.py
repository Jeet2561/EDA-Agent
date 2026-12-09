"""FastAPI entry point."""

from __future__ import annotations

import os

# Vercel functions are read-only apart from /tmp. Matplotlib needs a writable
# cache directory before it is imported.
if os.getenv("VERCEL"):
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agent.graph import EDAAgent
from app.api import router
from app.config import Settings, settings
from app.store import DatasetNotFound, DatasetStore, UploadError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
DEMO_DATASET = Path(__file__).resolve().parents[1] / "sample_data" / "ecommerce_customers.csv"


def create_app(config: Settings | None = None) -> FastAPI:
    app_settings = config or settings

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        app_settings.datasets_dir.mkdir(parents=True, exist_ok=True)
        store = DatasetStore(app_settings.datasets_dir, demo_source=DEMO_DATASET)
        agent = EDAAgent(store, app_settings)

        application.state.store = store
        application.state.agent = agent
        application.state.settings = app_settings

        logger.info(
            "EDA Agent started | data=%s | gemini=%s",
            app_settings.datasets_dir.resolve(),
            app_settings.gemini_enabled,
        )
        yield

    app = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description=(
            "Upload a dataset, inspect its profile, and ask analysis questions. "
            "LangGraph plans the work, runs pandas code in a separate process, "
            "and turns the result into a short explanation."
        ),
        lifespan=lifespan,
    )

    @app.exception_handler(DatasetNotFound)
    async def not_found_handler(request: Request, exc: DatasetNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(UploadError)
    async def upload_handler(request: Request, exc: UploadError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(router)

    if FRONTEND.exists():
        app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(FRONTEND / "index.html")

    @app.get("/api", include_in_schema=False)
    def api_root() -> dict[str, str]:
        return {"docs": "/docs", "health": "/api/health"}

    return app


app = create_app()
