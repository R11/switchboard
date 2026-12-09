#!/usr/bin/env python3
"""rig/tonight_sheet.py on the fixture logs in rig/fixtures/tonight/.  /usr/bin/python3 -m unittest rig.test_tonight_sheet
(or python3 rig/test_tonight_sheet.py)"""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "helper"))
import tonight_sheet as ts  # noqa: E402

FIX = HERE / "fixtures" / "tonight"


def read(name):
    return (FIX / name).read_text().splitlines()


class Sheet(unittest.TestCase):
    def rows(self, **kw):
        args = dict(helper=read("helper.journal"), switch=read("switch.journal"), wrapper=read("out.jsonl"),
                    mac=read("mac.log"), names={})
        args.update(kw)
        return ts.sheet(**args).split("\n\n")[0].splitlines()

    def test_one_row_per_session_and_per_launch_that_hung_up(self):
        rows = self.rows()
        self.assertEqual(len(rows), 5)
        wh, mac, hung, bomb = rows[1:]
        self.assertIn("ec_off [NONE 26400/26400]", wh)
        self.assertIn("WINTER HEAT 4P(wh) 5 182ms", wh)          # the delay after the helper's own change
        self.assertIn("own - peer 11/12/12 p/min 0.36 presses 4/4 noreact 1", wh)
        self.assertIn("launch reattached 6.3s / return reattached 4.1s", wh)
        self.assertIn("mac 4ACE252D: delay 5, own 8/10/10 peer -", mac)
        self.assertIn("v32b [LAPM 14400/14400]", hung)
        self.assertIn("SATURN BOMBERMAN launch hung up 60.0s, no session", hung)
        self.assertIn("v32b [no stats]", bomb)
        self.assertIn("probe: none (no PROBE=1 hook)", bomb)
        self.assertIn("return call ended 0.9s", bomb)

    def test_a_journal_that_disagrees_with_the_wrapper_is_shown(self):
        sw = ["1796849000.0 dreampi sb-play-modem[1]: modem setting v32b (wrapper started for 21600 s)"]
        self.assertIn("ec_off(journal v32b!)", self.rows(switch=sw)[1])

    def test_without_the_wrapper_record_only_the_journal_speaks(self):
        rows = self.rows(wrapper=[])
        self.assertIn("ec_off [no wrapper answer]", rows[1])
        self.assertIn("v32b [no wrapper answer]", rows[4])

    def test_each_answered_call_gets_a_line_with_what_it_trained(self):
        ev = [dict(ev="answered", setup="v34", connect=True, t=100.0,
                   lines=["+MCR: V32B", "+MRR: 14400", "CONNECT 14400"]),
              dict(ev="stats", cmd="AT&V1", t=150.0, lines=["HIGHEST TX rate............. 14400 BPS",
                                                             "HIGHEST RX rate............. 14400 BPS",
                                                             "PROTOCOL.................... LAPM",
                                                             "COMPRESSION................. V42Bis"]),
              dict(ev="stats", cmd="AT+MS?", t=150.1, lines=["+MS: V34,1,300,33600,300,33600"]),
              dict(ev="answered", setup="v34_only", connect=False, t=200.0, lines=["NO CARRIER"])]
        c = ts.calls(ev)
        self.assertEqual(len(c), 2)
        self.assertRegex(c[0], r"v34 +CONNECT 14400 +V32B 14400 +LAPM/V42Bis 14400/14400 \+MS: V34,1,")
        self.assertRegex(c[1], r"v34_only +no CONNECT +\(no \+MCR\) +\?/\? \?/\?")
        self.assertEqual(ts.line_of(ev, 105.0), ("v34", True, "LAPM ?/? V32B 14400"))
        self.assertIn("calls    setting", ts.sheet([], wrapper=[json.dumps(e) for e in ev]))

    def test_the_helpers_own_summary_line_is_read(self):
        import sbhelper
        p = sbhelper.LagProbe("wh", 2)
        p.R = [F + 6 + (k % 3) for k, (F, _, _) in enumerate(p.presses)]
        p.done = [True] * len(p.presses)
        line = "1796850200.0 dreampi python3[1]: x sbhelper INFO lag probe summary %s" % json.dumps(
            p.summary(1), sort_keys=True)
        begin = "1796850100.0 dreampi python3[1]: x sbhelper INFO lockstep 0000ABCD: seat 2 of 2, delay 4, game " \
                "5AD43FB7, 2-byte pads; host d526a396; START waits for our Saturn's POLL"
        r = ts.sessions([begin, line])[0]
        self.assertEqual((r["probe"]["peer"]["median"], r["probe"]["presses"]), (7, len(p.presses)))
        self.assertIn("SBWH4(wh)", ts.sheet([begin, line]))     # games.json's match_id when no LOADING line


if __name__ == "__main__":
    unittest.main()
