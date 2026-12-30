from dataclasses import dataclass, field
import math
import os
from typing import Optional

from dotenv import load_dotenv

VALID_ENVS = {"development", "test", "demo", "production"}
VALID_PROVIDERS = {"offline_demo", "openrouter"}
MIN_PROD_API_KEY_LEN = 16


def _parse_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean setting: {raw!r}")


def _parse_int(raw: Optional[str], default: int, name: str, minimum: int = 1) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if val < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {val}")
    return val


def _parse_float(
    raw: Optional[str], default: float, name: str, minimum: float, maximum: float
) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a finite number, got {raw!r}") from exc
    if not math.isfinite(val) or not (minimum <= val <= maximum):
        raise ValueError(f"{name} must be in [{minimum}, {maximum}], got {val}")
    return val


def _parse_origins(raw: Optional[str], default: list[str]) -> list[str]:
    if raw is None:
        return list(default)
    if raw.strip() == "":
        return []
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    if "*" in origins:
        raise ValueError("Wildcard '*' is not permitted in CORS_ALLOWED_ORIGINS.")
    return origins


@dataclass(frozen=True)
class Settings:
    app_env: str = "development"
    provider_mode: str = "offline_demo"
    demo_mode: bool = True
    api_key: str = ""
    database_url: str = "sqlite:///./smartmeet.db"
    max_upload_bytes: int = 5 * 1024 * 1024
    max_transcript_chars: int = 12000
    max_concurrent_jobs: int = 4
    processing_timeout_seconds: float = 45.0
    max_provider_response_bytes: int = 65536
    openrouter_api_key: str = ""
    openrouter_model: str = "openai/gpt-4o-mini"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    smtp_timeout_seconds: float = 15.0
    cors_allowed_origins: list[str] = field(default_factory=list)
    store_transcript: bool = True
    frontend_dist_dir: str = ""
    log_level: str = "INFO"

    def email_configured(self) -> bool:
        return bool(self.smtp_host.strip() and (self.smtp_from.strip() or self.smtp_user.strip()))

    def auth_required(self) -> bool:
        return bool(self.api_key.strip())

    def is_unauthenticated_demo(self) -> bool:
        return (
            (not self.auth_required())
            and self.demo_mode
            and self.provider_mode == "offline_demo"
        )

    def email_delivery_allowed(self) -> bool:
        return self.email_configured() and not self.is_unauthenticated_demo()

    def validate(self) -> None:
        if self.app_env not in VALID_ENVS:
            raise ValueError(f"APP_ENV must be one of {sorted(VALID_ENVS)}, got {self.app_env!r}")
        if self.provider_mode not in VALID_PROVIDERS:
            raise ValueError(
                f"PROVIDER_MODE must be one of {sorted(VALID_PROVIDERS)}, "
                f"got {self.provider_mode!r}"
            )
        if not self.database_url.startswith("sqlite"):
            raise ValueError("Only SQLite DATABASE_URL values are supported in this baseline.")
        if "*" in self.cors_allowed_origins:
            raise ValueError("Wildcard '*' is not permitted in CORS_ALLOWED_ORIGINS.")
        if self.max_upload_bytes < 1024:
            raise ValueError("MAX_UPLOAD_BYTES must be >= 1024.")
        if self.max_transcript_chars < 100:
            raise ValueError("MAX_TRANSCRIPT_CHARS must be >= 100.")
        if self.max_concurrent_jobs < 1:
            raise ValueError("MAX_CONCURRENT_JOBS must be >= 1.")
        if self.app_env == "production":
            if len(self.api_key.strip()) < MIN_PROD_API_KEY_LEN:
                raise ValueError(
                    f"In production, API_KEY must be at least {MIN_PROD_API_KEY_LEN} characters."
                )
            if self.provider_mode == "offline_demo" or self.demo_mode:
                raise ValueError("Offline demo mode is not permitted in production.")

    @classmethod
    def from_env(cls, env_file: Optional[str] = ".env") -> "Settings":
        if env_file:
            load_dotenv(env_file, override=False)
        app_env = os.getenv("APP_ENV", "development").strip().lower()
        default_provider = "openrouter" if app_env == "production" else "offline_demo"
        default_demo = app_env != "production"
        default_origins = (
            [] if app_env == "production" else ["http://localhost:5173", "http://127.0.0.1:5173"]
        )
        cfg = cls(
            app_env=app_env,
            provider_mode=os.getenv("PROVIDER_MODE", default_provider).strip().lower(),
            demo_mode=_parse_bool(os.getenv("DEMO_MODE"), default_demo),
            api_key=os.getenv("API_KEY", "").strip(),
            database_url=os.getenv("DATABASE_URL", "sqlite:///./smartmeet.db").strip(),
            max_upload_bytes=_parse_int(
                os.getenv("MAX_UPLOAD_BYTES"), 5 * 1024 * 1024, "MAX_UPLOAD_BYTES", 1024
            ),
            max_transcript_chars=_parse_int(
                os.getenv("MAX_TRANSCRIPT_CHARS"), 12000, "MAX_TRANSCRIPT_CHARS", 100
            ),
            max_concurrent_jobs=_parse_int(
                os.getenv("MAX_CONCURRENT_JOBS"), 4, "MAX_CONCURRENT_JOBS", 1
            ),
            processing_timeout_seconds=_parse_float(
                os.getenv("PROCESSING_TIMEOUT_SECONDS"),
                45.0,
                "PROCESSING_TIMEOUT_SECONDS",
                1.0,
                300.0,
            ),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip(),
            openrouter_base_url=os.getenv(
                "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
            )
            .strip()
            .rstrip("/"),
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=_parse_int(os.getenv("SMTP_PORT"), 587, "SMTP_PORT", 1),
            smtp_user=os.getenv("SMTP_USER", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_use_tls=_parse_bool(os.getenv("SMTP_USE_TLS"), True),
            smtp_timeout_seconds=_parse_float(
                os.getenv("SMTP_TIMEOUT_SECONDS"),
                15.0,
                "SMTP_TIMEOUT_SECONDS",
                1.0,
                120.0,
            ),
            cors_allowed_origins=_parse_origins(
                os.getenv("CORS_ALLOWED_ORIGINS"), default_origins
            ),
            store_transcript=_parse_bool(os.getenv("STORE_TRANSCRIPT"), True),
            frontend_dist_dir=os.getenv("FRONTEND_DIST_DIR", "").strip(),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
        cfg.validate()
        return cfg


settings = Settings.from_env()
