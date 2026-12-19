"""A connection to the auth server or a world server: frames and the packet cipher.

A frame is a 4-byte size (counting the whole frame), a 2-byte message id and the
payload. On the auth server the client's hello goes in a plain frame and the
server answers inside ServerAuthEncrypted. On a world server every message is
encrypted: the client's inside ClientEncrypted, the server's inside
ServerRealmEncrypted (each wrapper's payload is a 4-byte length + 4, then the
encrypted message id and payload). The key starts as the one made from the
client build and becomes the session key's after ClientHelloRealm.

Reference: `BezgelorProtocol.Framing`, `BezgelorProtocol.Connection` and the
headless client the server's end-to-end tests use (`BezgelorWorld.TestClient`).
"""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Callable

from . import client_messages as cm
from . import opcodes as op
from .crypto import PacketCrypt, key_from_auth_build, key_from_ticket

__all__ = ["GameConnection", "frame"]

_HEADER = struct.Struct("<IH")
_WRAPPERS = (op.ServerAuthEncrypted, op.ServerRealmEncrypted)


def frame(opcode: int, payload: bytes) -> bytes:
    """One frame: size (header included), message id, payload."""
    return _HEADER.pack(len(payload) + _HEADER.size, opcode) + payload


class GameConnection:
    """Sends and receives game messages on one socket."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, world: bool) -> None:
        self._reader = reader
        self._writer = writer
        self.world = world
        self.crypt = PacketCrypt(key_from_auth_build())
        self._send_lock = asyncio.Lock()

    @classmethod
    async def open(cls, host: str, port: int, *, world: bool, timeout: float = 15.0) -> "GameConnection":
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        return cls(reader, writer, world=world)

    def use_session_key(self, session_key: bytes) -> None:
        """Switch to the session key (after ClientHelloRealm, as the client does)."""
        self.crypt = PacketCrypt(key_from_ticket(session_key))

    async def send(
        self, message: cm.Message, *, plain: bool = False,
        before_write: Callable[[], None] | None = None, on_written: Callable[[], None] | None = None,
    ) -> None:
        """Send one message. Check and record a step under the lock, before yielding to drain."""
        async with self._send_lock:
            if before_write is not None:
                before_write()
            opcode, payload = message
            if self.world and not plain:
                inner = struct.pack("<H", opcode) + payload
                opcode, payload = cm.encrypted(self.crypt.encrypt(inner))
            self._writer.write(frame(opcode, payload))
            if on_written is not None:
                on_written()
            await self._writer.drain()

    async def receive(self) -> tuple[int, bytes]:
        """The next server message (unwrapped and decrypted): `(opcode, payload)`."""
        header = await self._reader.readexactly(_HEADER.size)
        size, opcode = _HEADER.unpack(header)
        payload = await self._reader.readexactly(size - _HEADER.size)
        if opcode in _WRAPPERS:
            inner = self.crypt.decrypt(payload[4:])
            (opcode,) = struct.unpack_from("<H", inner)
            payload = inner[2:]
        elif self.world:
            raise ConnectionError(f"world message 0x{opcode:04X} outside ServerRealmEncrypted")
        return opcode, payload

    async def close(self) -> None:
        self._writer.close()
        try:
            await self._writer.wait_closed()
        except (ConnectionError, OSError):
            pass
