class JobExecutionError(Exception):
    def __init__(
        self,
        *,
        error_code: str,
        error_message: str,
        retryable: bool = False,
        result: dict[str, object] | None = None,
    ) -> None:
        super().__init__(error_message)
        self.error_code = error_code
        self.error_message = error_message
        self.retryable = retryable
        self.result = result


class LeaseLostError(Exception):
    """Raised when a worker no longer owns a job attempt lease."""
