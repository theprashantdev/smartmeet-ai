import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
import re
from typing import Any, AsyncIterator, Optional
from urllib.parse import unquote

from sqlalchemy import Engine, desc, func, select
from sqlalchemy.orm import Session
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings, settings as default_settings
from app.core.errors import (
    BadRequestError,
    ConcurrencyLimitError,
    NotFoundError,
    ProcessingTimeoutError,
    SmartMeetError,
    UploadTooLargeError,
)
from app.core.logging import configure_logging, get_logger
from app.core.security import enforce_access
from app.db.models import Meeting
from app.db.session import create_sqlite_engine, init_db
from app.samples import get_sample_by_id, list_sample_fixtures
from app.services.emailer import (
    EmailDeliveryResult,
    SmtpFactory,
    parse_and_validate_emails,
    send_summary_email,
)
from app.services.extractor import (
    ExtractionProvider,
    build_extraction_provider,
)
from app.services.media import (
    SUPPORTED_FORMATS,
    cleanup_temp_file,
    save_validated_upload,
)
from app.services.transcriber import (
    TranscriptionProvider,
    build_transcription_provider,
)

SERVICE_VERSION = "2.0.0"
MULTIPART_OVERHEAD_BYTES = 256 * 1024
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
logger = get_logger("api")


def _resolve_static_file(dist_root: Path, raw_path: str) -> Optional[Path]:
    """Safely resolve a static asset or SPA fallback path strictly within dist_root."""
    if not dist_root.is_dir():
        return None
    try:
        root_resolved = dist_root.resolve(strict=True)
    except OSError:
        return None

    decoded = unquote(raw_path or "")
    if "\x00" in decoded or "\\" in decoded:
        return None

    rel = decoded.lstrip("/")
    if rel.startswith("api/") or rel == "api":
        return None

    parts = [p for p in rel.split("/") if p]
    if any(p in {".", ".."} or p.startswith(".") for p in parts):
        return None

    if rel == "":
        index_file = (root_resolved / "index.html").resolve(strict=False)
        if index_file.is_relative_to(root_resolved) and index_file.is_file():
            return index_file
        return None

    candidate = (root_resolved / "/".join(parts)).resolve(strict=False)
    if not candidate.is_relative_to(root_resolved):
        return None

    if candidate.is_file():
        return candidate

    # Missing assets or dotted paths must return 404 instead of SPA fallback.
    if parts[0] == "assets" or "." in parts[-1]:
        return None

    index_file = (root_resolved / "index.html").resolve(strict=False)
    if index_file.is_relative_to(root_resolved) and index_file.is_file():
        return index_file
    return None


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def _send(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"cache-control", b"no-store"),
                        (b"referrer-policy", b"no-referrer"),
                    ]
                )
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, _send)


def _error_response(exc: SmartMeetError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.error_code, "detail": exc.public_detail},
        headers=headers,
    )


def _parse_bool_field(raw: Any) -> bool:
    if raw is None:
        return False
    val = str(raw).strip().lower()
    if val in {"", "0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    raise BadRequestError("send_email must be a boolean value ('true' or 'false').")


def _serialize_meeting(m: Meeting, *, include_transcript: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "meeting_id": m.id,
        "id": m.id,
        "filename": m.filename,
        "audio_sha256": m.audio_sha256,
        "audio_size_bytes": m.audio_size_bytes,
        "audio_format": m.audio_format,
        "duration_seconds": m.duration_seconds,
        "summary": m.summary,
        "action_items": m.action_items,
        "decisions": m.decisions,
        "open_questions": m.open_questions,
        "transcript_coverage": m.transcript_coverage,
        "transcription_mode": m.transcription_mode,
        "extraction_mode": m.extraction_mode,
        "demo_mode": m.demo_mode,
        "model_used": m.model_used,
        "email": {
            "requested": m.email_requested,
            "status": m.email_status,
            "recipients": m.email_recipients,
            "error": m.email_error,
        },
        "created_at": m.created_at,
    }
    if include_transcript:
        data["transcript"] = m.transcript
    return data


def _build_openapi() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "SmartMeet AI",
            "version": SERVICE_VERSION,
            "description": (
                "Full-stack meeting intelligence API with bounded audio validation, "
                "temporary-file cleanup, SHA-256-bound offline sample fixtures, "
                "strictly validated extraction output, transcript coverage disclosure, "
                "and explicit opt-in HTML-escaped email delivery."
            ),
        },
        "paths": {
            "/health": {"get": {"summary": "Service status and limits"}},
            "/api/samples": {"get": {"summary": "List bundled synthetic sample meetings"}},
            "/api/samples/{sample_id}/audio": {
                "get": {"summary": "Download bundled sample WAV audio"}
            },
            "/api/meetings/process": {
                "post": {"summary": "Upload audio (multipart) and process meeting intelligence"}
            },
            "/api/meetings/": {"get": {"summary": "List persisted meetings (paginated)"}},
            "/api/meetings/{meeting_id}": {
                "get": {"summary": "Retrieve a single meeting record"},
                "delete": {"summary": "Delete a persisted meeting record"},
            },
        },
    }


