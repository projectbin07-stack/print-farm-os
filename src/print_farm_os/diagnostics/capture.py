"""A read-only session with one printer: probe TCP and TLS, sign in over MQTT, record reports.

Everything sent to the printer is listed here, and nothing else in the validation kit talks
to a printer:

- a TCP connection and a TLS handshake (once to read the certificate, once for MQTT);
- MQTT CONNECT with the user ``bblp`` and the access code, as the app does;
- SUBSCRIBE to the printer's report topic;
- one PUBLISH of the status request (``pushall``) the app also sends on connect;
- MQTT keep-alive pings and DISCONNECT.

No print, motion, temperature or file command is sent: :func:`_request_status` holds the only
``publish`` call of this module, and a test checks that.
"""

from __future__ import annotations

import socket
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import paho.mqtt.client as mqtt
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from paho.mqtt.enums import CallbackAPIVersion

from ..live.bambu import protocol
from ..live.bambu.client import is_auth_failure
from ..live.trust import client_context, fingerprint_of

CONNECT_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class TlsInfo:
    version: str | None
    cipher: str | None
    fingerprint: str
    subject_cn: str | None = None
    issuer: str | None = None
    self_signed: bool | None = None
    not_after: str | None = None
    key: str | None = None
    parse_error: str | None = None


@dataclass
class Session:
    """Everything observed during one validation session. Holds raw, unredacted data."""

    started_at: datetime
    tcp_ms: float | None = None
    tcp_error: str | None = None
    tls: TlsInfo | None = None
    tls_error: str | None = None
    mqtt_error: str | None = None
    connack: int | None = None
    connack_text: str | None = None
    auth_refused: bool = False
    connected: bool = False
    certificate_matches_probe: bool | None = None
    # (seconds since subscribing, topic, payload) for every message received
    frames: list[tuple[float, str, bytes]] = field(default_factory=list)
    # (topic, payload) for every message this tool published
    published: list[tuple[str, bytes]] = field(default_factory=list)
    duration_s: float = 0.0
    interrupted: bool = False
    closed_early: str | None = None

    @property
    def fatal(self) -> str | None:
        """Why the session could not be completed, or None when it ran."""
        if self.tcp_error:
            return "the printer could not be reached"
        if self.tls_error:
            return "the TLS handshake failed"
        if self.auth_refused:
            return "the printer refused the access code"
        if self.mqtt_error:
            return "the MQTT connection failed"
        if not self.connected:
            return "the MQTT connection was not established"
        return None


def _name_attr(name: x509.Name, oid: x509.ObjectIdentifier) -> str | None:
    attrs = name.get_attributes_for_oid(oid)
    value = attrs[0].value if attrs else None
    return value if isinstance(value, str) else (value.decode() if value else None)


def describe_certificate(der: bytes, version: str | None, cipher: str | None) -> TlsInfo:
    fingerprint = fingerprint_of(der)
    try:
        cert = x509.load_der_x509_certificate(der)
        public = cert.public_key()
        if isinstance(public, ec.EllipticCurvePublicKey):
            key: str | None = f"EC {public.curve.name}"
        elif isinstance(public, rsa.RSAPublicKey):
            key = f"RSA {public.key_size}"
        else:
            key = type(public).__name__
        issuer_cn = _name_attr(cert.issuer, NameOID.COMMON_NAME)
        issuer_org = _name_attr(cert.issuer, NameOID.ORGANIZATION_NAME)
        issuer = ", ".join(x for x in (issuer_cn, issuer_org) if x) or None
        return TlsInfo(
            version=version,
            cipher=cipher,
            fingerprint=fingerprint,
            subject_cn=_name_attr(cert.subject, NameOID.COMMON_NAME),
            issuer=issuer,
            self_signed=cert.issuer == cert.subject,
            not_after=cert.not_valid_after_utc.date().isoformat(),
            key=key,
        )
    except Exception as exc:  # an unreadable certificate is a finding, not a crash
        return TlsInfo(version, cipher, fingerprint, parse_error=f"{type(exc).__name__}: {exc}")


