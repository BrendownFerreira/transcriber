class AppError(Exception):
    """A failure with a stable code and a sentence that tells the user what to do."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class Cancelled(Exception):
    pass
