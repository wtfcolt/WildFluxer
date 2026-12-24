from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

import aiohttp

from ._botkit import events as ev


class NexusBot(Protocol):
    world: object

    async def login(self, email: str, password: str, two_step_code: object = None) -> object: ...

    async def characters(self) -> object: ...

    async def enter_world(self, character: object) -> object: ...

    async def say(self, text: str, channel: int = 4, chat_id: int = 0) -> None: ...

    def events(self) -> object: ...

    async def close(self) -> None: ...


class FluxerAdapter(Protocol):
    channel_id: str

    async def send_to(self, channel_id: str, content: str) -> None: ...

    async def consume(
        self,
        handler: Callable[[str, str, str, str], Awaitable[None]],
    ) -> None: ...


@dataclass
class Link:
    """One Fluxer channel paired with one Nexus chat channel."""

    label: str
    fluxer_channel_id: str
    nexus_channel: int
    chat_id: int | None = None


class Relay:
    NEXUS_CHANNEL = 33
    GUILD_CHANNEL = 15
    GUILD_TYPE = 1

    def __init__(
        self,
        nexus: NexusBot,
        fluxer: FluxerAdapter,
        relay_character_name: str | None = None,
        guild_channel_id: str | None = None,
    ) -> None:
        self.nexus = nexus
        self.fluxer = fluxer
        self.relay_character_name = relay_character_name
        self.nexus_link = Link("Nexus chat", fluxer.channel_id, self.NEXUS_CHANNEL)
        self.guild_link = (
            Link("guild chat", guild_channel_id, self.GUILD_CHANNEL) if guild_channel_id else None
        )
        self.links = {self.nexus_link.fluxer_channel_id: self.nexus_link}
        if self.guild_link is not None:
            self.links[self.guild_link.fluxer_channel_id] = self.guild_link
        self._tasks: set[asyncio.Task[object]] = set()

    @property
    def nexus_chat_id(self) -> int | None:
        return self.nexus_link.chat_id

    @nexus_chat_id.setter
    def nexus_chat_id(self, value: int | None) -> None:
        self.nexus_link.chat_id = value

    async def handle_fluxer_message(
        self, channel_id: str, author: str, author_id: str, content: str
    ) -> None:
        content = content.strip()
        if not content:
            return
        if author_id == getattr(self.fluxer, "bot_user_id", None):
            return
        link = self.links.get(channel_id)
        if link is None:
            return

        if link.chat_id is None:
            await self.fluxer.send_to(link.fluxer_channel_id, f"The relay has not joined {link.label} yet.")
            return

        await self.nexus.say(
            f"[Fluxer] {author}: {content}",
            channel=link.nexus_channel,
            chat_id=link.chat_id,
        )

    async def _post(self, channel_id: str, content: str) -> None:
        """Send to Fluxer; a message it rejects is logged and dropped, so the relay keeps running."""
        try:
            await self.fluxer.send_to(channel_id, content)
        except (RuntimeError, aiohttp.ClientError, TimeoutError, OSError) as exc:
            print(f"Fluxer message dropped: {exc!r}", flush=True)

    async def _link_guild(self, guild_id: int, name: str, announce: bool) -> None:
        if self.guild_link is None or self.guild_link.chat_id == guild_id:
            return
        self.guild_link.chat_id = guild_id
        print(f"Linked guild chat: {name}.", flush=True)
        if announce:
            await self._post(
                self.guild_link.fluxer_channel_id, f"WildFluxer linked to guild chat: {name}."
            )

    def _link_for(self, channel: int) -> Link | None:
        if channel == self.NEXUS_CHANNEL:
            return self.nexus_link
        if channel == self.GUILD_CHANNEL:
            return self.guild_link
        return None

    async def watch_nexus(self) -> None:
        world = self.nexus.world
        joined = getattr(world, "chat_channels", {}).get(self.NEXUS_CHANNEL)
        if joined is not None:
            self.nexus_chat_id = joined.chat_id
            print(f"Joined Nexus channel: {joined.name}.", flush=True)
        for guild in getattr(world, "guilds", {}).values():
            if guild.guild_type == self.GUILD_TYPE:
                await self._link_guild(guild.guild_id, guild.name, announce=False)

        async for event in self.nexus.events():
            if isinstance(event, ev.ChatJoined) and event.channel == self.NEXUS_CHANNEL:
                self.nexus_chat_id = event.chat_id
                await self._post(
                    self.nexus_link.fluxer_channel_id,
                    f"WildFluxer linked to Nexus chat: {event.name}.",
                )
                continue

            if isinstance(event, ev.GuildJoined):
                if event.guild_type == self.GUILD_TYPE:
                    await self._link_guild(event.guild_id, event.name, announce=True)
                continue

            if isinstance(event, ev.GuildLeft):
                if self.guild_link is not None and self.guild_link.chat_id == event.guild_id:
                    self.guild_link.chat_id = None
                    print("Left the linked guild; guild chat unlinked.", flush=True)
                continue

            if not isinstance(event, ev.ChatReceived):
                continue

            message = event.message
            link = self._link_for(message.channel)
            if link is None:
                continue
            if link is self.guild_link and link.chat_id is None:
                # The guild roster was not decoded: a guild's chat id is its guild id.
                await self._link_guild(message.chat_id, "guild", announce=False)
            if message.chat_id != link.chat_id:
                continue
            if message.from_name == self.relay_character_name:
                continue
            if message.text.startswith("[Fluxer]"):
                continue

            name = message.from_name or "Unknown"
            await self._post(link.fluxer_channel_id, f"**{name}:** {message.text}")
    async def run(self) -> None:
        watcher = asyncio.create_task(self.watch_nexus())
        consumer = asyncio.create_task(
            self.fluxer.consume(self.handle_fluxer_message)
        )
        self._tasks.update((watcher, consumer))
        try:
            done, _ = await asyncio.wait(
                self._tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in done:
                await task
        finally:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
