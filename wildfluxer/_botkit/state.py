"""What the client knows about the world, kept up to date from server messages.

`World.apply(message)` takes a decoded server message, updates the state and
returns the events it amounts to. The bot calls it for every message before
delivering the events, so `world` is always current when an event arrives.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from . import events as ev
from . import server_messages as sm
from .entity_commands import position_of, rotation_of

__all__ = ["EntityType", "Stat", "Property", "QuestState", "Unit", "Loot", "World", "distance"]

Vector3 = tuple[float, float, float]


class EntityType(IntEnum):
    """EntityType ids (ServerEntityCreate)."""

    NON_PLAYER = 0
    CHEST = 1
    DESTRUCTIBLE = 2
    VEHICLE = 3
    DOOR = 4
    HARVEST_UNIT = 5
    MOUNT = 7
    COLLECTABLE_UNIT = 8
    TAXI = 9
    SIMPLE = 10
    PLATFORM = 11
    MAILBOX = 12
    AI_TURRET = 13
    INSTANCE_PORTAL = 14
    PLUG = 15
    PINATA_LOOT = 18
    BIND_POINT = 19
    PLAYER = 20
    HIDDEN = 21
    TRIGGER = 22
    GHOST = 23
    PET = 24
    SIMPLE_COLLIDABLE = 32


class Stat(IntEnum):
    """Unit stat ids the kit reads."""

    HEALTH = 0
    RESOURCE0 = 2
    DASH = 9
    LEVEL = 10
    STAND_STATE = 12
    SHEATHED = 15


class Property(IntEnum):
    """Unit property ids the kit reads."""

    BASE_HEALTH = 7


class QuestState(IntEnum):
    ACCEPTED = 1
    ACHIEVED = 2
    COMPLETED = 3
    BOTCHED = 4
    MENTIONED = 5
    ABANDONED = 6
    IGNORED = 7


def distance(a: Vector3, b: Vector3) -> float:
    return math.dist(a, b)


def horizontal_distance(a: Vector3, b: Vector3) -> float:
    return math.hypot(a[0] - b[0], a[2] - b[2])


@dataclass
class Unit:
    """A unit the client has been told about."""

    guid: int
    entity_type: int
    creature_id: int | None = None
    name: str | None = None
    position: Vector3 = (0.0, 0.0, 0.0)
    rotation: Vector3 = (0.0, 0.0, 0.0)
    health: int | None = None
    max_health: float | None = None
    level: int | None = None
    faction: int = 0
    dead: bool = False
    in_combat: bool = False
    target_id: int = 0
    model: dict[str, Any] = field(default_factory=dict)
    stats: dict[int, float] = field(default_factory=dict)

    @property
    def is_player(self) -> bool:
        return self.entity_type == EntityType.PLAYER

    @property
    def is_creature(self) -> bool:
        return self.entity_type == EntityType.NON_PLAYER

    @property
    def is_loot(self) -> bool:
        return self.entity_type == EntityType.PINATA_LOOT

    @property
    def alive(self) -> bool:
        return not self.dead and (self.health is None or self.health > 0)

    def __str__(self) -> str:
        kind = EntityType(self.entity_type).name if self.entity_type in EntityType._value2member_map_ else self.entity_type
        who = self.name or (f"creature {self.creature_id}" if self.creature_id is not None else str(kind))
        hp = ""
        if self.health is not None:
            hp = f" hp {self.health}" + (f"/{self.max_health:.0f}" if self.max_health else "")
        lvl = f" lvl {self.level}" if self.level is not None else ""
        p = self.position
        return f"{who} [{self.guid}] {kind}{lvl}{hp} at ({p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f})"


@dataclass
class Loot:
    """A pinata the client may take: the loot manager's entry, by loot unit."""

    owner_unit_id: int
    item: sm.LootItem


