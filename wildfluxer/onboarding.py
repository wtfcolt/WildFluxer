"""Private account onboarding and recovery bound to a Fluxer user ID."""

from __future__ import annotations

import secrets
import sqlite3
import time
from pathlib import Path

import aiohttp

from .accounts import AccountBackend

COMMANDS = {"!register", "!password", "!status", "!online", "!play", "!help"}


class Onboarding:
    def __init__(self, fluxer, backend: AccountBackend, game_host: str, status_api: str, state_path: Path, *, command_channel_id: str | None = None) -> None:
        self.fluxer = fluxer
        self.backend = backend
        self.game_host = game_host
        self.status_api = status_api.rstrip("/")
        self.state_path = state_path
        self.command_channel_id = command_channel_id
        self.pending: dict[str, tuple[str, str, float]] = {}
        with sqlite3.connect(state_path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts (user_id TEXT, timestamp REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS accounts (user_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL)")
        state_path.chmod(0o600)

    def reserve_attempt(self, user_id: str) -> bool:
        now = time.time()
        with sqlite3.connect(self.state_path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE timestamp < ?", (now - 86400,))
            user_count = db.execute("SELECT COUNT(*) FROM attempts WHERE user_id = ?", (user_id,)).fetchone()[0]
            global_count = db.execute("SELECT COUNT(*) FROM attempts WHERE timestamp > ?", (now - 3600,)).fetchone()[0]
            if user_count >= 3 or global_count >= 20:
                return False
            db.execute("INSERT INTO attempts VALUES (?, ?)", (user_id, now))
            return True

    def account_email(self, user_id: str, *, create: bool) -> str | None:
        # Reserve an unpredictable alias before the RPC, so a crash after account
        # creation can be recovered by the same Fluxer user without adopting any
        # arbitrary existing game account.
        with sqlite3.connect(self.state_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT email FROM accounts WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                return row[0]
            if create:
                email = f"wildfluxer-{secrets.token_hex(12)}@wildfluxer.invalid"
                db.execute("INSERT INTO accounts VALUES (?, ?)", (user_id, email))
                return email
            return None

    async def handle(self, data: dict, *, in_community: bool) -> bool:
        author = data.get("author") or {}
        user_id = str(author.get("id") or "")
        channel_id = str(data.get("channel_id") or "")
        content = str(data.get("content") or "").strip()
        command = content.split(maxsplit=1)[0].lower() if content else ""
        direct = data.get("channel_type") == 1 and not data.get("guild_id")
        if not user_id or not channel_id or author.get("bot"):
            return False
        pending = self.pending.get(user_id)
        if pending and pending[0] == channel_id and not data.get("guild_id") and command not in COMMANDS:
            await self.finish(user_id, channel_id, content, pending)
            return True
        if self.command_channel_id and command in COMMANDS:
            if channel_id != self.command_channel_id:
                # Consume rejected commands so they cannot leak into Nexus chat.
                return True
            in_community = True
        if command not in COMMANDS or not (in_community or direct):
            return False
        if command in ("!register", "!password"):
            if content.lower() != command:
                await self.fluxer.send_to(channel_id, f"Use `{command}` by itself. I generate credentials privately.")
                return True
            # Requests are authorized through the configured community and then
            # confirmed by the same user in the exact private channel we opened.
            if not in_community:
                await self.fluxer.send_to(channel_id, f"Start with `{command}` in the WildStar community.")
                return True
            try:
                dm_channel = await self.fluxer.open_dm(user_id)
                if command == "!password" and self.account_email(user_id, create=False) is None:
                    await self.fluxer.send_to(dm_channel, "You don't have a linked account yet. Start with `!register` in the community.")
                    return True
                self.pending[user_id] = (dm_channel, command, time.monotonic() + 600)
                if command == "!register":
                    prompt = ("I can create a WildStar account linked to your Fluxer account. "
                              "I will send a generated login email and password here. Keep them private. "
                              "Reply `confirm` to create your account, or `cancel`.")
                else:
                    prompt = ("I can generate a new password for your WildStar account. "
                              "This will invalidate your old password and game sessions. Reply `confirm` or `cancel`.")
                await self.fluxer.send_to(dm_channel, prompt)
            except (RuntimeError, aiohttp.ClientError, TimeoutError):
                self.pending.pop(user_id, None)
                await self.fluxer.send_to(channel_id, "I couldn't open a private conversation. Enable DMs and try again.")
            return True
        if command in ("!status", "!online"):
            await self.status(channel_id, command)
        elif command == "!play":
            await self.fluxer.send_to(channel_id, self.play_instructions())
        else:
            await self.fluxer.send_to(channel_id, "`!register` create an account · `!password` reset password · `!status` server status · `!online` player count · `!play` connection instructions")
        return True

    def play_instructions(self) -> str:
        host = f"Configure the WildStar client to connect to `{self.game_host}`. " if self.game_host else "Ask the server administrator for the game server address. "
        return f"{host}Use `!register` for your game login, or `!password` to recover it."

    async def finish(self, user_id: str, channel_id: str, content: str, pending: tuple[str, str, float]) -> None:
        _, command, expiry = pending
        if time.monotonic() > expiry or content.lower() == "cancel":
            self.pending.pop(user_id, None)
            await self.fluxer.send_to(channel_id, "Request closed. Start again from the community when ready.")
            return
        if content.lower() != "confirm":
            await self.fluxer.send_to(channel_id, "Reply `confirm` to proceed, or `cancel`.")
            return
        self.pending.pop(user_id, None)
        if not self.reserve_attempt(user_id):
            await self.fluxer.send_to(channel_id, "Too many account requests. Please try again later.")
            return
        email = self.account_email(user_id, create=command == "!register")
        if email is None:
            await self.fluxer.send_to(channel_id, "Start with `!register` in the community.")
            return
        # The WildStar client and Bezgelor password reset enforce a maximum of
        # 16 characters. Twelve random bytes encode to exactly 16 characters.
        password = secrets.token_urlsafe(12)
        try:
            result = await self.backend.request("create" if command == "!register" else "reset", email, password)
        except (OSError, TimeoutError):
            result = "failed"
        if result in {"created", "reset"}:
            reply = (f"Your WildStar login is ready.\nEmail: `{email}`\nPassword: `{password}`\n\n"
                     f"{self.play_instructions()} Keep these credentials private.")
        elif result == "exists":
            reply = f"You already have a linked account (`{email}`). Use `!password` in the community to generate a new password."
        elif result == "missing":
            reply = "Your account setup was incomplete. Start with `!register` in the community."
        else:
            reply = "Account requests are temporarily unavailable. Please try again later."
        await self.fluxer.send_to(channel_id, reply)

    async def status(self, channel_id: str, command: str) -> None:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get(f"{self.status_api}/api/v1/status") as response:
                    response.raise_for_status()
                    status = await response.json()
            count = status["players_online"]
            reply = f"Players online: {count} (includes WildFluxer)." if command == "!online" else f"WildStar server: {status['status']}. Players online: {count}."
        except (aiohttp.ClientError, TimeoutError, KeyError, ValueError):
            reply = "WildStar server status is currently unavailable."
        await self.fluxer.send_to(channel_id, reply)
