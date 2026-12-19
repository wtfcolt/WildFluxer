"""The three ciphers a client needs: SRP6 and RC4 for the login server, the packet cipher for the game.

* **SRP6** proves the password to the login server (STS) without sending it; both
  sides end up with the same 64-byte session key.
* **RC4**, keyed with that session key, encrypts the rest of the STS conversation.
* **The packet cipher** encrypts game messages: on the auth (realm) and world
  connections, first with a key made from the client build, then on the world
  connection with a key made from the session key the auth server hands out.

Reference: `BezgelorCrypto.SRP6`, `BezgelorCrypto.RC4`, `BezgelorCrypto.PacketCrypt`
and the SRP6 client the server's own tests use (`BezgelorAuth.Test.Srp6Client`).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass

__all__ = [
    "CLIENT_BUILD",
    "AUTH_MESSAGE",
    "PacketCrypt",
    "RC4",
    "SrpProof",
    "srp6_respond",
    "srp6_verify_server",
    "key_from_auth_build",
    "key_from_ticket",
    "game_token_bytes",
]

#: The client build every Bezgelor server expects (the final live client).
CLIENT_BUILD = 16042
#: The constant the client mixes into the auth key.
AUTH_MESSAGE = 0x97998A0

_M64 = 0xFFFFFFFFFFFFFFFF
_MUL = 0xAA7F8EA9
_MUL2 = 0xAA7F8EAA
_INITIAL = 0x718DA9074F2DEB91


def key_from_auth_build(build: int = CLIENT_BUILD, auth_message: int = AUTH_MESSAGE) -> int:
    """The packet cipher key before the session key is known (auth server, world hello)."""
    key = (_INITIAL + 0x5B88D61139619662) & _M64
    key = (key * _MUL) & _M64
    key = ((key + build) * _MUL) & _M64
    return ((key + auth_message) * _MUL) & _M64


def game_token_bytes(token: str) -> bytes:
    """The 16 bytes ClientHelloAuth carries for the login server's game token GUID (.NET Guid.ToByteArray order)."""
    return uuid.UUID(token).bytes_le


def key_from_ticket(session_key: bytes, build: int = CLIENT_BUILD) -> int:
    """The world connection's key after ClientHelloRealm, from the 16-byte session key."""
    if len(session_key) != 16:
        raise ValueError(f"session key must be 16 bytes, got {len(session_key)}")
    key = _INITIAL
    for byte in session_key:
        key = ((key + byte) * _MUL) & _M64
    return ((key + key_from_auth_build(build)) * _MUL) & _M64


class PacketCrypt:
    """WildStar's packet cipher. Each message is encrypted on its own (no state carries over)."""

    __slots__ = ("key", "key_value")

    def __init__(self, key_integer: int) -> None:
        kv = _INITIAL
        v2 = ((kv + key_integer) * _MUL) & _M64
        chunks = []
        for _ in range(16):
            chunks.append(v2.to_bytes(8, "little"))
            kv, v2 = ((kv + v2) * _MUL) & _M64, ((key_integer + v2) * _MUL) & _M64
        self.key = b"".join(chunks)
        self.key_value = kv

    def _run(self, data: bytes, decrypt: bool) -> bytes:
        state = bytearray(self.key_value.to_bytes(8, "little"))
        key = self.key
        v4 = (_MUL2 * len(data)) & 0xFFFFFFFF
        v9 = 0
        out = bytearray(len(data))
        for i, byte in enumerate(data):
            index = i & 7
            if index == 0:
                v9 = (v4 & 0xF) * 8
                v4 += 1
            result = state[index] ^ byte ^ key[v9 + index]
            out[i] = result
            state[index] = byte if decrypt else result
        return bytes(out)

    def encrypt(self, data: bytes) -> bytes:
        return self._run(data, decrypt=False)

    def decrypt(self, data: bytes) -> bytes:
        return self._run(data, decrypt=True)


class RC4:
    """Plain RC4; one instance per direction, its state carries over between messages."""

    __slots__ = ("_s", "_i", "_j")

    def __init__(self, key: bytes) -> None:
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self._s = s
        self._i = 0
        self._j = 0

    def process(self, data: bytes) -> bytes:
        s, i, j = self._s, self._i, self._j
        out = bytearray(len(data))
        for n, byte in enumerate(data):
            i = (i + 1) & 0xFF
            j = (j + s[i]) & 0xFF
            s[i], s[j] = s[j], s[i]
            out[n] = byte ^ s[(s[i] + s[j]) & 0xFF]
        self._i, self._j = i, j
        return bytes(out)


# -- SRP6 ---------------------------------------------------------------------------------------