@dataclass
class World:
    """Everything the client has been told since it entered the world."""

    world_id: int | None = None
    guid: int | None = None
    """The player's own unit id (ServerPlayerChanged)."""
    units: dict[int, Unit] = field(default_factory=dict)
    quests: dict[int, sm.QuestProgress] = field(default_factory=dict)
    completed_quests: set[int] = field(default_factory=set)
    action_set: dict[int, int] = field(default_factory=dict)
    """LAS slot to Spell4Base id (spec 0)."""
    abilities: dict[int, int] = field(default_factory=dict)
    """Ability inventory slot (the BagIndex ClientCastSpell sends) to Spell4Base id."""
    loot: dict[int, Loot] = field(default_factory=dict)
    """Pinatas notified and not yet taken, by loot unit id."""
    update_interval_ms: int = 125
    """How often to send movement while moving (ServerInstanceSettings)."""
    pending_position: Vector3 | None = None
    """Where ServerChangeWorld put the player, until its own unit arrives."""
    dialog_unit: int | None = None
    resurrection: sm.ServerResurrectionShow | None = None
    chat_channels: dict[int, sm.ServerChatJoin] = field(default_factory=dict)
    guilds: dict[int, sm.GuildInfo] = field(default_factory=dict)
    """Guilds, circles and other guild types the player belongs to, by guild id (the chat id)."""

    @property
    def me(self) -> Unit | None:
        return self.units.get(self.guid) if self.guid is not None else None

    def find(self, predicate: Callable[[Unit], bool]) -> list[Unit]:
        """Units matching `predicate`, nearest to the player first."""
        found = [u for u in self.units.values() if u.guid != self.guid and predicate(u)]
        here = self.me.position if self.me else None
        if here is not None:
            found.sort(key=lambda u: distance(u.position, here))
        return found

    def nearest(self, predicate: Callable[[Unit], bool]) -> Unit | None:
        found = self.find(predicate)
        return found[0] if found else None

    def bag_index_of(self, spell4_base_id: int) -> int | None:
        """The Ability inventory slot holding an ability (what ClientCastSpell names)."""
        for index, base in self.abilities.items():
            if base == spell4_base_id:
                return index
        return None

    # -- applying messages ---------------------------------------------------------------------------

    def apply(self, msg: Any) -> list[ev.Event]:
        handler = _HANDLERS.get(type(msg))
        return handler(self, msg) if handler else []

    def _change_world(self, m: sm.ServerChangeWorld) -> list[ev.Event]:
        self.world_id = m.world_id
        self.pending_position = m.position
        # A new map: the client forgets the units of the old one (the player's own is re-sent).
        self.units.clear()
        self.loot.clear()
        return [ev.WorldChanged(m.world_id, m.position)]

    def _player_changed(self, m: sm.ServerPlayerChanged) -> list[ev.Event]:
        self.guid = m.guid
        return []

    def _instance_settings(self, m: sm.ServerInstanceSettings) -> list[ev.Event]:
        if m.entity_send_update_interval_ms > 0:
            self.update_interval_ms = m.entity_send_update_interval_ms
        return []

    def _entity_create(self, m: sm.ServerEntityCreate) -> list[ev.Event]:
        unit = Unit(
            guid=m.guid,
            entity_type=m.entity_type,
            creature_id=m.model.get("creature_id"),
            name=m.model.get("name"),
            position=position_of(m.commands) or (0.0, 0.0, 0.0),
            rotation=rotation_of(m.commands) or (0.0, 0.0, 0.0),
            faction=m.faction1,
            model=m.model,
            stats=dict(m.stats),
        )
        if Stat.HEALTH in m.stats:
            unit.health = int(m.stats[Stat.HEALTH])
            unit.dead = unit.health == 0 and unit.entity_type in (EntityType.NON_PLAYER, EntityType.PLAYER)
        if Stat.LEVEL in m.stats:
            unit.level = int(m.stats[Stat.LEVEL])
        if Property.BASE_HEALTH in m.properties:
            unit.max_health = m.properties[Property.BASE_HEALTH][1]
        self.units[m.guid] = unit
        return [ev.UnitAppeared(unit)]

    def _entity_destroy(self, m: sm.ServerEntityDestroy) -> list[ev.Event]:
        unit = self.units.pop(m.guid, None)
        return [ev.UnitDisappeared(m.guid, unit)]

    def _entity_command(self, m: sm.ServerEntityCommand) -> list[ev.Event]:
        unit = self.units.get(m.guid)
        position = position_of(m.commands)
        rotation = rotation_of(m.commands)
        if unit is None:
            return []
        if rotation is not None:
            unit.rotation = rotation
        if position is None:
            return []
        unit.position = position
        return [ev.UnitMoved(m.guid, position)]

    def _health(self, m: sm.ServerEntityHealthUpdate | sm.ServerPlayerHealthUpdate) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is None:
            return []
        unit.health = m.health
        unit.stats[Stat.HEALTH] = m.health
        return [ev.VitalsChanged(m.unit_id, m.health, unit.max_health)]

    def _stat(self, m: sm.ServerEntityStatUpdate) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is None:
            return []
        unit.stats[m.stat] = m.value
        if m.stat == Stat.HEALTH:
            unit.health = int(m.value)
        elif m.stat == Stat.LEVEL:
            unit.level = int(m.value)
        return [ev.VitalsChanged(m.unit_id, unit.health, unit.max_health, m.stat, m.value)]

    def _properties(self, m: sm.ServerEntityPropertiesUpdate) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is None or Property.BASE_HEALTH not in m.properties:
            return []
        unit.max_health = m.properties[Property.BASE_HEALTH][1]
        return [ev.VitalsChanged(m.unit_id, unit.health, unit.max_health)]

    def _death(self, m: sm.ServerEntityDeathState) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is not None:
            unit.dead = m.dead
            if m.dead:
                unit.health = 0
                unit.in_combat = False
        return [ev.UnitDied(m.unit_id) if m.dead else ev.UnitRevived(m.unit_id)]

    def _combat(self, m: sm.ServerUnitEnteredCombat) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is not None:
            unit.in_combat = m.in_combat
        return [ev.CombatStateChanged(m.unit_id, m.in_combat)]

    def _target(self, m: sm.ServerEntityTargetUnit) -> list[ev.Event]:
        unit = self.units.get(m.unit_id)
        if unit is not None:
            unit.target_id = m.target_id
        return [ev.TargetChanged(m.unit_id, m.target_id)]

    def _quest_init(self, m: sm.ServerQuestInit) -> list[ev.Event]:
        self.completed_quests = set(m.completed)
        self.quests = {q.quest_id: q for q in m.inactive + m.active}
        return [ev.QuestChanged(q.quest_id, q.state) for q in m.active]

    def _quest_state(self, m: sm.ServerQuestStateChange) -> list[ev.Event]:
        quest = self.quests.setdefault(m.quest_id, sm.QuestProgress(m.quest_id, m.state))
        quest.state = m.state
        if m.state == QuestState.COMPLETED:
            self.completed_quests.add(m.quest_id)
        return [ev.QuestChanged(m.quest_id, m.state)]

    def _quest_objective(self, m: sm.ServerQuestObjectiveUpdate) -> list[ev.Event]:
        quest = self.quests.setdefault(m.quest_id, sm.QuestProgress(m.quest_id, QuestState.ACCEPTED))
        while len(quest.objectives) <= m.objective_index:
            quest.objectives.append(0)
        quest.objectives[m.objective_index] = m.progress
        return [ev.QuestChanged(m.quest_id, quest.state, m.objective_index, m.progress)]

    def _loot_notify(self, m: sm.ServerLootNotify) -> list[ev.Event]:
        for item in m.items:
            self.loot[item.loot_unit_id] = Loot(m.owner_unit_id, item)
        return [ev.LootDropped(m)]

    def _loot_grant(self, m: sm.ServerLootGrant) -> list[ev.Event]:
        self.loot.pop(m.item.loot_unit_id, None)
        return [ev.LootTaken(m)]

    def _action_set(self, m: sm.ServerActionSet) -> list[ev.Event]:
        if m.spec != 0:
            return []
        self.action_set = m.abilities
        return [ev.ActionSetChanged(dict(self.action_set))]

    def _item_add(self, m: sm.ServerItemAdd) -> list[ev.Event]:
        if m.item.location == 4:  # Ability
            self.abilities[m.item.bag_index] = m.item.item_id
        return []

    def _dialog(self, m: sm.ServerDialogStart) -> list[ev.Event]:
        self.dialog_unit = m.unit_id
        return [ev.DialogOpened(m.unit_id)]

    def _resurrection(self, m: sm.ServerResurrectionShow) -> list[ev.Event]:
        self.resurrection = m if m.dead else None
        return [ev.ResurrectionOffered(m)] if m.dead else []

    def _chat_join(self, m: sm.ServerChatJoin) -> list[ev.Event]:
        self.chat_channels[m.channel] = m
        return [ev.ChatJoined(m.channel, m.chat_id, m.name)]

    def _guilds(self, guilds: list[sm.GuildInfo]) -> list[ev.Event]:
        for guild in guilds:
            self.guilds[guild.guild_id] = guild
        return [ev.GuildJoined(g.guild_id, g.name, g.guild_type) for g in guilds]


