"""The server messages the bot kit reads, decoded into dataclasses.

`decode(opcode, payload)` returns the message's dataclass, or None for a message
the kit does not decode (the event stream still reports it by name). Layouts are
the server's encoders (`write/2` in `apps/bezgelor_protocol/lib/bezgelor_protocol/packets/`),
which the client's own parser accepts (the client oracle), and the client's layouts
in `docs/community/protocol/messages.json`. Messages whose tail the kit does not
need are decoded up to what it needs.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from . import opcodes as op
from .bitstream import BitReader
from .entity_commands import EntityCommand, read_command

__all__ = ["decode", "DECODERS", "READERS", "PARTIAL"] + [
    "ServerHello",
    "ServerAuthAccepted",
    "ServerAuthDenied",
    "ServerRealmMessages",
    "ServerRealmInfo",
    "CharacterEntry",
    "ServerCharacterList",
    "ServerCharacterCreate",
    "ServerCharacterSelectFail",
    "RealmEntry",
    "ServerRealmList",
    "ServerNewRealm",
    "ServerChangeWorld",
    "ServerPlayerChanged",
    "ServerInstanceSettings",
    "ServerMovementControl",
    "ServerEntityCreate",
    "ServerEntityDestroy",
    "ServerEntityCommand",
    "ServerEntityStandState",
    "ServerEntityHealthUpdate",
    "ServerPlayerHealthUpdate",
    "ServerEntityStatUpdate",
    "ServerEntityPropertiesUpdate",
    "ServerEntityDeathState",
    "ServerUnitEnteredCombat",
    "ServerEntityTargetUnit",
    "QuestProgress",
    "ServerQuestInit",
    "ServerQuestStateChange",
    "ServerQuestObjectiveUpdate",
    "ServerCombatLog",
    "ServerChat",
    "ServerChatJoin",
    "GuildInfo",
    "ServerGuildInit",
    "ServerGuildJoin",
    "ServerGuildRemove",
    "ServerGuildResult",
    "WhoPlayer",
    "ServerWhoResponse",
    "ServerSpellCastResult",
    "ServerSpellStart",
    "ServerSpellConfirmCast",
    "ServerSpellFinish",
    "LootItem",
    "ServerLootNotify",
    "ServerLootGrant",
    "ServerDialogStart",
    "ServerExperienceGained",
    "ActionSlot",
    "ServerActionSet",
    "Item",
    "ServerItemAdd",
    "ServerGenericError",
    "ServerResurrectionShow",
]

Vector3 = tuple[float, float, float]
T = TypeVar("T")
#: Message id to the function that reads its payload from a BitReader.
READERS: dict[int, Callable[[BitReader], Any]] = {}
#: Message id to a function of the payload bytes.
DECODERS: dict[int, Callable[[bytes], Any]] = {}
#: Messages read only up to what the kit needs (the rest of the payload is left unread).
PARTIAL = {op.ServerSpellStart, op.ServerSpellConfirmCast}


def _decoder(opcode: int) -> Callable[[Callable[[BitReader], T]], Callable[[BitReader], T]]:
    def register(fn: Callable[[BitReader], T]) -> Callable[[BitReader], T]:
        READERS[opcode] = fn
        DECODERS[opcode] = lambda payload: fn(BitReader(payload))
        return fn

    return register


def decode(opcode: int, payload: bytes) -> Any | None:
    """Decode a server message; None when the kit has no decoder for it."""
    fn = DECODERS.get(opcode)
    return fn(payload) if fn else None


# -- login and realm ------------------------------------------------------------------------------


@dataclass
class ServerHello:
    auth_version: int
    realm_id: int
    realm_group_id: int
    connection_type: int
    """3 on the auth server, 11 on the world server."""
    auth_message: int


@_decoder(op.ServerHello)
def _hello(r: BitReader) -> ServerHello:
    version, realm, group = r.u32(), r.u32(), r.u32()
    r.u32()  # RealmGroupEnum
    r.u64()  # StartupTime
    r.u16()  # ListenPort
    conn_type, auth_message = r.bits(5), r.u32()
    r.skip(32 + 64 + 32)  # process id, process creation time, unused
    return ServerHello(version, realm, group, conn_type, auth_message)


@dataclass
class ServerAuthAccepted:
    disconnected_for_lag: int


@_decoder(op.ServerAuthAccepted)
def _auth_accepted(r: BitReader) -> ServerAuthAccepted:
    return ServerAuthAccepted(r.u32())


@dataclass
class ServerAuthDenied:
    result: int
    """NetworkResult: 2 database error, 16 invalid token, 18 no realms, 19 version mismatch, 20 banned, 21 suspended."""
    error_value: int
    suspended_days: float


@_decoder(op.ServerAuthDenied)
def _auth_denied(r: BitReader) -> ServerAuthDenied:
    return ServerAuthDenied(r.u32(), r.u32(), r.f32())


@dataclass
class ServerRealmMessages:
    messages: list[list[str]]
    """Each login notice as its lines."""


@_decoder(op.ServerRealmMessages)
def _realm_messages(r: BitReader) -> ServerRealmMessages:
    out = []
    for _ in range(r.u32()):
        r.u32()  # index
        out.append([r.wstring() for _ in range(r.bits(8))])
    return ServerRealmMessages(out)


@dataclass
class ServerRealmInfo:
    """The hand-off from the auth server to a world server."""

    host: str
    port: int
    session_key: bytes
    account_id: int
    realm_name: str
    flags: int
    type: int
    """0 PvE, 1 PvP."""
    note_text_id: int


def _ip(value: int) -> str:
    return str(ipaddress.IPv4Address(value))


@_decoder(op.ServerRealmInfo)
def _realm_info(r: BitReader) -> ServerRealmInfo:
    address, port, key, account = r.u32(), r.u16(), r.raw(16), r.u32()
    return ServerRealmInfo(_ip(address), port, key, account, r.wstring(), r.u32(), r.bits(2), r.bits(21))


@dataclass
class CharacterEntry:
    id: int
    name: str
    sex: int
    race: int
    class_id: int
    faction: int
    level: int
    world_id: int
    world_zone_id: int
    realm_id: int
    position: Vector3
    yaw: float
    path: int


def _item_visual(r: BitReader) -> tuple[int, int, int, int]:
    return (r.bits(7), r.bits(15), r.bits(14), r.u32())


def _character(r: BitReader) -> CharacterEntry:
    cid, name = r.u64(), r.wstring()
    sex, race, class_id = r.bits(2), r.bits(5), r.bits(5)
    faction, level = r.u32(), r.u32()
    for _ in range(r.u32()):  # appearance
        _item_visual(r)
    for _ in range(r.u32()):  # gear
        _item_visual(r)
    world_id, zone_id, realm_id = r.bits(15), r.bits(15), r.bits(14)
    position = r.vector3()
    yaw, _pitch = r.f32(), r.f32()
    path = r.bits(3)
    r.flag()  # locked
    r.flag()  # requires rename
    r.u32()  # gear mask
    labels = r.bits(4)
    r.skip(labels * 64)  # labels and values
    r.skip(r.u32() * 32)  # bones
    r.f32()  # days since last logout
    return CharacterEntry(
        cid, name, sex, race, class_id, faction, level, world_id, zone_id, realm_id, position, yaw, path
    )


@dataclass
class ServerCharacterList:
    server_time: int
    characters: list[CharacterEntry]
    enabled_creation_ids: list[int]
    disabled_creation_ids: list[int]
    realm_id: int
    max_characters: int


@_decoder(op.ServerCharacterList)
def _character_list(r: BitReader) -> ServerCharacterList:
    server_time = r.u64()
    characters = [_character(r) for _ in range(r.u32())]
    enabled = [r.u32() for _ in range(r.u32())]
    disabled = [r.u32() for _ in range(r.u32())]
    realm_id = r.bits(14)
    r.bits(14)  # removal identity: realm
    r.u64()  # removal identity: id
    r.u32()  # removal time
    r.u32()  # reservations
    max_characters = r.u32()
    r.u32()  # additional count
    r.bits(14)  # faction restriction
    r.flag()  # free level 50
    return ServerCharacterList(server_time, characters, enabled, disabled, realm_id, max_characters)


@dataclass
class ServerCharacterCreate:
    character_id: int
    world_id: int
    result: int
    """CharacterModifyResult: 3 is CreateOk; anything else is a refusal."""

    CREATE_OK = 3

    @property
    def ok(self) -> bool:
        return self.result == self.CREATE_OK


@_decoder(op.ServerCharacterCreate)
def _character_create(r: BitReader) -> ServerCharacterCreate:
    return ServerCharacterCreate(r.u64(), r.u32(), r.bits(6))


@dataclass
class ServerCharacterSelectFail:
    result: int


@_decoder(op.ServerCharacterSelectFail)
def _select_fail(r: BitReader) -> ServerCharacterSelectFail:
    return ServerCharacterSelectFail(r.bits(3))


@dataclass
class RealmEntry:
    realm_id: int
    name: str
    flags: int
    type: int
    status: int
    population: int
    character_count: int
    last_played_character: str


@dataclass
class ServerRealmList:
    realms: list[RealmEntry]
    messages: list[list[str]]


@_decoder(op.ServerRealmList)
def _realm_list(r: BitReader) -> ServerRealmList:
    r.u64()
    realms = []
    for _ in range(r.u32()):
        realm_id, name = r.u32(), r.wstring()
        r.u32()  # note string id
        flags, rtype, status, population = r.u32(), r.bits(2), r.bits(3), r.bits(3)
        r.u32()
        r.raw(16)
        r.bits(14)  # account data: realm id
        count, last = r.u32(), r.wstring()
        r.u64()  # last played time
        r.skip(64)  # four 16-bit unused fields
        realms.append(RealmEntry(realm_id, name, flags, rtype, status, population, count, last))
    messages = []
    for _ in range(r.u32()):
        r.u32()
        messages.append([r.wstring() for _ in range(r.bits(8))])
    return ServerRealmList(realms, messages)


@dataclass
class ServerNewRealm:
    """The answer to ClientSelectRealm: reconnect to this world server with this key."""

    session_key: bytes
    host: str
    port: int
    realm_name: str
    flags: int
    type: int


@_decoder(op.ServerNewRealm)
def _new_realm(r: BitReader) -> ServerNewRealm:
    r.u32()
    key, address, port = r.raw(16), r.u32(), r.bits(16)
    r.flag()
    name, flags, rtype = r.wstring(), r.u32(), r.bits(2)
    r.bits(21)  # note text id
    return ServerNewRealm(key, _ip(address), port, name, flags, rtype)


# -- entering a world --------------------------------------------------------------------------------


@dataclass
class ServerChangeWorld:
    """Load this map (sent on character select and on every teleport to another world)."""

    world_id: int
    position: Vector3
    yaw: float
    pitch: float


@_decoder(op.ServerChangeWorld)
def _change_world(r: BitReader) -> ServerChangeWorld:
    return ServerChangeWorld(r.bits(15), r.vector3(), r.f32(), r.f32())


@dataclass
class ServerPlayerChanged:
    """The unit the player controls."""

    guid: int
    unknown: int


@_decoder(op.ServerPlayerChanged)
def _player_changed(r: BitReader) -> ServerPlayerChanged:
    return ServerPlayerChanged(r.u32(), r.u32())


@dataclass
class ServerInstanceSettings:
    difficulty: int
    prime_level: int
    flags: int
    entity_send_update_interval_ms: int
    """How often the client sends its movement (ClientEntityCommand) while it moves."""


@_decoder(op.ServerInstanceSettings)
def _instance_settings(r: BitReader) -> ServerInstanceSettings:
    return ServerInstanceSettings(r.bits(2), r.u32(), r.bits(8), r.u32())


@dataclass
class ServerMovementControl:
    """Control of a unit given or taken; the client answers with Server0635 and the ticket."""

    ticket: int
    immediate: bool
    unit_id: int


@_decoder(op.ServerMovementControl)
def _movement_control(r: BitReader) -> ServerMovementControl:
    return ServerMovementControl(r.u32(), r.flag(), r.u32())


# -- units ------------------------------------------------------------------------------------------------


@dataclass
class ServerEntityCreate:
    """A unit comes into view."""

    guid: int
    entity_type: int
    """EntityType: 0 NonPlayer, 18 PinataLoot, 20 Player, 23 Ghost, ... (see `EntityType`)."""
    model: dict[str, Any]
    """The type's model: `creature_id` for creatures and objects; `name`, `race`, `class_id` for players;
    `item_id`, `item_count`, `loot_type` for loot."""
    create_flags: int
    stats: dict[int, float]
    """Stat id to value: 0 Health, 2 Resource0, 9 Dash, 10 Level, ..."""
    time: int
    commands: list[EntityCommand]
    properties: dict[int, tuple[float, float]]
    """Property id to (base value, value): 7 BaseHealth (the maximum health), ..."""
    faction1: int
    faction2: int
    unit_tag_owner: int
    group_tag_owner: int
    display_info: int
    outfit_info: int


def _model(r: BitReader, etype: int) -> dict[str, Any]:
    def vehicle(owner: bool) -> dict[str, Any]:
        m: dict[str, Any] = {"creature_id": r.bits(18), "unit_vehicle_id": r.bits(14)}
        if owner:
            m["owner_id"] = r.u32()
        m["passengers"] = [(r.bits(2), r.bits(3), r.u32()) for _ in range(r.bits(3))]
        return m

    def person(pets: bool) -> dict[str, Any]:
        m: dict[str, Any] = {"character_id": r.u64(), "realm_id": r.bits(14), "name": r.wstring()}
        m.update(race=r.bits(5), class_id=r.bits(5), sex=r.bits(2), group_id=r.u64())
        if pets:
            r.skip(r.bits(8) * 32)
        m["guild_name"] = r.wstring()
        m["guild_type"] = r.bits(4)
        r.skip(r.bits(5) * 64)  # guild ids
        r.skip(r.bits(6) * 32)  # bones
        if pets:
            r.bits(3)  # PvP flag
            r.bits(8)
        m["title"] = r.bits(14)
        return m

    if etype in (0, 8, 10, 11, 13, 32):
        return {"creature_id": r.bits(18), "quest_checklist_index": r.bits(8)}
    if etype in (1, 2, 4, 5, 6, 12, 16, 19, 21, 30, 33):
        return {"creature_id": r.bits(18)}
    if etype in (3, 9):
        return vehicle(owner=False)
    if etype == 7:
        return vehicle(owner=True)
    if etype in (14, 29):
        return {"creature_id": r.bits(18), "remaining_time_ms": r.u32()}
    if etype == 15:
        return {"socket_id": r.bits(14), "plug_id": r.bits(15), "plug_flags": r.bits(6)}
    if etype == 17:
        return {"creature_id": r.bits(18), "current_tier": r.bits(2), "socket_id": r.bits(14)}
    if etype == 18:
        return {"creature_id": r.bits(18), "item_id": r.u32(), "item_count": r.u32(), "loot_type": r.bits(4)}
    if etype == 20:
        return person(pets=True)
    if etype == 22:
        name = r.wstring()
        bounds = [(r.bits(2), r.vector3(), r.vector3(), r.f32()) for _ in range(r.bits(8))]
        return {"name": name, "bounds": bounds}
    if etype == 23:
        return person(pets=False)
    if etype in (24, 27):
        m = {"creature_id": r.bits(18), "owner_id": r.u32()}
        if etype == 24:
            r.bits(15)
        m["name"] = r.wstring()
        return m
    if etype == 25:
        return {"creature_id": r.bits(18), "owner_id": r.u32(), "owner_display_item_id": r.bits(15)}
    if etype in (26, 28):
        r.flag()
        return {}
    if etype == 31:
        return {"creature_id": r.bits(18), "owner_id": r.u32(), "unknown": r.u32()}
    if etype in (34, 35):
        return {"creature_id": r.bits(18), "field1": r.bits(14)}
    if etype == 36:
        cid = r.bits(18)
        r.skip(r.bits(16) * 32)
        return {"creature_id": cid}
    raise ValueError(f"unknown entity type {etype}")


def _spell_init(r: BitReader) -> None:
    r.skip(32 + 32 + 32 + 18 + 1)
    for _ in range(r.u32()):  # targets
        r.skip(32 + 8 + 8 + 16 + 4)
        for _ in range(r.bits(8)):  # effects
            r.skip(19 + 32 + 32 + 32)
            if r.bits(2) == 1:
                r.skip(7 * 32 + 1 + 4 + 3)
                r.skip(r.bits(8) * (7 * 32 + 3))
            else:
                r.flag()
    r.skip(r.bits(8) * (32 + 8 + 96 + 32 + 32))  # initial positions
    r.skip(r.bits(8) * (16 + 32 + 8 + 96 + 32 + 32))  # telegraph positions


@_decoder(op.ServerEntityCreate)
def _entity_create(r: BitReader) -> ServerEntityCreate:
    guid, etype = r.u32(), r.bits(6)
    model = _model(r, etype)
    flags = r.bits(8)
    stats: dict[int, float] = {}
    for _ in range(r.bits(5)):
        stat, stype = r.bits(5), r.bits(2)
        if stype == 1:
            stats[stat] = r.f32()
        else:
            stats[stat] = r.u32()
            if stype == 2:
                r.u32()
    time = r.u32()
    commands = [read_command(r) for _ in range(r.bits(5))]
    properties = {}
    for _ in range(r.bits(8)):
        prop = r.bits(8)
        properties[prop] = (r.f32(), r.f32())
    for _ in range(r.bits(7)):
        _item_visual(r)
    for _ in range(r.bits(9)):
        _spell_init(r)
    r.u32()  # current spell
    faction1, faction2, tag_owner, group_owner = r.bits(14), r.bits(14), r.u32(), r.u64()
    if r.bits(2) == 1:
        r.bits(17)
    else:
        r.flag()
    if r.bits(2) == 1:
        model["active_prop_id"] = r.u64()
        r.bits(14)  # socket
    else:
        r.flag()
    if r.bits(2) == 1:
        r.skip(32 + 18)
    else:
        r.flag()
    r.bits(14)  # minimap marker
    display, outfit = r.bits(17), r.bits(15)
    return ServerEntityCreate(
        guid,
        etype,
        model,
        flags,
        stats,
        time,
        commands,
        properties,
        faction1,
        faction2,
        tag_owner,
        group_owner,
        display,
        outfit,
    )


@dataclass
class ServerEntityDestroy:
    """A unit leaves view (out of range, despawned, a pinata taken)."""

    guid: int


@_decoder(op.ServerEntityDestroy)
def _entity_destroy(r: BitReader) -> ServerEntityDestroy:
    guid = r.u32()
    r.flag()
    return ServerEntityDestroy(guid)


@dataclass
class ServerEntityCommand:
    """A unit moves, turns or changes state."""

    guid: int
    time: int
    time_reset: bool
    server_controlled: bool
    commands: list[EntityCommand]


@_decoder(op.ServerEntityCommand)
def _entity_command(r: BitReader) -> ServerEntityCommand:
    guid, time, reset, controlled = r.u32(), r.u32(), r.flag(), r.flag()
    return ServerEntityCommand(guid, time, reset, controlled, [read_command(r) for _ in range(r.bits(5))])


@dataclass
class ServerEntityStandState:
    unit_id: int
    stand_state: int
    emote_id: int


@_decoder(op.ServerEntityStandState)
def _stand_state(r: BitReader) -> ServerEntityStandState:
    return ServerEntityStandState(r.u32(), r.bits(4), r.bits(14))


@dataclass
class ServerEntityHealthUpdate:
    unit_id: int
    health: int


@_decoder(op.ServerEntityHealthUpdate)
def _entity_health(r: BitReader) -> ServerEntityHealthUpdate:
    update = ServerEntityHealthUpdate(r.u32(), r.u32())
    r.flag()
    return update


@dataclass
class ServerPlayerHealthUpdate:
    unit_id: int
    health: int
    mask: int


@_decoder(op.ServerPlayerHealthUpdate)
def _player_health(r: BitReader) -> ServerPlayerHealthUpdate:
    return ServerPlayerHealthUpdate(r.u32(), r.u32(), r.bits(18))


@dataclass
class ServerEntityStatUpdate:
    """ServerEntityStatUpdateInteger and ServerEntityStatUpdateFloat."""

    unit_id: int
    stat: int
    value: float


@_decoder(op.ServerEntityStatUpdateInteger)
def _stat_int(r: BitReader) -> ServerEntityStatUpdate:
    return ServerEntityStatUpdate(r.u32(), r.bits(5), r.u32())


@_decoder(op.ServerEntityStatUpdateFloat)
def _stat_float(r: BitReader) -> ServerEntityStatUpdate:
    return ServerEntityStatUpdate(r.u32(), r.bits(5), r.f32())


@dataclass
class ServerEntityPropertiesUpdate:
    unit_id: int
    properties: dict[int, tuple[float, float]]


@_decoder(op.ServerEntityPropertiesUpdate)
def _properties(r: BitReader) -> ServerEntityPropertiesUpdate:
    unit = r.u32()
    props = {}
    for _ in range(r.bits(8)):
        prop = r.bits(8)
        props[prop] = (r.f32(), r.f32())
    return ServerEntityPropertiesUpdate(unit, props)


@dataclass
class ServerEntityDeathState:
    unit_id: int
    dead: bool
    reason: int
    rez_health: int


@_decoder(op.ServerEntityDeathState)
def _death_state(r: BitReader) -> ServerEntityDeathState:
    return ServerEntityDeathState(r.u32(), r.flag(), r.bits(5), r.u32())


@dataclass
class ServerUnitEnteredCombat:
    unit_id: int
    in_combat: bool


@_decoder(op.ServerUnitEnteredCombat)
def _entered_combat(r: BitReader) -> ServerUnitEnteredCombat:
    return ServerUnitEnteredCombat(r.u32(), r.flag())


@dataclass
class ServerEntityTargetUnit:
    """A creature picks a target (who it is attacking)."""

    unit_id: int
    target_id: int
    threat_level: int


@_decoder(op.ServerEntityTargetUnit)
def _target_unit(r: BitReader) -> ServerEntityTargetUnit:
    return ServerEntityTargetUnit(r.u32(), r.u32(), r.u32())


# -- quests ---------------------------------------------------------------------------------------------


@dataclass
class QuestProgress:
    quest_id: int
    state: int
    """QuestState: 1 Accepted, 2 Achieved (ready to hand in), 3 Completed, 4 Botched, 5 Mentioned, 6 Abandoned, 7 Ignored."""
    flags: int = 0
    objectives: list[int] = field(default_factory=list)
    timer: int = 0


@dataclass
class ServerQuestInit:
    """The quest log at login."""

    completed: list[int]
    inactive: list[QuestProgress]
    active: list[QuestProgress]


@_decoder(op.ServerQuestInit)
def _quest_init(r: BitReader) -> ServerQuestInit:
    completed = []
    for _ in range(r.u32()):
        completed.append(r.bits(15))
        r.flag()  # completed today
    inactive = [QuestProgress(r.bits(15), r.bits(4)) for _ in range(r.u32())]
    active = []
    for _ in range(r.u32()):
        quest, state = r.bits(15), r.bits(4)
        r.u32()
        flags = r.u32()
        count = r.u32()
        progress = [r.u32() for _ in range(count)]
        timer = r.u32()
        r.skip(count * 32)
        active.append(QuestProgress(quest, state, flags, progress, timer))
    r.u64()  # daily random seed
    return ServerQuestInit(completed, inactive, active)


@dataclass
class ServerQuestStateChange:
    quest_id: int
    state: int
    """QuestState, as in `QuestProgress.state`."""
    objective_id: int


@_decoder(op.ServerQuestStateChange)
def _quest_state(r: BitReader) -> ServerQuestStateChange:
    return ServerQuestStateChange(r.bits(15), r.u32(), r.u32())


@dataclass
class ServerQuestObjectiveUpdate:
    quest_id: int
    objective_index: int
    progress: int


@_decoder(op.ServerQuestObjectiveUpdate)
def _quest_objective(r: BitReader) -> ServerQuestObjectiveUpdate:
    return ServerQuestObjectiveUpdate(r.bits(15), r.u32(), r.u32())


# -- combat --------------------------------------------------------------------------------------------

COMBAT_LOG_TYPES = {
    0: "absorption",
    1: "cc_state",
    2: "cc_state_break",
    3: "damage",
    5: "reflect",
    6: "multi_hit",
    7: "multi_hit_shields",
    8: "falling_damage",
    9: "lifesteal",
    10: "delay_death",
    11: "dispel",
    12: "heal",
    13: "multi_heal",
    14: "modify_interrupt_armor",
    15: "transference",
    16: "vital_modifier",
    17: "deflect",
    18: "immune",
    19: "interrupted",
    20: "kill_streak",
    21: "kill_pvp",
    22: "death",
    23: "resurrect",
    24: "stealth",
    25: "mount",
    26: "pet",
    27: "experience",
    28: "modifying",
    29: "durability_loss",
    30: "crafting",
    31: "las",
    32: "build_switch",
    33: "datacube",
    35: "healing_absorption",
}


@dataclass
class ServerCombatLog:
    """A combat log line. `kind` names the entry; the kit decodes the kinds the server sends."""

    type: int
    kind: str
    caster_id: int | None = None
    target_id: int | None = None
    spell4_id: int | None = None
    combat_result: int | None = None
    """CombatResult: 0 Avoid, 1 Critical, 2 Hit (the values the server sends)."""
    amount: int | None = None
    """Damage dealt (after mitigation) or healing done."""
    killed: bool = False
    details: dict[str, Any] = field(default_factory=dict)


def _cast_data(r: BitReader, entry: ServerCombatLog) -> ServerCombatLog:
    entry.caster_id, entry.target_id = r.u32(), r.u32()
    entry.spell4_id, entry.combat_result = r.bits(18), r.bits(4)
    return entry


@_decoder(op.ServerCombatLog)
def _combat_log(r: BitReader) -> ServerCombatLog:
    ltype = r.bits(6)
    entry = ServerCombatLog(ltype, COMBAT_LOG_TYPES.get(ltype, f"type_{ltype}"))
    if ltype == 3:
        mitigated, raw, shield, absorption, overkill, glance = (r.u32() for _ in range(6))
        vulnerable, killed, periodic = r.flag(), r.flag(), r.flag()
        damage_type, effect_type = r.bits(3), r.bits(8)
        entry.amount, entry.killed = mitigated, killed
        entry.details = dict(
            raw_damage=raw,
            shield=shield,
            absorption=absorption,
            overkill=overkill,
            glance=glance,
            target_vulnerable=vulnerable,
            periodic=periodic,
            damage_type=damage_type,
            effect_type=effect_type,
        )
        return _cast_data(r, entry)
    if ltype == 12:
        entry.amount = r.u32()
        entry.details = dict(overheal=r.u32(), absorption=r.u32(), effect_type=r.bits(8))
        return _cast_data(r, entry)
    if ltype == 0:
        entry.amount = r.u32()
        return _cast_data(r, entry)
    if ltype in (17, 25):
        entry.details = {"multi_hit" if ltype == 17 else "dismounted": r.flag()}
        return _cast_data(r, entry)
    if ltype == 18:
        return _cast_data(r, entry)
    if ltype in (22, 23):
        entry.target_id = r.u32()
        return entry
    if ltype == 29:
        entry.target_id = r.u32()
        entry.details = {"amount": r.f32()}
        return entry
    return entry


# -- chat -------------------------------------------------------------------------------------------------


@dataclass
class ServerChat:
    channel: int
    chat_id: int
    gm: bool
    self_message: bool
    auto_response: bool
    from_realm_id: int
    from_character_id: int
    from_name: str
    from_realm: str
    presence: int
    text: str
    unit_id: int = 0


@dataclass
class ServerChatJoin:
    channel: int
    chat_id: int
    name: str
    member_count: int
    flags: int
    order: int


@_decoder(op.ServerChatJoin)
def _chat_join(r: BitReader) -> ServerChatJoin:
    channel = r.bits(14)
    chat_id = r.u64()
    name = r.wstring()
    member_count = r.u32()
    flags = r.u32()
    order = r.u32()
    return ServerChatJoin(channel, chat_id, name, member_count, flags, order)


# -- guilds -----------------------------------------------------------------------------------------------


@dataclass
class GuildInfo:
    """A guild, circle, war party, arena team or community the player belongs to.

    Its id is also the chat id of its chat channels (Guild 15, Society 17, ...).
    Types: 1 guild, 2 circle, 3 war party, 4-6 arena teams, 7 community.
    """

    guild_id: int
    name: str
    guild_type: int


@dataclass
class ServerGuildInit:
    guilds: list[GuildInfo]


@dataclass
class ServerGuildJoin:
    guild: GuildInfo


def _read_guild_data(r: BitReader) -> GuildInfo:
    """One guild's data (`BezgelorProtocol.Packets.World.Guild.guild_data/2`)."""
    guild_id = r.u64()
    name = r.wstring()
    r.skip(32)  # flags
    guild_type = r.bits(4)
    for _ in range(10):  # ranks: name, permissions, bank permissions, money limit, repair limit
        r.wstring()
        r.skip(32 + 64 + 64 + 64)
    r.skip(3 * 4 * 14)  # standard: background, foreground, scan lines
    r.skip(32 * 4 + 64 + 32 * 2)  # member/online counts, influence, bonus, money, war coins, bank tabs
    for _ in range(10):  # bank tab names
        r.wstring()
    r.skip(128)  # unlocked perks
    r.skip(r.u32() * (14 + 32))  # active perks
    r.wstring()  # motd
    r.wstring()  # info
    r.skip(3 + 32 * 6 + 32)  # queue state, pvp stats, created days ago
    return GuildInfo(guild_id, name, guild_type)


