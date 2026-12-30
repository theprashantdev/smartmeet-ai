from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Optional

SAMPLES_DIR = Path(__file__).resolve().parent / "static_samples"
Q3_SAMPLE_PATH = SAMPLES_DIR / "sample_q3_planning.wav"
EXPECTED_Q3_SHA256 = "45da3902cbe55f7711285aab1f4a1ac977696a5bf5c4804b74951a8d632b7f9f"


@dataclass(frozen=True)
class SampleMeetingFixture:
    id: str
    title: str
    filename: str
    content_type: str
    duration_seconds: int
    description: str
    file_path: Path
    sha256: str
    transcript: str
    summary: str
    action_items: list[dict[str, Any]]
    decisions: list[str]
    open_questions: list[str]


_Q3_TRANSCRIPT = (
    "[00:00] Priya: Thanks for joining the synthetic Q3 product planning sync. "
    "Let's confirm the beta release checklist before opening external signups.\n"
    "[00:18] Arjun: The onboarding flow is ready for staging review. "
    "We should publish the updated API rate-limit notes before Friday, 2026-07-03.\n"
    "[00:36] Priya: Agreed. Decision: we will launch the closed beta to twenty pilot teams first "
    "rather than opening public registration immediately.\n"
    "[00:54] Sam: Someone needs to audit the export templates for screen-reader labels. "
    "We did not assign an owner or deadline for that yet.\n"
    "[01:12] Arjun: Also, do we know which support channel pilot teams should use after hours? "
    "Let's leave that as an open question until ops responds.\n"
    "[01:28] Priya: Good catch. Decision: retain uploaded audio only in temporary storage "
    "and delete it immediately after processing completes."
)

_FIXTURES: tuple[SampleMeetingFixture, ...] = (
    SampleMeetingFixture(
        id="q3-beta-planning",
        title="Q3 Closed Beta Planning (Synthetic Sample)",
        filename="sample_q3_planning.wav",
        content_type="audio/wav",
        duration_seconds=1,
        description=(
            "Synthetic WAV audio fixture bound by SHA-256 to a prerecorded Q3 planning "
            "transcript. Exercises upload, validation, extraction, persistence, and export "
            "without paid API keys."
        ),
        file_path=Q3_SAMPLE_PATH,
        sha256=EXPECTED_Q3_SHA256,
        transcript=_Q3_TRANSCRIPT,
        summary=(
            "The team reviewed readiness for a synthetic Q3 closed beta launch. "
            "Participants agreed to release to twenty pilot teams first and to delete "
            "temporary audio immediately after processing. API rate-limit notes were "
            "assigned to Arjun with a stated deadline of 2026-07-03, while an accessibility "
            "audit remains unassigned without a due date and after-hours pilot support "
            "remains an open question."
        ),
        action_items=[
            {
                "task": "Publish updated API rate-limit notes for staging review",
                "owner": "Arjun",
                "due": "2026-07-03",
                "priority": "HIGH",
            },
            {
                "task": "Audit export templates for screen-reader labels",
                "owner": None,
                "due": None,
                "priority": "UNSPECIFIED",
            },
        ],
        decisions=[
            "Launch the closed beta to twenty pilot teams first instead of public registration.",
            "Keep uploaded audio only in temporary storage and delete it right after processing.",
        ],
        open_questions=[
            "Which support channel should pilot teams use after hours once ops responds?",
        ],
    ),
)

_BY_ID = {f.id: f for f in _FIXTURES}
_BY_SHA256 = {f.sha256: f for f in _FIXTURES}


def list_sample_fixtures() -> list[SampleMeetingFixture]:
    return list(_FIXTURES)


def get_sample_by_id(sample_id: str) -> Optional[SampleMeetingFixture]:
    return _BY_ID.get(sample_id)


def match_sample_by_sha256(digest: str) -> Optional[SampleMeetingFixture]:
    fixture = _BY_SHA256.get(digest.lower())
    if fixture is None:
        return None
    actual_bytes = fixture.file_path.read_bytes()
    actual_sha = hashlib.sha256(actual_bytes).hexdigest()
    if actual_sha != fixture.sha256:
        raise RuntimeError("Bundled sample audio fixture integrity mismatch.")
    return fixture
