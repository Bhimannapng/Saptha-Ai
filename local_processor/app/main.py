"""Saptha AI Secure Local Processor FastAPI App (127.0.0.1:8765 only)."""

from __future__ import annotations

import logging
import os
import platform
import shutil
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import init_or_load_pairing_token, get_local_settings
from app.extractor import LocalParseError, LocalValidationError, process_document_locally
from app.ollama_helper import check_ollama_status
from app.security import LocalAdminIdentity, require_local_admin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("saptha.local.main")


class StrictOriginAndPNAMiddleware:
    """Handle Chrome Private Network Access preflight cleanly while enforcing strict Origin allowlist."""

    def __init__(self, app: ASGIApp, allowed_origins: list[str]) -> None:
        self.app = app
        self.allowed_origins = set(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_raw = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        origin = headers_raw.get("origin", "")
        method = scope.get("method", "GET")
        pna_req = headers_raw.get("access-control-request-private-network", "").lower() == "true"

        is_allowed_origin = bool(origin and origin in self.allowed_origins)

        if method == "OPTIONS":
            resp_headers: list[tuple[bytes, bytes]] = [(b"vary", b"Origin, Access-Control-Request-Private-Network")]
            if is_allowed_origin:
                resp_headers.extend([
                    (b"access-control-allow-origin", origin.encode("latin-1")),
                    (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                    (b"access-control-allow-headers", b"Authorization, Content-Type, X-Local-Pairing-Token"),
                    (b"access-control-max-age", b"600"),
                ])
                if pna_req:
                    resp_headers.append((b"access-control-allow-private-network", b"true"))
            await send({"type": "http.response.start", "status": 204 if is_allowed_origin else 403, "headers": resp_headers})
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start" and is_allowed_origin:
                hdrs = list(message.get("headers", []))
                hdrs.append((b"access-control-allow-origin", origin.encode("latin-1")))
                hdrs.append((b"vary", b"Origin"))
                if pna_req:
                    hdrs.append((b"access-control-allow-private-network", b"true"))
                message = {**message, "headers": hdrs}
            await send(message)

        await self.app(scope, receive, send_wrapper)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_local_settings()
    if not getattr(app.state, "pairing_token", None):
        token = init_or_load_pairing_token(settings.pairing_token)
        app.state.pairing_token = token
        print("\n" + "=" * 68)
        print("SAPTHA AI LOCAL PROCESSOR RUNNING (Loopback 127.0.0.1 ONLY)")
        print(f"Endpoint       : http://{settings.host}:{settings.port}")
        print(f"Allowed Admin  : {', '.join(sorted(settings.admin_emails))}")
        print(f"Pairing Token  : {token}")
        print(f"Tesseract CLI  : {shutil.which('tesseract') or 'Not installed'}")
        print(f"Apple Vision   : {'Enabled' if platform.system() == 'Darwin' else 'Non-macOS'}")
        print("=" * 68 + "\n", flush=True)
    yield


def create_local_app(custom_pairing_token: str | None = None) -> FastAPI:
    settings = get_local_settings()
    app = FastAPI(
        title="Saptha AI Local Processor",
        version="1.0.0",
        lifespan=lifespan,
    )
    if custom_pairing_token is not None:
        app.state.pairing_token = custom_pairing_token

    app.add_middleware(StrictOriginAndPNAMiddleware, allowed_origins=settings.cors_origins)

    @app.get("/local/health")
    def local_health(request: Request) -> dict:
        """Minimal unprivileged health check telling Admin UI whether local daemon is running."""
        return {
            "running": True,
            "service": "saptha-local-processor",
            "host": settings.host,
            "port": settings.port,
            "machine": platform.machine(),
            "ocr": {
                "apple_vision_available": platform.system() == "Darwin",
                "tesseract_path": bool(shutil.which("tesseract")),
            },
            "ollama": check_ollama_status(settings),
        }

    @app.post("/local/verify")
    def verify_pairing(admin: LocalAdminIdentity = Depends(require_local_admin)) -> dict:
        """Verify BOTH Firebase Admin identity AND ephemeral pairing token."""
        return {
            "paired": True,
            "admin_email": admin.email,
            "ocr_apple_vision": platform.system() == "Darwin",
            "ocr_tesseract": bool(shutil.which("tesseract")),
            "ollama": check_ollama_status(settings),
        }

    @app.post("/local/process")
    async def process_uploaded_document(
        file: UploadFile = File(...),
        doc_category: str = Form(default="auto"),
        title: str = Form(default=""),
        description: str | None = Form(default=None),
        branch_hint: str | None = Form(default=None),
        semester_hint: int | None = Form(default=None),
        section_hint: str | None = Form(default=None),
        exam_name_hint: str | None = Form(default=None),
        _admin: LocalAdminIdentity = Depends(require_local_admin),
    ) -> JSONResponse:
        """Extract text, tables, OCR, and structured records locally in RAM without saving copies on Mac."""
        raw_bytes = await file.read()
        clean_title = " ".join((title or file.filename or "Uploaded Document").split())
        try:
            result = process_document_locally(
                filename=file.filename or "upload",
                title=clean_title,
                data=raw_bytes,
                requested_category=doc_category,
                settings=settings,
                description=description,
                branch_hint=branch_hint,
                semester_hint=semester_hint,
                section_hint=section_hint,
                exam_name_hint=exam_name_hint,
            )
            return JSONResponse(status_code=200, content=result)
        except LocalValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except LocalParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app


app = create_local_app()