def probe(session: Session, host: str, port: int, timeout: float = 5.0) -> bool:
    """TCP connect and TLS handshake. Fills ``session``; False when either failed."""
    started = time.monotonic()
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        session.tcp_error = f"{type(exc).__name__}: {exc}"
        return False
    session.tcp_ms = (time.monotonic() - started) * 1000.0
    try:
        with raw, client_context().wrap_socket(raw, server_hostname=None) as tls:
            der = tls.getpeercert(binary_form=True)
            version = tls.version()
            cipher = tls.cipher()
    except (OSError, ssl.SSLError) as exc:
        session.tls_error = f"{type(exc).__name__}: {exc}"
        return False
    if not der:
        session.tls_error = "the printer presented no certificate"
        return False
    session.tls = describe_certificate(der, version, cipher[0] if cipher else None)
    return True


def _request_status(client: mqtt.Client, serial: str, session: Session) -> None:
    """Publish the status request. The only message this kit ever publishes to a printer."""
    topic, payload = protocol.request_topic(serial), protocol.pushall()
    session.published.append((topic, payload))
    client.publish(topic, payload, qos=0)


def run_session(
    *,
    host: str,
    port: int,
    serial: str,
    access_code: str,
    seconds: float,
    on_progress: Callable[[str], None] | None = None,
) -> Session:
    """Probe the printer, then record its reports for ``seconds``. Never raises for I/O errors."""
    session = Session(started_at=datetime.now(timezone.utc))
    say = on_progress or (lambda _text: None)
    if not probe(session, host, port):
        return session
    assert session.tls is not None
    expected = session.tls.fingerprint

    ready = threading.Event()
    ended = threading.Event()
    stopping = threading.Event()
    t0 = [0.0]

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"print-farm-os-validate-{int(time.time())}",
        protocol=mqtt.MQTTv311,
    )
    client.username_pw_set(protocol.USERNAME, access_code)
    client.tls_set_context(client_context())
    client.tls_insecure_set(True)  # identity is checked by fingerprint, like the app

    def on_connect(c: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
        if ready.is_set() or ended.is_set():
            # paho reconnects by itself after a drop. One sign-in and one status request are
            # all this check sends, so a second CONNACK is not acted on.
            return
        value = getattr(rc, "value", rc)
        session.connack = value if isinstance(value, int) else None
        session.connack_text = str(rc)
        if value != 0:
            session.auth_refused = is_auth_failure(rc)
            if not session.auth_refused:
                session.mqtt_error = f"connection refused: {rc}"
            ended.set()
            return
        sock = c.socket()
        der = sock.getpeercert(binary_form=True) if isinstance(sock, ssl.SSLSocket) else None
        session.certificate_matches_probe = bool(der) and fingerprint_of(der or b"") == expected
        if not session.certificate_matches_probe:
            # The app refuses to go on here, before using the session; so does this check.
            session.mqtt_error = "the certificate changed between the probe and the MQTT session"
            ended.set()
            return
        session.connected = True
        t0[0] = time.monotonic()
        c.subscribe(protocol.report_topic(serial), qos=0)
        _request_status(c, serial, session)
        ready.set()

    def on_message(_c: mqtt.Client, _u: Any, msg: mqtt.MQTTMessage) -> None:
        session.frames.append((time.monotonic() - t0[0], msg.topic, bytes(msg.payload)))

    def on_disconnect(_c: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
        if ready.is_set() and not stopping.is_set():
            session.closed_early = f"the printer closed the connection ({rc})"
        ended.set()

    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect
    try:
        client.connect(host, port, keepalive=30)
    except (OSError, ssl.SSLError) as exc:
        session.mqtt_error = f"{type(exc).__name__}: {exc}"
        return session
    client.loop_start()
    try:
        deadline = time.monotonic() + CONNECT_TIMEOUT_S
        while not ready.is_set() and not ended.is_set() and time.monotonic() < deadline:
            time.sleep(0.02)
        if ready.is_set():
            say(f"Signed in. Listening for {seconds:g} s (nothing else is sent) ...")
            end = t0[0] + seconds
            try:
                while time.monotonic() < end and not ended.is_set():
                    time.sleep(min(0.05, max(0.0, end - time.monotonic())))
            except KeyboardInterrupt:
                session.interrupted = True
            session.duration_s = time.monotonic() - t0[0]
        elif not ended.is_set():
            session.mqtt_error = f"no answer to the MQTT sign-in within {CONNECT_TIMEOUT_S:g} s"
    finally:
        stopping.set()
        client.disconnect()
        client.loop_stop()
    return session