@_decoder(op.ServerGuildInit)
def _guild_init(r: BitReader) -> ServerGuildInit:
    count = r.u32()
    r.skip(32)  # nameplate index
    return ServerGuildInit([_read_guild_data(r) for _ in range(count)])


@_decoder(op.ServerGuildJoin)
def _guild_join(r: BitReader) -> ServerGuildJoin:
    return ServerGuildJoin(_read_guild_data(r))


@dataclass
class ServerGuildRemove:
    """The player left, or was removed from, a guild."""

    guild_id: int


@dataclass
class ServerGuildResult:
    """The outcome of a guild request (`BezgelorWorld.Guild.Result` codes), or an announcement."""

    guild_id: int
    reference_id: int
    target_name: str
    result: int


@_decoder(op.ServerGuildRemove)
def _guild_remove(r: BitReader) -> ServerGuildRemove:
    r.skip(14)  # realm
    return ServerGuildRemove(r.u64())


@_decoder(op.ServerGuildResult)
def _guild_result(r: BitReader) -> ServerGuildResult:
    r.skip(14)  # realm
    guild_id = r.u64()
    reference_id = r.u32()
    target_name = r.wstring()
    return ServerGuildResult(guild_id, reference_id, target_name, r.bits(8))


# -- who --------------------------------------------------------------------------------------------------


