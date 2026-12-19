"""Entity commands: how units move, turn and change state.

The client describes its own movement as a list of commands (ClientEntityCommand)
and the server describes everyone else's the same way (ServerEntityCommand, and
the initial state inside ServerEntityCreate). Each command is a 5-bit id followed
by its model. Commands are packed back to back, so reading a later one means
reading every earlier one: every model is decoded here.

Reference: the EntityCommand union in `docs/community/protocol/messages.json`
(Struct_1400af930, used by ClientEntityCommand, ServerEntityCommand and
ServerEntityCreate); `BezgelorProtocol.Packets.World.ServerEntityCommand`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from .bitstream import BitReader, BitWriter

__all__ = ["Cmd", "EntityCommand", "read_command", "write_command", "position_of", "rotation_of"]

Vector3 = tuple[float, float, float]


class Cmd(IntEnum):
    """EntityCommand ids (NexusForever names)."""

    SET_TIME = 0
    SET_PLATFORM = 1
    SET_POSITION = 2
    SET_POSITION_KEYS = 3
    SET_POSITION_PATH = 4
    SET_POSITION_SPLINE = 5
    SET_POSITION_MULTI_SPLINE = 6
    SET_POSITION_PROJECTILE = 7
    SET_VELOCITY = 8
    SET_VELOCITY_KEYS = 9
    SET_VELOCITY_DEFAULTS = 10
    SET_MOVE = 11
    SET_MOVE_KEYS = 12
    SET_MOVE_DEFAULTS = 13
    SET_ROTATION = 14
    SET_ROTATION_KEYS = 15
    SET_ROTATION_SPLINE = 16
    SET_ROTATION_MULTI_SPLINE = 17
    SET_ROTATION_FACE_UNIT = 18
    SET_ROTATION_FACE_POSITION = 19
    SET_ROTATION_SPIN = 20
    SET_ROTATION_DEFAULTS = 21
    SET_SCALE = 22
    SET_SCALE_KEYS = 23
    SET_STATE = 24
    SET_STATE_KEYS = 25
    SET_STATE_DEFAULT = 26
    SET_MODE = 27
    SET_MODE_KEYS = 28
    SET_MODE_DEFAULT = 29


@dataclass
class EntityCommand:
    """One command: its id and its model's fields by name."""

    command: int
    fields: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        try:
            return Cmd(self.command).name
        except ValueError:
            return f"COMMAND_{self.command}"


def _keys(r: BitReader, count_bits: int, value) -> dict[str, Any]:
    count = r.bits(count_bits)
    times = [r.u32() for _ in range(count)]
    values = [value(r) for _ in range(count)]
    return {"times": times, "values": values}


