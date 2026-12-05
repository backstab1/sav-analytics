from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import re
import time
from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from . import metrics
from .api_dependencies import get_repository, get_settings
from .api_errors import REQUEST_ID_HEADER, error_response, http_error_code, request_id_from
from .auth.middleware import security_middleware
from .auth.routes import admin as admin_router
from .auth.routes import router as auth_router
from .body_limits import BodyLimitMiddleware
from .configuration_revision import (
    ConfigurationConflictError,
    bind_expected_revision,
    reset_expected_revision,
)
from .core.not_applicable import NotApplicableConfirmationRequired
from .core.preflight import PreflightBlockedError
from .core.weight_validation import WeightNotUsableError
from .logging_setup import configure_logging
from .project_models import InvalidStoredProjectError
from .routers import (
    ai,
    analysis,
    assistant,
    autoreport,
    banners,
    codeframes,
    data_rows,
    demo_requests,
    filters,
    formulas,
    imports,
    projects,
    questions,
    recodings,
    report_books,
    report_settings,
    reports,
    survey_programming,
    table_reports,
    tables,
    waves,
    weights,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging(get_settings())
    cleanup = asyncio.create_task(expire_public_intake_data())
    try:
        yield
    finally:
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup


async def expire_public_intake_data() -> None:
    while True:
        await asyncio.sleep(900)
        try:
            await asyncio.to_thread(survey_programming.purge_expired, get_settings())
        except Exception:  # noqa: BLE001
            logger.exception("Survey draft cleanup failed")
        try:
            await asyncio.to_thread(demo_requests.purge_expired, get_settings())
        except Exception:  # noqa: BLE001
            logger.exception("Demo request cleanup failed")


app = FastAPI(title="sav-analytics API", version="0.1.0", lifespan=lifespan)
logger = logging.getLogger(__name__)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

# Добавленный раньше middleware оказывается внутри: проверка доступа идёт
# после того, как `request_context` присвоил запросу идентификатор.
app.add_middleware(BodyLimitMiddleware)
app.middleware("http")(security_middleware)


@app.middleware("http")
async def request_context(request: Request, call_next):
    supplied_request_id = request.headers.get(REQUEST_ID_HEADER)
    request.state.request_id = (
        supplied_request_id
        if supplied_request_id and _REQUEST_ID_PATTERN.fullmatch(supplied_request_id)
        else str(uuid4())
    )
    raw_revision = request.headers.get("If-Match")
    if raw_revision is None:
        expected_revision = None
    else:
        normalized = raw_revision.strip().strip('"')
        try:
            expected_revision = int(normalized)
        except ValueError:
            return error_response(
                request,
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="INVALID_CONFIGURATION_REVISION",
                detail="Заголовок If-Match должен содержать номер ревизии.",
            )
        if expected_revision < 1:
            return error_response(
                request,
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="INVALID_CONFIGURATION_REVISION",
                detail="Номер ревизии должен быть положительным.",
            )
    token = bind_expected_revision(expected_revision)
    started = time.perf_counter()
    try:
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 — no raw exception reaches an access logger
            response = await unexpected_error_handler(request, exc)
        response.headers[REQUEST_ID_HEADER] = request_id_from(request)
        if request.url.path.startswith("/api/"):
            metrics.observe_request(
                request.method, response.status_code, time.perf_counter() - started
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        reset_expected_revision(token)


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return error_response(
        request,
        status_code=exc.status_code,
        error_code=http_error_code(exc.status_code),
        detail=exc.detail,
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def request_validation_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return error_response(
        request,
        status_code=422,
        error_code="REQUEST_VALIDATION_FAILED",
        detail=jsonable_encoder([
            {
                "type": entry["type"],
                "loc": [
                    piece if not isinstance(piece, str) or len(piece) < 80 else "field"
                    for piece in entry["loc"]
                ],
                "msg": (
                    "Проверьте поле."
                    if request.url.path.startswith(("/api/auth/", "/api/admin/"))
                    else "Проверьте поле." if entry["type"] == "value_error" else entry["msg"]
                ),
            }
            for entry in exc.errors()
        ]),
    )


@app.exception_handler(ConfigurationConflictError)
async def configuration_conflict_handler(
    request: Request, exc: ConfigurationConflictError
) -> JSONResponse:
    return error_response(
        request,
        status_code=status.HTTP_409_CONFLICT,
        error_code="CONFIGURATION_CONFLICT",
        detail=str(exc),
    )


@app.exception_handler(PreflightBlockedError)
async def preflight_blocked_handler(
    request: Request, exc: PreflightBlockedError
) -> JSONResponse:
    return error_response(
        request,
        status_code=422,
        error_code="REPORT_PREFLIGHT_FAILED",
        detail=str(exc),
    )


@app.exception_handler(NotApplicableConfirmationRequired)
async def not_applicable_confirmation_handler(
    request: Request, exc: NotApplicableConfirmationRequired
) -> JSONResponse:
    return error_response(
        request,
        status_code=422,
        error_code="NOT_APPLICABLE_CONFIRMATION_REQUIRED",
        detail=str(exc),
    )


@app.exception_handler(WeightNotUsableError)
async def weight_not_usable_handler(
    request: Request, exc: WeightNotUsableError
) -> JSONResponse:
    # Код первой проблемы уходит в `error_code`: `requirements.md` §8 требует
    # отличать непригодный вес от прочих отказов конфигурации, а интерфейсу
    # по нему решать, куда вести аналитика.
    return error_response(
        request,
        status_code=422,
        error_code=exc.code,
        detail=str(exc),
    )


@app.exception_handler(InvalidStoredProjectError)
async def invalid_project_handler(
    request: Request, exc: InvalidStoredProjectError
) -> JSONResponse:
    _log_safe_failure("Invalid stored project", request, exc)
    return error_response(
        request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code="PROJECT_DATA_INVALID",
        detail="Сохранённая конфигурация проекта повреждена.",
    )


def _log_safe_failure(event: str, request: Request, exc: Exception) -> None:
    route = getattr(request.scope.get("route"), "path", "unknown")
    logger.error(
        "%s: %s (%s)", event, route, type(exc).__name__,
        extra={"request_id": request_id_from(request)},
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    _log_safe_failure("Unexpected API error", request, exc)
    return error_response(
        request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code="INTERNAL_ERROR",
        detail=(
            "Не удалось выполнить запрос из-за внутренней ошибки. "
            "Сообщите идентификатор запроса администратору."
        ),
    )


@app.get("/api/health", tags=["health"])
def health() -> dict[str, str]:
    """Процесс жив и отвечает — для restart policy контейнера."""
    return {"status": "ok"}


@app.get("/metrics", tags=["health"], include_in_schema=False)
def prometheus_metrics(request: Request) -> PlainTextResponse:
    settings = get_settings()
    expected = settings.metrics_token.get_secret_value() if settings.metrics_token else None
    supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if expected:
        allowed = hmac.compare_digest(expected, supplied)
    else:
        host = request.client.host if request.client else ""
        try:
            allowed = ipaddress.ip_address(host).is_loopback
        except ValueError:
            allowed = host == "testclient"
    if not allowed:
        return PlainTextResponse("forbidden", status_code=403)
    from .db import get_engine

    engine = get_engine(settings.resolved_database_url, migrate=settings.auto_migrate)
    return PlainTextResponse(
        metrics.render(engine, settings.data_dir),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/api/ready", tags=["health"])
def ready() -> JSONResponse:
    """Готов принимать запросы: база отвечает и на последней миграции,
    том данных доступен на запись — для балансировщика и развёртывания."""
    from .readiness import readiness

    report = readiness(get_settings())
    return JSONResponse(report, status_code=200 if report["ready"] else 503)


for router in (
    auth_router,
    admin_router,
    projects.router,
    imports.router,
    analysis.router,
    codeframes.router,
    data_rows.router,
    questions.router,
    recodings.router,
    formulas.router,
    banners.router,
    filters.router,
    weights.router,
    report_settings.router,
    reports.router,
    report_books.router,
    table_reports.router,
    tables.router,
    assistant.router,
    ai.router,
    autoreport.router,
    waves.router,
    demo_requests.router,
    survey_programming.router,
):
    app.include_router(router)


static_dir = Path(__file__).parent / "static"
if static_dir.is_dir():
    from fastapi.staticfiles import StaticFiles

    class DevelopmentStaticFiles(StaticFiles):
        async def get_response(
            self, path: str, scope: MutableMapping[str, Any]
        ) -> Response:
            response = await super().get_response(path, scope)
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
            return response

    app.mount("/", DevelopmentStaticFiles(directory=static_dir, html=True), name="frontend")


__all__ = ["app", "get_repository", "get_settings"]