@dataclass
class WhoPlayer:
    name: str
    realm: str
    level: int
    race: int
    class_id: int
    sex: int
    faction: int
    path: int
    zone: int


@dataclass
class ServerWhoResponse:
    players: list[WhoPlayer]
    result: int
    """0 ok, 1 partial (more matched than were sent), 2 asked too often."""


@_decoder(op.ServerWhoResponse)
def _who_response(r: BitReader) -> ServerWhoResponse:
    players = [
        WhoPlayer(r.wstring(), r.wstring(), r.u32(), r.bits(5), r.bits(5), r.bits(2), r.bits(14), r.bits(3), r.bits(15))
        for _ in range(r.u32())
    ]
    return ServerWhoResponse(players, r.bits(2))


def _skip_chat_format(r: BitReader) -> None:
    ftype = r.bits(4)
    r.skip(32)  # start, stop
    if ftype in (0, 2, 3):
        r.flag()
    elif ftype in (1, 7, 11):
        r.u32()
    elif ftype == 4:
        r.bits(18)
    elif ftype == 5:
        r.bits(15)
    elif ftype == 6:
        r.bits(14)
    elif ftype == 9:
        r.u64()
    elif ftype == 10:
        r.skip(14 + 64)
    elif ftype == 8:
        r.skip(64 + 18 + 64 + 64 + 32 + 64 + 32 + 32 + 8 + 18)
        r.skip(r.bits(3) * 32)
        r.skip(r.bits(4) * 32)
    else:
        raise ValueError(f"unknown chat format {ftype}")


