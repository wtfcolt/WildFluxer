"""The bot: log in, enter the world, act as a player and watch what happens.

    async with Bot("127.0.0.1") as bot:
        await bot.login("me@example.com", "password")
        characters = await bot.characters()
        await bot.enter_world(characters.characters[0])
        await bot.say("Hello, Nexus")

Everything the bot sends is a message the real client sends, in the order it
sends them. The bot does what a player's hands do; deciding what to do is up to
you.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, TypeVar

from . import client_messages as cm
from . import events as ev
from . import opcodes as op
from . import server_messages as sm
from .connection import GameConnection
from .crypto import game_token_bytes
from .entity_commands import Cmd, EntityCommand
from .state import QuestState, Unit, World, distance
from .sts import StsClient

__all__ = ["Bot", "BotError", "Vector3"]

log = logging.getLogger("bezgelor_botkit")

Vector3 = tuple[float, float, float]
E = TypeVar("E", bound=ev.Event)

#: The bot's walking speed in metres a second (our choice, the run speed the server
#: gives creatures by default; pass `speed=` to `move_to` for another).
RUN_SPEED = 7.0
#: The client's vacuum reach for item pinatas (GameFormula 326); cash has no limit.
VACUUM_RANGE = 30.0
#: How often the bot repeats the default attack while auto-attacking (our choice).
AUTO_ATTACK_INTERVAL = 0.5


class BotError(Exception):
    """An action could not be done (refused, timed out, or not possible now)."""


def _unit_id(unit: Unit | int) -> int:
    return unit.guid if isinstance(unit, Unit) else int(unit)


def _is_entered_world(event: ev.Event) -> bool:
    return isinstance(event, ev.MessageReceived) and event.opcode == op.ServerPlayerEnteredWorld


def yaw_towards(origin: Vector3, target: Vector3) -> float:
    """The yaw (radians) that faces `target` from `origin`, in the game's convention."""
    return math.atan2(-(target[0] - origin[0]), -(target[2] - origin[2]))


