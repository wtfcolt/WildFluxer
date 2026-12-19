from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

import aiohttp


class FluxerAdapter:
    bot_user_id: str | None = None

    def __init__(self, token: str, channel_id: str, api_base: str, gateway_url: str) -> None:
        self.token = token
        self.channel_id = channel_id
        self.api_base = api_base.rstrip("/")
        self.gateway_url = gateway_url

    @property
    def headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bot {self.token}",
            "Content-Type": "application/json",
        }

    async def send_message(self, content: str) -> None:
        url = f"{self.api_base}/channels/{self.channel_id}/messages"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(url, json={"content": content[:2000]}) as response:
                if response.status >= 400:
                    body = await response.text()
                    raise RuntimeError(f"Fluxer send failed ({response.status}): {body}")

    async def consume(
        self,
        handler: Callable[[str, str, str], Awaitable[None]],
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
        handler: Callable[[str, str, str], Awaitable[None]],
    ) -> None:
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
                        elif event_type in ("MESSAGE_CREATE", "message_create"):
                            await self._handle_message(data, handler)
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
        handler: Callable[[str, str, str], Awaitable[None]],
    ) -> None:
        if str(data.get("channel_id") or "") != self.channel_id:
            return
        author = data.get("author") or {}
        if not isinstance(author, dict):
            return
        author_id = str(author.get("id") or "")
        if author_id == self.bot_user_id:
            return
        name = str(author.get("global_name") or author.get("username") or "Unknown")
        content = str(data.get("content") or "")
        await handler(name, author_id, content)
