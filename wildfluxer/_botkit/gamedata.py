"""Game knowledge from your own WildStar client: names, quest givers, factions, start options.

The server never tells a client what a creature is called or which quests an NPC
gives: the client reads that from its own data files. A bot does the same. This
module reads a small knowledge file made from your client's tables with the
repository's offline extractors (tools/tbl_extractor):

    python3 -I tools/botkit/scripts/extract_gamedata.py \\
        --client-db <client data>/DB --lang <client data>/lang/en-US.bin --out botkit-data.json

Nothing here comes from the server.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

__all__ = ["GameData", "Quest", "Creation", "Faction", "Class", "Race", "disposition_of_level"]


class Faction:
    """The two player factions (Faction2 ids)."""

    DOMINION = 166
    EXILE = 167


class Class:
    WARRIOR = 1
    ENGINEER = 2
    ESPER = 3
    MEDIC = 4
    STALKER = 5
    SPELLSLINGER = 7


class Race:
    HUMAN = 1
    GRANOK = 3
    AURIN = 4
    DRAKEN = 5
    MECHARI = 12
    CHUA = 13
    MORDESH = 16


#: CharacterCreationStart values: 3 the Veteran start (level 3 on Nexus), 4 the New Player Experience.
START_VETERAN = 3
START_NOVICE = 4


def disposition_of_level(level: int) -> str:
    """A faction level (0..10) as the client groups it: 0-2 hostile, 3-7 neutral, 8-10 friendly."""
    if level <= 2:
        return "hostile"
    if level <= 7:
        return "neutral"
    return "friendly"


@dataclass(frozen=True)
class Quest:
    id: int
    title: str
    level: int
    """Quest2.conLevel, the level it is meant for."""
    required_level: int
    """Quest2.preq_level."""
    required_quests: tuple[int, ...]
    """Quest2.preq_quest0..2: quests to have completed first."""
    type: int
    prerequisite_id: int = 0
    """Quest2.prerequisiteId: a row of the client's Prerequisite table (not evaluated here; 0 for none)."""


@dataclass(frozen=True)
class Creation:
    """A CharacterCreation row: what ClientCharacterCreate's creation id stands for."""

    id: int
    class_id: int
    race_id: int
    sex: int
    faction_id: int
    start: int
    enabled: bool


class GameData:
    """Lookups over a knowledge file made by scripts/extract_gamedata.py."""

    def __init__(self, data: dict) -> None:
        self._creatures: dict[int, list] = {int(k): v for k, v in data["creatures"].items()}
        self._quests: dict[int, list] = {int(k): v for k, v in data["quests"].items()}
        self._parents: dict[int, int] = {int(k): v for k, v in data["factions"].items()}
        self._relations: dict[tuple[int, int], int] = {(a, b): lvl for a, b, lvl in data["relationships"]}
        self._spells: dict[int, str] = {int(k): v for k, v in data["spells"].items()}
        self.creations = [Creation(i, c, r, s, f, st, bool(e)) for i, c, r, s, f, st, e in data["creations"]]

    @classmethod
    def load(cls, path: str | Path) -> "GameData":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    # -- creatures ----------------------------------------------------------------------------------

    def creature_name(self, creature_id: int | None) -> str | None:
        row = self._creatures.get(creature_id or 0)
        return row[0] if row else None

    def creature_faction(self, creature_id: int) -> int | None:
        row = self._creatures.get(creature_id)
        return row[1] if row else None

    def quests_given(self, creature_id: int) -> list[int]:
        """The quests a creature offers (Creature2.questIdGiven00..24)."""
        row = self._creatures.get(creature_id)
        return list(row[2]) if row else []

    def quests_received(self, creature_id: int) -> list[int]:
        """The quests handed in to a creature (Creature2.questIdReceive00..)."""
        row = self._creatures.get(creature_id)
        return list(row[3]) if row else []

    # -- quests ----------------------------------------------------------------------------------------

    def quest(self, quest_id: int) -> Quest | None:
        row = self._quests.get(quest_id)
        if row is None:
            return None
        title, level, required_level, required, qtype, prerequisite = row
        return Quest(quest_id, title, level, required_level, tuple(required), qtype, prerequisite)

    def quest_title(self, quest_id: int) -> str | None:
        q = self.quest(quest_id)
        return q.title if q else None

    def offers(self, creature_id: int, level: int, completed: set[int], known: set[int] = frozenset()) -> list[Quest]:
        """The quests a creature gives that look open to a character: its level is high enough,
        the quests it needs are completed, and it is neither completed nor already in the log.
        Quests with a Prerequisite row (not evaluated here) come last; the server has the final
        word on those and on class, race and reputation."""
        out = []
        for qid in self.quests_given(creature_id):
            q = self.quest(qid)
            if q is None or qid in completed or qid in known:
                continue
            if q.required_level > level or any(r and r not in completed for r in q.required_quests):
                continue
            out.append(q)
        return sorted(out, key=lambda q: q.prerequisite_id != 0)

    # -- factions ----------------------------------------------------------------------------------

    def _ancestors(self, faction: int) -> list[int]:
        chain, seen = [], set()
        while faction and faction not in seen:
            chain.append(faction)
            seen.add(faction)
            faction = self._parents.get(faction, 0)
        return chain

    def faction_level(self, own: int, target: int) -> int:
        """The client's faction level (0..10) of a unit of faction `own` towards faction `target`,
        without reputation: the first Faction2Relationship row of `own` or an ancestor towards
        `target` or an ancestor (the target's ancestors outermost), else 10 for the same faction
        and 5 for any other (the client's CFactionTable::GetFactionLevel, as described in
        `BezgelorWorld.Faction`)."""
        mine = self._ancestors(own)
        for t in self._ancestors(target):
            for o in mine:
                if (o, t) in self._relations:
                    return self._relations[(o, t)]
        return 10 if own == target else 5

    def disposition(self, own: int, target: int) -> str:
        """"hostile", "neutral" or "friendly": how a unit of faction `own` sees faction `target`."""
        return disposition_of_level(self.faction_level(own, target))

    # -- characters and spells -------------------------------------------------------------------

    def creation_id(
        self, class_id: int, race_id: int, faction_id: int, *, sex: int = 0, start: int = START_VETERAN
    ) -> int | None:
        """The CharacterCreation row for a class, race, faction, sex and start, if the client has one."""
        for c in self.creations:
            if (c.class_id, c.race_id, c.faction_id, c.sex, c.start) == (class_id, race_id, faction_id, sex, start) and c.enabled:
                return c.id
        return None

    def spell_name(self, spell4_base_id: int) -> str | None:
        return self._spells.get(spell4_base_id)