@_decoder(op.ServerChat)
def _chat(r: BitReader) -> ServerChat:
    channel, chat_id = r.bits(14), r.u64()
    gm, own, auto = r.flag(), r.flag(), r.flag()
    realm_id, char_id = r.bits(14), r.u64()
    name, realm, presence, text = r.wstring(), r.wstring(), r.bits(3), r.wstring()
    msg = ServerChat(channel, chat_id, gm, own, auto, realm_id, char_id, name, realm, presence, text)
    for _ in range(r.bits(5)):
        _skip_chat_format(r)
    r.flag()  # cross faction
    r.u16()  # message id
    msg.unit_id = r.u32()
    r.u8()  # premium tier
    return msg


# -- spells -----------------------------------------------------------------------------------------------


@dataclass
class ServerSpellCastResult:
    """A cast of ours refused (or a cast result the client should show)."""

    client_cast_id: int
    spell4_id: int
    result: int
    """CastResult: e.g. 0x0E on global cooldown, 0x0F spell on cooldown, ..."""


@_decoder(op.ServerSpellCastResult)
def _cast_result(r: BitReader) -> ServerSpellCastResult:
    return ServerSpellCastResult(r.u32(), r.bits(18), r.bits(9))


@dataclass
class ServerSpellStart:
    server_cast_id: int
    spell4_id: int
    root_spell4_id: int
    parent_spell4_id: int
    caster_id: int
    primary_target_id: int


