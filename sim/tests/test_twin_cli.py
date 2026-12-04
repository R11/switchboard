#!/usr/bin/env python3
"""sim/twin.py and the command line.
  python3 -m unittest -v sim.tests.test_twin_cli"""

import contextlib
import io
import json
import os
import tempfile
import unittest

from sim.tests import util
from sim import __main__ as cli
from sim import lines, run, scenarios, twin


class Twin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sim = run.run_one(scenarios.by_name("home-mix"), util.small(minutes=1.5), 1, "edge")

    def real_like_sim(self):
        out = {}
        for fid, (path, _, _) in twin.FIELDS.items():
            v = twin._get(self.sim, path)
            if v is not None:
                out[fid] = v
        return out

    def test_a_session_is_its_own_twin(self):
        res = twin.twin_check(self.sim, twin.RealSummary(self.real_like_sim()))
        self.assertTrue(res["ok"], twin.report(res))

    def test_a_deviation_is_reported(self):
        real = self.real_like_sim()
        real["W1_mean"] *= 2
        real["W6_desyncs"] = 1
        res = twin.twin_check(self.sim, twin.RealSummary(real))
        self.assertFalse(res["ok"])
        bad = {x["id"] for x in res["rows"] if not x["ok"]}
        self.assertEqual(bad, {"W1_mean", "W6_desyncs"})
        self.assertIn("DIFFERS", twin.report(res))

    def test_missing_fields_and_the_lab_stub(self):
        res = twin.twin_check(self.sim, twin.RealSummary({"W1_mean": self.sim["W1_down_bytes_per_field"]["mean"]}))
        self.assertTrue(res["ok"])
        self.assertIn("W2_stalls_per_h", res["missing"])
        with self.assertRaises(ValueError):
            twin.RealSummary({"W99": 1})
        with self.assertRaises(NotImplementedError):
            twin.RealSummary.from_lab("bundle.tar")


class Cli(unittest.TestCase):
    def test_matrix_writes_a_labelled_table_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            j, t = os.path.join(d, "m.json"), os.path.join(d, "m.md")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main(["matrix", "--seats", "2", "--watchers", "1", "--minutes", "1", "--seeds", "1",
                               "--scenarios", "all-good", "--json", j, "--table", t])
            self.assertEqual(rc, 0)
            with open(j) as f:
                doc = json.load(f)
            with open(t) as f:
                tab = f.read()
        self.assertEqual(doc["label"], "synthetic, not measured")
        self.assertEqual([a["variant"] for a in doc["aggregate"]], ["host", "edge", "edge@host"])
        self.assertIn("Synthetic, not measured", tab)

    def test_trace_and_twin_commands(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.csv")
            cli.main(["trace", "--modem", "home", "--minutes", "0.5", "--out", p])
            tr = lines.read_trace(p)
            self.assertEqual(tr.meta["leg"], "modem")
            self.assertEqual(tr.meta["rate_Bps"], lines.MODEM_RATE)
            q = os.path.join(d, "n.csv")
            cli.main(["trace", "--access", "wifi+cable@35", "--minutes", "0.5", "--out", q])
            self.assertEqual(lines.read_trace(q).meta["leg"], "internet")
            s, r = os.path.join(d, "s.json"), os.path.join(d, "r.json")
            sim = run.run_one(scenarios.by_name("all-good"), util.small(minutes=1), 1, "host")
            with open(s, "w") as f:
                json.dump(sim, f)
            with open(r, "w") as f:
                json.dump({"W6_desyncs": 0, "W1_mean": sim["W1_down_bytes_per_field"]["mean"]}, f)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["twin", "--sim", s, "--real", r]), 0)


if __name__ == "__main__":
    unittest.main()
