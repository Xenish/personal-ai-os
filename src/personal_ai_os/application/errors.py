class ApplicationError(Exception):
    """Base application error."""


class NotFoundError(ApplicationError):
    """Raised when a requested resource does not exist."""


class ConflictError(ApplicationError):
    """Raised when the requested operation conflicts with current state."""


class CodedConflictError(ConflictError):
    """Raised when a conflict should expose a stable safe error code."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message

    def __str__(self) -> str:
        return self.message


class AuthorizationError(ApplicationError):
    """Raised when authentication or authorization fails."""


class InvalidRequestError(ApplicationError):
    """Raised when input validation fails at the application boundary."""


class PayloadTooLargeError(ApplicationError):
    """Raised when an uploaded payload exceeds configured limits."""
