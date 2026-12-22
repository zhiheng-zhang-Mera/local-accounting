from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domain.accounting_engine.engine import AccountingError


def error_payload(code: str, message: str, details: object | None = None) -> dict:
    error: dict[str, object] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return {"error": error}


def install_error_handlers(application: FastAPI) -> None:
    """Keep all non-2xx responses on the frozen error envelope."""

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        codes = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        code = codes.get(exc.status_code, f"HTTP_{exc.status_code}")
        return JSONResponse(
            error_payload(code, str(exc.detail)),
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            error_payload(
                "VALIDATION_ERROR",
                "请求参数或请求体不符合接口契约",
                {"errors": jsonable_encoder(exc.errors())},
            ),
            status_code=422,
        )

    @application.exception_handler(AccountingError)
    async def accounting_error_handler(
        request: Request, exc: AccountingError
    ) -> JSONResponse:
        return JSONResponse(
            error_payload(exc.code, exc.message, jsonable_encoder(exc.details) if exc.details is not None else None),
            status_code=exc.status_code,
        )
