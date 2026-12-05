"""Limit actual ASGI request bytes, not just Content-Length."""
from __future__ import annotations

import re

from fastapi import HTTPException, Request
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .api_dependencies import get_settings
from .api_errors import error_response

_JSON_LIMIT = 8 * 1024 * 1024
_AUTH_LIMIT = 16 * 1024
_PROJECT_UPLOAD = re.compile(
    r"^/api/projects/[0-9a-fA-F-]{36}/(source(?:/diff)?|waves/stage"
    r"|survey-schema|questionnaire|weights/targets-import)$",
)


def _body_limit(path: str, method: str, content_type: str) -> int:
    if path.startswith(("/api/auth/", "/api/admin/", "/api/demo-requests")):
        return _AUTH_LIMIT
    if content_type != "multipart/form-data" or method not in {"POST", "PUT"}:
        return _JSON_LIMIT
    if path in {"/api/imports", "/api/projects"}:
        limit = get_settings().max_upload_bytes
    elif path == "/api/survey-programming":
        limit = 30 * 1024 * 1024
    elif match := _PROJECT_UPLOAD.fullmatch(path):
        category = match[1]
        if category in {"questionnaire", "survey-schema", "weights/targets-import"}:
            limit = 30 * 1024 * 1024
        else:
            limit = get_settings().max_upload_bytes
    else:
        return _JSON_LIMIT
    return limit + 1024 * 1024


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        headers = Headers(scope=scope)
        content_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        limit = _body_limit(path, scope["method"], content_type)
        size = headers.get("content-length", "")
        if size.isascii() and size.isdecimal() and (
            len(size) > 12 or int(size) > limit
        ):
            response = error_response(
                Request(scope), status_code=413, error_code="PAYLOAD_TOO_LARGE",
                detail="Запрос больше допустимого размера.",
            )
            await response(scope, receive, send)
            return

        consumed = 0

        async def bounded_receive() -> Message:
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > limit:
                    raise HTTPException(
                        status_code=413, detail="Запрос больше допустимого размера.",
                    )
            return message

        await self.app(scope, bounded_receive, send)
