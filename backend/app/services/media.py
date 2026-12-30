from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Optional
import wave

from starlette.datastructures import UploadFile

from app.core.errors import EmptyUploadError, InvalidFormatError, UploadTooLargeError

SUPPORTED_FORMATS: dict[str, set[str]] = {
    ".wav": {"audio/wav", "audio/x-wav", "audio/wave", "application/octet-stream"},
    ".mp3": {"audio/mpeg", "audio/mp3", "application/octet-stream"},
    ".m4a": {"audio/mp4", "audio/x-m4a", "audio/m4a", "application/octet-stream"},
    ".ogg": {"audio/ogg", "application/ogg", "application/octet-stream"},
}

CHUNK_SIZE = 64 * 1024
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class SavedUpload:
    temp_path: Path
    display_filename: str
    audio_format: str
    size_bytes: int
    sha256: str
    duration_seconds: Optional[int]


def sanitize_display_filename(raw_name: Optional[str]) -> str:
    base = os.path.basename((raw_name or "recording.wav").replace("\\", "/"))
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return "recording.wav"
    return cleaned[:180]


def validate_magic_bytes(header: bytes, ext: str) -> bool:
    if ext == ".wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if ext == ".mp3":
        if len(header) >= 3 and header[:3] == b"ID3":
            return True
        return len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    if ext == ".m4a":
        return len(header) >= 8 and header[4:8] == b"ftyp"
    if ext == ".ogg":
        return len(header) >= 4 and header[:4] == b"OggS"
    return False


def _probe_wav_duration(path: Path) -> Optional[int]:
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate <= 0:
                return None
            return max(0, int(round(frames / rate)))
    except (wave.Error, EOFError, OSError):
        return None


async def save_validated_upload(upload: UploadFile, max_bytes: int) -> SavedUpload:
    display_name = sanitize_display_filename(upload.filename)
    ext = Path(display_name).suffix.lower()
    if ext not in SUPPORTED_FORMATS:
        raise InvalidFormatError()

    content_type = (upload.content_type or "application/octet-stream").split(";", 1)[0].strip()
    if content_type.lower() not in SUPPORTED_FORMATS[ext]:
        raise InvalidFormatError()

    tmp_fd, tmp_name = tempfile.mkstemp(prefix="smartmeet_", suffix=ext)
    tmp_path = Path(tmp_name)
    hasher = hashlib.sha256()
    total_bytes = 0
    header = bytearray()

    try:
        with os.fdopen(tmp_fd, "wb") as out:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise UploadTooLargeError(
                        f"Uploaded audio exceeds maximum size of {max_bytes} bytes."
                    )
                if len(header) < 16:
                    header.extend(chunk[: 16 - len(header)])
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0:
            raise EmptyUploadError()

        if not validate_magic_bytes(bytes(header), ext):
            raise InvalidFormatError(
                f"File contents do not match supported audio format '{ext}'."
            )

        duration = _probe_wav_duration(tmp_path) if ext == ".wav" else None
        return SavedUpload(
            temp_path=tmp_path,
            display_filename=display_name,
            audio_format=ext,
            size_bytes=total_bytes,
            sha256=hasher.hexdigest(),
            duration_seconds=duration,
        )
    except BaseException:
        cleanup_temp_file(tmp_path)
        raise


def cleanup_temp_file(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
