import json
import logging
import re
from typing import Any

REDACTED = "[REDACTED]"
SENSITIVE_KEYS = {
    "authorization",
    "x-api-key",
    "api_key",
    "openrouter_api_key",
    "smtp_password",
    "password",
    "token",
    "transcript",
    "attendee_emails",
}
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE)
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def redact_text(value: str) -> str:
    return _SK_RE.sub(REDACTED, _BEARER_RE.sub(r"\1" + REDACTED, value))


def redact_fields(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if k.lower() in SENSITIVE_KEYS:
            out[k] = REDACTED
        elif isinstance(v, dict):
            out[k] = redact_fields(v)
        elif isinstance(v, str):
            out[k] = redact_text(v)
        else:
            out[k] = v
    return out


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload["fields"] = redact_fields(extra)
        if record.exc_info and record.exc_info[0]:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, sort_keys=True)


def configure_logging(level: str = "INFO") -> None:
    logger = logging.getLogger("smartmeet")
    if logger.handlers:
        logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        return
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter())
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"smartmeet.{name}")
