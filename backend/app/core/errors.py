from typing import Optional


class SmartMeetError(Exception):
    status_code: int = 500
    error_code: str = "internal_error"
    public_detail: str = "An unexpected error occurred."

    def __init__(
        self,
        public_detail: Optional[str] = None,
        *,
        error_code: Optional[str] = None,
        status_code: Optional[int] = None,
    ) -> None:
        if public_detail is not None:
            self.public_detail = public_detail
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code
        super().__init__(self.public_detail)


class BadRequestError(SmartMeetError):
    status_code = 400
    error_code = "bad_request"
    public_detail = "Invalid request."


class EmptyUploadError(SmartMeetError):
    status_code = 400
    error_code = "empty_upload"
    public_detail = "Uploaded audio file is empty."


class InvalidFormatError(SmartMeetError):
    status_code = 415
    error_code = "invalid_format"
    public_detail = "Unsupported audio format. Supported formats: .wav, .mp3, .m4a, .ogg."


class UploadTooLargeError(SmartMeetError):
    status_code = 413
    error_code = "upload_too_large"
    public_detail = "Uploaded audio file exceeds the maximum allowed size."


class TranscriptionProviderRequiredError(SmartMeetError):
    status_code = 422
    error_code = "transcription_provider_required"
    public_detail = (
        "Offline demonstration mode only processes the bundled sample meeting audio "
        "(verified by SHA-256). Configure a real transcription provider to process arbitrary audio."
    )


class UnauthorizedError(SmartMeetError):
    status_code = 401
    error_code = "unauthorized"
    public_detail = "Invalid or missing API credentials."


class AuthNotConfiguredError(SmartMeetError):
    status_code = 503
    error_code = "auth_not_configured"
    public_detail = "Authentication is not configured for this server."


class NotFoundError(SmartMeetError):
    status_code = 404
    error_code = "not_found"
    public_detail = "Meeting record not found."


class ConcurrencyLimitError(SmartMeetError):
    status_code = 429
    error_code = "concurrency_limit"
    public_detail = "Server is busy processing other meetings. Please retry shortly."


class ProcessingTimeoutError(SmartMeetError):
    status_code = 504
    error_code = "processing_timeout"
    public_detail = "Meeting processing timed out."


class ProviderNotConfiguredError(SmartMeetError):
    status_code = 503
    error_code = "provider_not_configured"
    public_detail = "Required provider is not configured."


class ProviderUnavailableError(SmartMeetError):
    status_code = 502
    error_code = "provider_unavailable"
    public_detail = "External processing provider request failed."


class InvalidProviderResponseError(SmartMeetError):
    status_code = 502
    error_code = "invalid_provider_response"
    public_detail = "Processing provider returned a malformed response."
