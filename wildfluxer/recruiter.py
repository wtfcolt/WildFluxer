"""Invite online players who are in no guild to the relay character's guild."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path
from typing import Protocol


class RecruiterBot(Protocol):
    world: object

    async def who(self, level_min: int = 1, level_max: int = 100, timeout: float = 10.0) -> object: ...

    async def guild_invite(self, guild_id: int, name: str, timeout: float = 5.0) -> int | None: ...


# ServerGuildResult codes (BezgelorWorld.Guild.Result).
INVITE_SENT = 117
ALREADY_A_MEMBER = 76
IN_ANOTHER_GUILD = 7
HAS_PENDING_INVITE = 8
UNKNOWN_CHARACTER = 6
NO_PERMISSION = 5
GUILD_FULL = 51

GUILD_TYPE = 1
DAY = 24 * 60 * 60
#: /who answers at most 50 players, so the online list is asked for in level bands (min <= level < max).
LEVEL_BANDS = ((1, 11), (11, 21), (21, 31), (31, 41), (41, 50), (50, 1000))
#: How long to wait before asking about a player again, by what happened last time.
#: Players who got an invite (accepted or declined) are never asked again.
RECHECK_AFTER = {"member": DAY, "other_guild": DAY, "refused": DAY}


class InviteLog:
    """Who was invited or checked, so players are not asked twice."""

    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS guild_invites ("
            "guild_id INTEGER NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL, updated REAL NOT NULL, "
            "PRIMARY KEY (guild_id, name))"
        )
        self.db.commit()

    def due(self, guild_id: int, name: str, now: float) -> bool:
        row = self.db.execute(
            "SELECT status, updated FROM guild_invites WHERE guild_id = ? AND name = ?",
            (guild_id, name.casefold()),
        ).fetchone()
        if row is None:
            return True
        status, updated = row
        wait = RECHECK_AFTER.get(status)
        return wait is not None and now - updated >= wait

    def record(self, guild_id: int, name: str, status: str, now: float) -> None:
        self.db.execute(
            "INSERT INTO guild_invites (guild_id, name, status, updated) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (guild_id, name) DO UPDATE SET status = excluded.status, updated = excluded.updated",
            (guild_id, name.casefold(), status, now),
        )
        self.db.commit()


class GuildRecruiter:
    def __init__(
        self,
        nexus: RecruiterBot,
        guild_name: str,
        db_path: Path,
        relay_character_name: str | None = None,
        interval: float = 120.0,
        clock=time.time,
    ) -> None:
        self.nexus = nexus
        self.guild_name = guild_name
        self.log = InviteLog(db_path)
        self.relay_character_name = relay_character_name
        self.interval = interval
        self.clock = clock
        self._warned: set[str] = set()

    def _warn_once(self, key: str, text: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            print(text, flush=True)

    def guild_id(self) -> int | None:
        for guild in getattr(self.nexus.world, "guilds", {}).values():
            if guild.guild_type == GUILD_TYPE and guild.name.casefold() == self.guild_name.casefold():
                return guild.guild_id
        return None

    async def online_names(self) -> list[str]:
        names: dict[str, str] = {}
        for low, high in LEVEL_BANDS:
            answer = await self.nexus.who(low, high)
            if answer.result == 2:
                self._warn_once("who-cooldown", "Guild invites: /who was refused for asking too often.")
                break
            if answer.result == 1:
                self._warn_once(f"who-partial-{low}", f"Guild invites: more than 50 players at levels {low}-{high - 1}; some were missed.")
            for player in answer.players:
                names.setdefault(player.name.casefold(), player.name)
        return list(names.values())

    async def sweep(self) -> None:
        guild_id = self.guild_id()
        if guild_id is None:
            self._warn_once("no-guild", f"Guild invites: the relay character is not in the guild {self.guild_name!r}.")
            return
        self._warned.discard("no-guild")

        for name in await self.online_names():
            if self.relay_character_name and name.casefold() == self.relay_character_name.casefold():
                continue
            if not self.log.due(guild_id, name, self.clock()):
                continue

            result = await self.nexus.guild_invite(guild_id, name)
            now = self.clock()
            if result == INVITE_SENT:
                self.log.record(guild_id, name, "invited", now)
                print(f"Guild invites: invited {name} to {self.guild_name}.", flush=True)
            elif result == ALREADY_A_MEMBER:
                self.log.record(guild_id, name, "member", now)
            elif result == IN_ANOTHER_GUILD:
                self.log.record(guild_id, name, "other_guild", now)
            elif result in (HAS_PENDING_INVITE, UNKNOWN_CHARACTER, None):
                continue  # try again next sweep
            elif result == NO_PERMISSION:
                self._warn_once(
                    "no-permission",
                    f"Guild invites: the relay character's rank in {self.guild_name} cannot invite members.",
                )
                return
            elif result == GUILD_FULL:
                self._warn_once("full", f"Guild invites: {self.guild_name} is full.")
                return
            else:
                self.log.record(guild_id, name, "refused", now)
                print(f"Guild invites: inviting {name} was refused (result {result}).", flush=True)
            await asyncio.sleep(1)

    async def run(self) -> None:
        print(f"Guild invites enabled for {self.guild_name}.", flush=True)
        while True:
            try:
                await self.sweep()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a failed sweep must not stop the relay
                print(f"Guild invites: sweep failed: {exc}", flush=True)
            await asyncio.sleep(self.interval)
