"""Saptha AI FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import DatabaseManager, PostgresRepository
from app.routers import admin, auth, health, student
from app.services.ai_engine import GeminiAIEngine
from app.services.storage import S3ObjectStorageService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("saptha.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize PostgreSQL connection pool, schema, S3 storage, and Gemini engine cleanly."""
    settings = get_settings()
    app.state.ai_engine = GeminiAIEngine(settings)

    s3_storage = None
    if settings.has_s3_storage:
        s3_storage = S3ObjectStorageService(
            endpoint_url=settings.aws_endpoint_url_s3,
            region=settings.aws_region,
            access_key_id=settings.aws_access_key_id,
            secret_access_key=settings.aws_secret_access_key,
            bucket_name=settings.s3_bucket_name,
        )
        logger.info("Configured private S3 object storage bucket '%s'.", settings.s3_bucket_name)

    if getattr(app.state, "repo", None) is None:
        if settings.database_url.strip():
            db = DatabaseManager(settings.database_url, settings.srn_regex)
            db.open()
            app.state.db = db
            app.state.repo = PostgresRepository(db, s3_storage=s3_storage)
            logger.info("Connected to PostgreSQL and verified schema.")
        else:
            app.state.db = None
            logger.warning("DATABASE_URL is empty; running without persistent DB connection.")
    yield
    db = getattr(app.state, "db", None)
    if db is not None:
        db.close()


def create_app(custom_repo=None, custom_ai_engine=None) -> FastAPI:
    """Create configured FastAPI instance (supports dependency overrides for tests)."""
    settings = get_settings()
    app = FastAPI(
        title="Saptha AI Backend",
        description="University Intelligence Platform API for Sapthagiri NPS University, Bengaluru",
        version="1.0.0",
        lifespan=lifespan,
    )

    if custom_repo is not None:
        app.state.repo = custom_repo
    if custom_ai_engine is not None:
        app.state.ai_engine = custom_ai_engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred. Please try again."},
        )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(student.router)
    app.include_router(admin.router)
    return app


app = create_app()
