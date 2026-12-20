"""The messages a WildStar client sends, packed as the client packs them.

Each function returns `(opcode, payload)`. Only messages the real client sends are
here, with the layouts the server's readers parse (`BezgelorProtocol.Packets.*`
`read/1`, the handlers under `apps/bezgelor_protocol/lib/bezgelor_protocol/handler/`)
and the client's own layouts in `docs/community/protocol/messages.json`.
"""

from __future__ import annotations

from collections.abc import Sequence

from . import opcodes as op
from .bitstream import BitWriter
from .crypto import CLIENT_BUILD
from .entity_commands import EntityCommand, write_command

__all__ = [
    "Message",
    "ChatChannel",
    "INTERACT_TALK",
    "INTERACT_VENDOR",
    "LOCATION_NONE",
    "hello_auth",
    "hello_realm",
    "encrypted",
    "pregame_keep_alive",
    "character_list",
    "realm_list",
    "select_realm",
    "character_create",
    "character_select",
    "entered_world",
    "entity_command",
    "movement_control_ack",
    "entity_select",
    "cast_default_attack",
    "cast_spell",
    "entity_interact",
    "quest_accept",
    "quest_complete",
    "loot_vacuum",
    "loot_item",
    "chat",
    "resurrect_accept",
]

Message = tuple[int, bytes]

#: ClientEntityInteract types: talk to an NPC (0x25), open a vendor (0x31).
INTERACT_TALK = 0x25
INTERACT_VENDOR = 0x31
#: InventoryLocation "none" (a quest not started from an item).
LOCATION_NONE = 300


class ChatChannel:
    """ChatChannelType ids (NexusForever ChatChannelType, as `BezgelorWorld.Social` lists them)."""

    COMMAND = 1
    SYSTEM = 2
    DEBUG = 3
    SAY = 4
    YELL = 5
    WHISPER = 6
    PARTY = 7
    EMOTE = 8
    ZONE = 9
    ZONE_PVP = 10
    TRADE = 11
    GUILD = 15
    GUILD_OFFICER = 16
    CUSTOM = 18
    INSTANCE = 32
    NEXUS = 33
    ACCOUNT_WHISPER = 34


class GuildOperation:
    """ClientGuildOperation numbers (`BezgelorProtocol.Packets.World.ClientGuild`)."""

    MEMBER_INVITE = 8
    ROSTER_REQUEST = 11


def hello_auth(
    email: str,
    game_token: bytes,
    *,
    build: int = CLIENT_BUILD,
    machine_id: bytes = bytes(16),
    language: int = 0,
) -> Message:
    """ClientHelloAuth (auth server): build, crypt key 0x1588, email, ids, the hardware block.

    The email is a counted UTF-16 string with its NUL; the game token is the 16
    bytes of the GUID the login server handed out (.NET byte order). The
    hardware block (CPU, memory, GPU, OS) is sent empty.
    """
    if len(game_token) != 16 or len(machine_id) != 16:
        raise ValueError("game token and machine id are 16 bytes each")
    w = BitWriter().u32(build).u64(0x1588).wstring_z(email).raw(machine_id).raw(game_token)
    w.u32(0).u32(language).u32(0).u32(0)  # inet address, language, game mode, unused
    for _ in range(3):  # CPU manufacturer, name, description
        w.wstring("")
    w.u32(0).u32(0).u32(0).u32(0).u32(0)  # CPU family, level, revision, max clock, cores
    w.u32(0)  # memory
    w.wstring("")  # GPU name
    w.u32(0).u32(0).u32(0).u32(0).u32(0)  # GPU vendor, device, subsystem, revision, memory
    w.u32(0).u32(0).u32(0).u32(0)  # architecture, OS version, service pack, product type
    w.u32(0)  # realm datacenter
    return op.ClientHelloAuth, w.to_bytes()


def hello_realm(account_id: int, session_key: bytes, email: str) -> Message:
    """ClientHelloRealm (world server): account id, the session key, unused u64, email, 3."""
    if len(session_key) != 16:
        raise ValueError("session key is 16 bytes")
    w = BitWriter().u32(account_id).raw(session_key).u64(0).wstring(email).u32(3)
    return op.ClientHelloRealm, w.to_bytes()


def encrypted(ciphertext: bytes) -> Message:
    """ClientEncrypted: the wrapper every world message travels in (length + 4, then the bytes)."""
    return op.ClientEncrypted, (len(ciphertext) + 4).to_bytes(4, "little") + ciphertext


def pregame_keep_alive() -> Message:
    """ClientPregameKeepAlive: sent every minute at character select."""
    return op.ClientPregameKeepAlive, b""


def character_list() -> Message:
    """ClientCharacterList: ask for the account's characters."""
    return op.ClientCharacterList, b""


def realm_list() -> Message:
    """ClientRealmList: the "change realm" screen asks for the realms."""
    return op.ClientRealmList, b""


def select_realm(realm_id: int) -> Message:
    """ClientSelectRealm (NexusForever ClientRealmSelect): realm id u32."""
    return op.ClientSelectRealm, BitWriter().u32(realm_id).to_bytes()


