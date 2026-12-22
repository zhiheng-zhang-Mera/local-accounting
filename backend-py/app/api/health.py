from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app import API_VERSION, SCHEMA_VERSION, SERVICE_NAME

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["local-accounting"] = "local-accounting"
    api_version: str = API_VERSION
    schema_version: str = SCHEMA_VERSION


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse()
