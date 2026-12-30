import asyncio
from io import BytesIO
import json
from pathlib import Path
from typing import Any, Optional
import wave

import httpx
import pytest

from app.core.errors import InvalidProviderResponseError, ProviderUnavailableError
from app.samples import Q3_SAMPLE_PATH
from app.services.emailer import (
    build_email_html,
    parse_and_validate_emails,
    send_summary_email,
)
from app.services.extractor import (
    ActionItem,
    ExtractionResult,
    MeetingIntelligence,
    build_extraction_prompt,
    compute_transcript_coverage,
    validate_openrouter_intelligence,
)
from app.services.media import sanitize_display_filename, save_validated_upload
from app.services.transcriber import TranscriptionResult


def _make_wav_bytes(duration_s: float = 0.2) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * int(8000 * duration_s))
    return buf.getvalue()


class FakeSmtp:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent_messages: list[Any] = []
        self.started_tls = False
        self.logged_in = False

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def login(self, user: str, password: str) -> None:
        self.logged_in = True

    def send_message(self, msg: Any) -> None:
        if self.should_fail:
            raise RuntimeError("SMTP connection dropped")
        self.sent_messages.append(msg)


class StubTranscriber:
    def __init__(self, transcript: str, error: Optional[Exception] = None) -> None:
        self.transcript = transcript
        self.error = error

    async def transcribe(self, upload: Any) -> TranscriptionResult:
        if self.error is not None:
            raise self.error
        return TranscriptionResult(
            transcript=self.transcript,
            transcription_mode="stub_test",
            demo_mode=False,
            matched_sample_id=None,
        )


class StubExtractor:
    def __init__(
        self,
        intel: Optional[MeetingIntelligence] = None,
        error: Optional[Exception] = None,
    ) -> None:
        self.intel = intel
        self.error = error

    async def extract(
        self, transcript: str, *, matched_sample_id: Optional[str] = None
    ) -> ExtractionResult:
        if self.error is not None:
            raise self.error
        _bounded, cov = compute_transcript_coverage(transcript, 100)
        assert self.intel is not None
        return ExtractionResult(
            intelligence=self.intel,
            coverage=cov,
            extraction_mode="stub_test",
            model_used="stub/extractor",
        )


def test_prompt_template_handles_braces_and_no_invented_deadlines():
    tricky = 'Alice said {"key": "value"} and {0} and $other.'
    prompt = build_extraction_prompt(tricky)
    assert tricky in prompt
    assert "null" in prompt.lower()
    assert "infer 1 week" not in prompt.lower()


def test_email_html_escaping_and_recipient_validation():
    intel = MeetingIntelligence(
        summary="<script>alert('xss')</script> summary",
        action_items=[
            ActionItem(task="Review <b>doc</b>", owner=None, due=None, priority="HIGH")
        ],
        decisions=['Use "safe" <img>'],
        open_questions=["Who owns <this>?"],
    )
    rendered = build_email_html(intel, "Meeting <script>x</script>")
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "&lt;b&gt;doc&lt;/b&gt;" in rendered
    assert "<em>Not stated</em>" in rendered

    assert parse_and_validate_emails("a@example.com, b@example.com, A@example.com") == [
        "a@example.com",
        "b@example.com",
    ]
    with pytest.raises(ValueError):
        parse_and_validate_emails("bad-address")
    with pytest.raises(ValueError):
        parse_and_validate_emails("ok@example.com\r\nBcc: evil@example.com")


def test_filename_sanitization_and_coverage_disclosure():
    assert ".." not in sanitize_display_filename("../../etc/passwd.wav")
    assert sanitize_display_filename("meeting clip (1).mp3").endswith(".mp3")

    bounded, cov = compute_transcript_coverage("a" * 250, 100)
    assert len(bounded) == 100
    assert cov.truncated is True
    assert cov.total_chars == 250
    assert cov.analyzed_chars == 100
    assert cov.coverage_ratio == 0.4
    assert cov.notice is not None


def test_validate_openrouter_intelligence_strictness():
    valid_raw = json.dumps(
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": "Short summary.",
                                "action_items": [
                                    {
                                        "task": "Send notes",
                                        "owner": "TBD",
                                        "due": None,
                                        "priority": "MEDIUM",
                                    }
                                ],
                                "decisions": ["Ship pilot"],
                                "open_questions": [],
                            }
                        )
                    }
                }
            ]
        }
    ).encode("utf-8")
    parsed = validate_openrouter_intelligence(valid_raw, 4096)
    # "TBD" is normalized to None rather than pretending it is a known owner.
    assert parsed.action_items[0].owner is None
    assert parsed.action_items[0].due is None

    for bad in (
        b"not json",
        b'{"choices":[]}',
        b'{"choices":[{"message":{"content":"{}"}}]}',
        (
            b'{"choices":[{"message":{"content":"{\\"summary\\":\\"s\\",'
            b'\\"action_items\\":[{\\"task\\":\\"t\\",\\"extra\\":1}],'
            b'\\"decisions\\":[],\\"open_questions\\":[]}"}}]}'
        ),
    ):
        with pytest.raises(InvalidProviderResponseError):
            validate_openrouter_intelligence(bad, 4096)


