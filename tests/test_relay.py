import asyncio
import unittest

from wildfluxer._botkit import events as ev

from wildfluxer.relay import Relay


class FakeFluxer:
    bot_user_id = "relay-bot"

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send_message(self, content: str) -> None:
        self.messages.append(content)

    async def consume(self, handler) -> None:
        await asyncio.sleep(3600)


class FakeNexus:
    def __init__(self) -> None:
        self.sent: list[tuple[str, int, int]] = []
        self.event_queue: asyncio.Queue[object] = asyncio.Queue()
        self.world = type("World", (), {"chat_channels": {}})()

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
                await relay.handle_fluxer_message("Alice", "alice-id", "hello")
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

            await relay.handle_fluxer_message("Alice", "alice-id", "hello")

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


if __name__ == "__main__":
    unittest.main()