@_decoder(op.ServerSpellStart)
def _spell_start(r: BitReader) -> ServerSpellStart:
    cast, spell, root, parent, caster = r.u32(), r.bits(18), r.bits(18), r.bits(18), r.u32()
    r.u16()
    return ServerSpellStart(cast, spell, root, parent, caster, r.u32())


@dataclass
class ServerSpellConfirmCast:
    """Our ClientCastSpell press started its spell."""

    client_cast_id: int
    server_cast_id: int
    primary_target_id: int


@_decoder(op.ServerSpellConfirmCast)
def _confirm_cast(r: BitReader) -> ServerSpellConfirmCast:
    return ServerSpellConfirmCast(r.u32(), r.u32(), r.u32())


@dataclass
class ServerSpellFinish:
    server_cast_id: int


@_decoder(op.ServerSpellFinish)
def _spell_finish(r: BitReader) -> ServerSpellFinish:
    return ServerSpellFinish(r.u32())


# -- loot -------------------------------------------------------------------------------------------------


@dataclass
class LootItem:
    loot_unit_id: int
    """The PinataLoot unit (ServerEntityCreate) that holds it."""
    type: int
    """LootItemType: 0 StaticItem, 1 AltTable, 2 Cash (item_id is the CurrencyType), 6 VirtualItem, ..."""
    item_id: int
    amount: int
    can_loot: bool
    requires_roll: bool
    only_master_lootable: bool
    explosion: bool


