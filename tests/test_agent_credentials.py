import pytest

from agents.common.credentials import CredentialStoreError, _trusted_backend


class FakeSecretService:
    priority = 1


class FakeWindowsVault:
    priority = 1


def test_linux_credential_store_accepts_secret_service(monkeypatch):
    import agents.common.credentials as credentials

    monkeypatch.setattr(credentials.platform, "system", lambda: "Linux")
    backend = FakeSecretService()
    backend.__class__.__module__ = "keyring.backends.SecretService"
    selected = _trusted_backend(type("KeyringModule", (), {"get_keyring": lambda: backend}))
    assert selected is backend


def test_linux_credential_store_rejects_plaintext_or_unknown_backend(monkeypatch):
    import agents.common.credentials as credentials

    monkeypatch.setattr(credentials.platform, "system", lambda: "Linux")
    backend = FakeWindowsVault()
    backend.__class__.__module__ = "keyrings.alt.file"
    with pytest.raises(CredentialStoreError):
        _trusted_backend(type("KeyringModule", (), {"get_keyring": lambda: backend}))


def test_credential_store_rejects_unknown_operating_system(monkeypatch):
    import agents.common.credentials as credentials

    monkeypatch.setattr(credentials.platform, "system", lambda: "FreeBSD")
    backend = FakeSecretService()
    backend.__class__.__module__ = "keyring.backends.SecretService"
    with pytest.raises(CredentialStoreError):
        _trusted_backend(type("KeyringModule", (), {"get_keyring": lambda: backend}))
