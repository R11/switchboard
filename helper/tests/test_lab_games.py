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
import lab_game  # noqa: E402
import lab_matrix  # noqa: E402
import lab_seats  # noqa: E402

SES = tl.SES
WH4 = int(tl.PIN["SBWH4"]["match_id"], 16)
BOMB = int(tl.PIN["SBBOMB"]["match_id"], 16)


def rows(n, salt=0):
    return [bytes([(f // 3 + salt) & 0x3F, (f // 5 + 2 * salt) & 0x3F]) for f in range(n)]


def write_rec(path, data, seats=2, width=1, seed=None):
    w = sb.LsRecorder(path, seats, width, seed=seed)
    for f, r in enumerate(data):
        w.add(f, r)
    w.close()


def ident():
    return ls.Step("S0 IDENT", 0, lw.P_IDENT)


def game(sstep, disc, rec, stop, budget=300, auto=False):
    m = dict(sync=True, game=disc, rec=rec, stop=stop)
    if auto:
        m["auto_budget"] = True
    return ls.Step("S%d EXIT to %s" % (sstep, disc), sstep, lw.P_EXIT, dict(why=sstep), budget=budget,
                   expect_drop=True, retry="end", meta=m)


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


def seat_b(plan):
    """B's plan: its S5 steps play seat 1, as in a lab (lab_matrix gives B's seat_step B's lab); with both consoles
    in seat 0 their rows differ, and the two helpers' cross-check fails the step."""
    out = []
    for st in plan:
        if st.probe == lw.P_SEAT:
            m = st.meta
            st = lab_seats.seat_step(tl.Lab_B, SES, m["profile"], st.params["fields"], seats=m["seats"], mode=m["mode"],
                                     delay=m["delay"] or lab_seats.DELAY, name=st.name)
        out.append(st)
    return out


class Games(tl.LabCase):
    def setUp(self):
        super().setUp()
        # a digest every 120 frames, not 600, logged as a helper logs them (INFO lines): these games are a few hundred
        # frames, and a replay with no digest both helpers made is "not checked" (R11's step 4 approval, F1)
        import logging
        old, sb.LS_DIGEST_EVERY = sb.LS_DIGEST_EVERY, 120
        self.addCleanup(setattr, sb, "LS_DIGEST_EVERY", old)
        self.addCleanup(sb.log.setLevel, sb.log.level)
        sb.log.setLevel(logging.INFO)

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
        b = Bench(self.tmp, self.clock, "B", "BOB", lb, console=cb, plan=seat_b(plan()), role="B", recordings=self.recs,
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
        # every console logs its own state hashes (R11's rerun, #20 11:32Z: B's session file named one and none
        # came, as only the host's lockstep opened it); the host also compares the seats'
        for x in (a, b):
            for step in ("S6", "S7"):
                f = [n for n in os.listdir(x.lab.log.dir) if n.startswith(step + ".hashes.")]
                self.assertEqual(len(f), 1, (x.lab.label, f))
                with open(os.path.join(x.lab.log.dir, f[0])) as fh:
                    self.assertGreater(len(fh.read().split()), 20, (x.lab.label, step))
        ends = [e for e in a.games() if e["ev"] == "ended"]
        self.assertTrue(all("desyncs 0" in e["summary"] for e in ends), ends)
        cfg = json.load(open(os.path.join(a.lab.log.dir, "S6.session.json")))
        self.assertEqual((cfg["seats"], cfg["replay"]), (["ALICE", "BOB"], os.path.join(self.recs, "WH.lsrec")))
        self.assertNotIn("replay", json.load(open(os.path.join(b.lab.log.dir, "S6.session.json"))))
        for x in (a, b):                                    # the lockstep's own session file is back
            self.assertIsNone(x.srv.helper.links.ls.path)
            self.assertIsNone(x.srv.helper.links.ls.cfg)

    def test_a_game_step_plays_with_the_recordings_seed_on_both_consoles(self):
        """Rehearsal 3: R11's SBWH4 replays had the recording's bundles, but each ran under its own session seed, so
        Winter Heat's slRandom (seeded with it, and folded into its state hash) made another game each time. The host
        takes the recording's seed ("# seed") into the plan; both helpers' session files name it; both consoles' START
        carries it."""
        data = rows(300)
        a, b = self.pair(lambda: [ident(), game(6, "SBWH4", "WH", None)], {})
        write_rec(os.path.join(self.recs, "WH.lsrec"), data, seed=0x0BADC0DE)
        self.both_end(a, b, 300)
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], x.outcomes())
            cfg = json.load(open(os.path.join(x.lab.log.dir, "S6.session.json")))
            self.assertEqual(cfg.get("seed"), "0BADC0DE")
            self.assertEqual(x.client.session_seeds, [0x0BADC0DE])

    def test_the_session_file_comes_after_the_game_discs_hello_and_the_replay_is_checked(self):
        """#20, 23:22Z (R11): a session file there at the game disc's HELLO sends it back to its menu, so it is
        published after that HELLO; step 4's Beetle pair: published at the first of the disc's two HELLOs, Winter Heat
        went back to Aether 2 s later ("LOADING the menu ... (returning)" after its MY_GAME), so it is published at
        the game disc's MY_GAME. The EXIT step is judged on the replay too: the host
        relay's checks (parts 0-2 at every run; part 3 only counted) and both helpers' bundle digests."""
        import logging
        level = sb.log.level
        sb.log.setLevel(logging.INFO)                       # as a helper runs: the lockstep's digests are INFO lines
        self.addCleanup(sb.log.setLevel, level)
        data = rows(700)                                    # past LS_DIGEST_EVERY: a bundle digest to compare
        a, b = self.pair(lambda: [ident(), game(6, "SBWH4", "WH", None)], {"WH": data})
        self.both_end(a, b, 400)
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], x.outcomes())
            ev = x.games()
            hello = next(i for i, e in enumerate(ev) if e["ev"] == "hello" and e["game"] == "%08X" % WH4)
            pub = [i for i, e in enumerate(ev) if e["ev"] == "session_file"]
            self.assertEqual([ev[i]["published"] for i in pub], [False, True])
            self.assertLess(pub[0], hello)
            self.assertGreater(pub[1], hello)
            hellos = [i for i, e in enumerate(ev) if e["ev"] == "hello" and e["game"] == "%08X" % WH4 and i < pub[1]]
            self.assertEqual(len(hellos), 2)                # after both of the game disc's HELLOs
            self.assertEqual(ev[pub[1] - 1]["ev"], "my_game")   # at its MY_GAME
            rep = x.lab.session.history[1].helper["game"]["replay"]
            self.assertTrue(rep["peer"] and rep["digests_compared"] >= 1 and not rep["digests_differ"], rep)
            self.assertEqual((rep["relay"]["desync"], rep["hints"]), (0, 0))

    def test_the_replay_check_fails_on_parts_0_to_2_and_digests_and_counts_part_3(self):
        import lab_game

        class Peer:
            name = "BOB"

        class Lab:
            label = "A"
            sent = []

            def peer(self):
                return Peer()

            def _peer_send(self, m):
                self.sent.append(m)
        g = lab_game.Games(Lab())
        digests = [[600, "aa"], [1200, "bb"]]
        for relay, theirs, want in (
                (dict(desync=0, hints=3, parts=True, text="", first=None), digests, []),
                (dict(desync=2, hints=0, parts=True, text="", first=48), digests, ["differed 2 times"]),
                (dict(desync=0, hints=0, parts=True, text="", first=None), [[600, "aa"], [1200, "cc"]],
                 ["differ from the lab peer's by frame 1200"])):
            g.rec = dict(sid=1, relay=relay, digests=digests)
            g.peer_replay = {"S6 EXIT to SBWH4": dict(digests=theirs)}
            problems, rep = g.replay_check("S6 EXIT to SBWH4")
            self.assertEqual(len(problems), len(want), problems)
            for p, w in zip(problems, want):
                self.assertIn(w, p)
            self.assertEqual(rep["hints"], relay["hints"])        # part 3 (cd): counted, never a failure
        g.peer_replay = {}
        self.assertIn("no replay record", g.replay_check("S6 EXIT to SBWH4")[0][0])
        # R11's step 4 approval, F1: no frame both helpers digested (an empty list, or a game that ended before the
        # first checkpoint) is a replay not checked, never a pass
        ok = dict(desync=0, hints=0, parts=True, text="", first=None)
        for mine, theirs in ((digests, []), ([], digests), ([[600, "aa"]], [[1200, "bb"]])):
            g.rec = dict(sid=1, relay=ok, digests=mine)
            g.peer_replay = {"S6 EXIT to SBWH4": dict(digests=theirs)}
            problems, rep = g.replay_check("S6 EXIT to SBWH4")
            self.assertEqual(rep["digests_compared"], 0)
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("replay not checked", problems[0])

    def test_a_recording_too_long_for_its_steps_budget_is_refused_before_the_exit(self):
        """Rehearsal 3: R11's SBBOMB recordings were full matches, 50,213 and 34,506 frames: 10-23 minutes at the
        pair's 36-60 fps, against S7's 360 s, so S7 could only time out. S7 plays a short recording (one 1:00 round,
        notes/lab-runbook.md); one that cannot play within the step's budget at GAME_FPS, with GAME_OVERHEAD_S for
        the front and the loads, is refused on both consoles before EXIT, saying so. A short one runs."""
        long_rec, short_rec = rows(20000), rows(3000, salt=4)
        a, b = self.pair(lambda: [ident(), game(7, "SBBOMB", "LONG", None, budget=360),
                                  game(7, "SBBOMB", "SHORT", None, budget=360)],
                         {"LONG": long_rec, "SHORT": short_rec})
        self.both_end(a, b, 600)
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "skipped", "done"], x.outcomes())
            self.assertEqual(x.client.exits, 1)
        why = a.lab.session.history[1].why
        self.assertIn("20000 frames", why)
        self.assertIn("record a short one", why)

    def test_every_exit_budget_covers_its_game_at_the_measured_rate_with_loads_and_return(self):
        """#20 (0FF11EF, A): S7 failed "the console did not call back" at 03:00:38, exactly its 360 s budget, while
        SBBOMB's replay of 9,127 bundles ran in lockstep at ~33 frames/s on the two Saturns (~273 s), after ~60 s of
        loads, with ~45 s of return and redial still to come. The full plan's EXIT budgets come from the recording's
        length at the game's rate, plus the loads and the return, never a fixed number."""
        measured = {"SBWH4": 30.0, "SBBOMB": 33.0}     # frames/s: WH is a 30 Hz game; SBBOMB on hardware (0FF11EF)
        loads_s, return_s = 60.0, 48.0                 # 0FF11EF S7: step 02:54:38 -> GO 02:55:38; END -> back 48 s
        frames = {"SBWH4": 7950, "SBBOMB": 9127}       # the pinned recordings' lengths
        exits = [s for s in lab_matrix.plan(None, "full", SES) if s.probe == lw.P_EXIT]
        self.assertEqual(len(exits), 2)
        for s in exits:
            g = s.meta["game"]
            hold = frames[g] if s.meta["stop"] is None else min(s.meta["stop"], frames[g])
            need = hold / measured[g] + loads_s + return_s
            self.assertTrue(s.meta.get("auto_budget"), s.name)
            self.assertGreaterEqual(lab_game.exit_budget(hold), need, s.name)
            self.assertLessEqual(lab_game.exit_budget(hold), lab_game.EXIT_BUDGET_MAX, s.name)

    def test_the_hosts_budget_from_the_recording_is_both_consoles_deadline(self):
        """The plan's budget is a floor; the host derives the step's own from its recording and sends it with the game
        plan, so B (which has no recording) waits as long as A."""
        def plan():
            return [ident(), game(6, "SBWH4", "WH", 120, budget=70, auto=True)]
        a, b = self.pair(plan, {"WH": rows(300)}, ca=dict(front_s=(95.0, 3.0)))
        self.both_end(a, b, 600)
        for x in (a, b):
            ex = [r for r in x.lab.session.history if r.step.probe == lw.P_EXIT]
            self.assertEqual([(r.attempt, r.outcome) for r in ex], [(0, "done")], x.outcomes())
            self.assertEqual(ex[0].helper["plan"]["budget"], lab_game.exit_budget(120))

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
            return [ident(), game(6, "SBWH4", "WH", 120, budget=150), line("S7 A/A line", 7),
                    ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        a, b = self.pair(plan, {"WH": rows(300)}, ca=dict(front_s=(200.0, 3.0)))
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


class Mister(Games):
    """R11's rehearsal pair (#20, 00:24Z): a MiSTer (no Satiator, no Aether: its helper reloads the core with each
    disc) beside a Satiator console under Aether."""

    def discs(self):
        """The release's three discs in a MiSTer's online folder (small fakes), and a games.json pinning their Track
        01 md5s; the Aether console's manifest lists the same discs."""
        import hashlib
        online = os.path.join(self.tmp, "online")
        games = json.loads(json.dumps(tl.GAMES))
        cues, shelf = {}, []
        for disc in ("SBLINK", "SBWH4", "SBBOMB"):
            d = os.path.join(online, disc)
            os.makedirs(d, exist_ok=True)
            data = (disc.encode() * 1000)[:2352 * 4]
            with open(os.path.join(d, disc + " (Track 01).bin"), "wb") as f:
                f.write(data)
            cue = os.path.join(d, disc + ".cue")
            with open(cue, "w") as f:
                f.write('FILE "%s (Track 01).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n' % disc)
            pin = next(x for x in games["discs"] if x["disc"] == disc)
            pin["track01_md5"] = hashlib.md5(data).hexdigest()
            gid = int(pin["match_id"], 16)
            cues[cue] = gid
            shelf.append(dict(id=gid, title=disc, cue=cue, mtime=0.0))
        path = os.path.join(self.tmp, "games.json")
        with open(path, "w") as f:
            json.dump(games, f)
        pin = {d["disc"]: d for d in games["discs"]}
        self.card = tl.disc_cfg(manifest=tl.fake.manifest(
            "aether", {d: (pin[d]["match_id"], pin[d]["track01_md5"]) for d in ("SBLINK", "SBWH4", "SBBOMB", "SBGH")},
            commit=games["switchboard"]["commit"]))
        return cues, shelf, path

    def mister_pair(self, plan, recs, mister="A", exit_redial_s=None):
        cues, games, path = self.discs()
        self.recs = os.path.join(self.tmp, "recordings")
        os.makedirs(self.recs, exist_ok=True)
        for rid, data in recs.items():
            write_rec(os.path.join(self.recs, rid + ".lsrec"), data)
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        la.set_local(name="ALICE", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        out = []
        for role, name, player, links in (("A", "A", "ALICE", la), ("B", "B", "BOB", lb)):
            m = role == mister
            x = Bench(self.tmp, self.clock, name, player, links, plan=plan() if role == "A" else seat_b(plan()),
                      role=role, recordings=self.recs,
                      games_json=path, cfg=tl.disc_cfg(satiator=False) if m else self.card)
            if m:
                x.client.close()
                x.client = fake_front.MisterConsole(x.srv.addr[1], self.clock, cfg=tl.disc_cfg(satiator=False),
                                                    sb=sb, cues=cues, exit_redial_s=exit_redial_s)
                x.disc = x.client.disc
                h = x.lab.helper
                h.shelf = sb.GameShelf(folders=[])
                h.shelf.games = list(games)
                h.launcher = fake_front.FakeLauncher(x.client)
            out.append(x)
        self.benches += out
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.run_until(lambda: out[0].lab.peer() is not None and out[1].lab.peer() is not None, 10, dt=0.01)
        return out

    def test_a_mister_and_an_aether_console_run_the_game_steps(self):
        wh, bomb = rows(400), rows(250, salt=9)

        def plan():
            return [ident(), lab_seats.seat_step(None, SES, "good", 600, seats=4, mode="fixed", delay=12),
                    game(6, "SBWH4", "WH", 300), game(7, "SBBOMB", "BOMB", None), line("S8 A/A line", 8),
                    ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        for mister in ("A", "B"):
            a, b = self.mister_pair(plan, {"WH": wh, "BOMB": bomb}, mister=mister)
            self.both_end(a, b, 900)
            m, o = (a, b) if mister == "A" else (b, a)
            for x in (a, b):
                self.assertEqual([(n, oc) for n, _, oc in x.outcomes()],
                                 [("S0 IDENT", "done"), ("S5 4 seats fixed 12", "done"), ("S6 EXIT to SBWH4", "done"),
                                  ("S0 IDENT again", "done"), ("S7 EXIT to SBBOMB", "done"),
                                  ("S0 IDENT again", "done"), ("S8 A/A line", "done"), ("S8 END", "done")],
                                 (mister, x.lab.label, x.outcomes()))
                g6, g7 = x.client.games
                self.assertEqual((g6["game"], g6["reset_at_run"] if x is o else len(g6["bundles"])), (WH4, 300))
                self.assertEqual(g6["bundles"], wh[:300])
                self.assertEqual(g7["bundles"], bomb)
            # the MiSTer: its core reloaded with each disc, never a T_LOAD; no front; the gate read its discs here
            self.assertEqual(m.client.reloads, [WH4, sb.LT_MATCH, BOMB, sb.LT_MATCH])
            self.assertEqual(m.client.loads, [])
            self.assertEqual(o.client.loads, [("front", WH4), ("game", sb.LT_MATCH), ("front", BOMB),
                                              ("game", sb.LT_MATCH)])
            gate = json.load(open(os.path.join(m.lab.log.dir, "gate.json")))
            self.assertTrue(gate["ok"], gate)
            self.assertEqual(gate["discs_from"], "files")
            self.assertEqual(sorted(gate["disc_files"]), ["SBBOMB", "SBLINK", "SBWH4"])
            self.assertFalse(m.disc.sd)                                     # no Satiator: no SD record, none needed
            # R11's rerun (#20, 11:32Z): lab.c waits for a GRANT after IDENT's and EXIT's ACK, a Satiator or none.
            # B's EXITs never left and its IDENTs after an EXIT never ended. Each IDENT gets a window (nothing is
            # written), each EXIT a GRANT with none
            wins = [(r.step.name, w["bytes"]) for r in m.lab.session.history for w in r.helper.get("sddone", [])]
            self.assertEqual(wins, [("S0 IDENT", 0), ("S0 IDENT again", 0), ("S0 IDENT again", 0)])
            self.assertTrue(all(c["ok"] for c in m.events("check")), m.events("check"))
            self.assertTrue(o.disc.sd)
            for x in self.benches:
                x.close()
            self.benches = []

    def test_a_misters_quick_redial_after_exit_does_not_end_the_game_step(self):
        """With no Satiator, B's EXIT GRANT has no window: linktest's exit_to_menu leaves, satiator_return fails and
        connect() dials again at once. The helper's core load waits LAUNCH_DELAY_S after the hang-up; a redial inside
        it is the old disc, about to be replaced: its HELLO does not cancel the load, its LT_GO does not judge the step
        (the game never started), and the game's load goes, once."""
        wh = rows(200)
        a, b = self.mister_pair(lambda: [ident(), game(6, "SBWH4", "WH", None)], {"WH": wh}, mister="B",
                                exit_redial_s=0.1)
        self.both_end(a, b, 300)
        for x in (a, b):
            self.assertEqual([(n, oc) for n, _, oc in x.outcomes()],
                             [("S0 IDENT", "done"), ("S6 EXIT to SBWH4", "done")], (x.lab.label, x.outcomes()))
        self.assertEqual(b.client.reloads, [WH4, sb.LT_MATCH])      # the game, then linktest: no second load
        self.assertEqual(b.client.games[0]["bundles"], wh)
        self.assertEqual(b.disc.calls, 3)                           # boot, the quick redial, after the game
        self.assertEqual([e["step"] for e in b.games() if e["ev"] == "redial_ignored"], ["S6 EXIT to SBWH4"])

    def test_a_misters_discs_are_hashed_ahead_and_once(self):
        """S0 must not stall a MiSTer helper's loop on its Track 01s (SBBOMB's alone is 143 MB): they are hashed in
        the background at start, and the gate uses those hashes while the files are unchanged. Only the discs the
        plan uses are hashed (rehearsal 3: an old SBVON in the same folders stopped B's gate)."""
        cues, games, path = self.discs()
        old = os.path.join(self.tmp, "online", "SBVON")
        os.makedirs(old)
        with open(os.path.join(old, "SBVON (Track 01).bin"), "wb") as f:
            f.write(b"an older build" * 100)
        with open(os.path.join(old, "SBVON.cue"), "w") as f:
            f.write('FILE "SBVON (Track 01).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
        von = next(x for x in tl.GAMES["discs"] if x["disc"] == "SBVON")
        games = list(games) + [dict(id=int(von["match_id"], 16), title="SBVON", cue=os.path.join(old, "SBVON.cue"),
                                    mtime=0.0)]
        links = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        b = Bench(self.tmp, self.clock, "M", "ALICE", links, plan=[ident(), game(6, "SBWH4", "WH", 100),
                                                                   game(7, "SBBOMB", "BOMB", None)],
                  games_json=path, cfg=tl.disc_cfg(satiator=False))
        self.benches.append(b)
        h = b.lab.helper
        h.shelf = sb.GameShelf(folders=None, roots=[])
        h.shelf.games = list(games)
        import lab_gate
        calls = []
        orig = lab_gate._md5
        lab_gate._md5 = lambda p: calls.append(p) or orig(p)
        try:
            b.lab.gate.start_prefetch()
            b.lab.gate._prefetch.join(10)
            self.assertEqual(len(calls), 3)
            rows = b.lab.gate.from_files(b.lab.gate.games())
            self.assertEqual(len(calls), 3)                     # S0 took the hashes made ahead
            self.assertEqual(sorted(r[0] for r in rows), ["SBBOMB", "SBLINK", "SBWH4"])
            os.utime(next(iter(cues)).replace(".cue", " (Track 01).bin"), (1, 1))
            b.lab.gate.from_files(b.lab.gate.games())
            self.assertEqual(len(calls), 4)                     # a changed file is hashed again
        finally:
            lab_gate._md5 = orig

    def test_a_mister_without_the_releases_discs_stops_at_the_gate(self):
        a, b = self.mister_pair(lambda: [ident(), line("S1 A/A line", 1), game(7, "SBBOMB", "BOMB", None)], {})
        a.lab.helper.shelf.games = [g for g in a.lab.helper.shelf.games if g["title"] != "SBBOMB"]
        self.both_end(a, b, 120)
        self.assertIn("console A: SBBOMB is not in the helper's online folders", a.lab.stopped)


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
