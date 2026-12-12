class ApiError(Exception):
    """An error with an HTTP status that is safe to show to the user."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message