def _loot_item(r: BitReader) -> LootItem:
    unit, ltype, item, amount = r.u32(), r.u32(), r.u32(), r.u32()
    can, roll, master, explosion = r.flag(), r.flag(), r.flag(), r.flag()
    r.skip(32 + 64 + 32 + 32)  # roll time, circuit and glyph data, quality
    r.skip(r.u32() * (14 + 64))  # master looters
    return LootItem(unit, ltype, item, amount, can, roll, master, explosion)


@dataclass
class ServerLootNotify:
    """Loot dropped: who it came from and the pinatas that hold it."""

    owner_unit_id: int
    parent_unit_id: int
    explosion: bool
    items: list[LootItem]


@_decoder(op.ServerLootNotify)
def _loot_notify(r: BitReader) -> ServerLootNotify:
    owner, parent, explosion = r.u32(), r.u32(), r.flag()
    return ServerLootNotify(owner, parent, explosion, [_loot_item(r) for _ in range(r.u32())])


@dataclass
class ServerLootGrant:
    """A pinata was taken."""

    owner_unit_id: int
    looter_unit_id: int
    item: LootItem


@_decoder(op.ServerLootGrant)
def _loot_grant(r: BitReader) -> ServerLootGrant:
    return ServerLootGrant(r.u32(), r.u32(), _loot_item(r))


