from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


def error_docs(*codes: int) -> dict:
    headers = {401: "WWW-Authenticate", 429: "Retry-After"}
    responses = {}
    for code in codes:
        detail = {"model": ErrorEnvelope, "description": HTTPStatus(code).phrase}
        if code in headers:
            detail["headers"] = {headers[code]: {"schema": {"type": "string"}}}
        responses[code] = detail
    return responses


class AppError(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, headers: dict[str, str] | None = None
    ) -> None:
        self.headers = headers
        self.status = status
        self.code = code
        self.message = message


def unavailable() -> AppError:
    return AppError(503, "DATABASE_UNAVAILABLE", "The service is temporarily unavailable.")


def error_response(request: Request, error: AppError, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": error.code,
                "message": error.message,
                "request_id": request.state.request_id,
            }
        },
        status_code=error.status,
        headers=headers if headers is not None else error.headers,
    )


def register_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def application_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(request, AppError(422, "VALIDATION_ERROR", "Invalid request."))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        status = HTTPStatus._value2member_map_.get(exc.status_code)
        message = status.phrase if status else "Request failed."
        code = status.name if status else f"HTTP_{exc.status_code}"
        return error_response(request, AppError(exc.status_code, code, message), exc.headers)

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        return error_response(
            request, AppError(409, "DATA_CONFLICT", "The request conflicts with existing data.")
        )

    @app.exception_handler(PoolTimeout)
    async def pool_timeout(request: Request, exc: PoolTimeout) -> JSONResponse:
        return error_response(request, unavailable())

    @app.exception_handler(DBAPIError)
    async def database_error(request: Request, exc: DBAPIError) -> JSONResponse:
        if exc.connection_invalidated or isinstance(exc, OperationalError):
            return error_response(request, unavailable())
        raise exc