@pytest.mark.asyncio
async def test_sample_meeting_full_pipeline_and_persistence(make_app):
    app = make_app()
    sample_bytes = Q3_SAMPLE_PATH.read_bytes()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        health = (await client.get("/health")).json()
        assert health["demo_mode"] is True
        assert health["email_configured"] is False

        samples = (await client.get("/api/samples")).json()["items"]
        assert len(samples) == 1
        dl = await client.get(samples[0]["audio_url"])
        assert dl.status_code == 200
        assert dl.content == sample_bytes

        # Email typed without explicit send_email=true MUST stay not_requested.
        r = await client.post(
            "/api/meetings/process",
            files={"audio": ("sample_q3_planning.wav", sample_bytes, "audio/wav")},
            data={"attendee_emails": "alice@example.com", "send_email": "false"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["demo_mode"] is True
        assert body["transcription_mode"] == "fixture_matched_sample"
        assert body["extraction_mode"] == "deterministic_offline"
        assert body["transcript_coverage"]["truncated"] is False
        assert body["email"]["requested"] is False
        assert body["email"]["status"] == "not_requested"
        assert any(a["owner"] is None and a["due"] is None for a in body["action_items"])
        assert any(a["owner"] == "Arjun" and a["due"] == "2026-07-03" for a in body["action_items"])

        # Persisted record matches returned record.
        got = (await client.get(f"/api/meetings/{body['meeting_id']}")).json()
        assert got["summary"] == body["summary"]
        assert got["transcript"] == body["transcript"]
        assert got["email"]["status"] == "not_requested"

        listed = (await client.get("/api/meetings/")).json()
        assert listed["total"] == 1

        # Delete privacy control.
        deleted = await client.delete(f"/api/meetings/{body['meeting_id']}")
        assert deleted.status_code == 200
        assert (await client.get(f"/api/meetings/{body['meeting_id']}")).status_code == 404


@pytest.mark.asyncio
async def test_arbitrary_audio_rejected_in_offline_demo_mode(make_app):
    app = make_app()
    arbitrary_wav = _make_wav_bytes(0.25)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.post(
            "/api/meetings/process",
            files={"audio": ("my_recording.wav", arbitrary_wav, "audio/wav")},
        )
        assert r.status_code == 422
        assert r.json()["error"] == "transcription_provider_required"
        assert (await client.get("/api/meetings/")).json()["total"] == 0


@pytest.mark.asyncio
async def test_upload_validation_and_temp_cleanup(make_app, monkeypatch):
    app = make_app(settings={"max_upload_bytes": 2048})
    created_paths: list[Path] = []
    real_save = save_validated_upload

    async def tracking_save(*args: Any, **kwargs: Any) -> Any:
        saved = await real_save(*args, **kwargs)
        created_paths.append(saved.temp_path)
        return saved

    monkeypatch.setattr("app.main.save_validated_upload", tracking_save)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Unsupported extension
        r_ext = await client.post(
            "/api/meetings/process",
            files={"audio": ("notes.txt", b"hello", "text/plain")},
        )
        assert r_ext.status_code == 415
        assert r_ext.json()["error"] == "invalid_format"

        # Forged magic bytes
        r_magic = await client.post(
            "/api/meetings/process",
            files={"audio": ("fake.wav", b"not actually a wav file", "audio/wav")},
        )
        assert r_magic.status_code == 415

        # Empty upload
        r_empty = await client.post(
            "/api/meetings/process",
            files={"audio": ("empty.wav", b"", "audio/wav")},
        )
        assert r_empty.status_code == 400
        assert r_empty.json()["error"] == "empty_upload"

        # Oversized upload
        r_big = await client.post(
            "/api/meetings/process",
            files={"audio": ("huge.wav", _make_wav_bytes(1.0), "audio/wav")},
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"] == "upload_too_large"

        # Invalid email rejected
        r_email = await client.post(
            "/api/meetings/process",
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
            data={"attendee_emails": "not-an-email", "send_email": "true"},
        )
        assert r_email.status_code == 400
        assert r_email.json()["error"] == "invalid_email"

        # Arbitrary wav fails processing after temp file creation -> temp file MUST be deleted.
        r_arb = await client.post(
            "/api/meetings/process",
            files={"audio": ("small.wav", _make_wav_bytes(0.05), "audio/wav")},
        )
        assert r_arb.status_code == 422

    assert created_paths
    assert all(not p.exists() for p in created_paths)


@pytest.mark.asyncio
async def test_email_multipart_binding_sent_skipped_and_failed(make_app):
    # Skipped when SMTP not configured even with explicit send_email=true.
    app_no_smtp = make_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_no_smtp), base_url="http://test"
    ) as client:
        r_skip = await client.post(
            "/api/meetings/process",
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
            data={"attendee_emails": "alice@example.com", "send_email": "true"},
        )
        assert r_skip.status_code == 200
        assert r_skip.json()["email"]["requested"] is True
        assert r_skip.json()["email"]["status"] == "skipped"

    # Sent with mock SMTP factory when authenticated (API_KEY configured).
    fake_ok = FakeSmtp(should_fail=False)
    app_smtp_ok = make_app(
        settings={
            "api_key": "auth-smtp-key-123456",
            "demo_mode": False,
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_user": "bot@example.test",
            "smtp_password": "secret",
            "smtp_from": "bot@example.test",
        },
        smtp_factory=lambda h, p, t: fake_ok,
    )
    auth_hdr = {"X-API-Key": "auth-smtp-key-123456"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_smtp_ok), base_url="http://test"
    ) as client:
        r_sent = await client.post(
            "/api/meetings/process",
            headers=auth_hdr,
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
            data={"attendee_emails": "alice@example.com, bob@example.com", "send_email": "true"},
        )
        assert r_sent.status_code == 200
        assert r_sent.json()["email"]["status"] == "sent"
        assert r_sent.json()["email"]["recipients"] == ["alice@example.com", "bob@example.com"]
        assert fake_ok.started_tls is True
        assert fake_ok.logged_in is True
        assert len(fake_ok.sent_messages) == 1

    # Failed SMTP recorded accurately on both response and persisted DB row.
    fake_fail = FakeSmtp(should_fail=True)
    app_smtp_fail = make_app(
        settings={
            "api_key": "auth-smtp-key-123456",
            "demo_mode": False,
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_user": "bot@example.test",
            "smtp_password": "secret",
        },
        smtp_factory=lambda h, p, t: fake_fail,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_smtp_fail), base_url="http://test"
    ) as client:
        r_fail = await client.post(
            "/api/meetings/process",
            headers=auth_hdr,
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
            data={"attendee_emails": "alice@example.com", "send_email": "true"},
        )
        assert r_fail.status_code == 200
        data = r_fail.json()
        assert data["email"]["status"] == "failed"
        assert data["email"]["error"] is not None
        got = (await client.get(f"/api/meetings/{data['meeting_id']}", headers=auth_hdr)).json()
        assert got["email"]["status"] == "failed"


