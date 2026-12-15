from __future__ import annotations

import getpass
import platform
from typing import Any

SERVICE_NAME = "VOICEBRIDGE"
TOKEN_USERNAME = "device-token"
MAX_TOKEN_LENGTH = 4096


class CredentialStoreError(RuntimeError):
    """Raised when a trusted operating-system credential store is unavailable."""


def _trusted_backend(keyring_module: Any) -> Any:
    try:
        backend = keyring_module.get_keyring()
        priority = float(backend.priority)
    except Exception as exc:
        raise CredentialStoreError(
            "The operating-system credential store is unavailable or locked."
        ) from exc
    module = type(backend).__module__.lower()
    system = platform.system().lower()
    allowed = {
        "windows": ("keyring.backends.windows",),
        "darwin": ("keyring.backends.macos",),
        "linux": ("keyring.backends.secretservice",),
    }.get(system, ())
    if not allowed or not any(module.startswith(prefix) for prefix in allowed):
        raise CredentialStoreError(
            "A supported OS credential store is unavailable. Configure Windows Credential Manager, "
            "macOS Keychain, or Linux Secret Service before storing a device token."
        )
    if priority <= 0:
        raise CredentialStoreError("The selected OS credential store is unavailable.")
    return backend


def _load_keyring() -> tuple[Any, Any]:
    try:
        import keyring
    except ImportError as exc:
        raise CredentialStoreError(
            "The keyring package is not installed. Install the agent's credential-store dependencies."
        ) from exc
    backend = _trusted_backend(keyring)
    return keyring, backend


def store_device_token(token: str) -> None:
    token = token.strip()
    if not token or len(token) > MAX_TOKEN_LENGTH or any(ch.isspace() for ch in token):
        raise ValueError("The device token is empty, too long, or contains whitespace.")
    keyring, _ = _load_keyring()
    try:
        keyring.set_password(SERVICE_NAME, TOKEN_USERNAME, token)
    except Exception as exc:
        raise CredentialStoreError("The operating-system credential store rejected the token.") from exc


def load_device_token() -> str | None:
    keyring, _ = _load_keyring()
    try:
        token = keyring.get_password(SERVICE_NAME, TOKEN_USERNAME)
    except Exception as exc:
        raise CredentialStoreError("The operating-system credential store could not be read.") from exc
    if token is not None and (not token or len(token) > MAX_TOKEN_LENGTH or any(ch.isspace() for ch in token)):
        raise CredentialStoreError("The stored device token failed validation.")
    return token


def clear_device_token() -> None:
    keyring, _ = _load_keyring()
    try:
        keyring.delete_password(SERVICE_NAME, TOKEN_USERNAME)
    except Exception as exc:
        # Only treat the documented missing-entry error as an already-cleared token.
        if type(exc).__name__ != "PasswordDeleteError":
            raise CredentialStoreError("The operating-system credential store could not clear the token.") from exc


def prompt_and_store_device_token() -> None:
    token = getpass.getpass("VOICEBRIDGE device token (input hidden): ")
    store_device_token(token)
