"""What the client sees, as events.

`Bot.events()` yields these as messages arrive. Each is a small dataclass with a
readable `str()`; the state they change (units, vitals, quests) is already
applied to `Bot.world` when the event is delivered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import server_messages as sm

__all__ = [
    "Event",
    "MessageReceived",
    "EnteredWorld",
    "WorldChanged",
    "UnitAppeared",
    "UnitDisappeared",
    "UnitMoved",
    "VitalsChanged",
    "UnitDied",
    "UnitRevived",
    "CombatStateChanged",
    "TargetChanged",
    "CombatLogged",
    "QuestChanged",
    "ChatReceived",
    "ChatJoined",
    "GuildJoined",
    "GuildLeft",
    "GuildResult",
    "DialogOpened",
    "LootDropped",
    "LootTaken",
    "ExperienceGained",
    "CastConfirmed",
    "CastRefused",
    "SpellStarted",
    "SpellFinished",
    "ActionSetChanged",
    "ResurrectionOffered",
    "ErrorReceived",
    "Disconnected",
]

Vector3 = tuple[float, float, float]


def _pos(p: Vector3 | None) -> str:
    return "?" if p is None else f"({p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f})"


@dataclass
class Event:
    """Base class of every event."""

    def __str__(self) -> str:
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"{type(self).__name__}({fields})"


@dataclass
class MessageReceived(Event):
    """Every message from the server, decoded or not (`decoded` is None when the kit has no decoder)."""

    opcode: int
    name: str
    payload: bytes
    decoded: Any = None

    def __str__(self) -> str:
        return f"{self.name} ({len(self.payload)} bytes)"


@dataclass
class EnteredWorld(Event):
    """The loading screen is gone: the player is in the world."""

    world_id: int
    guid: int
    position: Vector3

    def __str__(self) -> str:
        return f"entered world {self.world_id} as unit {self.guid} at {_pos(self.position)}"


@dataclass
class WorldChanged(Event):
    """A map is loading (character select or a teleport to another world)."""

    world_id: int
    position: Vector3

    def __str__(self) -> str:
        return f"loading world {self.world_id} at {_pos(self.position)}"


@dataclass
class UnitAppeared(Event):
    unit: Any  # state.Unit

    def __str__(self) -> str:
        return f"appeared: {self.unit}"


@dataclass
class UnitDisappeared(Event):
    guid: int
    unit: Any = None

    def __str__(self) -> str:
        return f"gone: {self.unit if self.unit is not None else self.guid}"


@dataclass
class UnitMoved(Event):
    guid: int
    position: Vector3

    def __str__(self) -> str:
        return f"unit {self.guid} moves to {_pos(self.position)}"


@dataclass
class VitalsChanged(Event):
    """Health or another stat of a unit changed."""

    guid: int
    health: int | None
    max_health: float | None
    stat: int | None = None
    value: float | None = None

    def __str__(self) -> str:
        if self.stat is not None and self.stat != 0:
            return f"unit {self.guid} stat {self.stat} = {self.value}"
        top = f"/{self.max_health:.0f}" if self.max_health else ""
        return f"unit {self.guid} health {self.health}{top}"


@dataclass
class UnitDied(Event):
    guid: int

    def __str__(self) -> str:
        return f"unit {self.guid} died"


@dataclass
class UnitRevived(Event):
    guid: int

    def __str__(self) -> str:
        return f"unit {self.guid} is alive again"


@dataclass
class CombatStateChanged(Event):
    guid: int
    in_combat: bool

    def __str__(self) -> str:
        return f"unit {self.guid} {'enters' if self.in_combat else 'leaves'} combat"


@dataclass
class TargetChanged(Event):
    """A creature turns on a target (0: none)."""

    guid: int
    target_id: int

    def __str__(self) -> str:
        return f"unit {self.guid} targets {self.target_id}"


@dataclass
class CombatLogged(Event):
    entry: sm.ServerCombatLog

    def __str__(self) -> str:
        e = self.entry
        amount = f" {e.amount}" if e.amount is not None else ""
        killed = " (killed)" if e.killed else ""
        return f"combat: {e.kind}{amount} {e.caster_id} -> {e.target_id} spell {e.spell4_id}{killed}"


@dataclass
class QuestChanged(Event):
    """A quest's state or an objective's progress changed (or the log arrived at login)."""

    quest_id: int
    state: int | None
    objective_index: int | None = None
    progress: int | None = None

    STATES = {1: "accepted", 2: "achieved", 3: "completed", 4: "botched", 5: "mentioned", 6: "abandoned", 7: "ignored"}

    def __str__(self) -> str:
        if self.objective_index is not None:
            return f"quest {self.quest_id} objective {self.objective_index}: {self.progress}"
        return f"quest {self.quest_id} {self.STATES.get(self.state or 0, self.state)}"


@dataclass
class ChatReceived(Event):
    message: sm.ServerChat

    def __str__(self) -> str:
        m = self.message
        return f"chat [{m.channel}] {m.from_name or 'system'}: {m.text}"


@dataclass
class ChatJoined(Event):
    channel: int
    chat_id: int
    name: str

    def __str__(self) -> str:
        return f"joined chat {self.name} [{self.channel}/{self.chat_id}]"


@dataclass
class GuildJoined(Event):
    guild_id: int
    name: str
    guild_type: int

    def __str__(self) -> str:
        return f"in guild {self.name} [type {self.guild_type}/{self.guild_id}]"


@dataclass
class GuildLeft(Event):
    guild_id: int

    def __str__(self) -> str:
        return f"left guild {self.guild_id}"


@dataclass
class GuildResult(Event):
    guild_id: int
    target_name: str
    result: int

    def __str__(self) -> str:
        return f"guild {self.guild_id} result {self.result} ({self.target_name or '-'})"


@dataclass
class DialogOpened(Event):
    unit_id: int

    def __str__(self) -> str:
        return f"dialog with unit {self.unit_id}"


@dataclass
class LootDropped(Event):
    notify: sm.ServerLootNotify

    def __str__(self) -> str:
        items = ", ".join(f"{i.item_id}x{i.amount}" if i.type != 2 else f"{i.amount} copper" for i in self.notify.items)
        return f"loot from unit {self.notify.owner_unit_id}: {items}"


@dataclass
class LootTaken(Event):
    grant: sm.ServerLootGrant

    def __str__(self) -> str:
        i = self.grant.item
        what = f"{i.amount} copper" if i.type == 2 else f"item {i.item_id} x{i.amount}"
        return f"looted {what} (by {self.grant.looter_unit_id})"


@dataclass
class ExperienceGained(Event):
    message: sm.ServerExperienceGained

    def __str__(self) -> str:
        return f"+{self.message.total} XP (reason {self.message.reason})"


@dataclass
class CastConfirmed(Event):
    """A press of ours started its spell (ServerSpellConfirmCast)."""

    client_cast_id: int
    server_cast_id: int

    def __str__(self) -> str:
        return f"cast {self.client_cast_id} started (server cast {self.server_cast_id})"


@dataclass
class CastRefused(Event):
    """A press of ours was refused (ServerSpellCastResult)."""

    client_cast_id: int
    spell4_id: int
    result: int

    def __str__(self) -> str:
        return f"cast {self.client_cast_id} of spell {self.spell4_id} refused (result 0x{self.result:02X})"


@dataclass
class SpellStarted(Event):
    message: sm.ServerSpellStart

    def __str__(self) -> str:
        m = self.message
        return f"unit {m.caster_id} casts spell {m.spell4_id} at {m.primary_target_id}"


@dataclass
class SpellFinished(Event):
    server_cast_id: int


@dataclass
class ActionSetChanged(Event):
    abilities: dict[int, int] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"action set: {self.abilities}"


@dataclass
class ResurrectionOffered(Event):
    message: sm.ServerResurrectionShow

    def __str__(self) -> str:
        return f"dead: resurrection offered (wake here in {self.message.time_until_wake_here_ms} ms)"


@dataclass
class ErrorReceived(Event):
    error: int

    def __str__(self) -> str:
        return f"generic error 0x{self.error:02X}"


@dataclass
class Disconnected(Event):
    reason: str

    def __str__(self) -> str:
        return f"disconnected: {self.reason}"
