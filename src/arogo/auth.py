"""One local operator, explicit console pairing, memory-only browser sessions."""

import os
import secrets
import time

from pydantic import Field

from .errors import ArogoError
from .models import Model

COOKIE = "arogo_session"


class Login(Model):
    token: str = Field(min_length=32, max_length=256)


class OperatorAuth:
    def __init__(self):
        supplied = os.environ.get("AROGO_OPERATOR_TOKEN")
        if supplied is not None and not 32 <= len(supplied) <= 256:
            raise ArogoError(
                "operator_configuration", "AROGO_OPERATOR_TOKEN needs 32–256 characters."
            )
        self.token = supplied or secrets.token_urlsafe(32)
        self.generated = supplied is None
        self.session = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(32)
        self.preview_key = secrets.token_bytes(32)  # Signs workspace previews; rotates.
        self.expires = 0.0
        self.failures = []

    def bearer(self, request) -> bool:
        value = request.headers.get("authorization", "")
        return len(value) <= 263 and secrets.compare_digest(
            value.encode(), f"Bearer {self.token}".encode()
        )

    def browser(self, request) -> bool:
        value = request.cookies.get(COOKIE, "")
        return (
            len(value) <= 256
            and time.monotonic() < self.expires
            and secrets.compare_digest(value.encode(), self.session.encode())
        )

    def authenticated(self, request) -> bool:
        return self.bearer(request) or self.browser(request)

    def authorize(self, request):
        if self.bearer(request):
            return
        if not self.browser(request):
            raise ArogoError(
                "operator_required", "Unlock Arogo with the code shown in its local console.", 401
            )
        if request.method not in {"GET", "HEAD"}:
            value = request.headers.get("x-arogo-csrf", "")
            if not secrets.compare_digest(value.encode(), self.csrf.encode()):
                raise ArogoError(
                    "csrf_required", "Reload Arogo to renew the operator session.", 403
                )

    def login(self, token):
        now = time.monotonic()
        self.failures = [t for t in self.failures if t > now - 60]
        if len(self.failures) >= 10:
            raise ArogoError("login_limited", "Too many incorrect codes; wait one minute.", 429)
        if not secrets.compare_digest(token.encode(), self.token.encode()):
            self.failures.append(now)
            raise ArogoError("operator_required", "Incorrect operator code.", 401)
        self.failures.clear()
        self.session = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(32)
        self.preview_key = secrets.token_bytes(32)
        self.expires = now + 12 * 60 * 60
