from dataclasses import dataclass
import json
from string import Template
from typing import Any, Literal, Optional, Protocol

import httpx
from pydantic import BaseModel, ValidationError, validator

from app.core.config import Settings
from app.core.errors import (
    InvalidProviderResponseError,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
)
from app.core.logging import get_logger
from app.samples import get_sample_by_id

logger = get_logger("extractor")

EXTRACTION_PROMPT_TEMPLATE = Template(
    """Analyze the meeting transcript below and respond ONLY with a JSON object.

Rules:
- Summary: concise 2-5 sentence summary grounded only in the transcript.
- Action items: extract concrete tasks.
  ONLY include "owner" or "due" when explicitly stated in the transcript.
  If an owner or due date is NOT explicitly stated, return null.
  Never invent owners, commitments, or deadlines.
- Priority: "HIGH", "MEDIUM", "LOW", or "UNSPECIFIED".
- Decisions: list explicit decisions made.
- Open questions: list unresolved questions raised.

Transcript:
$transcript

Required JSON format:
{
  "summary": "...",
  "action_items": [
    {"task": "...", "owner": null, "due": null, "priority": "UNSPECIFIED"}
  ],
  "decisions": ["..."],
  "open_questions": ["..."]
}"""
)


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Disallowed JSON constant: {token}")


def parse_strict_json(raw: str) -> Any:
    return json.loads(raw, parse_constant=_reject_json_constant)


