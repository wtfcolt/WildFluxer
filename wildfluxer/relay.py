from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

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
    async def send_message(self, content: str) -> None: ...

    async def consume(
        self,
        handler: Callable[[str, str, str], Awaitable[None]],
    ) -> None: ...


class Relay:
    NEXUS_CHANNEL = 33

    def __init__(
        self,
        nexus: NexusBot,
        fluxer: FluxerAdapter,
        relay_character_name: str | None = None,
    ) -> None:
        self.nexus = nexus
        self.fluxer = fluxer
        self.relay_character_name = relay_character_name
        self.nexus_chat_id: int | None = None
        self._tasks: set[asyncio.Task[object]] = set()

    async def handle_fluxer_message(self, author: str, author_id: str, content: str) -> None:
        content = content.strip()
        if not content:
            return
        if author_id == getattr(self.fluxer, "bot_user_id", None):
            return

        if self.nexus_chat_id is None:
            await self.fluxer.send_message("Nexus chat has not joined yet.")
            return

        await self.nexus.say(
            f"[Fluxer] {author}: {content}",
            channel=self.NEXUS_CHANNEL,
            chat_id=self.nexus_chat_id,
        )

    async def watch_nexus(self) -> None:
        joined = getattr(self.nexus.world, "chat_channels", {}).get(self.NEXUS_CHANNEL)
        if joined is not None:
            self.nexus_chat_id = joined.chat_id
            print(f"Joined Nexus channel: {joined.name}.", flush=True)
        async for event in self.nexus.events():
            if isinstance(event, ev.ChatJoined) and event.channel == self.NEXUS_CHANNEL:
                self.nexus_chat_id = event.chat_id
                await self.fluxer.send_message(
                    f"WildFluxer linked to Nexus chat: {event.name}."
                )
                continue

            if not isinstance(event, ev.ChatReceived):
                continue

            message = event.message
            if message.channel != self.NEXUS_CHANNEL:
                continue
            if message.chat_id != self.nexus_chat_id:
                continue
            if message.from_name == self.relay_character_name:
                continue
            if message.text.startswith("[Fluxer]"):
                continue

            name = message.from_name or "Unknown"
            await self.fluxer.send_message(f"**{name}:** {message.text}")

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
