import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from geocoding import geocode_candidates  # noqa: E402


class Fakes:
    """Stand-ins for the two geocoders that record every query made."""

    def __init__(self, onemap=None, nominatim=None):
        self._onemap = onemap or {}
        self._nominatim = nominatim or {}
        self.calls = []

    def onemap(self, query, token):
        self.calls.append(("onemap", query))
        return self._onemap.get(query)

    def nominatim(self, query):
        self.calls.append(("nominatim", query))
        return self._nominatim.get(query)


def run(candidates, fakes, cache=None):
    return geocode_candidates(
        candidates, "tok", {} if cache is None else cache,
        onemap=fakes.onemap, nominatim=fakes.nominatim, sleep=lambda s: None,
    )


# addresses contain a food keyword so is_food_venue() accepts them
A = (1.30, 103.80, "ALPHA MARKET AND FOOD CENTRE")
B = (1.40, 103.90, "BETA MARKET AND FOOD CENTRE")


class Basics(unittest.TestCase):
    def test_returns_the_matching_candidate_not_the_query_variation(self):
        f = Fakes(onemap={"Alpha Hokkien Mee": A})
        self.assertEqual(run(["Alpha Hokkien Mee"], f), (A[0], A[1], "Alpha Hokkien Mee", A[2]))

    def test_nothing_found_returns_none_and_caches_the_misses(self):
        cache = {}
        self.assertIsNone(run(["Alpha Hokkien Mee"], Fakes(), cache))
        self.assertIn("onemap:alpha hokkien mee", cache)
        self.assertIsNone(cache["onemap:alpha hokkien mee"])

    def test_cached_answers_make_no_network_calls(self):
        cache = {"onemap:alpha hokkien mee": {"lat": 1.3, "lng": 103.8, "address": A[2]}}
        f = Fakes()
        self.assertIsNotNone(run(["Alpha Hokkien Mee"], f, cache))
        self.assertEqual(f.calls, [])

    def test_non_food_results_are_rejected_and_cached_as_misses(self):
        school = (1.3, 103.8, "ALPHA PRIMARY SCHOOL")
        cache = {}
        self.assertIsNone(run(["Alpha Hokkien Mee"], Fakes(onemap={"Alpha Hokkien Mee": school}), cache))
        self.assertIsNone(cache["onemap:alpha hokkien mee"])


class ProviderOrder(unittest.TestCase):
    """Candidate 1 resolves only on Nominatim; candidate 2 resolves on OneMap."""

    def setUp(self):
        self.f = Fakes(
            onemap={"Beta Hokkien Mee": B},
            nominatim={"Alpha Hokkien Mee": A},
        )
        self.candidates = ["Alpha Hokkien Mee", "Beta Hokkien Mee"]

    def test_CURRENT_BEHAVIOUR_every_candidate_is_tried_on_onemap_first(self):
        # Documents today's two-phase order, including its flaw: the *later*
        # candidate wins because OneMap is exhausted before Nominatim starts.
        got = run(self.candidates, self.f)
        self.assertEqual(got[2], "Beta Hokkien Mee")


if __name__ == "__main__":
    unittest.main()


class Tiered(unittest.TestCase):
    """Explicit candidates are fully tried (both geocoders) before any
    inferred guess is, so a guess can never beat explicit data."""

    def setUp(self):
        self.f = Fakes(
            onemap={"Beta Hokkien Mee": B},         # the guess resolves on OneMap
            nominatim={"Alpha Hokkien Mee": A},     # explicit resolves only on the fallback
        )

    def test_explicit_wins_even_when_only_the_guess_resolves_on_onemap(self):
        from geocoding import geocode_tiers

        got = geocode_tiers(
            (["Alpha Hokkien Mee"], ["Beta Hokkien Mee"]), "tok", {},
            onemap=self.f.onemap, nominatim=self.f.nominatim, sleep=lambda s: None,
        )
        self.assertEqual(got[2], "Alpha Hokkien Mee")

    def test_guess_is_used_when_explicit_candidates_fail(self):
        from geocoding import geocode_tiers

        got = geocode_tiers(
            (["Nowhere Hokkien Mee"], ["Beta Hokkien Mee"]), "tok", {},
            onemap=self.f.onemap, nominatim=self.f.nominatim, sleep=lambda s: None,
        )
        self.assertEqual(got[2], "Beta Hokkien Mee")

    def test_no_candidates_in_either_tier_returns_none(self):
        from geocoding import geocode_tiers

        self.assertIsNone(geocode_tiers(([], []), "tok", {}, onemap=self.f.onemap,
                                        nominatim=self.f.nominatim, sleep=lambda s: None))