def _save_meeting(engine: Engine, meeting: Meeting) -> Meeting:
    with Session(engine) as session:
        session.add(meeting)
        session.commit()
        session.refresh(meeting)
        return meeting


def _update_email_outcome(
    engine: Engine,
    meeting_id: str,
    result: EmailDeliveryResult,
) -> Meeting:
    with Session(engine) as session:
        record = session.get(Meeting, meeting_id)
        if record is None:
            raise NotFoundError()
        record.email_status = result.status
        record.email_recipients = result.recipients
        record.email_error = result.reason if result.status in {"failed", "skipped"} else None
        session.commit()
        session.refresh(record)
        return record


def _list_meetings_db(
    engine: Engine, limit: int, offset: int
) -> tuple[list[Meeting], int]:
    with Session(engine) as session:
        total = int(session.execute(select(func.count()).select_from(Meeting)).scalar_one())
        rows = (
            session.execute(
                select(Meeting).order_by(desc(Meeting.created_at)).limit(limit).offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total


def _get_meeting_db(engine: Engine, meeting_id: str) -> Optional[Meeting]:
    with Session(engine) as session:
        return session.get(Meeting, meeting_id)


def _delete_meeting_db(engine: Engine, meeting_id: str) -> bool:
    with Session(engine) as session:
        record = session.get(Meeting, meeting_id)
        if record is None:
            return False
        session.delete(record)
        session.commit()
        return True


def create_app(
    cfg: Optional[Settings] = None,
    *,
    engine: Optional[Engine] = None,
    transcription_provider: Optional[TranscriptionProvider] = None,
    extraction_provider: Optional[ExtractionProvider] = None,
    smtp_factory: Optional[SmtpFactory] = None,
) -> Starlette:
    active_cfg = cfg if cfg is not None else default_settings
    active_cfg.validate()
    configure_logging(active_cfg.log_level)

    owns_engine = engine is None
    active_engine = engine if engine is not None else create_sqlite_engine(active_cfg.database_url)
    active_transcriber = (
        transcription_provider
        if transcription_provider is not None
        else build_transcription_provider(active_cfg.provider_mode)
    )
    active_extractor = (
        extraction_provider
        if extraction_provider is not None
        else build_extraction_provider(active_cfg)
    )
    active_jobs = 0

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        init_db(active_engine)
        yield
        if owns_engine:
            active_engine.dispose()

    async def handle_smartmeet_error(_request: Request, exc: Exception) -> Response:
        assert isinstance(exc, SmartMeetError)
        return _error_response(exc)

    async def handle_unexpected_error(_request: Request, exc: Exception) -> Response:
        logger.error("unhandled_error", extra={"fields": {"error_type": type(exc).__name__}})
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "detail": "An unexpected error occurred."},
        )

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "service": "smartmeet-ai",
                "version": SERVICE_VERSION,
                "provider_mode": active_cfg.provider_mode,
                "demo_mode": active_cfg.demo_mode and active_cfg.provider_mode == "offline_demo",
                "auth_required": active_cfg.auth_required(),
                "email_configured": active_cfg.email_delivery_allowed(),
                "max_upload_bytes": active_cfg.max_upload_bytes,
                "max_transcript_chars": active_cfg.max_transcript_chars,
                "supported_formats": sorted(SUPPORTED_FORMATS.keys()),
                "store_transcript": active_cfg.store_transcript,
            }
        )

    async def openapi_json(_request: Request) -> JSONResponse:
        return JSONResponse(_build_openapi())

    async def list_samples(request: Request) -> JSONResponse:
        enforce_access(request, active_cfg)
        items = [
            {
                "id": f.id,
                "title": f.title,
                "filename": f.filename,
                "content_type": f.content_type,
                "duration_seconds": f.duration_seconds,
                "size_bytes": f.file_path.stat().st_size,
                "sha256": f.sha256,
                "description": f.description,
                "audio_url": f"/api/samples/{f.id}/audio",
            }
            for f in list_sample_fixtures()
        ]
        return JSONResponse({"items": items})

    async def sample_audio(request: Request) -> Response:
        enforce_access(request, active_cfg)
        sample_id = request.path_params["sample_id"]
        fixture = get_sample_by_id(sample_id)
        if fixture is None:
            raise NotFoundError("Sample meeting fixture not found.")
        return FileResponse(
            path=str(fixture.file_path),
            media_type=fixture.content_type,
            filename=fixture.filename,
        )

    async def process_meeting(request: Request) -> JSONResponse:
        nonlocal active_jobs
        enforce_access(request, active_cfg)

        max_request_bytes = active_cfg.max_upload_bytes + MULTIPART_OVERHEAD_BYTES
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError as exc:
                raise BadRequestError("Invalid Content-Length header.") from exc
            if declared < 0:
                raise BadRequestError("Invalid Content-Length header.")
            if declared > max_request_bytes:
                raise UploadTooLargeError(
                    f"Uploaded request exceeds maximum size of {active_cfg.max_upload_bytes} bytes."
                )

        if active_jobs >= active_cfg.max_concurrent_jobs:
            raise ConcurrencyLimitError()

        active_jobs += 1
        saved = None
        upload_obj: Optional[UploadFile] = None
        form: Optional[FormData] = None
        bytes_seen = 0

        async def bounded_receive() -> Message:
            nonlocal bytes_seen
            message = await request.receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                bytes_seen += len(chunk)
                if bytes_seen > max_request_bytes:
                    raise UploadTooLargeError(
                        "Uploaded request exceeds maximum size of "
                        f"{active_cfg.max_upload_bytes} bytes."
                    )
            return message

        bounded_request = Request(request.scope, bounded_receive)
        try:
            try:
                form = await bounded_request.form(max_files=1, max_fields=10)
            except SmartMeetError:
                raise
            except ClientDisconnect as exc:
                raise BadRequestError("Upload was interrupted before completion.") from exc
            except Exception as exc:
                raise BadRequestError("Request must be valid multipart/form-data.") from exc

            audio_field = form.get("audio")
            if not isinstance(audio_field, UploadFile):
                raise BadRequestError("Multipart field 'audio' containing a file is required.")
            upload_obj = audio_field

            raw_emails = str(form.get("attendee_emails") or "")
            send_requested = _parse_bool_field(form.get("send_email"))
            try:
                recipients = parse_and_validate_emails(raw_emails)
            except ValueError as exc:
                raise BadRequestError(str(exc), error_code="invalid_email") from exc

            saved = await save_validated_upload(upload_obj, active_cfg.max_upload_bytes)

            try:
                tx_result, ext_result = await asyncio.wait_for(
                    _run_pipeline(
                        active_transcriber,
                        active_extractor,
                        saved,
                    ),
                    timeout=active_cfg.processing_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise ProcessingTimeoutError() from exc

            meeting = Meeting(
                filename=saved.display_filename,
                audio_sha256=saved.sha256,
                audio_size_bytes=saved.size_bytes,
                audio_format=saved.audio_format,
                duration_seconds=saved.duration_seconds,
                transcript=tx_result.transcript if active_cfg.store_transcript else None,
                transcript_coverage=asdict(ext_result.coverage),
                summary=ext_result.intelligence.summary,
                action_items=[item.dict() for item in ext_result.intelligence.action_items],
                decisions=list(ext_result.intelligence.decisions),
                open_questions=list(ext_result.intelligence.open_questions),
                transcription_mode=tx_result.transcription_mode,
                extraction_mode=ext_result.extraction_mode,
                demo_mode=tx_result.demo_mode,
                model_used=ext_result.model_used,
                email_requested=send_requested,
                email_status="pending" if send_requested else "not_requested",
                email_recipients=recipients if send_requested else [],
                email_error=None,
            )
            meeting = await run_in_threadpool(_save_meeting, active_engine, meeting)

            email_result = await run_in_threadpool(
                send_summary_email,
                cfg=active_cfg,
                recipients=recipients,
                send_requested=send_requested,
                intelligence=ext_result.intelligence,
                subject=f"Meeting Summary — {saved.display_filename}",
                smtp_factory=smtp_factory,
            )
            meeting = await run_in_threadpool(
                _update_email_outcome, active_engine, meeting.id, email_result
            )

            response_data = _serialize_meeting(meeting, include_transcript=True)
            if not active_cfg.store_transcript:
                response_data["transcript"] = tx_result.transcript
                response_data["transcript_persisted"] = False
            else:
                response_data["transcript_persisted"] = True
            return JSONResponse(response_data)
        finally:
            if upload_obj is not None:
                await upload_obj.close()
            if form is not None:
                await form.close()
            cleanup_temp_file(saved.temp_path if saved is not None else None)
            active_jobs -= 1

    async def list_meetings(request: Request) -> JSONResponse:
        enforce_access(request, active_cfg)
        raw_limit = request.query_params.get("limit", "25")
        raw_offset = request.query_params.get("offset", "0")
        try:
            limit = int(raw_limit)
            offset = int(raw_offset)
        except ValueError as exc:
            raise BadRequestError("limit and offset must be integers.") from exc
        if not (1 <= limit <= 100) or offset < 0:
            raise BadRequestError("limit must be 1..100 and offset >= 0.")

        rows, total = await run_in_threadpool(_list_meetings_db, active_engine, limit, offset)
        has_more = offset + len(rows) < total
        return JSONResponse(
            {
                "items": [_serialize_meeting(r, include_transcript=False) for r in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_offset": (offset + len(rows)) if has_more else None,
            }
        )

    async def get_meeting(request: Request) -> JSONResponse:
        enforce_access(request, active_cfg)
        meeting_id = request.path_params["meeting_id"]
        if not _ID_RE.match(meeting_id):
            raise BadRequestError("Invalid meeting_id format.")
        record = await run_in_threadpool(_get_meeting_db, active_engine, meeting_id)
        if record is None:
            raise NotFoundError()
        return JSONResponse(_serialize_meeting(record, include_transcript=True))

    async def delete_meeting(request: Request) -> JSONResponse:
        enforce_access(request, active_cfg)
        meeting_id = request.path_params["meeting_id"]
        if not _ID_RE.match(meeting_id):
            raise BadRequestError("Invalid meeting_id format.")
        deleted = await run_in_threadpool(_delete_meeting_db, active_engine, meeting_id)
        if not deleted:
            raise NotFoundError()
        return JSONResponse({"deleted": True, "meeting_id": meeting_id})

    async def api_not_found(_request: Request) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"error": "not_found", "detail": "API endpoint not found."},
        )

    frontend_dist_path = (
        Path(active_cfg.frontend_dist_dir) if active_cfg.frontend_dist_dir else None
    )

    async def serve_frontend(request: Request) -> Response:
        if frontend_dist_path is None:
            raise NotFoundError("Frontend assets are not configured.")
        raw_path = request.path_params.get("full_path", "")
        target = _resolve_static_file(frontend_dist_path, raw_path)
        if target is None:
            raise NotFoundError("Resource not found.")
        return FileResponse(path=str(target))

    routes = [
        Route("/health", health, methods=["GET"]),
        Route("/openapi.json", openapi_json, methods=["GET"]),
        Route("/api/samples", list_samples, methods=["GET"]),
        Route("/api/samples/{sample_id}/audio", sample_audio, methods=["GET"]),
        Route("/api/meetings/process", process_meeting, methods=["POST"]),
        Route("/api/meetings/", list_meetings, methods=["GET"]),
        Route("/api/meetings", list_meetings, methods=["GET"]),
        Route("/api/meetings/{meeting_id}", get_meeting, methods=["GET"]),
        Route("/api/meetings/{meeting_id}", delete_meeting, methods=["DELETE"]),
        Route("/api/{rest:path}", api_not_found, methods=["GET", "POST", "PUT", "DELETE"]),
        Route("/", serve_frontend, methods=["GET"]),
        Route("/{full_path:path}", serve_frontend, methods=["GET"]),
    ]

    middleware: list[Middleware] = [Middleware(SecurityHeadersMiddleware)]
    if active_cfg.cors_allowed_origins:
        middleware.append(
            Middleware(
                CORSMiddleware,
                allow_origins=active_cfg.cors_allowed_origins,
                allow_methods=["GET", "POST", "DELETE"],
                allow_headers=["Authorization", "X-API-Key", "Content-Type"],
            )
        )

    return Starlette(
        routes=routes,
        middleware=middleware,
        lifespan=lifespan,
        exception_handlers={
            SmartMeetError: handle_smartmeet_error,
            Exception: handle_unexpected_error,
        },
    )


async def _run_pipeline(
    transcriber: TranscriptionProvider,
    extractor: ExtractionProvider,
    saved: Any,
) -> tuple[Any, Any]:
    tx_result = await transcriber.transcribe(saved)
    ext_result = await extractor.extract(
        tx_result.transcript,
        matched_sample_id=tx_result.matched_sample_id,
    )
    return tx_result, ext_result


app = create_app()
