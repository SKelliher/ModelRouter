from __future__ import annotations

import hmac
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.datastructures import UploadFile

from .adapters import RequestError
from .config import RouterConfig, load_config
from .routing import ModelRouter, MultipartFile, RequestContext, RoutingError
from .upstream import UpstreamError, UpstreamTransport
from .usage_log import UsageLogger


def _error(message: str, status: int, request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"message": message, "type": "model_router_error", "code": None}},
        headers={"X-Request-ID": request_id},
    )


def create_app(config: RouterConfig | None = None, config_path: str | Path | None = None) -> FastAPI:
    # uvicorn's default logging config leaves the root logger without handlers,
    # which silently drops this app's INFO request logs. Install a handler here
    # so every launch path gets them; basicConfig is a no-op when the
    # root logger already has handlers.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        selected = config or load_config(
            config_path or Path("~/.config/model-router/model_router.yaml")
        )
        transport = UpstreamTransport()
        usage_logger = None
        if selected.usage_log is not None:
            usage_logger = UsageLogger(selected.usage_log.path, selected.usage_log.include_cost)
        app.state.router = ModelRouter(selected, transport, usage_logger)
        app.state.server_config = selected.server
        try:
            yield
        finally:
            await transport.close()

    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex
        expected = getattr(request.app.state, "server_config", None)
        key = expected.api_key if expected else None
        if key and request.url.path != "/healthz":
            supplied = request.headers.get("Authorization", "")
            if not supplied.startswith("Bearer ") or not hmac.compare_digest(
                supplied[7:].encode("utf-8"), key.encode("utf-8")
            ):
                return _error("Invalid router API key", 401, request.state.request_id)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(RequestError)
    @app.exception_handler(RoutingError)
    @app.exception_handler(UpstreamError)
    async def routing_error(request: Request, exc: Exception):
        return _error(str(exc), exc.status_code, request.state.request_id)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/models")
    async def models(request: Request):
        return request.app.state.router.models()

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            return _error("Request body must be valid JSON", 400, request.state.request_id)
        if not isinstance(payload, dict):
            return _error("Request body must be a JSON object", 400, request.state.request_id)
        context = RequestContext(request.state.request_id, request.headers)
        result = await request.app.state.router.chat_completions(payload, context)
        if result.stream is not None:
            return StreamingResponse(
                result.stream,
                status_code=result.status_code,
                headers=dict(result.headers),
                media_type=result.headers.get("content-type"),
            )
        return Response(
            content=result.content or b"",
            status_code=result.status_code,
            headers=dict(result.headers),
            media_type=result.headers.get("content-type"),
        )

    @app.post("/v1/audio/transcriptions")
    async def audio_transcriptions(request: Request):
        content_type = request.headers.get("content-type", "")
        if "multipart/form-data" not in content_type.lower():
            return _error(
                "Request must be multipart/form-data", 400, request.state.request_id
            )
        try:
            form = await request.form()
        except Exception:
            return _error(
                "Request body must be valid multipart/form-data",
                400,
                request.state.request_id,
            )
        try:
            fields: list[tuple[str, str]] = []
            upload: UploadFile | None = None
            for key, value in form.multi_items():
                if isinstance(value, UploadFile):
                    if key == "file":
                        upload = value
                else:
                    fields.append((key, str(value)))
            if upload is None:
                return _error(
                    "Request must include an audio file", 400, request.state.request_id
                )
            file_part = MultipartFile(
                field="file",
                filename=upload.filename or "audio",
                content=await upload.read(),
                content_type=upload.content_type or "application/octet-stream",
            )
        finally:
            await form.close()
        context = RequestContext(request.state.request_id, request.headers)
        result = await request.app.state.router.audio_transcriptions(
            fields, file_part, context
        )
        return Response(
            content=result.content or b"",
            status_code=result.status_code,
            headers=dict(result.headers),
            media_type=result.headers.get("content-type"),
        )

    return app
