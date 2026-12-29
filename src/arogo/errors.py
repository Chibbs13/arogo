class ArogoError(Exception):
    """An expected failure safe to display, without raw provider/tool exceptions."""

    def __init__(
        self, code: str, message: str, status: int = 400, *, no_effect=False, recoverable=False
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.no_effect = no_effect
        self.recoverable = recoverable
        self.run_id: str | None = None
        # Adapters may preserve metered usage even when the response content is invalid.
        self.metered = None


def reject(code, message, *, recoverable=False):
    raise ArogoError(code, message, no_effect=True, recoverable=recoverable)


def provider_not_chosen() -> ArogoError:
    return ArogoError(
        "provider_not_chosen",
        "Arogo has no model yet, so it cannot reply. See “Choose a model” in the read me.",
        503,
    )
