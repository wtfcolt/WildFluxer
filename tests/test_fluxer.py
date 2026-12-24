import json
import unittest

from aiohttp import web

from wildfluxer.fluxer import FluxerAdapter


class FluxerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.responses: list[tuple[int, dict[str, str]]] = []
        self.posts = 0
        app = web.Application()
        app.router.add_post("/channels/{id}/messages", self.post)
        app.router.add_get("/gateway", self.gateway)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.fluxer = FluxerAdapter("token", "room", f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}/gateway")

    async def post(self, request: web.Request) -> web.Response:
        self.posts += 1
        status, headers = self.responses.pop(0)
        return web.Response(status=status, headers=headers)

    async def gateway(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        for text in ("bad", "good"):
            data = {"author": {"id": "alice"}, "channel_id": "room", "content": text}
            await socket.send_str(json.dumps({"op": 0, "t": "MESSAGE_CREATE", "d": data}))
        await socket.close()
        return socket

    async def test_rate_limited_message_is_sent_again(self) -> None:
        self.responses = [(429, {"Retry-After": "0"}), (200, {})]
        await self.fluxer.send_to("room", "hello")
        self.assertEqual(self.posts, 2)

    async def test_retries_end(self) -> None:
        for responses, posts in (
            ([(429, {"Retry-After": "0"})] * 3, 3),
            ([(429, {"Retry-After": "3600"})], 1),
            ([(403, {})], 1),
        ):
            self.posts, self.responses = 0, list(responses)
            with self.assertRaises(RuntimeError):
                await self.fluxer.send_to("room", "hello")
            self.assertEqual(self.posts, posts)

    async def test_failed_message_keeps_the_gateway_open(self) -> None:
        handled = []

        async def handler(channel_id, name, author_id, content) -> None:
            if content == "bad":
                raise RuntimeError("Fluxer send failed (500)")
            handled.append(content)

        await self.fluxer._consume_once(handler)
        self.assertEqual(handled, ["good"])


if __name__ == "__main__":
    unittest.main()
