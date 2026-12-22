from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import API_VERSION
from app.api.errors import install_error_handlers
from app.api.health import router as health_router
from app.api.routes import router as api_router
from app.config import Settings


def create_app(frontend_dir: Path | None = None) -> FastAPI:
    """Create the Phase 0 application.

    Auto-generated FastAPI docs are deliberately disabled: contracts/openapi.yaml
    is the single source of truth shared with the future Go backend.
    """
    application = FastAPI(
        title="Local Accounting API",
        version=API_VERSION,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )
    install_error_handlers(application)
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(api_router)
    dist = frontend_dir if frontend_dir is not None else Settings.from_env().frontend_dir
    index_file = dist / "index.html"
    if index_file.is_file():
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            application.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @application.get("/", include_in_schema=False, response_model=None)
        def frontend_index() -> FileResponse:
            return FileResponse(index_file, media_type="text/html; charset=utf-8")

    return application


app = create_app()