def character_create(
    creation_id: int,
    name: str,
    path: int = 0,
    labels: Sequence[int] = (),
    values: Sequence[int] = (),
    bones: Sequence[float] = (),
) -> Message:
    """ClientCharacterCreate: CharacterCreation id, name, path, customisation and bones.

    `creation_id` is a row of the client's CharacterCreation table (race, class,
    sex, faction and start). Paths: 0 Soldier, 1 Settler, 2 Scientist, 3 Explorer.
    """
    if len(labels) != len(values):
        raise ValueError("labels and values pair up")
    w = BitWriter().u32(creation_id).wstring(name).bits(path, 3).u32(len(labels))
    for label in labels:
        w.u32(label)
    for value in values:
        w.u32(value)
    w.u32(len(bones))
    for bone in bones:
        w.f32(bone)
    return op.ClientCharacterCreate, w.to_bytes()


def character_select(character_id: int) -> Message:
    """ClientCharacterSelect: character id u64."""
    return op.ClientCharacterSelect, BitWriter().u64(character_id).to_bytes()


def entered_world(world_zone_id: int) -> Message:
    """ClientEnteredWorld: the map has loaded (the WorldZone the client thinks it is in, 15 bits)."""
    return op.ClientEnteredWorld, BitWriter().bits(world_zone_id, 15).to_bytes()


def entity_command(time_ms: int, commands: Sequence[EntityCommand]) -> Message:
    """ClientEntityCommand: the player's movement; client time u32, count u32, the commands."""
    w = BitWriter().u32(time_ms & 0xFFFFFFFF).u32(len(commands))
    for command in commands:
        write_command(w, command)
    return op.ClientEntityCommand, w.to_bytes()


def movement_control_ack(ticket: int) -> Message:
    """Server0635 (client to server): the answer to ServerMovementControl, with its ticket."""
    return op.Server0635, BitWriter().u32(ticket).to_bytes()


def entity_select(unit_id: int) -> Message:
    """ClientEntitySelect: target a unit (0 clears the target)."""
    return op.ClientEntitySelect, BitWriter().u32(unit_id).to_bytes()


def cast_default_attack(keep_attacking: bool = True) -> Message:
    """ClientCastDefaultAttack: one swing of the default attack (sent again on each attempt)."""
    return op.ClientCastDefaultAttack, BitWriter().flag(keep_attacking).to_bytes()


def cast_spell(cast_id: int, bag_index: int, target_id: int, pressed: bool) -> Message:
    """ClientCastSpell: cast id u32, the Ability inventory slot u16, target u32, pressed bit.

    The client never names a spell: the slot's item is the Spell4Base. A press
    is followed by a release (pressed false).
    """
    w = BitWriter().u32(cast_id).u16(bag_index).u32(target_id).flag(pressed)
    return op.ClientCastSpell, w.to_bytes()


def entity_interact(unit_id: int, kind: int = INTERACT_TALK) -> Message:
    """ClientEntityInteract: unit u32, interaction type 7 bits (talk 0x25, vendor 0x31)."""
    return op.ClientEntityInteract, BitWriter().u32(unit_id).bits(kind, 7).to_bytes()


def quest_accept(quest_id: int, location: int = LOCATION_NONE, bag_index: int = 0) -> Message:
    """ClientQuestAccept: the item it came from (location 9 bits, bag index u32; none 300), quest 15 bits."""
    w = BitWriter().bits(location, 9).u32(bag_index).bits(quest_id, 15)
    return op.ClientQuestAccept, w.to_bytes()


def quest_complete(quest_id: int, reward: int = 0, communicator: bool = False) -> Message:
    """ClientQuestComplete: quest 15 bits, chosen reward 15 bits, by communicator 1 bit."""
    w = BitWriter().bits(quest_id, 15).bits(reward, 15).flag(communicator)
    return op.ClientQuestComplete, w.to_bytes()


def loot_vacuum() -> Message:
    """ClientLootVacuum: the Vacuum key (V)."""
    return op.ClientLootVacuum, b""


def loot_item(owner_unit_id: int, loot_unit_id: int, request: bool = False) -> Message:
    """ClientLootItem: take one pinata (owner u32, loot unit u32, request bit)."""
    w = BitWriter().u32(owner_unit_id).u32(loot_unit_id).flag(request)
    return op.ClientLootItem, w.to_bytes()


def chat(text: str, channel: int = ChatChannel.SAY, chat_id: int = 0, message_id: int = 0) -> Message:
    """ClientChat: channel 14 bits, chat id u64, text, format count 5 bits (none), message id u16."""
    w = BitWriter().bits(channel, 14).u64(chat_id).wstring(text).bits(0, 5).u16(message_id)
    return op.ClientChat, w.to_bytes()


def who_levels(level_min: int, level_max: int) -> Message:
    """ClientWhoRequest for online players with level_min <= level < level_max.

    One Level parameter (type 0: min u32, max u32) in one group (no group counts).
    """
    w = BitWriter().u32(1).bits(0, 4).u32(level_min).u32(level_max).u32(0)
    return op.ClientWhoRequest, w.to_bytes()


def guild_operation(
    guild_id: int, operation: int, text: str = "", rank: int = 0, data: int = 0, realm_id: int = 0
) -> Message:
    """ClientGuildOperation: guild identity (realm 14, id u64), rank u32, data u64, text, operation 6."""
    w = BitWriter().bits(realm_id, 14).u64(guild_id).u32(rank).u64(data).wstring(text).bits(operation, 6)
    return op.ClientGuildOperation, w.to_bytes()


def resurrect_accept(unit_id: int, rez_type: int = 1) -> Message:
    """ClientResurrectAccept: unit u32, resurrection type 7 bits (1 wake here), data u32 (0)."""
    return op.ClientResurrectAccept, BitWriter().u32(unit_id).bits(rez_type, 7).u32(0).to_bytes()
