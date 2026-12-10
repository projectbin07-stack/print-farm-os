"""FastAPI application factory."""

from __future__ import annotations

import hmac
import logging
import secrets as pysecrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__
from ..config import Settings
from ..db import Database, migrate
from ..live.hub import ConnectionFactory, LiveHub
from ..live.trust import TrustStore
from ..secrets import SecretStore, make_secret_store
from ..services import ServiceError
from .diagnostics_routes import router as diagnostics_router
from .routes import router

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent.parent / "web" / "static"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@dataclass
class AppState:
    settings: Settings
    db: Database
    secrets: SecretStore
    trust: TrustStore
    hub: LiveHub
    api_token: str | None
    ssdp_port: int


def load_or_create_token(settings: Settings) -> str:
    path = settings.data_dir / "api-token"
    if path.exists():
        return path.read_text(encoding="ascii").strip()
    token = pysecrets.token_urlsafe(32)
    path.write_text(token + "\n", encoding="ascii")
    return token


def create_app(
    settings: Settings | None = None,
    *,
    secrets: SecretStore | None = None,
    connection_factory: ConnectionFactory | None = None,
    ssdp_port: int = 2021,
) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()
    db = Database(settings.db_url)
    migrate(db, backup_dir=settings.backup_dir)
    store = secrets or make_secret_store(settings.secret_backend)
    trust = TrustStore(settings.trust_dir)
    hub_kwargs: dict[str, Any] = {}
    if connection_factory is not None:
        hub_kwargs["connection_factory"] = connection_factory
    hub = LiveHub(db, store, trust, **hub_kwargs)
    local_only = settings.host in LOOPBACK
    token = None if local_only else load_or_create_token(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await hub.start(connect=settings.connect_printers)
        log.info("Print Farm OS %s ready (data in %s)", __version__, settings.data_dir)
        try:
            yield
        finally:
            await hub.stop()
            db.dispose()

    app = FastAPI(
        title="Print Farm OS",
        version=__version__,
        description="Local-first print farm management. All endpoints are under /api/v1.",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.pfos = AppState(settings, db, store, trust, hub, token, ssdp_port)

    if local_only:
        # Blocks DNS-rebinding: a web page cannot reach the API through a hostile hostname.
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"]
        )
    else:

        @app.middleware("http")
        async def require_token(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            if request.url.path.startswith("/api/"):
                given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                given = given or request.cookies.get("pfos_token", "")
                if not (given and token and hmac.compare_digest(given, token)):
                    return JSONResponse({"detail": "missing or wrong API token"}, status_code=401)
            response = await call_next(request)
            query_token = request.query_params.get("token")
            if query_token and token and hmac.compare_digest(query_token, token):
                response.set_cookie("pfos_token", token, httponly=True, samesite="strict")
            return response

    @app.exception_handler(ServiceError)
    async def service_error(_r: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_r: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            f"{'.'.join(str(p) for p in e['loc'] if p != 'body')}: {e['msg']}" for e in exc.errors()
        ]
        return JSONResponse(
            {"detail": "; ".join(problems), "errors": exc.errors()}, status_code=422
        )

    app.include_router(router)
    app.include_router(diagnostics_router)

    index = STATIC / "index.html"
    if (STATIC / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse({"detail": "not found"}, status_code=404)
        candidate = (STATIC / path).resolve()
        if path and candidate.is_file() and STATIC in candidate.parents:
            return FileResponse(candidate)
        if index.exists():
            return FileResponse(index)
        return JSONResponse(
            {
                "detail": "the web interface is not built; run `npm run build` in frontend/ "
                "or use the API at /api/docs"
            },
            status_code=404,
        )

    return app
