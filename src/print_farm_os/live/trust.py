"""Trust on first use for printer TLS certificates.

Bambu printers present a certificate from Bambu Lab's private CA with the serial as its CN.
Print Farm OS does not ship that CA, so it pins the SHA-256 fingerprint of the certificate seen
on the first successful connection and refuses to send the access code to a host presenting a
different one. An operator can clear the pin (``DELETE /api/v1/printers/{id}/trust``) after,
for example, a mainboard replacement.
"""

from __future__ import annotations

import hashlib
import re
import socket
import ssl
from dataclasses import dataclass
from pathlib import Path

_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


class UntrustedCertificate(Exception):
    def __init__(self, expected: str, got: str) -> None:
        super().__init__(
            f"certificate fingerprint changed: pinned {expected[:16]}..., got {got[:16]}..."
        )
        self.expected = expected
        self.got = got


def client_context() -> ssl.SSLContext:
    """TLS context for printers: no CA verification (TOFU instead), TLS 1.2 at most.

    Community finding (ha-bambulab): newer Bambu firmware hangs on TLS 1.3 handshakes.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def fingerprint_of(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def fetch_fingerprint(host: str, port: int, timeout: float = 5.0) -> str:
    with (
        socket.create_connection((host, port), timeout=timeout) as raw,
        client_context().wrap_socket(raw, server_hostname=None) as tls,
    ):
        der = tls.getpeercert(binary_form=True)
    if not der:
        raise ssl.SSLError("printer presented no certificate")
    return fingerprint_of(der)


@dataclass
class TrustStore:
    directory: Path

    def _path(self, identity: str) -> Path:
        return self.directory / f"{_SAFE.sub('_', identity)}.sha256"

    def pinned(self, identity: str) -> str | None:
        p = self._path(identity)
        return p.read_text(encoding="ascii").strip() if p.exists() else None

    def pin(self, identity: str, fingerprint: str) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(identity).write_text(fingerprint + "\n", encoding="ascii")

    def clear(self, identity: str) -> bool:
        p = self._path(identity)
        if p.exists():
            p.unlink()
            return True
        return False

    def check(self, identity: str, fingerprint: str) -> bool:
        """True if newly pinned or matching; raises ``UntrustedCertificate`` on a mismatch."""
        expected = self.pinned(identity)
        if expected is None:
            self.pin(identity, fingerprint)
            return True
        if expected != fingerprint:
            raise UntrustedCertificate(expected, fingerprint)
        return True
