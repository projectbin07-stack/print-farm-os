"""Printer access codes are secrets: they never go into the database, logs or API responses.

The default store is the operating system's credential store through ``keyring`` (Windows
Credential Manager, macOS Keychain, Secret Service on Linux). The database keeps only whether a
printer has a stored code. ``MemorySecretStore`` is for tests and the demo.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Protocol

SERVICE = "print-farm-os"


class SecretStoreError(RuntimeError):
    pass


class SecretStore(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> None: ...


class MemorySecretStore:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._data.get(key)

    def set(self, key: str, value: str) -> None:
        with self._lock:
            self._data[key] = value

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)


class KeyringSecretStore:
    def __init__(self, service: str = SERVICE) -> None:
        try:
            import keyring
            from keyring.errors import KeyringError
        except ImportError as exc:  # pragma: no cover - keyring is a dependency
            raise SecretStoreError("the keyring package is not installed") from exc
        self._keyring = keyring
        self._error = KeyringError
        self._service = service

    def get(self, key: str) -> str | None:
        try:
            return self._keyring.get_password(self._service, key)
        except self._error as exc:
            raise SecretStoreError(f"credential store read failed: {exc}") from exc

    def set(self, key: str, value: str) -> None:
        try:
            self._keyring.set_password(self._service, key, value)
        except self._error as exc:
            raise SecretStoreError(f"credential store write failed: {exc}") from exc

    def delete(self, key: str) -> None:
        with contextlib.suppress(self._error):
            self._keyring.delete_password(self._service, key)


def printer_secret_key(printer_id: int) -> str:
    return f"printer/{printer_id}/access-code"


def make_secret_store(backend: str) -> SecretStore:
    if backend == "memory":
        return MemorySecretStore()
    if backend == "keyring":
        return KeyringSecretStore()
    raise SecretStoreError(f"unknown secret backend {backend!r}")
