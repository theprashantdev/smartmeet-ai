# SmartMeet AI

Full-stack meeting intelligence application with bounded audio validation, temporary-file cleanup, SHA-256-bound offline sample demonstration, strictly validated structured extraction, transcript coverage disclosure, explicit opt-in HTML-escaped email delivery, and downloadable Markdown/JSON summaries.

## Supported Runtimes
- **Python:** 3.11+ (verified on Linux Python 3.12 in CI and Python 3.14 locally)
- **Node.js:** 20+ (verified on Node.js 22 in CI and Node.js 24 locally)
- **Database:** SQLite baseline (verified; PostgreSQL is not included or tested in this baseline)

## Guarantees and Limitations

### Implemented Guarantees
- **Bounded, validated uploads:** Streaming upload reader enforces `MAX_UPLOAD_BYTES` (default 5 MB), explicit format allowlist (`.wav`, `.mp3`, `.m4a`, `.ogg`), MIME check, and magic-byte verification (`RIFF/WAVE`, `ID3`/MPEG sync, `ftyp`, `OggS`). Temporary files are always deleted in `finally` blocks after both success and failure.
- **Honest offline demonstration:** `PROVIDER_MODE=offline_demo` ships a real synthetic WAV fixture (`backend/app/static_samples/sample_q3_planning.wav`) bound by SHA-256. Uploading arbitrary audio in offline demo mode returns `422 transcription_provider_required` instead of returning a fictional transcript.
- **Accurate meeting extraction:** Prompt formatting uses `string.Template` (safe against `{`/`}` inside transcripts), forbids inventing owners or deadlines, and validates all LLM output against a strict Pydantic schema (`extra = "forbid"`). Values like `"TBD"`/`"Unknown"` are normalized to `null` and rendered as *Not stated*.
- **Transcript coverage disclosure:** If a transcript exceeds `MAX_TRANSCRIPT_CHARS`, the response explicitly sets `transcript_coverage.truncated = true` with analyzed/total character counts and a user-visible warning banner.
- **Safe email delivery:** Multipart fields `attendee_emails` and `send_email` are parsed explicitly from `multipart/form-data`. Email is **never** sent unless `send_email=true`. All HTML content is escaped with `html.escape(..., quote=True)`, recipients are validated against CR/LF injection, and delivery outcome (`not_requested`, `sent`, `skipped`, `failed`) is persisted in SQLite and returned consistently.
- **Access control & privacy:** If `API_KEY` is configured, all `/api/*` endpoints require `X-API-Key` or `Authorization: Bearer` (constant-time compare). Without `API_KEY`, access is allowed only when `DEMO_MODE=true` and `PROVIDER_MODE=offline_demo` (forbidden when `APP_ENV=production`). Uploaded audio is never permanently stored. Users can delete saved meeting records via `DELETE /api/meetings/{id}`.
- **Frontend reliability:** Uses `import.meta.env.VITE_API_BASE_URL` (same-origin relative URLs + Vite dev proxy; no hardcoded `localhost` URL), `AbortController` cancellation, request-ID stale-response protection, accessible keyboard controls (skip link, labeled file picker, `ArrowLeft`/`ArrowRight` tab navigation), retry state, and Markdown/JSON export.

### Known Limitations
- **No bundled speech-to-text ML model:** Heavyweight Whisper/`ffmpeg` dependencies are intentionally excluded from the default offline setup. Real transcription of arbitrary recordings requires wiring an external or optional STT provider.
- **Live OpenRouter and SMTP calls are unverified locally:** Both integrations are tested with strict validation and mock boundaries; no paid API keys or real emails are used in development/CI.
- **Single-node SQLite baseline:** Processing is bounded in-process (`MAX_CONCURRENT_JOBS`, `PROCESSING_TIMEOUT_SECONDS`); there is no durable distributed background job queue.
- **No multi-tenant user accounts:** Uses either a single service-level `API_KEY` or explicit synthetic-only `DEMO_MODE=true`.
- **Single-container Docker deployment:** The multi-stage Dockerfile builds `frontend/dist` with reproducible `npm ci` and serves both the compiled React frontend and the API on the same origin (`http://localhost:8000`) via `FRONTEND_DIST_DIR=/app/frontend_dist`. Static file serving strictly enforces path containment within `frontend_dist`, blocks dotfiles and symlink escapes, and returns JSON `404` for unknown `/api/*` paths.
- **Unauthenticated demo email guard:** When running without `API_KEY` in `offline_demo` mode, SMTP delivery is forcibly disabled even if SMTP environment variables are accidentally set.
- **Local Android Playwright limitation:** Browser E2E tests and screenshots execute on Linux `ubuntu-24.04` in GitHub Actions (Chromium is not available in the Android Termux environment).

## Quick Start (Offline Demo — No API Keys Required)

### 1. Start the Backend
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 2. Start the Frontend
```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** and click **Run sample meeting**.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Service status, mode flags, upload limits, supported formats |
| `GET` | `/openapi.json` | OpenAPI 3.0.3 schema |
| `GET` | `/api/samples` | List bundled synthetic sample meetings |
| `GET` | `/api/samples/{sample_id}/audio` | Download bundled WAV sample audio |
| `POST` | `/api/meetings/process` | Multipart upload (`audio`, optional `attendee_emails`, `send_email`) |
| `GET` | `/api/meetings/` | Paginated list of persisted meetings (`limit` 1–100, `offset >= 0`) |
| `GET` | `/api/meetings/{meeting_id}` | Full meeting record including transcript, coverage, and email outcome |
| `DELETE` | `/api/meetings/{meeting_id}` | Delete a persisted meeting record |

## Verification Commands

Backend:
```bash
cd backend
pip check
flake8 app tests
mypy app tests
pytest --tb=short -v
pip-audit -r requirements.txt
```

Frontend & Browser E2E:
```bash
cd frontend
npm run typecheck
npm test
npm run build
npx playwright install --with-deps chromium
npm run test:e2e
```

Single-container Docker (serves both compiled React frontend and API on `http://localhost:8000`):
```bash
docker build -t smartmeet-ai:ci .
docker run --rm -p 127.0.0.1:8000:8000 \
  -e APP_ENV=demo \
  -e PROVIDER_MODE=offline_demo \
  -e DEMO_MODE=true \
  -e DATABASE_URL=sqlite:////tmp/smartmeet.db \
  smartmeet-ai:ci
```

## Architecture

```
React + TypeScript (Vite)
  │  POST /api/meetings/process (multipart/form-data)
  ▼
Starlette 1.x API
  ├── Access Control (API_KEY or explicit offline DEMO_MODE)
  ├── Bounded Streaming Upload + Format & Magic-Byte Validation
  ├── Temp File Storage (deleted in finally)
  ├── Concurrency Cap & Processing Timeout
  ├── Transcription Provider (SHA-256 matched sample fixture in offline mode)
  ├── Extraction Provider (strict schema + transcript coverage disclosure)
  ├── SQLite Persistence (Meeting + email outcome)
  └── Optional Opt-In Emailer (send_email=true, HTML-escaped, mock-tested SMTP)
```

## External Deployment Note

Previous revisions of this README referenced `https://smartmeet-ai-yxjr.onrender.com`. Render Auto-Deploy is disabled; this upgrade does not trigger or verify any live Render deployment.

## License

MIT © [Prashant Raj](https://github.com/theprashantdev)
