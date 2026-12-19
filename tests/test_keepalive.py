import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from wildfluxer._botkit import Bot
from wildfluxer._botkit import client_messages as cm


class KeepAliveTest(unittest.IsolatedAsyncioTestCase):
    async def test_keep_alive_is_sent_before_and_after_entering_world(self) -> None:
        for in_world in (False, True):
            with self.subTest(in_world=in_world):
                bot = Bot()
                bot._conn = AsyncMock()
                bot.in_world = in_world
                sleep = AsyncMock(side_effect=[None, asyncio.CancelledError])
                with patch("wildfluxer._botkit.client.asyncio.sleep", sleep):
                    with self.assertRaises(asyncio.CancelledError):
                        await bot._keep_alive()
                bot._conn.send.assert_awaited_once_with(cm.pregame_keep_alive())
                sleep.assert_awaited_with(60)


if __name__ == "__main__":
    unittest.main()
