from __future__ import annotations

import unittest

from lexicon import is_synonym, metadata, synonyms


class LexiconTests(unittest.TestCase):
    def test_english_synonyms(self) -> None:
        values = synonyms("automobile")
        self.assertIn("car", values)
        self.assertIn("auto", values)
        self.assertTrue(is_synonym("automobile", "car"))

    def test_unknown_word(self) -> None:
        self.assertEqual(synonyms("unknownwordxyz"), [])

    def test_metadata(self) -> None:
        meta = metadata()
        self.assertEqual(meta["language"], "en")
        self.assertIn("WordNet", meta["source"])
        self.assertGreater(meta["words"], 1000)


if __name__ == "__main__":
    unittest.main()