def _clean_optional_text(value: Any, max_len: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Expected string or null.")
    stripped = value.strip()
    if not stripped or stripped.lower() in {"unknown", "tbd", "n/a", "none", "unassigned"}:
        return None
    if len(stripped) > max_len:
        raise ValueError(f"Value exceeds max length of {max_len}.")
    return stripped


class ActionItem(BaseModel):
    task: str
    owner: Optional[str] = None
    due: Optional[str] = None
    priority: Literal["HIGH", "MEDIUM", "LOW", "UNSPECIFIED"] = "UNSPECIFIED"

    class Config:
        extra = "forbid"

    @validator("task", pre=True)
    def validate_task(cls, v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("task must be a non-empty string.")
        stripped = v.strip()
        if len(stripped) > 500:
            raise ValueError("task exceeds maximum length.")
        return stripped

    @validator("owner", pre=True)
    def validate_owner(cls, v: Any) -> Optional[str]:
        return _clean_optional_text(v, 160)

    @validator("due", pre=True)
    def validate_due(cls, v: Any) -> Optional[str]:
        return _clean_optional_text(v, 64)


class MeetingIntelligence(BaseModel):
    summary: str
    action_items: list[ActionItem]
    decisions: list[str]
    open_questions: list[str]

    class Config:
        extra = "forbid"

    @validator("summary", pre=True)
    def validate_summary(cls, v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("summary must be a non-empty string.")
        stripped = v.strip()
        if len(stripped) > 4000:
            raise ValueError("summary exceeds maximum length.")
        return stripped

    @validator("decisions", "open_questions", each_item=True, pre=True)
    def validate_string_items(cls, v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("list items must be non-empty strings.")
        return v.strip()[:1000]


@dataclass(frozen=True)
class TranscriptCoverage:
    total_chars: int
    analyzed_chars: int
    truncated: bool
    coverage_ratio: float
    segments_total: int
    segments_analyzed: int
    notice: Optional[str]


@dataclass(frozen=True)
class ExtractionResult:
    intelligence: MeetingIntelligence
    coverage: TranscriptCoverage
    extraction_mode: str
    model_used: str


class ExtractionProvider(Protocol):
    async def extract(
        self,
        transcript: str,
        *,
        matched_sample_id: Optional[str] = None,
    ) -> ExtractionResult:
        ...


def build_extraction_prompt(transcript: str) -> str:
    # Template.safe_substitute avoids crashing on braces/placeholders inside transcript text.
    return EXTRACTION_PROMPT_TEMPLATE.safe_substitute(transcript=transcript)


def compute_transcript_coverage(
    transcript: str,
    max_chars: int,
) -> tuple[str, TranscriptCoverage]:
    total = len(transcript)
    if total <= max_chars:
        return (
            transcript,
            TranscriptCoverage(
                total_chars=total,
                analyzed_chars=total,
                truncated=False,
                coverage_ratio=1.0,
                segments_total=1,
                segments_analyzed=1,
                notice=None,
            ),
        )
    bounded = transcript[:max_chars]
    segments_total = (total + max_chars - 1) // max_chars
    ratio = round(len(bounded) / total, 4) if total > 0 else 1.0
    return (
        bounded,
        TranscriptCoverage(
            total_chars=total,
            analyzed_chars=len(bounded),
            truncated=True,
            coverage_ratio=ratio,
            segments_total=segments_total,
            segments_analyzed=1,
            notice=(
                f"Only the first {len(bounded)} of {total} transcript characters "
                f"({ratio * 100:.1f}%) were analyzed. Content after character {len(bounded)} "
                "was not included in extraction."
            ),
        ),
    )


def validate_openrouter_intelligence(
    raw_body: bytes,
    max_bytes: int,
) -> MeetingIntelligence:
    if len(raw_body) > max_bytes:
        raise InvalidProviderResponseError("Extraction provider response exceeded size limit.")
    try:
        envelope = parse_strict_json(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise InvalidProviderResponseError("Extraction provider returned invalid JSON.") from exc

    if not isinstance(envelope, dict):
        raise InvalidProviderResponseError("Extraction response envelope must be an object.")
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise InvalidProviderResponseError("Extraction response missing choices.")
    first = choices[0]
    if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
        raise InvalidProviderResponseError("Extraction response missing message.")
    content = first["message"].get("content")
    if not isinstance(content, str) or not content.strip():
        raise InvalidProviderResponseError("Extraction response missing message content.")

    try:
        parsed = parse_strict_json(content)
    except (json.JSONDecodeError, ValueError) as exc:
        raise InvalidProviderResponseError("Extraction content was not strict JSON.") from exc
    if not isinstance(parsed, dict):
        raise InvalidProviderResponseError("Extraction content must be a JSON object.")
    try:
        return MeetingIntelligence(**parsed)
    except ValidationError as exc:
        raise InvalidProviderResponseError("Extraction output failed schema validation.") from exc


class DeterministicOfflineExtractor:
    """Credential-free extractor returning verified fixture data for known samples."""

    MODEL_LABEL = "offline/deterministic-fixture-v1"

    def __init__(self, max_transcript_chars: int) -> None:
        self._max_chars = max_transcript_chars

    async def extract(
        self,
        transcript: str,
        *,
        matched_sample_id: Optional[str] = None,
    ) -> ExtractionResult:
        _bounded, coverage = compute_transcript_coverage(transcript, self._max_chars)
        if matched_sample_id is not None:
            fixture = get_sample_by_id(matched_sample_id)
            if fixture is not None:
                intel = MeetingIntelligence(
                    summary=fixture.summary,
                    action_items=[ActionItem(**a) for a in fixture.action_items],
                    decisions=list(fixture.decisions),
                    open_questions=list(fixture.open_questions),
                )
                return ExtractionResult(
                    intelligence=intel,
                    coverage=coverage,
                    extraction_mode="deterministic_offline",
                    model_used=self.MODEL_LABEL,
                )

        raise ProviderNotConfiguredError(
            "Offline extractor only supports bundled sample fixtures. "
            "Configure OPENROUTER_API_KEY and PROVIDER_MODE=openrouter for arbitrary transcripts."
        )


class OpenRouterExtractor:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: float,
        max_transcript_chars: int,
        max_response_bytes: int,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_chars = max_transcript_chars
        self._max_response_bytes = max_response_bytes

    async def extract(
        self,
        transcript: str,
        *,
        matched_sample_id: Optional[str] = None,
    ) -> ExtractionResult:
        if not self._api_key:
            raise ProviderNotConfiguredError("OPENROUTER_API_KEY is not configured.")

        bounded, coverage = compute_transcript_coverage(transcript, self._max_chars)
        prompt = build_extraction_prompt(bounded)
        endpoint = f"{self._base_url}/chat/completions"

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                async with client.stream(
                    "POST",
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self._model,
                        "messages": [{"role": "user", "content": prompt}],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.1,
                    },
                ) as resp:
                    if resp.status_code >= 400:
                        logger.warning(
                            "extractor_http_error",
                            extra={"fields": {"status_code": resp.status_code}},
                        )
                        raise ProviderUnavailableError()
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > self._max_response_bytes:
                            raise InvalidProviderResponseError(
                                "Extraction response exceeded size limit."
                            )
                        chunks.append(chunk)
                    raw_body = b"".join(chunks)
        except httpx.TimeoutException as exc:
            logger.warning("extractor_timeout")
            raise ProviderUnavailableError("Extraction provider timed out.") from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "extractor_network_error",
                extra={"fields": {"error": type(exc).__name__}},
            )
            raise ProviderUnavailableError() from exc

        intelligence = validate_openrouter_intelligence(raw_body, self._max_response_bytes)
        return ExtractionResult(
            intelligence=intelligence,
            coverage=coverage,
            extraction_mode="openrouter",
            model_used=self._model,
        )


def build_extraction_provider(cfg: Settings) -> ExtractionProvider:
    if cfg.provider_mode == "offline_demo":
        return DeterministicOfflineExtractor(cfg.max_transcript_chars)
    return OpenRouterExtractor(
        api_key=cfg.openrouter_api_key,
        model=cfg.openrouter_model,
        base_url=cfg.openrouter_base_url,
        timeout_seconds=cfg.processing_timeout_seconds,
        max_transcript_chars=cfg.max_transcript_chars,
        max_response_bytes=cfg.max_provider_response_bytes,
    )
