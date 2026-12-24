"""Private account onboarding and recovery bound to a Fluxer user ID."""

from __future__ import annotations

import math
import secrets
import sqlite3
import time
from pathlib import Path

import aiohttp

from .accounts import PREORDER_ITEMS, AccountBackend

COMMANDS = {"!register", "!password", "!preorder", "!stuck", "!status", "!online", "!play", "!help"}
#: Seconds between one user's !preorder and !stuck requests (each starts a server RPC).
REQUEST_INTERVAL = 15
#: Seconds before a user can move a character with !stuck again.
STUCK_COOLDOWN = 60 * 60
STUCK_REFUSALS = {
    "missing": "Your account setup was incomplete. Start with `!register` in the community.",
    "no_character": "I couldn't find that character on your linked account.",
    "cooldown": "That character was moved in the last few minutes. Try again shortly.",
    "dead": "That character is dead. Resurrect first, then try `!stuck` again.",
    "combat": "That character is in combat. Try `!stuck` again after the fight.",
    "pvp": "`!stuck` doesn't work in a battleground.",
    "on_taxi": "That character is on a taxi. Try again after landing.",
    "pending": "That character is already being teleported.",
    "not_in_world": "That character is still loading. Try again in a moment.",
}


class Onboarding:
    def __init__(self, fluxer, backend: AccountBackend, game_host: str, status_api: str, state_path: Path, *, command_channel_id: str | None = None) -> None:
        self.fluxer = fluxer
        self.backend = backend
        self.game_host = game_host
        self.status_api = status_api.rstrip("/")
        self.state_path = state_path
        self.command_channel_id = command_channel_id
        self.pending: dict[str, tuple[str, str, float]] = {}
        self.last_request: dict[str, float] = {}
        with sqlite3.connect(state_path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts (user_id TEXT, timestamp REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS accounts (user_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS preorders (user_id TEXT PRIMARY KEY, timestamp REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS stuck_moves (user_id TEXT PRIMARY KEY, timestamp REAL)")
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
        if command in ("!preorder", "!stuck"):
            await self.account_request(user_id, channel_id, command, content[len(command):].strip())
        elif command in ("!status", "!online"):
            await self.status(channel_id, command)
        elif command == "!play":
            await self.fluxer.send_to(channel_id, self.play_instructions())
        else:
            await self.fluxer.send_to(channel_id, "`!register` create an account · `!password` reset password · `!preorder` claim the pre-order items · `!stuck` move your character to its capital city · `!status` server status · `!online` player count · `!play` connection instructions")
        return True

    async def account_request(self, user_id: str, channel_id: str, command: str, argument: str) -> None:
        """Run !preorder or !stuck for the user's own linked account; the answer goes to their DM."""
        now = time.monotonic()
        if now - self.last_request.get(user_id, float("-inf")) < REQUEST_INTERVAL:
            await self.fluxer.send_to(channel_id, "Please wait a few seconds between requests.")
            return
        self.last_request[user_id] = now
        try:
            dm_channel = await self.fluxer.open_dm(user_id)
        except (RuntimeError, aiohttp.ClientError, TimeoutError):
            await self.fluxer.send_to(channel_id, "I couldn't open a private conversation. Enable DMs and try again.")
            return
        email = self.account_email(user_id, create=False)
        if email is None:
            reply = "You don't have a linked account yet. Start with `!register` in the community."
        elif command == "!preorder":
            reply = await self.preorder(user_id, email)
        else:
            reply = await self.stuck(user_id, email, argument)
        await self.fluxer.send_to(dm_channel, reply)

    async def preorder(self, user_id: str, email: str) -> str:
        already = "Your account already received the pre-order items. Look in your account inventory in game."
        with sqlite3.connect(self.state_path) as db:
            if db.execute("SELECT 1 FROM preorders WHERE user_id = ?", (user_id,)).fetchone():
                return already
        try:
            result = await self.backend.grant_preorder(email)
        except (OSError, TimeoutError):
            result = "failed"
        if result in ("granted", "already"):
            with sqlite3.connect(self.state_path) as db:
                db.execute("INSERT OR IGNORE INTO preorders VALUES (?, ?)", (user_id, time.time()))
        if result == "granted":
            items = "\n".join(f"- {name}" for name in PREORDER_ITEMS.values())
            return f"The pre-order items are in your account inventory. Claim them in game on the character you want:\n{items}"
        if result == "already":
            return already
        if result == "missing":
            return STUCK_REFUSALS["missing"]
        return "I couldn't add the pre-order items. Please try again later."

    async def stuck(self, user_id: str, email: str, character: str) -> str:
        with sqlite3.connect(self.state_path) as db:
            row = db.execute("SELECT timestamp FROM stuck_moves WHERE user_id = ?", (user_id,)).fetchone()
        left = row[0] + STUCK_COOLDOWN - time.time() if row else 0
        if left > 0:
            minutes = math.ceil(left / 60)
            return f"You can use `!stuck` once an hour. Try again in {minutes} minute{'' if minutes == 1 else 's'}."
        try:
            result = await self.backend.unstick(email, character)
        except (OSError, TimeoutError):
            result = "failed"
        outcome, _, rest = result.partition("|")
        city, _, name = rest.partition("|")
        if outcome in ("moved", "saved"):
            with sqlite3.connect(self.state_path) as db:
                db.execute("INSERT OR REPLACE INTO stuck_moves VALUES (?, ?)", (user_id, time.time()))
        if outcome == "moved":
            return f"{name} is being moved to {city}."
        if outcome == "saved":
            return f"{name} is offline and will be in {city} at the next login."
        return STUCK_REFUSALS.get(outcome, "I couldn't move your character. Please try again later.")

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
