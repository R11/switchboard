"""The S0FF11EF calibration profile loads, and its scenario runs without a desync."""

import unittest

from sim.tests import util
from sim import calib, run


class Calib(unittest.TestCase):
    def test_the_profile_loads_with_its_provenance(self):
        p = calib.load()
        self.assertEqual(p["name"], "0ff11ef")
        self.assertIn("S0FF11EF", p["provenance"]["session"])
        self.assertFalse(p["split"]["supported"])
        self.assertAlmostEqual(p["modem"]["A"]["rtt_ms"]["p50"], 121.6)
        self.assertAlmostEqual(p["modem"]["B"]["rtt_ms"]["p50"], 129.0)      # B's own A/A lines, measured
        self.assertIn("B0FF", p["provenance"]["source_B"])
        self.assertIn("variation_ms", p["split"])

    def test_its_scenario_runs_both_models(self):
        sc = calib.scenario(2)
        cfg = util.small(seats=2, watchers=0, minutes=1.0)
        for model in ("edge", "host+loop+pace"):
            r = run.run_one(sc, cfg, 1, model)
            self.assertEqual(r["W6_desyncs"], 0)


if __name__ == "__main__":
    unittest.main()
