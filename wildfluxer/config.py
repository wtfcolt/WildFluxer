from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    bezgelor_host: str
    bezgelor_email: str
    bezgelor_password: str
    bezgelor_world_host: str | None
    fluxer_bot_token: str
    fluxer_channel_id: str
    fluxer_api_base: str
    fluxer_gateway_url: str
    bezgelor_container: str = ""
    bezgelor_public_host: str = ""
    bezgelor_status_api: str = "http://127.0.0.1:4002"
    fluxer_command_channel_id: str | None = None
    fluxer_guild_channel_id: str | None = None
    bezgelor_character: str | None = None
    bezgelor_invite_guild: str | None = None

    @classmethod
    def from_env(cls) -> "Config":
        def required(name: str) -> str:
            value = os.getenv(name, "").strip()
            if not value:
                raise RuntimeError(f"{name} is required")
            return value

        world_host = os.getenv("BEZGELOR_WORLD_HOST", "").strip() or None
        return cls(
            bezgelor_host=os.getenv("BEZGELOR_HOST", "127.0.0.1").strip(),
            bezgelor_email=required("BEZGELOR_EMAIL"),
            bezgelor_password=required("BEZGELOR_PASSWORD"),
            bezgelor_world_host=world_host,
            fluxer_bot_token=required("FLUXER_BOT_TOKEN"),
            fluxer_channel_id=required("FLUXER_CHANNEL_ID"),
            fluxer_api_base=required("FLUXER_API_BASE").rstrip("/"),
            fluxer_gateway_url=required("FLUXER_GATEWAY_URL"),
            bezgelor_container=os.getenv("BEZGELOR_CONTAINER", "").strip(),
            bezgelor_public_host=os.getenv("BEZGELOR_PUBLIC_HOST", "").strip(),
            bezgelor_status_api=os.getenv("BEZGELOR_STATUS_API", "http://127.0.0.1:4002").strip(),
            fluxer_command_channel_id=os.getenv("FLUXER_COMMAND_CHANNEL_ID", "").strip() or None,
            fluxer_guild_channel_id=os.getenv("FLUXER_GUILD_CHANNEL_ID", "").strip() or None,
            bezgelor_character=os.getenv("BEZGELOR_CHARACTER", "").strip() or None,
            bezgelor_invite_guild=os.getenv("BEZGELOR_INVITE_GUILD", "").strip() or None,
        )
