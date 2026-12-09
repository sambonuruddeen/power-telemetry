from contextlib import asynccontextmanager
import logging
from time import perf_counter
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.redis import redis
from app.api.routes import router as api_router
from app.api.websocket import router as ws_router
from app.db.base import Base
from app.db.session import engine
from app.models import entities  # noqa: F401

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Convenience for first boot. Production deployments should run Alembic migrations instead.
    if settings.environment == "development":
        async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    yield
    await redis.aclose()
    await engine.dispose()

app = FastAPI(title=settings.app_name, version="1.0.0", description="Live power-station telemetry ingestion and data API", lifespan=lifespan)

request_log = logging.getLogger("api.performance")
request_log.setLevel(logging.INFO)


@app.middleware("http")
async def record_request_metrics(request, call_next):
    started = perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        request_log.exception(
            "api_request_failed method=%s path=%s duration_ms=%.2f",
            request.method,
            request.url.path,
            (perf_counter() - started) * 1000,
        )
        raise

    route = request.scope.get("route")
    route_template = getattr(route, "path", request.url.path)
    request_log.info(
        "api_request method=%s route=%s status=%s duration_ms=%.2f response_bytes=%s",
        request.method,
        route_template,
        response.status_code,
        (perf_counter() - started) * 1000,
        response.headers.get("content-length", "unknown"),
    )
    return response


app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False, allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["X-API-Key", "Content-Type"])
app.include_router(api_router, prefix=settings.api_v1_prefix)
app.include_router(ws_router, prefix=settings.api_v1_prefix)

@app.get("/")
async def root(): return {"service": settings.app_name, "docs": "/docs", "api": settings.api_v1_prefix}
