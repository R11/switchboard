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

    def test_the_sims_field_rate_is_the_saturns_measured_one(self):
        """#20 S0FF11EF: both consoles' field clocks run a steady ~1,916 ppm slow of the nominal 59.94 Hz (R11: real
        hardware); the console-to-console spread stays cfg.ppm."""
        from sim import session
        f = calib.load()["console"]["field_hz"]
        self.assertAlmostEqual(session.FIELD_HZ, f["value"], places=3)
        self.assertAlmostEqual(f["value"], 59.94 / (1 + f["ppm_slow"] * 1e-6), places=3)
        self.assertLess(session.FIELD_HZ, 59.84)

    def test_bs_fixed_15_rows_are_kept_with_their_labels(self):
        """R11 (05:17Z): B's 4-seat fixed-15 attempts 0 and 2 stay in the calibration, attempt 1 (289 missed, partly
        drop_bulk) is out."""
        rows = calib.load()["s5_fixed_15_B"]
        four = {r["attempt"]: r for r in rows if r["seats"] == 4}
        self.assertEqual(sorted(four), [0, 2])
        self.assertEqual(four[0]["stalls_net"], 974)
        self.assertFalse(four[2]["paired"])

    def test_its_scenario_runs_both_models(self):
        sc = calib.scenario(2)
        cfg = util.small(seats=2, watchers=0, minutes=1.0)
        for model in ("edge", "host+loop+pace"):
            r = run.run_one(sc, cfg, 1, model)
            self.assertEqual(r["W6_desyncs"], 0)


if __name__ == "__main__":
    unittest.main()
