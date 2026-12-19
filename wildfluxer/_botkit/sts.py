"""The login server (STS, port 6600): email and password in, a game token out.

STS messages look like web requests (`POST /Auth/LoginStart STS/1.0`, a length
and a sequence header, an XML body). The password is proved with SRP6, and from
the KeyData reply on both directions are encrypted with RC4 keyed by the SRP6
session key.

Reference: `BezgelorAuth.Sts.*` (packet.ex, handler.ex, handler/auth_handler.ex,
two_step.ex) and the server's STS test client (`BezgelorAuth.Test.StsClient`).
"""

from __future__ import annotations

import asyncio
import base64
import re
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .crypto import CLIENT_BUILD, RC4, game_token_bytes, srp6_respond, srp6_verify_server

__all__ = ["StsError", "StsReply", "StsClient"]

CodeSource = Callable[[], "str | Awaitable[str]"]


class StsError(Exception):
    """The login server refused a step (status and body attached)."""

    def __init__(self, step: str, status: int, body: str) -> None:
        code = re.search(r'code="(\d+)"', body)
        detail = f" (error {code.group(1)})" if code else ""
        super().__init__(f"{step}: STS {status}{detail}")
        self.step = step
        self.status = status
        self.body = body


@dataclass
class StsReply:
    status: int
    body: str


def _tag(body: str, name: str) -> str | None:
    m = re.search(rf"<{name}>([^<]*)</{name}>", body)
    return m.group(1) if m else None


class StsClient:
    """One login: connect, prove the password, get the game token."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._seq = 1
        self._out: RC4 | None = None
        self._in: RC4 | None = None
        self._buffer = b""

    @classmethod
    async def connect(cls, host: str, port: int = 6600, timeout: float = 15.0) -> "StsClient":
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        client = cls(reader, writer)
        # /Sts/Connect has no reply.
        await client._send(
            "/Sts/Connect",
            "<Connect>\n<ConnType>400</ConnType>\n<Address>127.0.0.1</Address>\n<ProductType>0</ProductType>\n"
            f"<AppIndex>1</AppIndex>\n<Epoch>1</Epoch>\n<Program>4</Program>\n<Build>{CLIENT_BUILD}</Build>\n"
            "<Process>1</Process>\n</Connect>\n",
        )
        return client

    async def close(self) -> None:
        self._writer.close()
        try:
            await self._writer.wait_closed()
        except (ConnectionError, OSError):
            pass

    async def request(self, uri: str, body: str, timeout: float = 15.0) -> StsReply:
        """Send one request and read its reply."""
        await self._send(uri, body)
        return await asyncio.wait_for(self._read_reply(), timeout)

    async def login(self, email: str, password: str, two_step_code: CodeSource | None = None) -> str:
        """Log in and return the game token (a GUID string) for the auth server.

        `two_step_code` is asked for the 6-digit code when the account has 2-Step
        Verification on (a function returning the code, or a coroutine function).
        """
        reply = await self.request("/Auth/LoginStart", f"<Request>\n<LoginName>{email}</LoginName>\n</Request>\n")
        if reply.status != 200:
            raise StsError("LoginStart", reply.status, reply.body)
        key_data = base64.b64decode(_tag(reply.body, "KeyData") or "")
        (salt_len,) = struct.unpack_from("<I", key_data, 0)
        salt = key_data[4 : 4 + salt_len]
        (b_len,) = struct.unpack_from("<I", key_data, 4 + salt_len)
        b = key_data[8 + salt_len : 8 + salt_len + b_len]

        proof = srp6_respond(email, password, salt, b)
        data = struct.pack("<I", len(proof.a)) + proof.a + struct.pack("<I", len(proof.m1)) + proof.m1
        reply = await self.request(
            "/Auth/KeyData", f"<Request>\n<KeyData>{base64.b64encode(data).decode()}</KeyData>\n</Request>\n"
        )
        if reply.status != 200:
            raise StsError("KeyData", reply.status, reply.body)
        m2_data = base64.b64decode(_tag(reply.body, "KeyData") or "")
        (m2_len,) = struct.unpack_from("<I", m2_data, 0)
        if not srp6_verify_server(proof, m2_data[4 : 4 + m2_len]):
            raise StsError("KeyData", reply.status, "the server's proof does not match")
        self._out = RC4(proof.session_key)
        self._in = RC4(proof.session_key)

        empty = "<Request></Request>\n"
        reply = await self.request("/Auth/LoginFinish", empty)
        if reply.status != 200:
            raise StsError("LoginFinish", reply.status, reply.body)
        if _tag(reply.body, "AuthType") is not None:
            if two_step_code is None:
                raise StsError("LoginFinish", reply.status, "the account asks for a 2-Step Verification code")
            code = two_step_code()
            if not isinstance(code, str):
                code = await code
            reply = await self.request(
                "/Auth/VerifySecondaryAuth", f"<Request><AuthType>5</AuthType><Value>{code}</Value></Request>"
            )
            if reply.status != 200:
                raise StsError("VerifySecondaryAuth", reply.status, reply.body)
            reply = await self.request("/Auth/LoginFinish", "<Request/>")
            if reply.status != 200:
                raise StsError("LoginFinish", reply.status, reply.body)

        await self.request("/GameAccount/ListMyAccounts", empty)
        reply = await self.request("/Auth/RequestGameToken", empty)
        token = _tag(reply.body, "Token")
        if reply.status != 200 or not token:
            raise StsError("RequestGameToken", reply.status, reply.body)
        return token

    async def _send(self, uri: str, body: str) -> None:
        data = body.encode()
        packet = f"POST {uri} STS/1.0\r\nl:{len(data)}\r\ns:{self._seq}\r\n\r\n".encode() + data
        self._seq += 1
        if self._out is not None:
            packet = self._out.process(packet)
        self._writer.write(packet)
        await self._writer.drain()

    async def _read_reply(self) -> StsReply:
        while True:
            parsed = self._parse()
            if parsed is not None:
                return parsed
            chunk = await self._reader.read(65536)
            if not chunk:
                raise ConnectionError("the login server closed the connection")
            if self._in is not None:
                chunk = self._in.process(chunk)
            self._buffer += chunk

    def _parse(self) -> StsReply | None:
        head_end = self._buffer.find(b"\r\n\r\n")
        if head_end < 0:
            return None
        lines = self._buffer[:head_end].decode("latin-1").split("\r\n")
        parts = lines[0].split()
        if len(parts) < 2 or parts[0] != "STS/1.0":
            raise ConnectionError(f"not an STS reply: {lines[0]!r}")
        length = 0
        for line in lines[1:]:
            key, _, value = line.partition(":")
            if key == "l":
                length = int(value)
        start = head_end + 4
        if len(self._buffer) < start + length:
            return None
        body = self._buffer[start : start + length].decode("utf-8", errors="replace")
        self._buffer = self._buffer[start + length :]
        return StsReply(int(parts[1]), body)
