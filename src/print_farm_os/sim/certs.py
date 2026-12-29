"""Self-signed certificates for simulated printers (CN = serial, like the real ones)."""

from __future__ import annotations

import datetime as dt
import ssl
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def make_cert(common_name: str, directory: Path) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / f"{common_name}.crt"
    key_path = directory / f"{common_name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def server_context(
    common_name: str, directory: Path | None = None, *, reuse: bool = False
) -> ssl.SSLContext:
    """A TLS server context with a self-signed certificate for ``common_name``.

    ``reuse``: keep using the certificate already in ``directory`` instead of making a new one,
    so a client that pinned its fingerprint still trusts the server after a restart.
    """
    d = directory or Path(tempfile.mkdtemp(prefix="pfos-sim-"))
    d.mkdir(parents=True, exist_ok=True)
    cert, key = d / f"{common_name}.crt", d / f"{common_name}.key"
    if not (reuse and cert.is_file() and key.is_file()):
        cert, key = make_cert(common_name, d)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx
