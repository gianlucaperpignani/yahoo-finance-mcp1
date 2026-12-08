import unittest
from unittest.mock import patch

import server
from universe import UNIVERSE_US, filtered_level_a, universe_stats


class UniverseLifecycleTests(unittest.TestCase):
    def test_us_current_scan_keeps_historical_keys_only_in_original_membership(self):
        us = filtered_level_a("US")
        self.assertIn("PSKY", UNIVERSE_US)
        self.assertIn("WBD", UNIVERSE_US)
        self.assertTrue({"PSKY", "WBD", "KVUE", "TECH", "UTZ", "AES"}.isdisjoint(us))
        self.assertEqual(us.count("SKYD"), 1)
        self.assertEqual(universe_stats()["us"], 576)
        self.assertEqual(universe_stats()["eu"], 210)

    def test_retired_extra_does_not_consume_warmer_budget(self):
        with patch.object(server, "_EXTRA", {"UTZ", "PSKY", "AAPL", "SKYD"}):
            warm = server._warm_list()
        self.assertTrue({"UTZ", "PSKY"}.isdisjoint(warm))
        self.assertIn("AAPL", warm)
        self.assertEqual(warm.count("SKYD"), 1)
