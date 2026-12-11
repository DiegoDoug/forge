from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("forge.errors")


class AppError(Exception):
    """Base class for domain errors; carries an HTTP status and a machine-readable code."""

    def __init__(self, message: str, *, status_code: int = status.HTTP_400_BAD_REQUEST, code: str = "app_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found"):
        super().__init__(message, status_code=status.HTTP_404_NOT_FOUND, code="not_found")


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Authentication required"):
        super().__init__(message, status_code=status.HTTP_401_UNAUTHORIZED, code="unauthorized")


class ForbiddenError(AppError):
    """Authenticated, but lacking a required permission/scope - distinct from
    UnauthorizedError (no/invalid credential at all). First used by Phase 11's
    MCP scope enforcement (app/mcp/auth.py::require_scope)."""

    def __init__(self, message: str = "Insufficient permissions"):
        super().__init__(message, status_code=status.HTTP_403_FORBIDDEN, code="forbidden")


class ConflictError(AppError):
    def __init__(self, message: str = "Conflict"):
        super().__init__(message, status_code=status.HTTP_409_CONFLICT, code="conflict")


def _envelope(*, code: str, message: str, details: object | None = None) -> dict:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(code=exc.code, message=exc.message, details=getattr(exc, "details", None)),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(code="http_error", message=str(exc.detail)),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Pydantic's per-error `ctx` dict can carry the raw exception instance
        # (e.g. from a `raise ValueError(...)` inside a field/model validator),
        # which plain `json.dumps` (Starlette's JSONResponse.render) can't
        # serialize. jsonable_encoder converts it to a JSON-safe shape first.
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_envelope(
                code="validation_error",
                message="Invalid request",
                details=jsonable_encoder([_without_query_input(error) for error in exc.errors()]),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception while processing request")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_envelope(code="internal_error", message="An unexpected error occurred"),
        )


def _without_query_input(error: dict) -> dict:
    """Drops the echoed value from a query-parameter validation error.

    A search field sends what the user typed or pasted as `?q=`, which can be a
    token; a 422 body must not hand it back (and it would reach any log that
    records response bodies). Body and path errors keep their `input`.
    """
    loc = error.get("loc") or ()
    if loc and loc[0] == "query":
        return {key: value for key, value in error.items() if key != "input"}
    return error