def read_command(r: BitReader) -> EntityCommand:
    """Read one command (id and model)."""
    cid = r.bits(5)
    f: dict[str, Any] = {}
    if cid in (Cmd.SET_TIME, Cmd.SET_PLATFORM, Cmd.SET_STATE, Cmd.SET_MODE):
        f["value"] = r.u32()
    elif cid in (Cmd.SET_POSITION, Cmd.SET_ROTATION, Cmd.SET_ROTATION_FACE_POSITION):
        f["vector"] = r.vector3()
        f["blend"] = r.flag()
    elif cid in (Cmd.SET_POSITION_KEYS, Cmd.SET_ROTATION_KEYS):
        f.update(_keys(r, 10, BitReader.vector3))
        f["type"] = r.bits(2)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_POSITION_PATH:
        count = r.bits(10)
        f["positions"] = [r.vector3() for _ in range(count)]
        f["speed"] = r.half()
        f["type"] = r.bits(2)
        f["mode"] = r.bits(4)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_POSITION_SPLINE:
        f["spline_id"] = r.u32()
        f["speed"] = r.f32()
        f["position"] = r.f32()
        f["formation"] = r.half_vector3()
        f["mode"] = r.bits(4)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
        f["is_continuing"] = r.flag()
        f["adjust_speed_to_length"] = r.flag()
    elif cid == Cmd.SET_POSITION_MULTI_SPLINE:
        count = r.bits(10)
        f["spline_ids"] = [r.u32() for _ in range(count)]
        f["speed"] = r.half()
        f["position"] = r.f32()
        f["takeoff_height"] = r.f32()
        f["landing_height"] = r.f32()
        f["formation"] = r.half_vector3()
        f["mode"] = r.bits(4)
        f["offset"] = r.u32()
        f["flags"] = r.u32()
        f["blend"] = r.flag()
        f["is_continuing"] = r.flag()
    elif cid == Cmd.SET_POSITION_PROJECTILE:
        f["position"] = r.vector3()
        f["velocity"] = r.vector3()
        f["flight_time"] = r.u32()
        f["gravity"] = r.f32()
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid in (Cmd.SET_VELOCITY, Cmd.SET_MOVE):
        f["vector"] = r.half_vector3()
        f["blend"] = r.flag()
    elif cid in (Cmd.SET_VELOCITY_KEYS, Cmd.SET_MOVE_KEYS):
        f.update(_keys(r, 10, BitReader.half_vector3))
        f["type"] = r.bits(2)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid in (
        Cmd.SET_VELOCITY_DEFAULTS,
        Cmd.SET_MOVE_DEFAULTS,
        Cmd.SET_ROTATION_DEFAULTS,
        Cmd.SET_STATE_DEFAULT,
        Cmd.SET_MODE_DEFAULT,
    ):
        f["flag"] = r.flag()
    elif cid == Cmd.SET_ROTATION_SPLINE:
        f["spline_id"] = r.u32()
        f["speed"] = r.half()
        f["position"] = r.f32()
        f["mode"] = r.bits(4)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
        f["adjust_speed_to_length"] = r.flag()
    elif cid == Cmd.SET_ROTATION_MULTI_SPLINE:
        count = r.bits(10)
        f["spline_ids"] = [r.u32() for _ in range(count)]
        f["speed"] = r.half()
        f["position"] = r.f32()
        f["takeoff_height"] = r.f32()
        f["landing_height"] = r.f32()
        f["mode"] = r.bits(4)
        f["offset"] = r.u32()
        f["flags"] = r.u32()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_ROTATION_FACE_UNIT:
        f["unit_id"] = r.u32()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_ROTATION_SPIN:
        f["rotation"] = r.vector3()
        f["flight_time"] = r.u32()
        f["spin"] = r.bits(16)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_SCALE:
        f["scale"] = r.half()
        f["blend"] = r.flag()
    elif cid == Cmd.SET_SCALE_KEYS:
        f.update(_keys(r, 8, BitReader.half))
        f["type"] = r.bits(2)
        f["offset"] = r.u32()
        f["blend"] = r.flag()
    elif cid in (Cmd.SET_STATE_KEYS, Cmd.SET_MODE_KEYS):
        f.update(_keys(r, 8, BitReader.u32))
        f["offset"] = r.u32()
    else:
        raise ValueError(f"unknown entity command {cid}")
    return EntityCommand(cid, f)


def write_command(w: BitWriter, cmd: EntityCommand) -> BitWriter:
    """Write one of the commands a player's client sends about itself."""
    cid, f = cmd.command, cmd.fields
    w.bits(cid, 5)
    if cid in (Cmd.SET_TIME, Cmd.SET_PLATFORM, Cmd.SET_STATE, Cmd.SET_MODE):
        w.u32(f.get("value", 0))
    elif cid in (Cmd.SET_POSITION, Cmd.SET_ROTATION, Cmd.SET_ROTATION_FACE_POSITION):
        w.vector3(f["vector"]).flag(f.get("blend", False))
    elif cid in (Cmd.SET_VELOCITY, Cmd.SET_MOVE):
        w.half_vector3(f["vector"]).flag(f.get("blend", False))
    elif cid == Cmd.SET_ROTATION_FACE_UNIT:
        w.u32(f["unit_id"]).flag(f.get("blend", False))
    elif cid in (
        Cmd.SET_VELOCITY_DEFAULTS,
        Cmd.SET_MOVE_DEFAULTS,
        Cmd.SET_ROTATION_DEFAULTS,
        Cmd.SET_STATE_DEFAULT,
        Cmd.SET_MODE_DEFAULT,
    ):
        w.flag(f.get("flag", False))
    elif cid == Cmd.SET_SCALE:
        w.half(f.get("scale", 1.0)).flag(f.get("blend", False))
    else:
        raise ValueError(f"writing entity command {cid} is not supported")
    return w


def position_of(commands: list[EntityCommand]) -> Vector3 | None:
    """Where the commands put the unit: the last SetPosition, or a path's or keyframes' last point."""
    found: Vector3 | None = None
    for c in commands:
        if c.command == Cmd.SET_POSITION:
            found = c.fields["vector"]
        elif c.command == Cmd.SET_POSITION_PATH and c.fields["positions"]:
            found = c.fields["positions"][-1]
        elif c.command == Cmd.SET_POSITION_KEYS and c.fields["values"]:
            found = c.fields["values"][-1]
    return found


def rotation_of(commands: list[EntityCommand]) -> Vector3 | None:
    """The last SetRotation (yaw, pitch, roll in radians), if any."""
    found: Vector3 | None = None
    for c in commands:
        if c.command == Cmd.SET_ROTATION:
            found = c.fields["vector"]
    return found
