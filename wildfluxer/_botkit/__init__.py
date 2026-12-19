"""A small library for bots that play on a Bezgelor server over the real WildStar client protocol.

    import asyncio
    from bezgelor_botkit import Bot

    async def main():
        async with Bot("127.0.0.1") as bot:
            await bot.login("me@example.com", "password")
            characters = await bot.characters()
            me = await bot.enter_world(characters.characters[0])
            await bot.say("Hello, Nexus")

    asyncio.run(main())

See README.md for the whole API.
"""

from .client import Bot, BotError, yaw_towards
from .gamedata import GameData
from .state import EntityType, QuestState, Stat, Unit, World, distance

__all__ = [
    "Bot",
    "BotError",
    "GameData",
    "EntityType",
    "QuestState",
    "Stat",
    "Unit",
    "World",
    "distance",
    "yaw_towards",
]

__version__ = "0.1.0"