class Bot:
    """One player's client."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        *,
        sts_port: int = 6600,
        auth_port: int = 23115,
        world_host: str | None = None,
    ) -> None:
        """`world_host` replaces the world server address the auth server hands out (for a server
        that advertises an address this machine can't reach)."""
        self.host = host
        self.sts_port = sts_port
        self.auth_port = auth_port
        self.world_host = world_host
        self.world = World()
        self.realm_info: sm.ServerRealmInfo | None = None
        self.character_list: sm.ServerCharacterList | None = None
        self.in_world = False
        self.target_id = 0
        """The unit the bot last targeted."""
        self._email = ""
        self._conn: GameConnection | None = None
        self._tasks: list[asyncio.Task[Any]] = []
        self._subscribers: list[asyncio.Queue[ev.Event]] = []
        self._waiters: list[tuple[Callable[[ev.Event], bool], asyncio.Future[ev.Event]]] = []
        self._clock = time.monotonic()
        self._cast_id = 1
        self._zone_id = 0
        self._move_lock = asyncio.Lock()
        self._move_task: asyncio.Task[Vector3] | None = None
        self._attack_task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "Bot":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # -- the event stream ----------------------------------------------------------------------------------

    async def events(self, *, messages: bool = False) -> AsyncIterator[ev.Event]:
        """Every event from now on, in order. `messages=True` also yields each raw message."""
        queue: asyncio.Queue[ev.Event] = asyncio.Queue()
        self._subscribers.append(queue)
        try:
            while True:
                event = await queue.get()
                if messages or not isinstance(event, ev.MessageReceived):
                    yield event
                if isinstance(event, ev.Disconnected):
                    return
        finally:
            self._subscribers.remove(queue)

    def expect(self, predicate: Callable[[ev.Event], bool]) -> asyncio.Future[ev.Event]:
        """A future for the first event from now on that matches (register before you act)."""
        future: asyncio.Future[ev.Event] = asyncio.get_running_loop().create_future()
        self._waiters.append((predicate, future))
        return future

    async def wait_for(
        self, kind: type[E], predicate: Callable[[E], bool] | None = None, timeout: float = 10.0
    ) -> E:
        """Wait for the next event of a type (and matching `predicate`); BotError on timeout."""
        future = self.expect(lambda e: isinstance(e, kind) and (predicate is None or predicate(e)))
        return await self._await(future, timeout, f"no {kind.__name__}")  # type: ignore[return-value]

    async def _await(self, future: asyncio.Future[ev.Event], timeout: float, what: str) -> ev.Event:
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise BotError(f"{what} within {timeout:.0f} s") from None
        finally:
            self._waiters = [(p, f) for p, f in self._waiters if f is not future]

    def _publish(self, event: ev.Event) -> None:
        for queue in self._subscribers:
            queue.put_nowait(event)
        for predicate, future in list(self._waiters):
            if not future.done():
                try:
                    matched = predicate(event)
                except Exception:  # a waiter's test must not stop the stream
                    matched = False
                if matched:
                    future.set_result(event)

    def _message(self, decoded_type: type) -> Callable[[ev.Event], bool]:
        return lambda e: isinstance(e, ev.MessageReceived) and isinstance(e.decoded, decoded_type)

    # -- logging in -----------------------------------------------------------------------------------------

    async def login(self, email: str, password: str, *, two_step_code: Any = None) -> sm.ServerRealmInfo:
        """Log in: the login server (STS), the auth server, then the world server it points to.

        Returns the realm the auth server picked. `two_step_code`: a function returning
        the 2-Step Verification code, for accounts that have it on.
        """
        sts = await StsClient.connect(self.host, self.sts_port)
        try:
            token = await sts.login(email, password, two_step_code)
        finally:
            await sts.close()

        auth = await GameConnection.open(self.host, self.auth_port, world=False)
        try:
            opcode, payload = await asyncio.wait_for(auth.receive(), 15)
            if opcode != op.ServerHello:
                raise BotError(f"auth server sent {op.name(opcode)} instead of ServerHello")
            await auth.send(cm.hello_auth(email, game_token_bytes(token)), plain=True)
            info: sm.ServerRealmInfo | None = None
            while info is None:
                opcode, payload = await asyncio.wait_for(auth.receive(), 15)
                message = sm.decode(opcode, payload)
                if isinstance(message, sm.ServerAuthDenied):
                    raise BotError(f"auth server refused the login (NetworkResult {message.result})")
                if isinstance(message, sm.ServerRealmMessages):
                    for lines in message.messages:
                        log.info("notice: %s", " / ".join(lines))
                if isinstance(message, sm.ServerRealmInfo):
                    info = message
        finally:
            await auth.close()

        self._email = email
        self.realm_info = info
        await self._connect_world(self.world_host or info.host, info.port, info.session_key, info.account_id)
        return info

    async def _connect_world(self, host: str, port: int, session_key: bytes, account_id: int) -> None:
        conn = await GameConnection.open(host, port, world=True)
        opcode, _ = await asyncio.wait_for(conn.receive(), 15)
        if opcode != op.ServerHello:
            raise BotError(f"world server sent {op.name(opcode)} instead of ServerHello")
        await conn.send(cm.hello_realm(account_id, session_key, self._email))
        conn.use_session_key(session_key)
        self._conn = conn
        self._tasks.append(asyncio.create_task(self._read_loop(conn), name="botkit-reader"))
        self._tasks.append(asyncio.create_task(self._keep_alive(), name="botkit-keepalive"))

    async def send(self, message: cm.Message) -> None:
        """Send a client message (`client_messages` builds them). Prefer the actions below."""
        if self._conn is None:
            raise BotError("not connected to a world server")
        await self._conn.send(message)

    async def _request(self, message: cm.Message, predicate: Callable[[ev.Event], bool], timeout: float, what: str) -> ev.Event:
        future = self.expect(predicate)
        await self.send(message)
        return await self._await(future, timeout, what)

    async def realms(self) -> list[sm.RealmEntry]:
        """The realm list (the "change realm" screen)."""
        event = await self._request(cm.realm_list(), self._message(sm.ServerRealmList), 15, "no ServerRealmList")
        return event.decoded.realms  # type: ignore[attr-defined]

    async def select_realm(self, realm_id: int, timeout: float = 10.0) -> sm.ServerNewRealm:
        """Move to another realm: the server hands out a new key and the bot reconnects there."""
        event = await self._request(
            cm.select_realm(realm_id), self._message(sm.ServerNewRealm), timeout, "no ServerNewRealm"
        )
        new: sm.ServerNewRealm = event.decoded  # type: ignore[attr-defined]
        account_id = self.realm_info.account_id if self.realm_info else 0
        await self._disconnect()
        await self._connect_world(self.world_host or new.host, new.port, new.session_key, account_id)
        return new

    async def characters(self) -> sm.ServerCharacterList:
        """The account's characters on this realm."""
        event = await self._request(
            cm.character_list(), self._message(sm.ServerCharacterList), 15, "no ServerCharacterList"
        )
        self.character_list = event.decoded  # type: ignore[attr-defined]
        return self.character_list  # type: ignore[return-value]

    async def create_character(self, name: str, creation_id: int, path: int = 0) -> sm.CharacterEntry:
        """Create a character from a CharacterCreation row (race, class, sex, faction, start) and a path."""
        event = await self._request(
            cm.character_create(creation_id, name, path),
            self._message(sm.ServerCharacterCreate),
            20,
            "no ServerCharacterCreate",
        )
        result: sm.ServerCharacterCreate = event.decoded  # type: ignore[attr-defined]
        if not result.ok:
            raise BotError(f"character creation refused (CharacterModifyResult {result.result})")
        listed = await self.characters()
        for character in listed.characters:
            if character.id == result.character_id:
                return character
        raise BotError(f"created character {result.character_id} is not in the character list")

    async def enter_world(self, character: sm.CharacterEntry | int, timeout: float = 120.0) -> Unit:
        """Select a character and enter the world; returns the player's own unit."""
        if isinstance(character, int):
            listed = self.character_list or await self.characters()
            match = [c for c in listed.characters if c.id == character]
            if not match:
                raise BotError(f"no character {character} on this account")
            character = match[0]
        self._zone_id = character.world_zone_id

        change = self.expect(lambda e: isinstance(e, ev.WorldChanged) or self._message(sm.ServerCharacterSelectFail)(e))
        settings = self.expect(self._message(sm.ServerInstanceSettings))
        await self.send(cm.character_select(character.id))
        first = await self._await(change, timeout, "no ServerChangeWorld")
        if isinstance(first, ev.MessageReceived):
            raise BotError(f"character select refused (result {first.decoded.result})")
        # The loading screen waits for ServerInstanceSettings; then the client says it has loaded.
        with contextlib.suppress(BotError):
            await self._await(settings, 30, "no ServerInstanceSettings")
        entered = self.expect(_is_entered_world)
        await self.send(cm.entered_world(self._zone_id))
        await self._await(entered, timeout, "no ServerPlayerEnteredWorld")
        self.in_world = True
        me = self.world.me
        if me is None:
            raise BotError("in the world but the player's own unit never arrived")
        self._publish(ev.EnteredWorld(self.world.world_id or 0, me.guid, me.position))
        return me

    # -- the connection's loops ---------------------------------------------------------------------------

    async def _read_loop(self, conn: GameConnection) -> None:
        reason = "closed"
        try:
            while True:
                opcode, payload = await conn.receive()
                try:
                    decoded = sm.decode(opcode, payload)
                except Exception as error:  # a message the kit misreads must not end the session
                    log.warning("could not decode %s: %s", op.name(opcode), error)
                    decoded = None
                self._publish(ev.MessageReceived(opcode, op.name(opcode), payload, decoded))
                if decoded is None:
                    continue
                if isinstance(decoded, sm.ServerMovementControl):
                    # As the client does: acknowledge, before moving that unit again.
                    await conn.send(cm.movement_control_ack(decoded.ticket))
                for event in self.world.apply(decoded):
                    self._publish(event)
                if isinstance(decoded, sm.ServerChangeWorld) and self.in_world:
                    # A teleport to another world: load it and say so, as the client does. The wait
                    # for the map's ServerInstanceSettings is registered now, before it can arrive.
                    self.in_world = False
                    settings = self.expect(self._message(sm.ServerInstanceSettings))
                    self._tasks.append(asyncio.create_task(self._reenter(settings), name="botkit-reenter"))
        except asyncio.CancelledError:
            raise  # close() or a realm change: they say what happened
        except asyncio.IncompleteReadError:
            self._lost("the server closed the connection")
        except Exception as error:
            log.exception("reader stopped")
            self._lost(f"{type(error).__name__}: {error}")

    def _lost(self, reason: str) -> None:
        self.in_world = False
        self._publish(ev.Disconnected(reason))

    async def _reenter(self, settings: asyncio.Future[ev.Event]) -> None:
        with contextlib.suppress(BotError):
            await self._await(settings, 30, "no ServerInstanceSettings")
        entered = self.expect(_is_entered_world)
        # The bot reads no map data: it names the zone it last knew (the server does not use it).
        await self.send(cm.entered_world(self._zone_id))
        with contextlib.suppress(BotError):
            await self._await(entered, 120, "no ServerPlayerEnteredWorld")
            self.in_world = True
            me = self.world.me
            if me is not None:
                self._publish(ev.EnteredWorld(self.world.world_id or 0, me.guid, me.position))

    async def _keep_alive(self) -> None:
        """ClientPregameKeepAlive every minute for the whole connection.

        The server closes connections it hears nothing from for 180 s, including in the world.
        It accepts this message in any state and only resets its idle timer.
        """
        while True:
            await asyncio.sleep(60)
            if self._conn is not None:
                await self._conn.send(cm.pregame_keep_alive())

    # -- moving -------------------------------------------------------------------------------------------------

    @property
    def me(self) -> Unit:
        """The player's own unit."""
        me = self.world.me
        if me is None:
            raise BotError("not in the world")
        return me

    def _client_time(self) -> int:
        return int((time.monotonic() - self._clock) * 1000)

    async def _send_movement(self, commands: list[EntityCommand]) -> None:
        await self.send(cm.entity_command(self._client_time(), commands))

    async def move_to(
        self, target: Vector3, *, speed: float = RUN_SPEED, within: float = 0.5, timeout: float | None = None
    ) -> Vector3:
        """Walk in a straight line to `target`, sending the position at the client's rate.

        The bot follows no terrain or paths: the height is interpolated between here
        and the target. Returns where the bot stopped. `stop()` ends a walk early.
        """
        async with self._move_lock:
            walk = asyncio.create_task(self._walk(target, speed, within), name="botkit-walk")
            self._move_task = walk
            try:
                return await asyncio.wait_for(walk, timeout)
            except asyncio.TimeoutError:
                raise BotError(f"did not reach {target} in {timeout} s") from None
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise  # our caller was cancelled, not just the walk
                return self.me.position  # stop() ended the walk
            finally:
                self._move_task = None

    async def _walk(self, target: Vector3, speed: float, within: float, *, pace: bool = True) -> Vector3:
        """Only an offline movement recorder should disable pacing."""
        me = self.me
        interval = max(self.world.update_interval_ms, 50) / 1000
        last_velocity: Vector3 | None = None
        last_yaw: float | None = None
        try:
            while True:
                here = me.position
                gap = distance(here, target)
                if gap <= within:
                    break
                step = min(gap, speed * interval)
                direction = tuple((t - h) / gap for t, h in zip(target, here))
                here = tuple(h + d * step for h, d in zip(here, direction))  # type: ignore[assignment]
                velocity = tuple(d * speed for d in direction)
                yaw = yaw_towards(me.position, target)
                commands = [EntityCommand(Cmd.SET_POSITION, {"vector": here})]
                if velocity != last_velocity:
                    commands.append(EntityCommand(Cmd.SET_VELOCITY, {"vector": velocity}))
                    last_velocity = velocity  # type: ignore[assignment]
                if yaw != last_yaw:
                    commands.append(EntityCommand(Cmd.SET_ROTATION, {"vector": (yaw, 0.0, 0.0)}))
                    me.rotation = (yaw, 0.0, 0.0)
                    last_yaw = yaw
                await self._send_movement(commands)
                me.position = here  # the server does not echo the player's own movement
                if pace:
                    await asyncio.sleep(interval)
        finally:
            if last_velocity is not None:
                await self._send_movement(
                    [
                        EntityCommand(Cmd.SET_POSITION, {"vector": me.position}),
                        EntityCommand(Cmd.SET_VELOCITY, {"vector": (0.0, 0.0, 0.0)}),
                    ]
                )
        return me.position

    async def move_near(self, unit: Unit | int, distance_m: float = 3.0, **kwargs: Any) -> Vector3:
        """Walk to within `distance_m` of a unit and face it."""
        target = self._unit(unit)
        here = self.me.position
        gap = distance(here, target.position)
        if gap > distance_m:
            t = (gap - distance_m) / gap
            goal = tuple(h + (p - h) * t for h, p in zip(here, target.position))
            await self.move_to(goal, **kwargs)  # type: ignore[arg-type]
        await self.face(target)
        return self.me.position

    async def stop(self) -> None:
        """Stop walking (the walk's `move_to` returns where the bot stopped)."""
        task = self._move_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def face(self, target: Unit | int | Vector3) -> None:
        """Turn on the spot towards a unit or a point."""
        point = target if isinstance(target, tuple) else self._unit(target).position
        yaw = yaw_towards(self.me.position, point)
        self.me.rotation = (yaw, 0.0, 0.0)
        await self._send_movement([EntityCommand(Cmd.SET_ROTATION, {"vector": (yaw, 0.0, 0.0)})])

    def _unit(self, unit: Unit | int) -> Unit:
        found = self.world.units.get(_unit_id(unit))
        if found is None:
            raise BotError(f"unit {_unit_id(unit)} is not in view")
        return found

    # -- fighting ------------------------------------------------------------------------------------------------

    async def target(self, unit: Unit | int | None) -> None:
        """Select a unit as the target (None clears it)."""
        await self.send(cm.entity_select(0 if unit is None else _unit_id(unit)))
        self.target_id = 0 if unit is None else _unit_id(unit)

    async def attack(self) -> None:
        """One press of the default attack (left click) at the current target."""
        await self.send(cm.cast_default_attack(True))

    def start_auto_attack(self, interval: float = AUTO_ATTACK_INTERVAL) -> None:
        """Keep pressing the default attack until the target dies or `stop_auto_attack()`."""
        if self._attack_task is not None and not self._attack_task.done():
            return

        async def loop() -> None:
            while True:
                target = self.world.units.get(self.target_id)
                if target is None or not target.alive:
                    return
                await self.attack()
                await asyncio.sleep(interval)

        self._attack_task = asyncio.create_task(loop(), name="botkit-auto-attack")

    async def stop_auto_attack(self) -> None:
        if self._attack_task is not None:
            self._attack_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._attack_task
            self._attack_task = None

    async def cast(self, slot: int, target: Unit | int | None = None, timeout: float = 3.0) -> ev.Event:
        """Press the ability in action set slot `slot` (0 is the first) at a target (default: the current one).

        Returns CastConfirmed when it started, CastRefused when the server said no.
        """
        base = self.world.action_set.get(slot)
        if base is None:
            raise BotError(f"action set slot {slot} is empty")
        bag_index = self.world.bag_index_of(base)
        if bag_index is None:
            raise BotError(f"ability {base} of slot {slot} is not in the Ability inventory")
        target_id = self.target_id if target is None else _unit_id(target)
        cast_id = self._cast_id
        self._cast_id += 1
        future = self.expect(
            lambda e: isinstance(e, (ev.CastConfirmed, ev.CastRefused)) and e.client_cast_id == cast_id
        )
        await self.send(cm.cast_spell(cast_id, bag_index, target_id, True))
        await self.send(cm.cast_spell(cast_id, bag_index, target_id, False))
        return await self._await(future, timeout, f"no answer to cast {cast_id}")

    async def resurrect(self, rez_type: int = 1) -> None:
        """Accept a resurrection (1: wake here, when the timer allows)."""
        show = self.world.resurrection
        await self.send(cm.resurrect_accept(show.ghost_id if show else self.me.guid, rez_type))

    # -- NPCs and quests -------------------------------------------------------------------------------------------

    async def talk_to(self, unit: Unit | int, timeout: float = 10.0) -> ev.DialogOpened:
        """Talk to an NPC (be within reach); returns when its dialog opens."""
        uid = _unit_id(unit)
        event = await self._request(
            cm.entity_interact(uid),
            lambda e: isinstance(e, ev.DialogOpened) and e.unit_id == uid,
            timeout,
            f"no dialog from unit {uid}",
        )
        return event  # type: ignore[return-value]

    async def accept_quest(self, quest_id: int, timeout: float = 10.0) -> ev.QuestChanged:
        """Accept a quest offered by the NPC whose dialog is open."""
        event = await self._request(
            cm.quest_accept(quest_id),
            lambda e: isinstance(e, ev.QuestChanged)
            and e.quest_id == quest_id
            and e.objective_index is None
            and e.state in (QuestState.ACCEPTED, QuestState.ACHIEVED),
            timeout,
            f"quest {quest_id} not accepted",
        )
        return event  # type: ignore[return-value]

    async def complete_quest(self, quest_id: int, reward: int = 0, *, communicator: bool = False, timeout: float = 10.0) -> ev.QuestChanged:
        """Hand in a quest (talk to its receiver first, unless `communicator`); `reward` picks a reward choice."""
        event = await self._request(
            cm.quest_complete(quest_id, reward, communicator),
            lambda e: (isinstance(e, ev.QuestChanged) and e.quest_id == quest_id and e.state == QuestState.COMPLETED)
            or isinstance(e, ev.ErrorReceived),
            timeout,
            f"quest {quest_id} not completed",
        )
        if isinstance(event, ev.ErrorReceived):
            raise BotError(f"quest {quest_id} hand-in refused (generic error 0x{event.error:02X})")
        return event  # type: ignore[return-value]

    # -- loot and chat --------------------------------------------------------------------------------------------------

    def can_vacuum(self) -> bool:
        """The client's rule for the Vacuum key: alive, and a lootable pinata it can see that is cash
        or within reach (`docs/research/2026-10-21-vacuum-prompt.md`)."""
        me = self.world.me
        if me is None or not me.alive:
            return False
        for loot_unit_id, loot in self.world.loot.items():
            unit = self.world.units.get(loot_unit_id)
            if unit is None or not loot.item.can_loot or loot.item.explosion:
                continue
            if loot.item.type == 2 or distance(unit.position, me.position) <= VACUUM_RANGE:
                return True
        return False

    async def vacuum(self, wait: float = 2.0) -> list[ev.LootTaken]:
        """Press the Vacuum key (only when the client would allow it); returns what was taken."""
        if not self.can_vacuum():
            return []
        taken: list[ev.LootTaken] = []
        queue: asyncio.Queue[ev.Event] = asyncio.Queue()
        self._subscribers.append(queue)
        try:
            await self.send(cm.loot_vacuum())
            deadline = asyncio.get_running_loop().time() + wait
            while (left := deadline - asyncio.get_running_loop().time()) > 0:
                try:
                    event = await asyncio.wait_for(queue.get(), left)
                except asyncio.TimeoutError:
                    break
                if isinstance(event, ev.LootTaken):
                    taken.append(event)
        finally:
            self._subscribers.remove(queue)
        return taken

    async def loot(self, loot_unit: Unit | int, timeout: float = 5.0) -> ev.LootTaken:
        """Take one pinata (click it)."""
        uid = _unit_id(loot_unit)
        entry = self.world.loot.get(uid)
        if entry is None:
            raise BotError(f"unit {uid} holds no loot the bot was told about")
        event = await self._request(
            cm.loot_item(entry.owner_unit_id, uid),
            lambda e: isinstance(e, ev.LootTaken) and e.grant.item.loot_unit_id == uid,
            timeout,
            f"pinata {uid} not taken",
        )
        return event  # type: ignore[return-value]

    async def say(self, text: str, channel: int = cm.ChatChannel.SAY, chat_id: int = 0) -> None:
        """Say something in chat, using a channel chat id for Nexus/Trade/custom channels."""
        await self.send(cm.chat(text, channel, chat_id))

    async def who(self, level_min: int = 1, level_max: int = 100, timeout: float = 10.0) -> sm.ServerWhoResponse:
        """/who: online players with level_min <= level < level_max (at most 50 per answer)."""
        event = await self._request(
            cm.who_levels(level_min, level_max), self._message(sm.ServerWhoResponse), timeout, "no ServerWhoResponse"
        )
        return event.decoded  # type: ignore[attr-defined,no-any-return]

    async def guild_invite(self, guild_id: int, name: str, timeout: float = 5.0) -> int | None:
        """Invite an online player to a guild; the ServerGuildResult code, or None if none came."""
        wanted = name.casefold()

        def answer(e: ev.Event) -> bool:
            return isinstance(e, ev.GuildResult) and e.guild_id == guild_id and e.target_name.casefold() in (wanted, "")

        try:
            event = await self._request(
                cm.guild_operation(guild_id, cm.GuildOperation.MEMBER_INVITE, name), answer, timeout, "no guild result"
            )
        except BotError:
            return None
        return event.result  # type: ignore[attr-defined,no-any-return]

    # -- closing ---------------------------------------------------------------------------------------------------------

    async def _disconnect(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks.clear()
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
        self.in_world = False

    async def close(self) -> None:
        """Stop everything and disconnect (the server saves the character as on a logout)."""
        await self.stop_auto_attack()
        await self.stop()
        connected = self._conn is not None
        await self._disconnect()
        if connected:
            self._publish(ev.Disconnected("closed"))
