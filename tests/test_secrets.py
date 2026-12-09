from __future__ import annotations

from collections.abc import Iterator

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError, PasswordDeleteError

from print_farm_os.secrets import (
    KeyringSecretStore,
    MemorySecretStore,
    SecretStoreError,
    make_secret_store,
    printer_secret_key,
)


class DictKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}
        self.broken = False

    def get_password(self, service: str, username: str) -> str | None:
        if self.broken:
            raise KeyringError("locked")
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.broken:
            raise KeyringError("locked")
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.data:
            raise PasswordDeleteError("missing")
        del self.data[(service, username)]


@pytest.fixture
def backend() -> Iterator[DictKeyring]:
    old = keyring.get_keyring()
    kr = DictKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


def test_keyring_store_roundtrip(backend: DictKeyring) -> None:
    store = make_secret_store("keyring")
    assert isinstance(store, KeyringSecretStore)
    key = printer_secret_key(3)
    store.set(key, "abcd1234")
    assert backend.data[("print-farm-os", "printer/3/access-code")] == "abcd1234"
    assert store.get(key) == "abcd1234"
    store.delete(key)
    store.delete(key)  # deleting a missing secret is not an error
    assert store.get(key) is None


def test_keyring_failures_become_secret_store_errors(backend: DictKeyring) -> None:
    backend.broken = True
    store = KeyringSecretStore()
    with pytest.raises(SecretStoreError, match="read failed"):
        store.get("x")
    with pytest.raises(SecretStoreError, match="write failed"):
        store.set("x", "y")


def test_memory_store_and_unknown_backend() -> None:
    m = make_secret_store("memory")
    assert isinstance(m, MemorySecretStore)
    m.set("a", "b")
    assert m.get("a") == "b"
    with pytest.raises(SecretStoreError):
        make_secret_store("plaintext")
