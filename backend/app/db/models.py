from datetime import datetime, timezone
from typing import Any, Optional
import uuid

from sqlalchemy import Boolean, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class Base(DeclarativeBase):
    pass


class Meeting(Base):
    __tablename__ = "meetings"

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: f"mtg_{uuid.uuid4().hex[:16]}"
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    audio_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    audio_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    audio_format: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    transcript: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transcript_coverage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    action_items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    decisions: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    open_questions: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    transcription_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    demo_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_used: Mapped[str] = mapped_column(String(255), nullable=False)

    email_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_requested")
    email_recipients: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    email_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[str] = mapped_column(String(40), nullable=False, default=utc_now_iso)
