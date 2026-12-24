import asyncio
import unittest

from wildfluxer._botkit import events as ev
from wildfluxer._botkit import server_messages as sm

from wildfluxer.relay import Relay


class FakeFluxer:
    bot_user_id = "relay-bot"
    channel_id = "nexus-room"

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.sent: list[tuple[str, str]] = []

    async def send_to(self, channel_id: str, content: str) -> None:
        self.sent.append((channel_id, content))
        if channel_id == self.channel_id:
            self.messages.append(content)

    async def consume(self, handler) -> None:
        await asyncio.sleep(3600)


class FakeNexus:
    def __init__(self) -> None:
        self.sent: list[tuple[str, int, int]] = []
        self.event_queue: asyncio.Queue[object] = asyncio.Queue()
        self.world = type("World", (), {"chat_channels": {}, "guilds": {}})()

    async def say(self, text: str, channel: int = 4, chat_id: int = 0) -> None:
        self.sent.append((text, channel, chat_id))

    def events(self):
        async def stream():
            while True:
                yield await self.event_queue.get()
        return stream()


class RelayTest(unittest.TestCase):
    def test_nexus_join_before_watcher_starts(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            nexus.world.chat_channels[33] = ev.ChatJoined(33, 987, "Nexus")
            relay = Relay(nexus, fluxer)
            watcher = asyncio.create_task(relay.watch_nexus())
            try:
                await asyncio.sleep(0)
                await relay.handle_fluxer_message("nexus-room", "Alice", "alice-id", "hello")
                self.assertEqual(nexus.sent, [("[Fluxer] Alice: hello", 33, 987)])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(run())

    def test_fluxer_message_is_sent_to_nexus_channel(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            relay = Relay(nexus, fluxer)
            relay.nexus_chat_id = 987

            await relay.handle_fluxer_message("nexus-room", "Alice", "alice-id", "hello")

            self.assertEqual(nexus.sent, [("[Fluxer] Alice: hello", 33, 987)])

        asyncio.run(run())

    def test_nexus_join_is_stored_and_nexus_line_is_relayed(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            relay = Relay(nexus, fluxer)

            await nexus.event_queue.put(ev.ChatJoined(33, 987, "Nexus"))
            relay_task = asyncio.create_task(relay.watch_nexus())
            await asyncio.sleep(0)

            nexus_message = ev.ChatReceived(
                type("ServerChat", (), {
                    "channel": 33,
                    "chat_id": 987,
                    "from_name": "Bob",
                    "text": "hello from Nexus",
                })()
            )
            await nexus.event_queue.put(nexus_message)
            await asyncio.sleep(0)

            relay_task.cancel()
            await asyncio.gather(relay_task, return_exceptions=True)

            self.assertEqual(relay.nexus_chat_id, 987)
            self.assertIn("**Bob:** hello from Nexus", fluxer.messages)

        asyncio.run(run())

    def test_guild_chat_links_from_world_and_relays_both_ways(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            nexus.world.guilds[5] = sm.GuildInfo(5, "Some Circle", 2)
            nexus.world.guilds[42] = sm.GuildInfo(42, "Dominion Crew", 1)
            relay = Relay(nexus, fluxer, relay_character_name="WildFluxer", guild_channel_id="guild-room")
            watcher = asyncio.create_task(relay.watch_nexus())
            try:
                await asyncio.sleep(0)
                self.assertEqual(relay.guild_link.chat_id, 42)

                await relay.handle_fluxer_message("guild-room", "Alice", "alice-id", "hi guild")
                self.assertEqual(nexus.sent, [("[Fluxer] Alice: hi guild", 15, 42)])

                for sender, chat_id, text in (
                    ("Bob", 42, "hello from guild"),
                    ("Eve", 5, "circle line on another guild id"),
                    ("WildFluxer", 42, "[Fluxer] Alice: hi guild"),
                ):
                    await nexus.event_queue.put(ev.ChatReceived(chat(15, chat_id, sender, text)))
                await asyncio.sleep(0.01)
                self.assertEqual(fluxer.sent, [("guild-room", "**Bob:** hello from guild")])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(run())

    def test_guild_joined_event_links_guild_chat(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            relay = Relay(nexus, fluxer, guild_channel_id="guild-room")
            await relay.handle_fluxer_message("guild-room", "Alice", "alice-id", "early")
            self.assertEqual(nexus.sent, [])
            self.assertEqual(fluxer.sent, [("guild-room", "The relay has not joined guild chat yet.")])

            watcher = asyncio.create_task(relay.watch_nexus())
            try:
                await nexus.event_queue.put(ev.GuildJoined(77, "New Guild", 1))
                await asyncio.sleep(0.01)
                self.assertEqual(relay.guild_link.chat_id, 77)
                self.assertIn(("guild-room", "WildFluxer linked to guild chat: New Guild."), fluxer.sent)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(run())

    def test_rejected_message_does_not_stop_the_relay(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            send = fluxer.send_to
            failures = [RuntimeError("Fluxer send failed (429)"), TimeoutError()]

            async def flaky(channel_id: str, content: str) -> None:
                if failures:
                    raise failures.pop(0)
                await send(channel_id, content)

            fluxer.send_to = flaky
            nexus.world.chat_channels[33] = ev.ChatJoined(33, 987, "Nexus")
            running = asyncio.create_task(Relay(nexus, fluxer).run())
            try:
                for text in ("one", "two", "three"):
                    await nexus.event_queue.put(ev.ChatReceived(chat(33, 987, "Bob", text)))
                await asyncio.sleep(0.01)
                self.assertFalse(running.done())
                self.assertEqual(fluxer.messages, ["**Bob:** three"])
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)

        asyncio.run(run())

    def test_leaving_the_guild_unlinks_guild_chat(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            relay = Relay(nexus, fluxer, guild_channel_id="guild-room")
            relay.guild_link.chat_id = 42
            watcher = asyncio.create_task(relay.watch_nexus())
            try:
                await nexus.event_queue.put(ev.GuildLeft(42))
                await asyncio.sleep(0.01)
                self.assertIsNone(relay.guild_link.chat_id)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(run())

    def test_guild_lines_ignored_without_guild_channel(self) -> None:
        async def run() -> None:
            nexus = FakeNexus()
            fluxer = FakeFluxer()
            relay = Relay(nexus, fluxer)
            watcher = asyncio.create_task(relay.watch_nexus())
            try:
                await nexus.event_queue.put(ev.ChatReceived(chat(15, 42, "Bob", "guild only")))
                await asyncio.sleep(0.01)
                await relay.handle_fluxer_message("guild-room", "Alice", "alice-id", "stray")
                self.assertEqual(fluxer.sent, [])
                self.assertEqual(nexus.sent, [])
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(run())


def chat(channel: int, chat_id: int, from_name: str, text: str) -> object:
    return type("ServerChat", (), {
        "channel": channel, "chat_id": chat_id, "from_name": from_name, "text": text,
    })()


if __name__ == "__main__":
    unittest.main()