@pytest.mark.asyncio
async def test_auth_required_when_api_key_set_or_demo_disabled(make_app):
    app_auth = make_app(settings={"api_key": "smartmeet-secret-key-1234", "demo_mode": False})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_auth), base_url="http://test"
    ) as client:
        assert (await client.get("/api/meetings/")).status_code == 401
        assert (await client.get("/api/samples")).status_code == 401
        assert (
            await client.get("/api/meetings/", headers={"X-API-Key": "smartmeet-secret-key-1234"})
        ).status_code == 200

    app_unconfigured = make_app(settings={"api_key": "", "demo_mode": False})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unconfigured), base_url="http://test"
    ) as client:
        assert (await client.get("/api/meetings/")).status_code == 503


@pytest.mark.asyncio
async def test_provider_failure_and_transcript_coverage_disclosure(make_app):
    # Provider failure does not persist.
    app_err = make_app(
        transcription_provider=StubTranscriber("hi"),
        extraction_provider=StubExtractor(error=ProviderUnavailableError()),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_err), base_url="http://test"
    ) as client:
        r_err = await client.post(
            "/api/meetings/process",
            files={"audio": ("a.wav", _make_wav_bytes(0.1), "audio/wav")},
        )
        assert r_err.status_code == 502
        assert (await client.get("/api/meetings/")).json()["total"] == 0

    # Long transcript discloses truncation honestly.
    long_tx = "word " * 80
    app_cov = make_app(
        transcription_provider=StubTranscriber(long_tx),
        extraction_provider=StubExtractor(
            intel=MeetingIntelligence(
                summary="Partial summary.",
                action_items=[ActionItem(task="Follow up", owner=None, due=None)],
                decisions=[],
                open_questions=[],
            )
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_cov), base_url="http://test"
    ) as client:
        r = await client.post(
            "/api/meetings/process",
            files={"audio": ("long.wav", _make_wav_bytes(0.1), "audio/wav")},
        )
        assert r.status_code == 200
        cov = r.json()["transcript_coverage"]
        assert cov["truncated"] is True
        assert cov["analyzed_chars"] == 100
        assert cov["notice"] is not None


