import unittest
from types import SimpleNamespace

from wildfluxer.main import choose_character


class ChooseCharacterTest(unittest.TestCase):
    characters = [SimpleNamespace(name="WildFluxer"), SimpleNamespace(name="RelayBot")]

    def test_first_character_by_default(self) -> None:
        self.assertIs(choose_character(self.characters, None), self.characters[0])

    def test_named_character_any_case(self) -> None:
        self.assertIs(choose_character(self.characters, "relaybot"), self.characters[1])

    def test_missing_character_names_the_choices(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "WildFluxer, RelayBot"):
            choose_character(self.characters, "Nobody")
        with self.assertRaisesRegex(RuntimeError, "no characters"):
            choose_character([], None)


if __name__ == "__main__":
    unittest.main()