# The modulus as its bytes, little-endian (BezgelorCrypto.SRP6 @n_bytes).
_N = int.from_bytes(
    bytes.fromhex(
        "E306EBC02F1DC69F5B437683FE3851FD9AAA6E97F4CBD42FC06C72053CBCED68"
        "EC570E6666F529C58518CF7B299B5582495DB169ADF48ECEB6D65461B4D7C75D"
        "D1DA89601D5C498EE48BB950E2D8D5E0E0C692D613483B38D381EA9674DF74D6"
        "7665259C4C31A29E0B3CFF7587617260E8C58FFA0AF8339CD68DB3ADB90AAFEE"
    ),
    "little",
)
_G = 2


def _int_bytes(value: int) -> bytes:
    if value == 0:
        return b"\0"
    return value.to_bytes((value.bit_length() + 7) // 8, "little")


def _int_bytes_padded(value: int, size: int) -> bytes:
    data = _int_bytes(value)
    return data.ljust(size, b"\0")[:size]


def _reverse_uint32s(data: bytes) -> bytes:
    return b"".join(data[i : i + 4] for i in range(len(data) - 4, -4, -4))


def _hash_integers(reverse: bool, values: list[int]) -> int:
    h = hashlib.sha256()
    for value in values:
        data = _int_bytes(value)
        h.update(data + b"\0" * ((4 - len(data) % 4) % 4))
    digest = h.digest()
    if reverse:
        digest = _reverse_uint32s(digest)
    return int.from_bytes(digest, "little")


def _sha_interleave(s: int) -> bytes:
    s_bytes = _int_bytes(s)
    t = s_bytes[::-1]
    first_zero = s_bytes.find(b"\0")
    if first_zero < 0:
        first_zero = len(s_bytes)
    length = len(t) - first_zero if first_zero < len(t) - 4 else 4
    half = length // 2
    e = bytes(t[i * 2] for i in range(half))
    f = bytes(t[i * 2 + 1] for i in range(half))
    g = hashlib.sha256(e).digest()
    h = hashlib.sha256(f).digest()
    return bytes(g[i // 2] if i % 2 == 0 else h[i // 2] for i in range(64))


@dataclass(frozen=True)
class SrpProof:
    """The client's half of the SRP6 exchange."""

    a: bytes
    """The public value A, little-endian."""
    m1: bytes
    """The client's proof M1 (32 bytes)."""
    session_key: bytes
    """The shared 64-byte key K (RC4 is keyed with it)."""
    m2: bytes
    """The server proof M2 the client expects back."""


def srp6_respond(
    email: str, password: str, salt: bytes, b_bytes: bytes, private_a: int | None = None
) -> SrpProof:
    """Answer the server's salt and B: A, the proof M1 and the session key.

    `email` must be written as the account's email is stored (the proof hashes
    it as given; the password hash uses it in lower case). `private_a` is only
    for tests; normally a fresh random value is used.
    """
    b = int.from_bytes(b_bytes, "little")
    a_priv = private_a if private_a is not None else int.from_bytes(secrets.token_bytes(32), "big")
    a = pow(_G, a_priv, _N)

    k = _hash_integers(True, [_N, _G])
    u = _hash_integers(True, [a, b])
    p = hashlib.sha256(f"{email.lower()}:{password}".encode()).digest()
    x = _hash_integers(True, [int.from_bytes(salt, "little"), int.from_bytes(p, "little")])

    base = (b - k * pow(_G, x, _N)) % _N
    s = pow(base, a_priv + u * x, _N)
    key = _sha_interleave(s)

    h_n = _int_bytes_padded(_hash_integers(False, [_N]), 32)
    h_g = _int_bytes_padded(_hash_integers(False, [_G]), 32)
    xor_ng = bytes(x1 ^ x2 for x1, x2 in zip(h_n, h_g))
    h_i = hashlib.sha256(email.encode()).digest()
    m1 = _hash_integers(
        False,
        [
            int.from_bytes(xor_ng, "little"),
            int.from_bytes(h_i, "little"),
            int.from_bytes(salt, "little"),
            a,
            b,
            int.from_bytes(key, "little"),
        ],
    )
    m1_bytes = _int_bytes_padded(m1, 32)
    m2 = _hash_integers(True, [a, int.from_bytes(m1_bytes, "little"), int.from_bytes(key, "little")])
    m2_bytes = _reverse_uint32s(_int_bytes_padded(m2, 32))
    return SrpProof(a=_int_bytes(a), m1=m1_bytes, session_key=key, m2=m2_bytes)


def srp6_verify_server(proof: SrpProof, server_m2: bytes) -> bool:
    """Did the server prove it knows the same key (its M2 matches)?"""
    return secrets.compare_digest(proof.m2, server_m2)
