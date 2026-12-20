import unittest

from wildfluxer._botkit import opcodes as op
from wildfluxer._botkit import server_messages as sm
from wildfluxer._botkit.bitstream import BitWriter
from wildfluxer._botkit.state import World
from wildfluxer._botkit import events as ev


def guild_data(w: BitWriter, guild_id: int, name: str, guild_type: int, active_perks: int = 0) -> None:
    """Mirrors BezgelorProtocol.Packets.World.Guild.guild_data/2."""
    w.u64(guild_id).wstring(name).u32(0).bits(guild_type, 4)
    for i in range(10):
        w.wstring(f"Rank {i}" if i < 3 else "").u32(0).u64(0).u64(0).u64(0)
    for _ in range(3 * 4):
        w.bits(0, 14)
    w.u32(3).u32(1).u32(0).u32(0).u64(1234).u32(0).u32(0)
    for _ in range(10):
        w.wstring("")
    w.u64(0).u64(0)
    w.u32(active_perks)
    for _ in range(active_perks):
        w.bits(7, 14).f32(1.5)
    w.wstring("Welcome!").wstring("About us").bits(0, 3)
    for _ in range(6):
        w.u32(0)
    w.f32(10.0)


class GuildMessagesTest(unittest.TestCase):
    def test_guild_init_decodes_every_guild(self) -> None:
        w = BitWriter().u32(2).u32(0)
        guild_data(w, 42, "Dominion Crew", 1, active_perks=2)
        guild_data(w, 5, "Some Circle", 2)
        w.u32(0xDEAD)  # member and withdraw data the decoder does not read

        message = sm.decode(op.ServerGuildInit, w.to_bytes())

        self.assertEqual(message.guilds, [
            sm.GuildInfo(42, "Dominion Crew", 1),
            sm.GuildInfo(5, "Some Circle", 2),
        ])
        world = World()
        events = world.apply(message)
        self.assertEqual(set(world.guilds), {42, 5})
        self.assertIn(ev.GuildJoined(42, "Dominion Crew", 1), events)

    def test_guild_join_decodes_guild(self) -> None:
        w = BitWriter()
        guild_data(w, 77, "New Guild", 1)
        message = sm.decode(op.ServerGuildJoin, w.to_bytes())
        self.assertEqual(message.guild, sm.GuildInfo(77, "New Guild", 1))


if __name__ == "__main__":
    unittest.main()
