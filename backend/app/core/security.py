import hmac
from typing import Optional

from starlette.requests import Request

from app.core.config import Settings
from app.core.errors import AuthNotConfiguredError, UnauthorizedError


def _parse_bearer(header: Optional[str]) -> Optional[str]:
    if header is None:
        return None
    parts = header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise UnauthorizedError()
    return parts[1].strip()


def enforce_access(request: Request, cfg: Settings) -> None:
    """Enforce API-key auth, or allow explicitly restricted offline demo mode."""
    configured_key = cfg.api_key.strip()
    if not configured_key:
        if cfg.demo_mode and cfg.provider_mode == "offline_demo" and cfg.app_env != "production":
            return
        raise AuthNotConfiguredError()

    x_api_key_raw = request.headers.get("x-api-key")
    x_api_key = x_api_key_raw.strip() if x_api_key_raw is not None else None
    bearer = _parse_bearer(request.headers.get("authorization"))

    if x_api_key is not None and not x_api_key:
        raise UnauthorizedError()

    if x_api_key is not None and bearer is not None:
        if not hmac.compare_digest(x_api_key, bearer):
            raise UnauthorizedError()
        presented = x_api_key
    elif x_api_key is not None:
        presented = x_api_key
    elif bearer is not None:
        presented = bearer
    else:
        raise UnauthorizedError()

    if not hmac.compare_digest(presented.encode("utf-8"), configured_key.encode("utf-8")):
        raise UnauthorizedError()
