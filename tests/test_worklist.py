import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from mentions import build_mention  # noqa: E402
from worklist import rank_unresolved  # noqa: E402


def unresolved(key, *cands):
    return build_mention(key, list(cands), None)


class Rank(unittest.TestCase):
    def test_groups_case_and_whitespace_variants_and_sorts_by_count(self):
        ms = [
            unresolved("a", "AhJie Hokkien Mee"),
            unresolved("b", "ahjie  hokkien mee"),
            unresolved("c", "Ah Huat Hokkien Mee"),
            unresolved("d", "AhJie Hokkien Mee", "second candidate ignored"),
        ]
        out = rank_unresolved(ms, {})
        self.assertEqual([(i.name, i.post_count) for i in out],
                         [("AhJie Hokkien Mee", 3), ("Ah Huat Hokkien Mee", 1)])

    def test_folds_spacing_and_punctuation_variants_of_one_stall(self):
        ms = [
            unresolved("a", "AhJie Hokkien Mee"),
            unresolved("b", "Ah Jie Hokkien Mee"),
            unresolved("c", "Ah-Jie Hokkien Mee"),
            unresolved("d", "Ah Huat Hokkien Mee"),
        ]
        out = rank_unresolved(ms, {})
        self.assertEqual([i.post_count for i in out], [3, 1])
        self.assertIn(out[0].name, {"AhJie Hokkien Mee", "Ah Jie Hokkien Mee", "Ah-Jie Hokkien Mee"})

    def test_ignores_resolved_and_candidate_less_mentions(self):
        ms = [
            build_mention("r", ["x"], (1.0, 2.0, "x", "ADDR")),
            build_mention("n", [], None),
        ]
        self.assertEqual(rank_unresolved(ms, {}), [])

    def test_ties_are_broken_by_name_for_determinism(self):
        ms = [unresolved("a", "Bbb"), unresolved("b", "Aaa")]
        self.assertEqual([i.name for i in rank_unresolved(ms, {})], ["Aaa", "Bbb"])


if __name__ == "__main__":
    unittest.main()
