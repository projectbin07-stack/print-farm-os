"""Just enough of an MQTT 3.1.1 server to stand in for a printer's LAN broker.

Supports CONNECT (with username/password check), SUBSCRIBE, PUBLISH QoS 0/1 from the client,
PINGREQ and DISCONNECT. The server publishes QoS 0 messages to subscribed clients.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

CONNECT, CONNACK, PUBLISH, PUBACK = 1, 2, 3, 4
SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 12, 13, 14


def encode_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(ptype: int, flags: int, body: bytes) -> bytes:
    return bytes([(ptype << 4) | flags]) + encode_length(len(body)) + body


def utf8(s: str) -> bytes:
    b = s.encode()
    return struct.pack("!H", len(b)) + b


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    head = await reader.readexactly(1)
    mult, length = 1, 0
    for _ in range(4):
        b = (await reader.readexactly(1))[0]
        length += (b & 0x7F) * mult
        if not b & 0x80:
            break
        mult *= 128
    else:
        raise ValueError("malformed remaining length")
    body = await reader.readexactly(length) if length else b""
    return head[0] >> 4, head[0] & 0x0F, body


def _string(body: bytes, i: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("!H", body, i)
    return body[i + 2 : i + 2 + n].decode(), i + 2 + n


@dataclass
class _Session:
    writer: asyncio.StreamWriter
    topics: set[str] = field(default_factory=set)


class MiniBroker:
    def __init__(
        self,
        username: str,
        password: str,
        on_publish: Callable[[str, bytes], None],
        on_subscribe: Callable[[str], None] | None = None,
    ) -> None:
        self.username = username
        self.password = password
        self._on_publish = on_publish
        self._on_subscribe = on_subscribe
        self._sessions: list[_Session] = []
        self.connections = 0
        self.rejected = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session: _Session | None = None
        try:
            ptype, _, body = await asyncio.wait_for(read_packet(reader), 10)
            if ptype != CONNECT:
                return
            session = self._connect(body, writer)
            await writer.drain()
            if session is None:
                return
            while True:
                ptype, flags, body = await read_packet(reader)
                if ptype == PUBLISH:
                    topic, i = _string(body, 0)
                    qos = (flags >> 1) & 3
                    if qos:
                        (pid,) = struct.unpack_from("!H", body, i)
                        i += 2
                        writer.write(packet(PUBACK, 0, struct.pack("!H", pid)))
                    self._on_publish(topic, body[i:])
                elif ptype == SUBSCRIBE:
                    (pid,) = struct.unpack_from("!H", body, 0)
                    i, granted = 2, bytearray()
                    while i < len(body):
                        topic, i = _string(body, i)
                        i += 1  # requested QoS
                        session.topics.add(topic)
                        granted.append(0)
                        if self._on_subscribe:
                            self._on_subscribe(topic)
                    writer.write(packet(SUBACK, 0, struct.pack("!H", pid) + bytes(granted)))
                elif ptype == PINGREQ:
                    writer.write(packet(PINGRESP, 0, b""))
                elif ptype == DISCONNECT:
                    return
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError, OSError):
            pass
        except Exception:
            log.exception("simulated broker error")
        finally:
            if session in self._sessions:
                self._sessions.remove(session)  # type: ignore[arg-type]
            writer.close()

    def _connect(self, body: bytes, writer: asyncio.StreamWriter) -> _Session | None:
        _proto, i = _string(body, 0)
        i += 1  # level
        flags = body[i]
        i += 3  # flags + keepalive
        _client_id, i = _string(body, i)
        if flags & 0x04:  # will
            _, i = _string(body, i)
            _, i = _string(body, i)
        user = pw = None
        if flags & 0x80:
            user, i = _string(body, i)
        if flags & 0x40:
            pw, i = _string(body, i)
        if user != self.username or pw != self.password:
            self.rejected += 1
            writer.write(packet(CONNACK, 0, bytes([0, 4])))  # bad username or password
            return None
        writer.write(packet(CONNACK, 0, bytes([0, 0])))
        self.connections += 1
        s = _Session(writer)
        self._sessions.append(s)
        return s

    def publish(self, topic: str, payload: bytes) -> None:
        data = packet(PUBLISH, 0, utf8(topic) + payload)
        for s in list(self._sessions):
            if topic in s.topics and not s.writer.is_closing():
                s.writer.write(data)

    def drop_all(self) -> None:
        for s in list(self._sessions):
            s.writer.close()
        self._sessions.clear()
