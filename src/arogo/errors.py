class ArogoError(Exception):
    """An expected failure safe to display, without raw provider/tool exceptions."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.run_id: str | None = None
        # Adapters may preserve metered usage even when the response content is invalid.
        self.metered = None