# -- NPCs, progress, inventory --------------------------------------------------------------------------


@dataclass
class ServerDialogStart:
    """An NPC's dialog window opens (the answer to ClientEntityInteract)."""

    unit_id: int


@_decoder(op.ServerDialogStart)
def _dialog_start(r: BitReader) -> ServerDialogStart:
    unit = r.u32()
    r.flag()  # unused
    return ServerDialogStart(unit)


@dataclass
class ServerExperienceGained:
    total: int
    rest_bonus: int
    signature_bonus: int
    reason: int
    """ExpReason: 2 a kill, 3 a quest, ..."""
    unit_id: int


@_decoder(op.ServerExperienceGained)
def _experience(r: BitReader) -> ServerExperienceGained:
    return ServerExperienceGained(r.u32(), r.u32(), r.u32(), r.u32(), r.u32())


@dataclass
class ActionSlot:
    slot: int
    shortcut_type: int
    """4 SpellbookItem: `object_id` is a Spell4Base id."""
    location: int
    bag_index: int
    object_id: int


@dataclass
class ServerActionSet:
    """The Limited Action Set (the ability bar) of one spec."""

    spec: int
    unlocked: int
    result: int
    slots: list[ActionSlot]

    @property
    def abilities(self) -> dict[int, int]:
        """Slot to Spell4Base id, for the slots that hold an ability."""
        return {s.slot: s.object_id for s in self.slots if s.shortcut_type == 4 and s.object_id}


