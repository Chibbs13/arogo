"""API keys in Windows Credential Manager, under the current user's account. Nowhere else:
without it a key is refused, never written to a file, the database, a log or a backup."""

import os

from .errors import ArogoError

NOT_FOUND = 1168


def unavailable() -> ArogoError:
    return ArogoError(
        "credential_storage",
        "Windows Credential Manager is not available, so Arogo cannot keep an API key safely. "
        "Nothing was saved.",
        503,
    )


def _store():
    if os.name != "nt":
        raise unavailable()
    try:
        import pywintypes
        import win32cred
    except ImportError as exc:
        raise unavailable() from exc
    return win32cred, pywintypes.error


def _target(provider: str) -> str:
    return f"Arogo/{provider}-api-key"


def available() -> bool:
    try:
        _store()
    except ArogoError:
        return False
    return True


def read(provider: str) -> str | None:
    store, error = _store()
    try:
        saved = store.CredRead(_target(provider), store.CRED_TYPE_GENERIC)
    except error as exc:
        if exc.winerror == NOT_FOUND:
            return None
        raise unavailable() from None
    return saved["CredentialBlob"].decode("utf-16-le")


def save(provider: str, key: str) -> None:
    store, error = _store()
    try:
        store.CredWrite(
            {
                "Type": store.CRED_TYPE_GENERIC,
                "TargetName": _target(provider),
                "UserName": "Arogo",
                "CredentialBlob": key,
                "Persist": store.CRED_PERSIST_LOCAL_MACHINE,  # Never roams to other computers.
            }
        )
    except error:
        raise unavailable() from None
    if read(provider) != key:
        raise unavailable()


def delete(provider: str) -> None:
    store, error = _store()
    try:
        store.CredDelete(_target(provider), store.CRED_TYPE_GENERIC)
    except error as exc:
        if exc.winerror != NOT_FOUND:
            raise unavailable() from None
