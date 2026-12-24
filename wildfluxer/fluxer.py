from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

import aiohttp


SEND_TIMEOUT = aiohttp.ClientTimeout(total=15)
SEND_ATTEMPTS = 3
#: The longest rate-limit wait to sit out, in seconds; a longer one drops the message.
MAX_RETRY_WAIT = 10.0


def retry_after(headers) -> float:
    """Seconds a rate-limited response asks to wait (1 when it doesn't say)."""
    try:
        return max(float(headers.get("Retry-After", 1)), 0.0)
    except ValueError:
        return 1.0


class FluxerAdapter:
    bot_user_id: str | None = None

    def __init__(self, token: str, channel_id: str, api_base: str, gateway_url: str) -> None:
        self.token = token
        self.channel_id = channel_id
        self.relay_channel_ids = {channel_id}
        self.api_base = api_base.rstrip("/")
        self.gateway_url = gateway_url
        self.onboarding = None
        self.guild_id: str | None = None

    @property
    def headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bot {self.token}",
            "Content-Type": "application/json",
        }

    async def send_message(self, content: str) -> None:
        await self.send_to(self.channel_id, content)

    async def send_to(self, channel_id: str, content: str) -> None:
        url = f"{self.api_base}/channels/{channel_id}/messages"
        body = {"content": content[:2000], "allowed_mentions": {"parse": []}}
        async with aiohttp.ClientSession(headers=self.headers, timeout=SEND_TIMEOUT) as session:
            for attempt in range(1, SEND_ATTEMPTS + 1):
                async with session.post(url, json=body) as response:
                    if response.status < 400:
                        return
                    wait = retry_after(response.headers)
                    if response.status != 429 or attempt == SEND_ATTEMPTS or wait > MAX_RETRY_WAIT:
                        raise RuntimeError(f"Fluxer send failed ({response.status})")
                await asyncio.sleep(wait)

    async def open_dm(self, user_id: str) -> str:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(f"{self.api_base}/users/@me/channels", json={"recipient_id": user_id}) as response:
                if response.status >= 400:
                    raise RuntimeError(f"Fluxer DM failed ({response.status})")
                channel = await response.json()
                return str(channel["id"])

    async def find_guild(self) -> None:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(f"{self.api_base}/channels/{self.channel_id}") as response:
                response.raise_for_status()
                channel = await response.json()
                self.guild_id = str(channel.get("guild_id") or "") or None

    async def consume(
        self,
        handler: Callable[[str, str, str, str], Awaitable[None]],
    ) -> None:
        while True:
            try:
                await self._consume_once(handler)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"Fluxer gateway disconnected: {exc}", flush=True)
            await asyncio.sleep(5)

    async def _consume_once(
        self,
        handler: Callable[[str, str, str, str], Awaitable[None]],
    ) -> None:
        if self.onboarding is not None:
            await self.find_guild()
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(self.gateway_url) as websocket:
                while True:
                    message = await websocket.receive()
                    if message.type in (
                        aiohttp.WSMsgType.CLOSED,
                        aiohttp.WSMsgType.ERROR,
                        aiohttp.WSMsgType.CLOSE,
                    ):
                        return
                    if message.type != aiohttp.WSMsgType.TEXT:
                        continue

                    payload = json.loads(message.data)
                    op = payload.get("op")

                    if op == 10:
                        interval = payload["d"]["heartbeat_interval"] / 1000
                        asyncio.create_task(self._heartbeat(websocket, interval))
                        await websocket.send_json({
                            "op": 2,
                            "d": {
                                "token": self.token,
                                "intents": 512,
                                "properties": {"os": "linux", "browser": "wildfluxer", "device": "wildfluxer"},
                            },
                        })
                    elif op == 0:
                        event_type = payload.get("t")
                        data = payload.get("d") or {}
                        if event_type == "READY":
                            user = data.get("user") or {}
                            self.bot_user_id = str(user.get("id") or "")
                            print("Fluxer gateway ready.", flush=True)
                        elif event_type in ("MESSAGE_CREATE", "message_create"):
                            try:
                                await self._handle_message(data, handler)
                            except Exception as exc:  # one bad message must not drop the gateway
                                print(f"Fluxer message not handled: {exc!r}", flush=True)
                    elif op == 11:
                        pass

    async def _heartbeat(self, websocket: aiohttp.ClientWebSocketResponse, interval: float) -> None:
        while not websocket.closed:
            await asyncio.sleep(interval)
            if websocket.closed:
                return
            await websocket.send_json({"op": 1, "d": None})

    async def _handle_message(
        self,
        data: dict[str, object],
        handler: Callable[[str, str, str, str], Awaitable[None]],
    ) -> None:
        author = data.get("author") or {}
        if not isinstance(author, dict):
            return
        author_id = str(author.get("id") or "")
        if author_id == self.bot_user_id or author.get("bot"):
            return
        channel_id = str(data.get("channel_id") or "")
        if self.onboarding is not None:
            in_community = channel_id in self.relay_channel_ids or (
                self.guild_id is not None and str(data.get("guild_id") or "") == self.guild_id
            )
            if await self.onboarding.handle(data, in_community=in_community):
                return
        if channel_id not in self.relay_channel_ids:
            return
        name = str(author.get("global_name") or author.get("username") or "Unknown")
        content = str(data.get("content") or "")
        await handler(channel_id, name, author_id, content)