@pytest.mark.asyncio
async def test_send_summary_email_direct_not_requested(make_settings):
    cfg = make_settings()
    intel = MeetingIntelligence(
        summary="s", action_items=[], decisions=[], open_questions=[]
    )
    res = send_summary_email(
        cfg=cfg,
        recipients=["a@example.com"],
        send_requested=False,
        intelligence=intel,
        subject="subj",
    )
    assert res.status == "not_requested"
    _ = asyncio.sleep


@pytest.mark.asyncio
async def test_concurrency_limit_and_timeout(make_app):
    gate = asyncio.Event()

    class SlowTranscriber:
        async def transcribe(self, upload: Any) -> TranscriptionResult:
            await gate.wait()
            return TranscriptionResult(
                transcript="slow transcript",
                transcription_mode="stub",
                demo_mode=False,
            )

    app_busy = make_app(
        settings={"max_concurrent_jobs": 1, "processing_timeout_seconds": 5.0},
        transcription_provider=SlowTranscriber(),
        extraction_provider=StubExtractor(
            intel=MeetingIntelligence(
                summary="s", action_items=[], decisions=[], open_questions=[]
            )
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_busy), base_url="http://test"
    ) as client:
        req1 = asyncio.create_task(
            client.post(
                "/api/meetings/process",
                files={"audio": ("a.wav", _make_wav_bytes(0.1), "audio/wav")},
            )
        )
        await asyncio.sleep(0.05)
        req2 = await client.post(
            "/api/meetings/process",
            files={"audio": ("b.wav", _make_wav_bytes(0.1), "audio/wav")},
        )
        assert req2.status_code == 429
        assert req2.json()["error"] == "concurrency_limit"
        gate.set()
        res1 = await req1
        assert res1.status_code == 200

    # Timeout test
    class NeverEndingTranscriber:
        async def transcribe(self, upload: Any) -> TranscriptionResult:
            await asyncio.sleep(2.0)
            raise AssertionError("should have timed out")

    app_timeout = make_app(
        settings={"processing_timeout_seconds": 0.05},
        transcription_provider=NeverEndingTranscriber(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_timeout), base_url="http://test"
    ) as client:
        r_to = await client.post(
            "/api/meetings/process",
            files={"audio": ("t.wav", _make_wav_bytes(0.1), "audio/wav")},
        )
        assert r_to.status_code == 504
        assert r_to.json()["error"] == "processing_timeout"


def test_production_settings_validation():
    from app.core.config import Settings

    with pytest.raises(ValueError):
        Settings(
            app_env="production",
            api_key="short",
            provider_mode="openrouter",
            demo_mode=False,
        ).validate()
    with pytest.raises(ValueError):
        Settings(
            app_env="production",
            api_key="a" * 24,
            provider_mode="offline_demo",
            demo_mode=False,
        ).validate()
    with pytest.raises(ValueError):
        Settings(cors_allowed_origins=["*"]).validate()
    with pytest.raises(ValueError):
        Settings(database_url="postgresql://user:pass@localhost/db").validate()


