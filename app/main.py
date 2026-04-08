from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from app.api.contracts import error_response, should_wrap_api_response
from app.core.settings import get_settings
from app.db.database import init_db
from app.db.mongo import get_mongo_database
from app.routes.api_auth import router as api_auth_router
from app.routes.api_v2 import router as api_v2_router
from app.services.auth import seed_auth_entities


settings = get_settings()
init_db()


def _safe_log_line(text: str) -> None:
    print(str(text).encode("ascii", errors="backslashreplace").decode("ascii"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.mongo_db = get_mongo_database()
    app.state.settings = settings
    seed_auth_entities()
    try:
        yield
    finally:
        return


app = FastAPI(
    title="Vibe Architecture Platform",
    version="4.0.0",
    description="Agentic architecture and home-design platform runtime with project workspaces, reviewer flows, and contractor handoff.",
    lifespan=lifespan,
)

allowed_origins = [
    "http://127.0.0.1:3000",
    "http://localhost:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    if should_wrap_api_response(request.url.path):
        return JSONResponse(status_code=429, content=error_response("Too many requests. Please slow down."))
    return JSONResponse(status_code=429, content={"detail": "Too many requests. Please slow down."})


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if should_wrap_api_response(request.url.path):
        return JSONResponse(status_code=exc.status_code, content=error_response(str(exc.detail)))
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    _safe_log_line(f"[app] unhandled_exception path={request.url.path!r} error={exc!r}")
    if should_wrap_api_response(request.url.path):
        return JSONResponse(status_code=500, content=error_response("Internal server error."))
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


app.include_router(api_auth_router)
app.include_router(api_v2_router)


@app.get("/health")
def healthcheck() -> dict:
    return {
        "status": "ok",
        "environment": settings.environment,
        "debug_mode": settings.debug_mode,
        "runtime": "v2",
    }
