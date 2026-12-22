from __future__ import annotations

from fastapi import FastAPI

from app import API_VERSION
from app.api.errors import install_error_handlers
from app.api.health import router as health_router


def create_app() -> FastAPI:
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
    return application


app = create_app()