@pytest.mark.asyncio
async def test_unauthenticated_demo_mode_never_sends_email(make_app):
    smtp_calls = 0

    def _forbid_smtp(host: str, port: int, timeout: float) -> FakeSmtp:
        nonlocal smtp_calls
        smtp_calls += 1
        return FakeSmtp()

    app = make_app(
        settings={
            "api_key": "",
            "demo_mode": True,
            "provider_mode": "offline_demo",
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_user": "accidental@example.test",
            "smtp_password": "secret",
            "smtp_from": "accidental@example.test",
        },
        smtp_factory=_forbid_smtp,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        health = (await client.get("/health")).json()
        assert health["demo_mode"] is True
        assert health["email_configured"] is False

        r = await client.post(
            "/api/meetings/process",
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
            data={"attendee_emails": "alice@example.com", "send_email": "true"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["email"]["requested"] is True
        assert body["email"]["status"] == "skipped"
        assert "unauthenticated demo mode" in (body["email"]["error"] or "").lower()
        assert smtp_calls == 0


@pytest.mark.asyncio
async def test_chunked_headerless_oversized_and_interrupted_uploads_release_slot(make_app):
    from starlette.requests import ClientDisconnect

    # Use max_concurrent_jobs=1 so any leaked slot causes subsequent request to fail with 429.
    app = make_app(settings={"max_upload_bytes": 32768, "max_concurrent_jobs": 1})

    async def _send_raw_asgi(
        headers: list[tuple[bytes, bytes]],
        chunks: list[bytes],
        disconnect_after: Optional[int] = None,
    ) -> tuple[int, bytes]:
        sent_messages: list[dict[str, Any]] = []
        idx = 0

        async def receive() -> dict[str, Any]:
            nonlocal idx
            if disconnect_after is not None and idx >= disconnect_after:
                raise ClientDisconnect()
            if idx < len(chunks):
                chunk = chunks[idx]
                idx += 1
                more = idx < len(chunks)
                return {"type": "http.request", "body": chunk, "more_body": more}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            sent_messages.append(message)

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/meetings/process",
            "raw_path": b"/api/meetings/process",
            "query_string": b"",
            "headers": headers,
        }
        await app(scope, receive, send)
        start = next(m for m in sent_messages if m["type"] == "http.response.start")
        body = b"".join(
            m.get("body", b"") for m in sent_messages if m["type"] == "http.response.body"
        )
        return int(start["status"]), body

    boundary = b"----smartmeetbound"
    mp_headers = [(b"content-type", b"multipart/form-data; boundary=----smartmeetbound")]

    # 1. Headerless (no Content-Length) streaming body exceeding max_upload_bytes + 256 KB.
    prefix = (
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="audio"; filename="big.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\nRIFF\x00\x00\x00\x00WAVE"
    )
    big_chunk = b"x" * (128 * 1024)
    chunks = [prefix, big_chunk, big_chunk, big_chunk]
    status_big, raw_big = await _send_raw_asgi(mp_headers, chunks)
    assert status_big == 413
    assert json.loads(raw_big)["error"] == "upload_too_large"

    # 2. Malformed multipart upload.
    status_bad, raw_bad = await _send_raw_asgi(
        [(b"content-type", b"multipart/form-data")], [b"not-valid-multipart"]
    )
    assert status_bad == 400

    # 3. Interrupted upload mid-stream.
    status_disc, _ = await _send_raw_asgi(mp_headers, [prefix, b"partial"], disconnect_after=1)
    assert status_disc == 400

    # 4. Concurrency slot MUST be completely released so a valid sample upload succeeds.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r_ok = await client.post(
            "/api/meetings/process",
            files={"audio": ("sample.wav", Q3_SAMPLE_PATH.read_bytes(), "audio/wav")},
        )
        assert r_ok.status_code == 200


@pytest.mark.asyncio
async def test_static_frontend_serving_and_traversal_protection(tmp_path: Path, make_app):
    dist_dir = tmp_path / "frontend_dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><title>SmartMeet AI</title></html>", "utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", "utf-8")
    (dist_dir / ".env").write_text("SECRET=nope", "utf-8")

    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP_SECRET", "utf-8")
    escape_link = assets_dir / "escape.txt"
    escape_link.symlink_to(outside_secret)

    app = make_app(settings={"frontend_dist_dir": str(dist_dir)})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r_root = await client.get("/")
        assert r_root.status_code == 200
        assert "SmartMeet AI" in r_root.text
        assert r_root.headers["x-content-type-options"] == "nosniff"
        assert r_root.headers["x-frame-options"] == "DENY"

        r_asset = await client.get("/assets/app.js")
        assert r_asset.status_code == 200
        assert "console.log('ok')" in r_asset.text

        # SPA client-side route serves index.html.
        r_spa = await client.get("/workspace")
        assert r_spa.status_code == 200
        assert "SmartMeet AI" in r_spa.text

        # Unknown API route returns JSON 404 (not index.html).
        r_api_404 = await client.get("/api/does-not-exist")
        assert r_api_404.status_code == 404
        assert r_api_404.json()["error"] == "not_found"

        # Path traversal, dotfiles, symlinks escaping dist root, and missing assets return 404.
        for bad_path in (
            "/..%2foutside_secret.txt",
            "/assets/..%2f..%2foutside_secret.txt",
            "/.env",
            "/assets/escape.txt",
            "/assets/missing.js",
            "/%2e%2e/outside_secret.txt",
        ):
            r_bad = await client.get(bad_path)
            assert r_bad.status_code == 404, f"Expected 404 for {bad_path}, got {r_bad.status_code}"
            assert "TOP_SECRET" not in r_bad.text
            assert "SECRET=nope" not in r_bad.text
