import sqlite3
import tempfile
import unittest
from pathlib import Path

from wildfluxer.fluxer import FluxerAdapter
from wildfluxer.onboarding import Onboarding


class FakeFluxer(FluxerAdapter):
    def __init__(self):
        super().__init__("token", "relay", "https://example.com/api", "wss://example.com/gateway")
        self.guild_id = "community"
        self.messages = []
        self.opened = []

    async def send_to(self, channel_id, content):
        self.messages.append((channel_id, content))

    async def open_dm(self, user_id):
        self.opened.append(user_id)
        return "dm-" + user_id


class FakeBackend:
    def __init__(self):
        self.requests = []
        self.accounts = {}
        self.preorder_results = ["granted"]
        self.preorders = []
        self.stuck_result = "moved|Thayd|Alice Ace"
        self.unstuck = []

    async def grant_preorder(self, email):
        self.preorders.append(email)
        return self.preorder_results.pop(0)

    async def unstick(self, email, character=""):
        self.unstuck.append((email, character))
        return self.stuck_result

    async def request(self, action, email, password):
        self.requests.append((action, email, password))
        if action == "create" and email in self.accounts:
            return "exists"
        self.accounts[email] = password
        return "created" if action == "create" else "reset"


def message(user, channel, text, *, guild=None):
    return {"author": {"id": user}, "channel_id": channel, "content": text,
            "guild_id": guild, "channel_type": 0 if guild else 1}


class OnboardingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "state.sqlite3"
        self.fluxer = FakeFluxer()
        self.backend = FakeBackend()
        self.onboarding = Onboarding(self.fluxer, self.backend, "game.example.com", "http://localhost", self.path)
        self.fluxer.onboarding = self.onboarding
        self.relayed = []

    async def dispatch(self, data):
        async def relay(*args):
            self.relayed.append(args)
        await self.fluxer._handle_message(data, relay)

    async def test_registration_private_and_bound_to_requester(self):
        await self.dispatch(message("alice", "relay", "!register", guild="community"))
        await self.dispatch(message("bob", "dm-alice", "confirm"))
        await self.dispatch(message("alice", "relay", "confirm", guild="community"))
        self.assertEqual(self.backend.requests, [])
        await self.dispatch(message("alice", "dm-alice", "confirm"))
        action, email, password = self.backend.requests[0]
        self.assertEqual(action, "create")
        self.assertTrue(email.endswith("@wildfluxer.invalid"))
        self.assertEqual(len(password), 16)
        self.assertEqual(self.fluxer.messages[-1][0], "dm-alice")
        self.assertIn(password, self.fluxer.messages[-1][1])
        self.assertNotIn(password, self.path.read_bytes().decode(errors="replace"))
        self.assertEqual(len(self.relayed), 1)  # ordinary public confirm only

    async def test_recovery_uses_persisted_owner_and_unique_password(self):
        await self.dispatch(message("alice", "relay", "!register", guild="community"))
        await self.dispatch(message("alice", "dm-alice", "confirm"))
        _, email, first_password = self.backend.requests[0]
        self.fluxer.onboarding = Onboarding(self.fluxer, self.backend, "game.example.com", "http://localhost", self.path)
        await self.dispatch(message("bob", "relay", "!password", guild="community"))
        self.assertEqual(len(self.backend.requests), 1)
        await self.dispatch(message("alice", "relay", "!password", guild="community"))
        await self.dispatch(message("alice", "dm-alice", "confirm"))
        action, reset_email, new_password = self.backend.requests[-1]
        self.assertEqual((action, reset_email), ("reset", email))
        self.assertNotEqual(first_password, new_password)

    async def test_limits_persist_and_other_communities_cannot_register(self):
        await self.dispatch(message("alice", "other", "!register", guild="another"))
        self.assertEqual(self.fluxer.opened, [])
        for _ in range(4):
            await self.dispatch(message("alice", "relay", "!register", guild="community"))
            await self.dispatch(message("alice", "dm-alice", "confirm"))
        self.assertEqual(len(self.backend.requests), 3)
        self.assertIn("Too many", self.fluxer.messages[-1][1])

    async def test_restricted_commands_and_private_confirmations(self):
        self.onboarding.command_channel_id = "commands"
        await self.dispatch(message("alice", "relay", "!register", guild="community"))
        await self.dispatch(message("alice", "other", "!help", guild="community"))
        await self.dispatch(message("alice", "dm-alice", "!help"))
        self.assertEqual(self.fluxer.opened, [])
        self.assertEqual(self.fluxer.messages, [])
        self.assertEqual(self.relayed, [])

        await self.dispatch(message("alice", "relay", "hello", guild="community"))
        self.assertEqual(len(self.relayed), 1)
        await self.dispatch(message("alice", "commands", "!register", guild="community"))
        self.assertEqual(self.fluxer.opened, ["alice"])
        await self.dispatch(message("alice", "dm-alice", "confirm"))
        self.assertEqual(self.backend.requests[0][0], "create")

    async def register(self, user):
        await self.dispatch(message(user, "relay", "!register", guild="community"))
        await self.dispatch(message(user, f"dm-{user}", "confirm"))
        return self.backend.requests[-1][1]

    async def ask(self, user, text):
        self.onboarding.last_request.clear()
        await self.dispatch(message(user, "relay", text, guild="community"))
        return self.fluxer.messages[-1]

    async def test_preorder_is_granted_once_and_failures_can_be_retried(self):
        email = await self.register("alice")
        self.backend.preorder_results = ["failed", "granted"]
        self.assertIn("try again", (await self.ask("alice", "!preorder"))[1])
        channel, reply = await self.ask("alice", "!preorder")
        self.assertEqual(channel, "dm-alice")
        self.assertIn("Chosen of the Progenitors", reply)
        self.assertIn("already", (await self.ask("alice", "!preorder"))[1])
        self.assertEqual(self.backend.preorders, [email, email])

    async def test_stuck_moves_only_the_requesters_account(self):
        self.assertIn("!register", (await self.ask("bob", "!stuck Alice Ace"))[1])
        self.assertEqual(self.backend.unstuck, [])
        email = await self.register("alice")
        self.assertEqual(await self.ask("alice", "!stuck"), ("dm-alice", "Alice Ace is being moved to Thayd."))
        self.clear_stuck_cooldown()
        self.backend.stuck_result = "saved|Illium|Alt"
        self.assertIn("Illium at the next login", (await self.ask("alice", "!STUCK Alt"))[1])
        self.clear_stuck_cooldown()
        self.backend.stuck_result = "combat"
        self.assertIn("in combat", (await self.ask("alice", "!stuck"))[1])
        self.assertEqual(self.backend.unstuck, [(email, ""), (email, "Alt"), (email, "")])
        self.assertEqual(self.relayed, [])

    def clear_stuck_cooldown(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM stuck_moves")

    async def test_stuck_has_a_one_hour_cooldown_that_survives_a_restart(self):
        await self.register("alice")
        await self.register("bob")
        self.backend.stuck_result = "combat"
        await self.ask("alice", "!stuck")
        self.backend.stuck_result = "moved|Thayd|Alice Ace"
        self.assertIn("being moved", (await self.ask("alice", "!stuck"))[1])  # a refusal doesn't count

        self.onboarding = Onboarding(self.fluxer, self.backend, "game.example.com", "http://localhost", self.path)
        self.fluxer.onboarding = self.onboarding
        self.assertIn("in 60 minutes", (await self.ask("alice", "!stuck Alt"))[1])
        self.assertIn("being moved", (await self.ask("bob", "!stuck"))[1])
        self.assertEqual(len(self.backend.unstuck), 3)

        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE stuck_moves SET timestamp = timestamp - 3601")
        self.assertIn("being moved", (await self.ask("alice", "!stuck"))[1])

    async def test_account_requests_are_spaced_out(self):
        await self.register("alice")
        await self.ask("alice", "!stuck")
        await self.dispatch(message("alice", "relay", "!stuck", guild="community"))
        self.assertIn("wait", self.fluxer.messages[-1][1])
        self.assertEqual(len(self.backend.unstuck), 1)
