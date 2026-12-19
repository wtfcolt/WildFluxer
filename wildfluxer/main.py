from __future__ import annotations

import asyncio
import os

from bezgelor_botkit import Bot

from .config import Config
from .fluxer import FluxerAdapter
from .relay import Relay


def load_env_file(path: str) -> None:
    with open(path, encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


async def async_main() -> None:
    env_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(env_file):
        load_env_file(env_file)
    config = Config.from_env()
    fluxer = FluxerAdapter(
        token=config.fluxer_bot_token,
        channel_id=config.fluxer_channel_id,
        api_base=config.fluxer_api_base,
        gateway_url=config.fluxer_gateway_url,
    )
    nexus = Bot(config.bezgelor_host, world_host=config.bezgelor_world_host)

    async with nexus:
        await nexus.login(config.bezgelor_email, config.bezgelor_password)
        listed = await nexus.characters()
        if not listed.characters:
            raise RuntimeError("The relay account has no characters")

        me = await nexus.enter_world(listed.characters[0])
        relay = Relay(nexus, fluxer, relay_character_name=me.name)
        await relay.run()


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