@_decoder(op.ServerActionSet)
def _action_set(r: BitReader) -> ServerActionSet:
    spec, unlocked, result = r.bits(3), r.bits(2), r.bits(6)
    slots = [ActionSlot(i, r.bits(4), r.bits(9), r.u32(), r.u32()) for i in range(r.bits(6))]
    return ServerActionSet(spec, unlocked, result, slots)


@dataclass
class Item:
    guid: int
    item_id: int
    """An Item2 id; in the Ability location (4), a Spell4Base id."""
    location: int
    """InventoryLocation: 0 Equipped, 1 Inventory, 2 PlayerBank, 4 Ability."""
    bag_index: int
    stack_count: int
    charges: int
    durability: float


@dataclass
class ServerItemAdd:
    item: Item
    reason: int


@_decoder(op.ServerItemAdd)
def _item_add(r: BitReader) -> ServerItemAdd:
    guid = r.u64()
    r.u64()
    item_id, location, bag_index = r.bits(18), r.bits(9), r.u32()
    stack, charges = r.u32(), r.u32()
    r.skip(64 + 32 + 64)  # circuit, glyph, threshold data
    durability = r.f32()
    r.skip(32 + 8 + 32 + 32 + 32)
    r.skip(2 * (3 + 32 + 32))
    r.bits(18)
    r.skip(r.bits(3) * 32)  # microchips
    r.skip(r.bits(4) * 32)  # glyphs
    r.skip(r.bits(6) * (14 + 64))
    r.u32()  # effective item level
    item = Item(guid, item_id, location, bag_index, stack, charges, durability)
    return ServerItemAdd(item, r.bits(6))


@dataclass
class ServerGenericError:
    error: int
    """GenericError: 0x1B inventory full, 0x11 vendor too far, ..."""


@_decoder(op.ServerGenericError)
def _generic_error(r: BitReader) -> ServerGenericError:
    return ServerGenericError(r.bits(8))


@dataclass
class ServerResurrectionShow:
    """The player died: the resurrection options."""

    ghost_id: int
    rez_cost: int
    time_until_rez_ms: int
    dead: bool
    show_rez_flags: int
    has_caster_rez_request: bool
    time_until_wake_here_ms: int
    time_until_force_rez_ms: int


@_decoder(op.ServerResurrectionShow)
def _resurrection_show(r: BitReader) -> ServerResurrectionShow:
    return ServerResurrectionShow(r.u32(), r.u32(), r.u32(), r.flag(), r.bits(8), r.flag(), r.u32(), r.u32())
