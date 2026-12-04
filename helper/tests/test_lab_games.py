#!/usr/bin/env python3
"""Lab mode's game steps (S6/S7, lab_game.py) end to end: two real helpers linked, each with a fake console
(fake_front.Console: the fake linktest disc, then its front, the game disc in lockstep, and back) under one virtual
clock. The recorded inputs are lsrec files made here (the real S6/S7 recordings are not in the repo).
python3 -m unittest -v test_lab_games"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_lab_mode as tl  # noqa: E402

sb, lw, ls = tl.sb, tl.lw, tl.ls
import fake_front  # noqa: E402
import lab_seats  # noqa: E402

SES = tl.SES
WH4 = int(tl.PIN["SBWH4"]["match_id"], 16)
BOMB = int(tl.PIN["SBBOMB"]["match_id"], 16)


def rows(n, salt=0):
    return [bytes([(f // 3 + salt) & 0x3F, (f // 5 + 2 * salt) & 0x3F]) for f in range(n)]


def write_rec(path, data, seats=2, width=1):
    w = sb.LsRecorder(path, seats, width)
    for f, r in enumerate(data):
        w.add(f, r)
    w.close()


def ident():
    return ls.Step("S0 IDENT", 0, lw.P_IDENT)


def game(sstep, disc, rec, stop, budget=120):
    return ls.Step("S%d EXIT to %s" % (sstep, disc), sstep, lw.P_EXIT, dict(why=sstep), budget=budget,
                   expect_drop=True, retry="end", meta=dict(sync=True, game=disc, rec=rec, stop=stop))


def line(name, sstep, fields=240):
    return ls.Step(name, sstep, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=fields, stamped=1), budget=30,
                   meta=dict(sync=True))


class Bench(tl.Bench):
    """A helper with lockstep (as main() gives it) and a named player, and the fake console."""

    def __init__(self, tmp, clock, name, player, links, console=None, **kw):
        d = os.path.join(tmp, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "player.txt"), "w") as f:
            f.write(player + "\n")
        links.ls = sb.Lockstep(links, None)
        super().__init__(tmp, clock, name=name, links=links, **kw)
        self.client.close()
        self.client = fake_front.Console(self.srv.addr[1], clock, cfg=kw.get("cfg") or tl.disc_cfg(), sb=sb,
                                         console=console)
        self.disc = self.client.disc

    def games(self):
        return self.events("game")


class Games(tl.LabCase):
    def pair(self, plan, recs, ca=None, cb=None, **opt):
        self.recs = os.path.join(self.tmp, "recordings")
        os.makedirs(self.recs, exist_ok=True)
        for rid, data in recs.items():
            write_rec(os.path.join(self.recs, rid + ".lsrec"), data)
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        la.set_local(name="ALICE", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        a = Bench(self.tmp, self.clock, "A", "ALICE", la, console=ca, plan=plan(), role="A", recordings=self.recs,
                  **opt)
        b = Bench(self.tmp, self.clock, "B", "BOB", lb, console=cb, plan=plan(), role="B", recordings=self.recs,
                  **opt)
        self.benches += [a, b]
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.run_until(lambda: a.lab.peer() is not None and b.lab.peer() is not None, 10, dt=0.01)
        self.assertIsNotNone(a.lab.peer())
        return a, b

    def both_end(self, a, b, secs):
        ok = self.run_until(lambda: tl.ended(a)() and tl.ended(b)(), secs, dt=0.005)
        self.assertTrue(ok, (a.outcomes(), b.outcomes(), a.games()[-5:], b.games()[-5:]))

    def test_s5_s6_s7_s8_in_order_with_the_session_kept(self):
        wh, bomb = rows(400), rows(250, salt=9)

        def plan():
            return [ident(), lab_seats.seat_step(None, SES, "good", 600),
                    game(6, "SBWH4", "WH", 300), game(7, "SBBOMB", "BOMB", None),
                    line("S8 A/A line", 8), ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        a, b = self.pair(plan, {"WH": wh, "BOMB": bomb})
        self.both_end(a, b, 900)
        for x in (a, b):
            names = [(n, o) for n, _, o in x.outcomes()]
            self.assertEqual(names, [("S0 IDENT", "done"), ("S5 seats good", "done"), ("S6 EXIT to SBWH4", "done"),
                                     ("S0 IDENT again", "done"), ("S7 EXIT to SBBOMB", "done"),
                                     ("S0 IDENT again", "done"), ("S8 A/A line", "done"), ("S8 END", "done")],
                             x.outcomes())
            c = x.client
            self.assertEqual([g for _, g in c.loads], [WH4, sb.LT_MATCH, BOMB, sb.LT_MATCH])
            self.assertEqual([m for m, _ in c.loads], ["front", "game", "front", "game"])
            g6, g7 = c.games
            self.assertEqual((g6["game"], g6["reset_at_run"]), (WH4, 300))
            self.assertEqual(g6["bundles"], wh[:300])             # every seat played the recording, frame for frame
            self.assertEqual((g7["game"], g7["reset_at_run"]), (BOMB, 250))
            self.assertEqual(g7["bundles"], bomb)
            # the disc came back three times (two games) and every lab message carried the one session
            self.assertEqual(c.disc.calls, 3)
            self.assertEqual(c.disc.session, SES)
            sessions = {e["session"] for e in x.events() if e.get("ev") == "step"}
            self.assertEqual(sessions, {"%07X" % SES})
            for r in x.lab.session.history:
                if r.step.probe == lw.P_EXIT:
                    self.assertEqual(r.helper["game"]["stopped_at"], r.helper["game"]["planned"])
        # the host stopped both on one frame through the switch end
        stops = [e for e in a.games() if e["ev"] == "stop"]
        self.assertEqual([(e["step"], e["frame"]) for e in stops], [("S6 EXIT to SBWH4", 300),
                                                                    ("S7 EXIT to SBBOMB", 250)])
        self.assertEqual([e["why"] for e in stops], ["the stop frame", "the recording's end"])
        self.assertFalse([e for e in b.games() if e["ev"] == "stop"])
        for step in ("S6", "S7"):                  # the host logs its console's hashes and compares the seats'
            f = [n for n in os.listdir(a.lab.log.dir) if n.startswith(step + ".hashes.")]
            self.assertEqual(len(f), 1, f)
            with open(os.path.join(a.lab.log.dir, f[0])) as fh:
                self.assertGreater(len(fh.read().split()), 20)
        ends = [e for e in a.games() if e["ev"] == "ended"]
        self.assertTrue(all("desyncs 0" in e["summary"] for e in ends), ends)
        cfg = json.load(open(os.path.join(a.lab.log.dir, "S6.session.json")))
        self.assertEqual((cfg["seats"], cfg["replay"]), (["ALICE", "BOB"], os.path.join(self.recs, "WH.lsrec")))
        self.assertNotIn("replay", json.load(open(os.path.join(b.lab.log.dir, "S6.session.json"))))
        for x in (a, b):                                    # the lockstep's own session file is back
            self.assertIsNone(x.srv.helper.links.ls.path)
            self.assertIsNone(x.srv.helper.links.ls.cfg)

    def test_the_stop_frame_is_honoured_on_both_consoles(self):
        data = rows(600)
        a, b = self.pair(lambda: [ident(), game(6, "SBWH4", "WH", 157)], {"WH": data},
                         cb=dict(lag_s=0.01))           # B runs slower: A waits for it, both stop at 157
        self.both_end(a, b, 300)
        for x in (a, b):
            g = x.client.games[0]
            self.assertEqual(g["reset_at_run"], 157)
            self.assertEqual(len(g["bundles"]), 157)
            self.assertEqual(g["bundles"], data[:157])
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"])
        hold = open(os.path.join(a.lab.log.dir, "S6.session.json.hold")).read().split()
        self.assertEqual(hold, ["157"])

    def test_a_front_that_does_not_come_back_is_logged_and_retried_at_the_end(self):
        def plan():
            return [ident(), game(6, "SBWH4", "WH", 120, budget=60), line("S7 A/A line", 7),
                    ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        a, b = self.pair(plan, {"WH": rows(300)}, ca=dict(front_s=(95.0, 3.0)))
        self.both_end(a, b, 900)
        for x in (a, b):
            got = [(n, at, o) for n, at, o in x.outcomes() if not n.startswith("S0")]
            self.assertEqual(got, [("S6 EXIT to SBWH4", 0, "failed"), ("S7 A/A line", 0, "done"),
                                   ("S6 EXIT to SBWH4", 1, "done"), ("S8 END", 0, "done")], x.outcomes())
            first = next(r for r in x.lab.session.history if r.step.probe == lw.P_EXIT)
            self.assertIn("did not", first.why)
            self.assertIsNone(first.helper["game"]["sid"])
            self.assertEqual(x.client.games[-1]["reset_at_run"], 120)
        # where it was stuck is logged: A waiting for its front, B in its game waiting for A
        ta = [e for e in a.games() if e["ev"] == "timeout"]
        tb = [e for e in b.games() if e["ev"] == "timeout"]
        self.assertEqual([e["phase"] for e in ta], ["front"])
        self.assertEqual([e["phase"] for e in tb], ["game"])
        # the late front and B's waiting game disc were both sent back to linktest
        self.assertEqual([g for _, g in a.client.loads][:1], [sb.LT_MATCH])
        self.assertIn(("game", sb.LT_MATCH), b.client.loads)

    def test_a_recording_that_ends_early_stops_both_at_its_end_and_is_not_repeated(self):
        data = rows(140)
        a, b = self.pair(lambda: [ident(), game(6, "SBWH4", "WH", 300)], {"WH": data})
        self.both_end(a, b, 300)
        for x in (a, b):
            g = x.client.games[0]
            self.assertEqual(g["reset_at_run"], 140)
            self.assertEqual(g["bundles"], data)
            ex = [r for r in x.lab.session.history if r.step.probe == lw.P_EXIT]
            self.assertEqual([(r.attempt, r.outcome) for r in ex], [(0, "incomplete")])
            self.assertIn("recording ends at frame 140, before the stop frame 300", ex[0].why)
        short = [e for e in a.games() if e["ev"] == "recording_short"]
        self.assertEqual(len(short), 1)
        self.assertEqual([e["why"] for e in a.games() if e["ev"] == "stop"], ["the recording's end"])

    def test_no_recording_skips_the_game_on_both_and_sends_no_exit(self):
        a, b = self.pair(lambda: [ident(), game(6, "SBWH4", "NOPE", 100)], {})
        self.both_end(a, b, 120)
        for x in (a, b):
            self.assertEqual([(n, o) for n, _, o in x.outcomes()], [("S0 IDENT", "done"),
                                                                    ("S6 EXIT to SBWH4", "skipped")])
            self.assertEqual(x.client.exits, 0)
        self.assertIn("no recording NOPE", a.lab.session.history[1].why)


class Alone(tl.LabCase):
    def test_a_game_step_with_no_lab_peer_is_skipped(self):
        links = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        b = Bench(self.tmp, self.clock, "A", "ALICE", links, plan=[ident(), game(6, "SBWH4", "WH", 100)])
        self.benches.append(b)
        self.assertTrue(self.run_until(tl.ended(b), 60), b.outcomes())
        self.assertEqual([o for _, _, o in b.outcomes()], ["done", "skipped"])
        self.assertIn("no lab peer", b.lab.session.history[1].why)


if __name__ == "__main__":
    unittest.main()
