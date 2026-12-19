"""WildStar's bit-packed fields.

Every game message is a stream of fields packed back to back with no byte
alignment between them: a 5-bit number can be followed directly by a 13-bit
one. Bits are taken least significant first, bytes are little-endian. A
message is padded with zero bits to a whole byte at the end.

Reference: `BezgelorProtocol.PacketWriter` / `PacketReader` and the
conventions block of `docs/community/protocol/messages.json`.
"""

from __future__ import annotations

import struct

__all__ = ["BitWriter", "BitReader", "pack_half", "unpack_half", "EndOfMessage"]


class EndOfMessage(ValueError):
    """A read went past the end of the message."""


def pack_half(value: float) -> int:
    """A float as the 16-bit "packed float" the protocol uses (NexusForever WritePackedFloat)."""
    (v1,) = struct.unpack("<I", struct.pack("<f", value))
    v2 = v1 & 0x7FFFFFFF
    v3 = (v1 >> 16) & 0x8000
    if v2 < 0x33800000:
        return v3
    if v2 <= 0x387FEFFF:
        mantissa = (v1 & 0x7FFFFF) | 0x800000
        exponent = (v1 & 0x7FFFFFFF) >> 23
        return v3 | (((mantissa >> (113 - exponent)) + 4096) >> 13)
    if v2 > 0x47FFEFFF:
        return v3 | 0x43FF
    return v3 | ((v2 - 0x37FFF000) >> 13)


def unpack_half(bits: int) -> float:
    """The float a 16-bit packed float stands for (IEEE 754 half precision)."""
    return struct.unpack("<e", (bits & 0xFFFF).to_bytes(2, "little"))[0]


class BitWriter:
    """Builds a message payload field by field.

    >>> BitWriter().bits(3, 5).u32(1).to_bytes().hex()
    '23000000'
    """

    __slots__ = ("_value", "_pos")

    def __init__(self) -> None:
        self._value = 0
        self._pos = 0

    @property
    def bit_length(self) -> int:
        """Bits written so far."""
        return self._pos

    def bits(self, value: int, count: int) -> "BitWriter":
        """Write the low `count` bits of `value`."""
        if count <= 0:
            return self
        self._value |= (int(value) & ((1 << count) - 1)) << self._pos
        self._pos += count
        return self

    def flag(self, value: bool) -> "BitWriter":
        return self.bits(1 if value else 0, 1)

    def u8(self, value: int) -> "BitWriter":
        return self.bits(value, 8)

    def u16(self, value: int) -> "BitWriter":
        return self.bits(value, 16)

    def u32(self, value: int) -> "BitWriter":
        return self.bits(value, 32)

    def i32(self, value: int) -> "BitWriter":
        return self.bits(value & 0xFFFFFFFF, 32)

    def u64(self, value: int) -> "BitWriter":
        return self.bits(value, 64)

    def f32(self, value: float) -> "BitWriter":
        (raw,) = struct.unpack("<I", struct.pack("<f", float(value)))
        return self.bits(raw, 32)

    def half(self, value: float) -> "BitWriter":
        """A 16-bit packed float."""
        return self.bits(pack_half(value), 16)

    def vector3(self, v: tuple[float, float, float]) -> "BitWriter":
        return self.f32(v[0]).f32(v[1]).f32(v[2])

    def half_vector3(self, v: tuple[float, float, float]) -> "BitWriter":
        return self.half(v[0]).half(v[1]).half(v[2])

    def raw(self, data: bytes) -> "BitWriter":
        """Bytes, 8 bits each, continuing at the current bit position."""
        for byte in data:
            self.bits(byte, 8)
        return self

    def wstring(self, text: str) -> "BitWriter":
        """A UTF-16LE string: 1-bit extended flag, length in 7 or 15 bits (code units), the units."""
        data = text.encode("utf-16-le")
        length = len(data) // 2
        extended = length > 0x7F
        self.flag(extended)
        self.bits(length, 15 if extended else 7)
        return self.raw(data)

    def string(self, text: str) -> "BitWriter":
        """An 8-bit string, laid out like `wstring`."""
        data = text.encode("latin-1")
        extended = len(data) > 0x7F
        self.flag(extended)
        self.bits(len(data), 15 if extended else 7)
        return self.raw(data)

    def wstring_z(self, text: str) -> "BitWriter":
        """A 16-bit count of characters including the NUL, then the UTF-16LE units and the NUL."""
        data = (text + "\0").encode("utf-16-le")
        return self.u16(len(data) // 2).raw(data)

    def to_bytes(self) -> bytes:
        """The payload, padded with zero bits to a whole byte."""
        return self._value.to_bytes((self._pos + 7) // 8, "little")


class BitReader:
    """Reads fields from a message payload in order."""

    __slots__ = ("_data", "_pos", "_end")

    def __init__(self, data: bytes) -> None:
        self._data = bytes(data)
        self._pos = 0
        self._end = len(self._data) * 8

    @property
    def position(self) -> int:
        """Bits read so far."""
        return self._pos

    @property
    def remaining(self) -> int:
        """Bits left (including the final byte's padding)."""
        return self._end - self._pos

    def bits(self, count: int) -> int:
        """Read `count` bits as an unsigned integer."""
        if count <= 0:
            return 0
        if self._pos + count > self._end:
            raise EndOfMessage(f"need {count} bits at bit {self._pos}, message has {self._end}")
        first = self._pos >> 3
        last = (self._pos + count + 7) >> 3
        chunk = int.from_bytes(self._data[first:last], "little")
        value = (chunk >> (self._pos & 7)) & ((1 << count) - 1)
        self._pos += count
        return value

    def skip(self, count: int) -> None:
        if self._pos + count > self._end:
            raise EndOfMessage(f"cannot skip {count} bits at bit {self._pos}")
        self._pos += count

    def flag(self) -> bool:
        return self.bits(1) == 1

    def u8(self) -> int:
        return self.bits(8)

    def u16(self) -> int:
        return self.bits(16)

    def u32(self) -> int:
        return self.bits(32)

    def i32(self) -> int:
        value = self.bits(32)
        return value - (1 << 32) if value & 0x80000000 else value

    def u64(self) -> int:
        return self.bits(64)

    def f32(self) -> float:
        return struct.unpack("<f", self.bits(32).to_bytes(4, "little"))[0]

    def half(self) -> float:
        return unpack_half(self.bits(16))

    def vector3(self) -> tuple[float, float, float]:
        return (self.f32(), self.f32(), self.f32())

    def half_vector3(self) -> tuple[float, float, float]:
        return (self.half(), self.half(), self.half())

    def raw(self, count: int) -> bytes:
        """`count` bytes, 8 bits each from the current bit position."""
        if self._pos & 7 == 0:
            start = self._pos >> 3
            if self._pos + count * 8 > self._end:
                raise EndOfMessage(f"need {count} bytes at bit {self._pos}")
            self._pos += count * 8
            return self._data[start : start + count]
        return bytes(self.bits(8) for _ in range(count))

    def wstring(self) -> str:
        extended = self.flag()
        length = self.bits(15 if extended else 7)
        return self.raw(length * 2).decode("utf-16-le", errors="replace")

    def string(self) -> str:
        extended = self.flag()
        length = self.bits(15 if extended else 7)
        return self.raw(length).decode("latin-1")

    def wstring_z(self) -> str:
        length = self.u16()
        text = self.raw(length * 2).decode("utf-16-le", errors="replace")
        return text[:-1] if text.endswith("\0") else text