_HANDLERS: dict[type, Callable[[World, Any], list[ev.Event]]] = {
    sm.ServerChangeWorld: World._change_world,
    sm.ServerPlayerChanged: World._player_changed,
    sm.ServerInstanceSettings: World._instance_settings,
    sm.ServerEntityCreate: World._entity_create,
    sm.ServerEntityDestroy: World._entity_destroy,
    sm.ServerEntityCommand: World._entity_command,
    sm.ServerEntityStandState: lambda w, m: w._stat(sm.ServerEntityStatUpdate(m.unit_id, Stat.STAND_STATE, m.stand_state)),
    sm.ServerEntityHealthUpdate: World._health,
    sm.ServerPlayerHealthUpdate: World._health,
    sm.ServerEntityStatUpdate: World._stat,
    sm.ServerEntityPropertiesUpdate: World._properties,
    sm.ServerEntityDeathState: World._death,
    sm.ServerUnitEnteredCombat: World._combat,
    sm.ServerEntityTargetUnit: World._target,
    sm.ServerQuestInit: World._quest_init,
    sm.ServerQuestStateChange: World._quest_state,
    sm.ServerQuestObjectiveUpdate: World._quest_objective,
    sm.ServerLootNotify: World._loot_notify,
    sm.ServerLootGrant: World._loot_grant,
    sm.ServerActionSet: World._action_set,
    sm.ServerItemAdd: World._item_add,
    sm.ServerDialogStart: World._dialog,
    sm.ServerResurrectionShow: World._resurrection,
    sm.ServerCombatLog: lambda w, m: [ev.CombatLogged(m)],
    sm.ServerChat: lambda w, m: [ev.ChatReceived(m)],
    sm.ServerChatJoin: lambda w, m: w._chat_join(m),
    sm.ServerGuildInit: lambda w, m: w._guilds(m.guilds),
    sm.ServerGuildJoin: lambda w, m: w._guilds([m.guild]),
    sm.ServerGuildRemove: lambda w, m: [ev.GuildLeft(m.guild_id)] if w.guilds.pop(m.guild_id, None) else [],
    sm.ServerGuildResult: lambda w, m: [ev.GuildResult(m.guild_id, m.target_name, m.result)],
    sm.ServerExperienceGained: lambda w, m: [ev.ExperienceGained(m)],
    sm.ServerSpellConfirmCast: lambda w, m: [ev.CastConfirmed(m.client_cast_id, m.server_cast_id)],
    sm.ServerSpellCastResult: lambda w, m: [ev.CastRefused(m.client_cast_id, m.spell4_id, m.result)],
    sm.ServerSpellStart: lambda w, m: [ev.SpellStarted(m)],
    sm.ServerSpellFinish: lambda w, m: [ev.SpellFinished(m.server_cast_id)],
    sm.ServerGenericError: lambda w, m: [ev.ErrorReceived(m.error)],
}
