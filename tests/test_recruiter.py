import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from wildfluxer._botkit import client_messages as cm
from wildfluxer._botkit import events as ev
from wildfluxer._botkit import opcodes as op
from wildfluxer._botkit import server_messages as sm
from wildfluxer._botkit.bitstream import BitReader, BitWriter
from wildfluxer._botkit.state import World
from wildfluxer import recruiter as rc


def who_answer(names, result=0):
    return SimpleNamespace(players=[SimpleNamespace(name=n) for n in names], result=result)


class FakeBot:
    def __init__(self, online, results, guilds=None):
        self.world = SimpleNamespace(guilds=guilds if guilds is not None else {2: sm.GuildInfo(2, "Night Watch", 1)})
        self.online = online
        self.results = results
        self.invited = []
        self.who_calls = []

    async def who(self, level_min=1, level_max=100, timeout=10.0):
        self.who_calls.append((level_min, level_max))
        return who_answer(self.online if level_min == 1 else [])

    async def guild_invite(self, guild_id, name, timeout=5.0):
        self.invited.append((guild_id, name))
        return self.results.get(name)


class RecruiterTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "invites.sqlite3"
        self.now = 1_000_000.0
        sleep = asyncio.sleep

        async def no_sleep(_):
            await sleep(0)
        rc.asyncio.sleep = no_sleep
        self.addCleanup(setattr, rc.asyncio, "sleep", sleep)

    def recruiter(self, bot):
        return rc.GuildRecruiter(bot, "night watch", self.db, relay_character_name="RelayBot", clock=lambda: self.now)

    async def test_invites_guildless_players_once(self):
        bot = FakeBot(
            ["Newbie", "RelayBot", "Member", "Other", "Busy"],
            {"Newbie": rc.INVITE_SENT, "Member": rc.ALREADY_A_MEMBER, "Other": rc.IN_ANOTHER_GUILD, "Busy": rc.HAS_PENDING_INVITE},
        )
        await self.recruiter(bot).sweep()
        self.assertEqual([n for _, n in bot.invited], ["Newbie", "Member", "Other", "Busy"])
        self.assertTrue(all(g == 2 for g, _ in bot.invited))
        self.assertEqual(len(bot.who_calls), len(rc.LEVEL_BANDS))

        bot.invited.clear()
        await self.recruiter(bot).sweep()
        self.assertEqual([n for _, n in bot.invited], ["Busy"])

        self.now += rc.DAY + 1
        bot.invited.clear()
        await self.recruiter(bot).sweep()
        self.assertEqual([n for _, n in bot.invited], ["Member", "Other", "Busy"])

    async def test_stops_without_permission(self):
        bot = FakeBot(["A", "B"], {"A": rc.NO_PERMISSION, "B": rc.INVITE_SENT})
        await self.recruiter(bot).sweep()
        self.assertEqual([n for _, n in bot.invited], ["A"])
        bot.invited.clear()
        bot.results["A"] = rc.INVITE_SENT
        await self.recruiter(bot).sweep()
        self.assertEqual([n for _, n in bot.invited], ["A", "B"])

    async def test_nothing_happens_outside_the_guild(self):
        bot = FakeBot(["A"], {"A": rc.INVITE_SENT}, guilds={1: sm.GuildInfo(1, "Night Watch", 2)})
        await self.recruiter(bot).sweep()
        self.assertEqual(bot.invited, [])
        self.assertEqual(bot.who_calls, [])


class GuildProtocolTest(unittest.TestCase):
    def test_who_request_layout(self):
        opcode, payload = cm.who_levels(11, 21)
        self.assertEqual(opcode, op.ClientWhoRequest)
        r = BitReader(payload)
        self.assertEqual((r.u32(), r.bits(4), r.u32(), r.u32(), r.u32()), (1, 0, 11, 21, 0))

    def test_guild_invite_layout(self):
        opcode, payload = cm.guild_operation(2, cm.GuildOperation.MEMBER_INVITE, "Newbie")
        self.assertEqual(opcode, op.ClientGuildOperation)
        r = BitReader(payload)
        self.assertEqual((r.bits(14), r.u64(), r.u32(), r.u64(), r.wstring(), r.bits(6)), (0, 2, 0, 0, "Newbie", 8))

    def test_who_response_and_guild_messages_decode(self):
        w = BitWriter().u32(1).wstring("Newbie").wstring("").u32(7)
        w.bits(1, 5).bits(1, 5).bits(0, 2).bits(166, 14).bits(2, 3).bits(1234, 15).bits(0, 2)
        answer = sm.decode(op.ServerWhoResponse, w.to_bytes())
        self.assertEqual(answer.result, 0)
        self.assertEqual((answer.players[0].name, answer.players[0].level, answer.players[0].faction), ("Newbie", 7, 166))

        result = sm.decode(op.ServerGuildResult, BitWriter().bits(1, 14).u64(2).u32(0).wstring("Newbie").bits(117, 8).to_bytes())
        self.assertEqual(result, sm.ServerGuildResult(2, 0, "Newbie", 117))

        world = World()
        world.guilds[2] = sm.GuildInfo(2, "Night Watch", 1)
        self.assertEqual(world.apply(result), [ev.GuildResult(2, "Newbie", 117)])
        removed = sm.decode(op.ServerGuildRemove, BitWriter().bits(1, 14).u64(2).to_bytes())
        self.assertEqual(world.apply(removed), [ev.GuildLeft(2)])
        self.assertEqual(world.guilds, {})


if __name__ == "__main__":
    unittest.main()
