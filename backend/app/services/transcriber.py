from dataclasses import dataclass
from typing import Protocol

from app.core.errors import TranscriptionProviderRequiredError
from app.samples import match_sample_by_sha256
from app.services.media import SavedUpload


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: str
    transcription_mode: str
    demo_mode: bool
    matched_sample_id: str | None = None


class TranscriptionProvider(Protocol):
    async def transcribe(self, upload: SavedUpload) -> TranscriptionResult:
        ...


class OfflineSampleTranscriptionProvider:
    """Only returns a prerecorded transcript when the upload SHA-256 matches a known sample.

    Arbitrary uploaded audio is explicitly rejected rather than given a fictional transcript.
    """

    async def transcribe(self, upload: SavedUpload) -> TranscriptionResult:
        fixture = match_sample_by_sha256(upload.sha256)
        if fixture is None:
            raise TranscriptionProviderRequiredError()
        return TranscriptionResult(
            transcript=fixture.transcript,
            transcription_mode="fixture_matched_sample",
            demo_mode=True,
            matched_sample_id=fixture.id,
        )


def build_transcription_provider(provider_mode: str) -> TranscriptionProvider:
    if provider_mode == "offline_demo":
        return OfflineSampleTranscriptionProvider()
    # Optional real transcription is intentionally not bundled with heavyweight ML/Whisper deps.
    return _UnconfiguredAudioTranscriptionProvider()


class _UnconfiguredAudioTranscriptionProvider:
    async def transcribe(self, upload: SavedUpload) -> TranscriptionResult:
        fixture = match_sample_by_sha256(upload.sha256)
        if fixture is not None:
            return TranscriptionResult(
                transcript=fixture.transcript,
                transcription_mode="fixture_matched_sample",
                demo_mode=False,
                matched_sample_id=fixture.id,
            )
        raise TranscriptionProviderRequiredError(
            "No real speech-to-text provider is installed in this lightweight build. "
            "Use the bundled sample meeting or install an optional transcription backend."
        )
