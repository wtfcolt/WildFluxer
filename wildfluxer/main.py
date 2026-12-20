from __future__ import annotations

import asyncio
import os
from pathlib import Path

from ._botkit import Bot

from .config import Config
from .accounts import AccountBackend
from .fluxer import FluxerAdapter
from .onboarding import Onboarding
from .recruiter import GuildRecruiter
from .relay import Relay


def load_env_file(path: str) -> None:
    with open(path, encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def choose_character(characters: list, name: str | None):
    """The relay character: the one named `name` (any case), or the account's first."""
    if not characters:
        raise RuntimeError("The relay account has no characters")
    if name is None:
        return characters[0]
    for character in characters:
        if character.name.casefold() == name.casefold():
            return character
    names = ", ".join(c.name for c in characters)
    raise RuntimeError(f"BEZGELOR_CHARACTER {name!r} is not on the relay account (found: {names})")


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
    if config.fluxer_guild_channel_id:
        fluxer.relay_channel_ids.add(config.fluxer_guild_channel_id)
    if config.bezgelor_container:
        fluxer.onboarding = Onboarding(
            fluxer, AccountBackend(config.bezgelor_container), config.bezgelor_public_host,
            config.bezgelor_status_api, Path(env_file).with_name("onboarding.sqlite3"),
            command_channel_id=config.fluxer_command_channel_id,
        )
    nexus = Bot(config.bezgelor_host, world_host=config.bezgelor_world_host)

    async with nexus:
        await nexus.login(config.bezgelor_email, config.bezgelor_password)
        listed = await nexus.characters()
        me = await nexus.enter_world(choose_character(listed.characters, config.bezgelor_character))
        print(f"Entered Nexus realm as {me.name}.", flush=True)
        relay = Relay(
            nexus, fluxer, relay_character_name=me.name,
            guild_channel_id=config.fluxer_guild_channel_id,
        )
        recruiter = None
        if config.bezgelor_invite_guild:
            recruiter = asyncio.create_task(GuildRecruiter(
                nexus, config.bezgelor_invite_guild, Path(env_file).with_name("guild_invites.sqlite3"),
                relay_character_name=me.name,
            ).run())
        try:
            await relay.run()
        finally:
            if recruiter is not None:
                recruiter.cancel()
                await asyncio.gather(recruiter, return_exceptions=True)


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
