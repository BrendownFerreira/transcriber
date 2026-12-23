class AppError(Exception):
    """A failure with a stable code and a sentence that tells the user what to do."""

    def __init__(self, code: str, message: str, status: int = 400, headers=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.headers: dict[str, str] | None = headers


def storage_full() -> AppError:
    return AppError("storage_full", "The disk is full; remove old jobs first.", 507)


class Cancelled(Exception):
    pass
