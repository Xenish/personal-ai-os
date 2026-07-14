class ApplicationError(Exception):
    """Base application error."""


class NotFoundError(ApplicationError):
    """Raised when a requested resource does not exist."""


class ConflictError(ApplicationError):
    """Raised when the requested operation conflicts with current state."""


class AuthorizationError(ApplicationError):
    """Raised when authentication or authorization fails."""
