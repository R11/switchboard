#!/usr/bin/env python3
"""Helper lab mode (#20) end to end: a real sbhelper Server with lab mode attached, the fake linktest disc
(fake_linktest.py) on its Saturn socket, all under one virtual clock. S0-S8, the gate's stops, a lost call, a silent
console, an SD window that overruns, two helpers (B7, H1, S5's real seats), and lab mode off. Also the pieces:
the plan, SB_LAB_CTL, the traces, the NTP readers and the bundle.
python3 -m unittest -v test_lab_mode"""

import gzip
import itertools
import json
import math
import os
import shutil
import socket
import struct
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import test_e2e  # noqa: E402

sb = test_e2e.sb
import labwire as lw  # noqa: E402

lw.sb = sb
import fake_linktest as fake  # noqa: E402
import lab_bundle  # noqa: E402
import lab_matrix  # noqa: E402
import lab_mode  # noqa: E402
import lab_seats  # noqa: E402
import lab_session as ls  # noqa: E402
import lab_stamps  # noqa: E402
import lab_summary  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
with open(os.path.join(REPO, "games.json"), encoding="utf-8") as _f:
    GAMES = json.load(_f)
PIN = {d["disc"]: d for d in GAMES["discs"]}
SES = 0x0123ABC


def good_manifest(front="aether", **over):
    discs = {d: (PIN[d]["match_id"], PIN[d]["track01_md5"]) for d in ("SBLINK", "SBWH4", "SBBOMB", "SBGH")}
    discs.update(over)
    return fake.manifest(front, discs, commit=GAMES["switchboard"]["commit"])


def disc_cfg(**kw):
    cfg = dict(version=GAMES["switchboard"]["version"], commit=GAMES["switchboard"]["commit"],
               manifest=good_manifest())
    cfg.update(kw)
    return cfg


class Clock:
    def __init__(self):
        self.t = 5000.0

    def __call__(self):
        return self.t


class Bench:
    """One helper (Server + lab mode) and its fake disc, on a shared clock."""

    def __init__(self, tmp, clock, cfg=None, plan="short", role="A", links=None, name="A", **opt):
        self.clock, self.name = clock, name
        self.dir = os.path.join(tmp, name)
        os.makedirs(self.dir, exist_ok=True)
        h = sb.Helper(os.path.join(self.dir, "player.txt"), links, clock=clock)
        self.srv = sb.Server(h, "127.0.0.1", 0, clock=clock)
        self.ctl = os.path.join(self.dir, "ctl.json")
        o = dict(role=role, dir=os.path.join(self.dir, "lab"), plan=plan, games_json=os.path.join(REPO, "games.json"),
                 ctl=self.ctl, wrapper_out=os.path.join(self.dir, "out.jsonl"), session=SES if role == "A" else None,
                 ntp=lambda: (0.0012, 0.0008, "test"), helper_file=sb.__file__)
        o.update(opt)
        self.lab = lab_mode.attach(sb, h, lab_mode.Options(**o))
        self.client = fake.Client(self.srv.addr[1], clock=clock, cfg=cfg if cfg is not None else disc_cfg(), sb=sb)
        self.disc = self.client.disc

    def step(self):
        self.client.pump()
        self.srv.step(0)

    def close(self):
        self.client.close()
        self.srv.close()
        self.lab.log.close()

    def events(self, stream="events"):
        self.lab.log.flush()
        d = self.lab.log.dir
        path = os.path.join(d, stream + ".jsonl") if d else None
        if path and os.path.exists(path + ".gz"):
            with gzip.open(path + ".gz", "rt") as f:
                return [json.loads(line) for line in f]
        if not path or not os.path.exists(path):
            return [r for s, r in self.lab.log.pending if s == stream]
        with open(path) as f:
            return [json.loads(line) for line in f]

    def outcomes(self):
        return [(r.step.name, r.attempt, r.outcome) for r in self.lab.session.history] if self.lab.session else []


class LabCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.clock = Clock()
        self.benches = []

    def tearDown(self):
        for b in self.benches:
            b.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def bench(self, **kw):
        b = Bench(self.tmp, self.clock, name="B%d" % len(self.benches), **kw)
        self.benches.append(b)
        return b

    def run_until(self, cond, secs, dt=0.004):
        end = self.clock.t + secs
        while self.clock.t < end:
            self.clock.t += dt
            for b in self.benches:
                b.step()
            if cond():
                return True
        return False


class Lab_B:
    label = "B"


def ended(b):
    return lambda: b.lab.session is not None and (b.lab.session.ended or b.lab.session.stopped)


class Session(LabCase):
    """The short plan end to end: S0 to S8, one of each probe."""

    def test_the_short_plan_runs_every_step_once_and_logs_it(self):
        b = self.bench()
        self.assertTrue(self.run_until(ended(b), 400), b.outcomes())
        s = b.lab.session
        self.assertIsNone(s.stopped)
        bad = [x for x in b.outcomes() if x[2] != "done"]
        self.assertEqual(bad, [])
        names = [n for n, a, o in b.outcomes()]
        for want in ("S0 IDENT", "S0 modem probe", "S1 A/A line", "S2 dial ec_off #1", "S3 A/A line", "S4 FIFO x2",
                     "S4 DECODE", "S4 XOR", "S5 10 seats adaptive", "S8 END"):
            self.assertIn(want, names)
        self.assertEqual(sum(1 for n in names if n.startswith("S2 line")), 5)     # 2 setups x 2, and the A/B
        gate = json.load(open(os.path.join(b.lab.log.dir, "gate.json")))
        self.assertTrue(gate["ok"], gate)
        checks = b.events("check")
        self.assertTrue(checks and all(c["ok"] for c in checks), [c for c in checks if not c["ok"]])
        self.assertTrue(os.path.exists(os.path.join(b.lab.log.dir, "summary.json")))
        # every step went to the disc's SD record, in windows, and reads back whole
        recs, off = lw.records(bytes(b.disc.sd))
        self.assertEqual(off, len(b.disc.sd))
        self.assertGreater(sum(1 for t, _ in recs if t == lw.R_RESULT), 20)
        # L8: each DIAL's hang-up to the next call is timed
        rec = [r for r in b.events("recovery") if r.get("ev") == "cycle"]
        self.assertGreaterEqual(len(rec), 9)
        self.assertTrue(all("line_down" in r and "accepted" in r for r in rec))
        dials = [r for r in b.events("recovery") if r.get("ev") == "dial"]
        self.assertTrue(all(r.get("derived") for r in dials if r["step"] != "S0 modem probe"), dials)

    def test_the_modem_plan_runs_alone_and_writes_each_settings_answer_commands(self):
        b = self.bench(plan="modem", scale=0.02)
        seen = []

        def watch():
            if os.path.exists(b.ctl):
                c = json.load(open(b.ctl))
                if not seen or seen[-1]["setup"] != c["setup"]:
                    seen.append(c)
            return ended(b)()
        self.assertTrue(self.run_until(watch, 900), b.outcomes())
        self.assertEqual([x for x in b.outcomes() if x[2] != "done"], [])
        self.assertEqual([c["setup"] for c in seen], ["M-ident"] + ["M-%s-%d" % (s, k) for k, s in
                                                                    enumerate(lab_matrix.MODEM_PLAN, 1)])
        self.assertEqual(seen[2]["answer_at"], ["AT+MR=2", "AT+MS=V34"])
        self.assertEqual(b.lab._plan_spec(), "modem")

    def test_lab_messages_wait_for_ident_and_a_step_is_resent_until_its_ack(self):
        b = self.bench(cfg=disc_cfg(ack_delay_s=2.5))
        self.run_until(lambda: b.lab.session and b.lab.session.history, 60)
        steps = [e for e in b.events() if e.get("ev") == "step"]
        self.assertEqual(steps[0]["step"], "S0 IDENT")
        first = b.lab.session.history[0]
        self.assertEqual(first.step.name, "S0 IDENT")
        self.assertGreaterEqual(first.helper.get("step_resends", 0), 2)
        self.assertEqual(sum(1 for st in b.disc.steps.values() if st["probe"] == lw.P_IDENT), 1)   # never twice

    def test_the_answer_wrappers_control_file_is_written_before_each_dial(self):
        b = self.bench()
        seen = []

        def watch():
            if os.path.exists(b.ctl):
                c = json.load(open(b.ctl))
                if not seen or seen[-1]["setup"] != c["setup"]:
                    seen.append(c)
            return ended(b)()
        self.run_until(watch, 400)
        labels = [c["setup"] for c in seen]
        self.assertEqual(labels[0], "S0-probe")
        self.assertIn("S2-ec_off-1", labels)
        ec = next(c for c in seen if c["setup"] == "S2-ec_off-1")
        self.assertEqual(ec["answer_at"], ["AT\\N0"])
        self.assertEqual(ec["stats_at"], ["AT&V", "AT&V1", "AT%L", "AT%Q", "AT+MS?", "AT#UD"])
        self.assertGreater(ec["deadline"], time.time())         # epoch seconds, as the wrapper reads it
        self.assertNotIn("S1-default", labels)                  # S1 and S8: the untouched service, no file
        svc = [e["mode"] for e in b.events() if e.get("ev") == "service"]
        self.assertEqual(svc[:3], ["wrapper", "dreampi", "wrapper"])


class Listening(LabCase):
    def test_a_dial_after_a_service_switch_goes_out_once_dreampi_listens(self):
        """#20 (0FF11EF, A): 7 of 7 first-attempt dial failures came right after a DreamPi service switch, 0 on dials
        with none: DreamPi's startup takes ~35-57 s to `<LISTENING>`, and the switch ran at the DIAL's own hang-up,
        2 s before its dial. A DIAL that needs the other service has the switch made first (the call ends, the
        console redials once DreamPi listens), and goes out only once DreamPi listens."""
        switches = []
        listen_s = 40.0

        def service(mode):
            switches.append((mode, self.clock.t))

        def listening(mode, since):
            return bool(switches) and self.clock.t >= switches[-1][1] + listen_s

        def answered():                 # a dial reaches DreamPi only while it listens (and not mid-switch)
            return not switches or self.clock.t >= switches[-1][1] + listen_s
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT),
                lab_matrix._dial("S1 dial default", 1, "default", "S1-default", "dreampi"),
                lab_matrix._dial("S2 dial ec_off #1", 2, "ec_off", "S2-ec_off-1", "wrapper"),
                lab_matrix._dial("S2 dial ec_off #2", 2, "ec_off", "S2-ec_off-2", "wrapper"),
                lab_matrix._dial("S8 dial default", 8, "default", "S8-default", "dreampi"),
                ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        b = self.bench(plan=plan, cfg=disc_cfg(answered=answered), service_cmd=service, listening=listening,
                       listen_poll_s=0.0)
        self.assertTrue(self.run_until(ended(b), 900, dt=0.01), b.outcomes())
        self.assertEqual([(n, a, o) for n, a, o in b.outcomes()],
                         [(s.name, 0, "done") for s in plan], b.outcomes())
        self.assertEqual([m for m, _ in switches], ["dreampi", "wrapper", "dreampi"])
        sent = {e["step"]: e["h"] / 1e9 for e in b.events() if e.get("ev") == "step"}
        for (mode, t), name in zip(switches, ("S1 dial default", "S2 dial ec_off #1", "S8 dial default")):
            self.assertGreaterEqual(sent[name], t + listen_s, (name, mode, t))
        dials = [x[2] for x in b.disc.log if x[:2] == ("hangup", "dial")]
        missed = [x[1] for x in b.disc.log if x[0] == "dial not answered"]
        self.assertEqual(len(dials), 4)
        for t in dials:                                     # each DIAL's own redial is answered the first time
            self.assertFalse([m for m in missed if abs(m - (t + 6.0)) < 0.5], (t, b.disc.log))


    def test_listening_is_read_from_the_units_journal_and_unknown_when_it_cannot_be(self):
        from unittest import mock
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for body, want in (('case "$*" in *sb-lab-dreampi*--since*) echo "Starting dcvoip"; echo "<LISTENING>";; '
                            '*) echo x;; esac', (True, False)),
                           ('case "$*" in *--since*) echo "Starting dcvoip";; *) echo x;; esac', (False, False)),
                           ('exit 0', (None, None))):
            p = os.path.join(d, "journalctl")
            with open(p, "w") as f:
                f.write("#!/bin/sh\n%s\n" % body)
            os.chmod(p, 0o755)
            with mock.patch.dict(os.environ, {"PATH": d}):
                got = (lab_mode.journal_listening("wrapper", 1e9), lab_mode.journal_listening("dreampi", 1e9))
            self.assertEqual(got, want, body)


class Drain(LabCase):
    def test_the_sd_backlog_is_drained_below_64_kb_before_the_next_step(self):
        """#20 (0FF11EF, A): `sdreq pending 151128` at the start of S5 10 seats fixed 12: 151 KB of records left over
        from earlier steps, as each step's end granted one window (~16 KB). The window then filled the 248 KB buffer
        and every log_flush dropped a BULK. Before a step starts the helper grants windows while more than 64 KB
        waits."""
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8,
                                                                                         groups=20), budget=60),
                ls.Step("S4 XOR again", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=20), budget=60),
                ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        b = self.bench(plan=plan, cfg=disc_cfg(backlog=150000, sd_window_bytes=16384))
        self.assertTrue(self.run_until(ended(b), 400), b.outcomes())
        self.assertEqual([o for _, _, o in b.outcomes()], ["done"] * 4, b.outcomes())
        pending, before, most = None, {}, 0
        for e in b.events():
            if e.get("ev") in ("sdreq", "sddone") and e.get("pending") is not None:
                pending = e["pending"]
                most = max(most, pending)
            elif e.get("ev") == "step":
                before[e["step"]] = pending
        self.assertGreater(most, 100000)
        for name in ("S4 XOR", "S4 XOR again", "S8 END"):
            self.assertLessEqual(before[name], ls.SD_DRAIN_BELOW, (name, before))


class Loop(LabCase):
    def test_lab_loop_runs_the_next_session_on_the_same_call_when_sblink_has_no_remote_pad(self):
        """#20 (2EC449B): an SBLINK with no remote pad cannot be sent back to its menu, and takes a new session's IDENT
        on the call it is on: --lab-loop starts the next session there."""
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        # the first session's record still waits in RAM at its END (windows of 16 KB): it is written first
        b = self.bench(plan=plan, cfg=disc_cfg(backlog=100000, sd_window_bytes=16384))
        b.srv.debug = sb.DebugRemote(b.srv, os.path.join(self.tmp, "ctl.sock"))
        b.srv.debug.lab_attach, b.srv.debug.lab_loops = lab_mode.attach, 1
        first = b.lab
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        self.assertTrue(self.run_until(lambda: b.srv.helper.lab is not first and b.srv.helper.lab.session is not None
                                       and b.srv.helper.lab.session.ended, 120))
        new = b.srv.helper.lab
        self.assertNotEqual(new.sid, first.sid)
        self.assertEqual([(r.step.name, r.outcome) for r in new.session.history],
                         [("S0 IDENT", "done"), ("S8 END", "done")])
        self.assertEqual(b.disc.calls, 1)                   # no hang-up, no menu: the same call
        self.assertEqual(b.disc.session, new.sid)
        heads = [struct.unpack(">BI", p)[1] for t, p in lw.records(b.disc.sd)[0] if t == lw.R_HEAD]
        self.assertEqual(heads, [first.sid, new.sid])
        first_recs = b.disc.sd[:b.disc.sd.index(lw.record(lw.R_HEAD, struct.pack(">BI", 1, new.sid)))]
        self.assertIn(lw.R_END, [t for t, _ in lw.records(first_recs)[0]])    # the last session's record was written whole
        new.log.close()
        b.srv.debug.close()
        b.srv.debug = None


class Disk(LabCase):
    """#20 (likeagfeld, DreamPi SD): a full lab session is 300-600 MB, /tmp/sblab-out is on the SD's root fs and
    --lab-keep held a second copy of each, so an unattended --lab-loop could fill the card in 5-8 sessions."""

    def stop_of(self, cfg, secs=60, **opt):
        b = self.bench(cfg=cfg, **opt)
        self.run_until(lambda: b.lab.stopped, secs)
        return b, b.lab.stopped

    def test_a_session_does_not_start_below_the_free_space_floor(self):
        seen = []

        def free(path):
            seen.append(path)
            return lab_mode.MIN_FREE_BYTES - 1
        with self.assertLogs("sbhelper", "WARNING") as logs:
            b, why = self.stop_of(disc_cfg(), disk_free=free)
        self.assertIn("free", why)
        self.assertIsNone(b.lab.session)
        self.assertEqual(b.disc.steps, {})
        self.assertIn(os.path.join(b.dir, "lab"), seen)
        self.assertTrue(any("no lab session" in m for m in logs.output), logs.output)

    def test_a_loop_stops_below_the_free_space_floor(self):
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
        free = [10 << 30]
        b = self.bench(plan=plan, disk_free=lambda path: free[0])
        b.srv.debug = sb.DebugRemote(b.srv, os.path.join(self.tmp, "ctl.sock"))
        b.srv.debug.lab_attach, b.srv.debug.lab_loops = lab_mode.attach, 3
        first = b.lab
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        free[0] = lab_mode.MIN_FREE_BYTES - 1
        with self.assertLogs("sbhelper", "WARNING") as logs:
            self.run_until(lambda: False, 30)
        self.assertIs(b.srv.helper.lab, first)
        self.assertEqual(b.srv.debug.lab_loops, 0)
        self.assertTrue(any("--lab-loop stops" in m for m in logs.output), logs.output)
        b.srv.debug.close()
        b.srv.debug = None

    def test_keep_moves_the_session_so_one_copy_stays(self):
        tmp = tempfile.mkdtemp()
        try:
            log = lab_mode.LabLog(os.path.join(tmp, "fast"), time.monotonic, time.monotonic_ns, time.time_ns)
            log.open(0x123)
            live = log.dir
            log.write("events", ev="x")
            kept = log.keep(os.path.join(tmp, "keep"))
            self.assertEqual(kept, os.path.join(tmp, "keep", "S0000123"))
            self.assertFalse(os.path.exists(live))
            log.write("events", ev="after")             # a record after END lands in the one copy
            log.close()
            with open(os.path.join(kept, "events.jsonl")) as f:
                self.assertEqual([json.loads(x)["ev"] for x in f], ["x", "after"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ProbesLog(unittest.TestCase):
    """#20: probes.jsonl (H1 at 60 Hz, two records a probe) reached 257 MB in 0FF11EF, ~100 MB an hour."""

    def test_probes_are_gzipped_whole_and_capped(self):
        tmp = tempfile.mkdtemp()
        try:
            # a 60 Hz prober's stamps, not this host's clocks (the gzip ratio is the claim, not a byte count)
            tick = itertools.count(1)
            mono = lambda: 3874421532944611 + next(tick) * 16666667     # noqa: E731
            log = lab_mode.LabLog(os.path.join(tmp, "fast"), time.monotonic, mono, lambda: mono() + 10 ** 18)
            log.open(0x123)
            for k in range(3):
                for i in range(2000):
                    log.write("probes", ev="echo", seq=k * 2000 + i, h1=3874421532944611 + i * 16666666)
                log.write("events", ev="x", k=k)
                log.flush()
            path = os.path.join(log.dir, "probes.jsonl")
            self.assertFalse(os.path.exists(path))
            with gzip.open(path + ".gz", "rt") as f:              # one gzip member a flush: read whole
                plain = f.read()
            self.assertEqual([json.loads(x)["seq"] for x in plain.splitlines()], list(range(6000)))
            self.assertLess(os.path.getsize(path + ".gz"), len(plain) / 3)
            with open(os.path.join(log.dir, "events.jsonl")) as f:
                self.assertEqual(len(f.readlines()), 3)          # the other streams stay plain
            cap = os.path.getsize(path + ".gz") + 100
            with mock.patch.dict(lab_mode.STREAM_MAX_BYTES, {"probes": cap}):
                for i in range(4000):
                    log.write("probes", ev="echo", seq=6000 + i, h1=i)
                log.flush()
                log.flush()
            self.assertLessEqual(os.path.getsize(path + ".gz"), cap)
            log.close()
            with open(os.path.join(log.dir, "events.jsonl")) as f:
                capped = [json.loads(x) for x in f if "stream_capped" in x]
            self.assertEqual([c["which"] for c in capped], ["probes"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Retries(LabCase):
    """End-of-session retries come before END; a LINE is retried with its DIAL; a DIAL that failed or fell back is
    never followed by a LINE labelled with its setup (review of #27, finding 3)."""

    def unit(self, setup="ec_off"):
        dial = lab_matrix._dial("S2 dial %s #1" % setup, 2, setup, "S2-%s-1" % setup, "wrapper")
        line = lab_matrix._line("S2 line %s #1" % setup, 2, 120, meta=dict(setup="S2-%s-1" % setup), lead=dial)
        return dial, line

    def test_end_of_session_retries_run_before_end(self):
        line = ls.Step("S3 A/A line", 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                       budget=30)
        b = self.bench(cfg=disc_cfg(status={"LINE": 3}),
                       plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line, ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 300), b.outcomes())
        self.assertEqual([(n, a) for n, a, _ in b.outcomes()], [("S0 IDENT", 0), ("S3 A/A line", 0),
                                                                ("S3 A/A line", 1), ("S3 A/A line", 2),
                                                                ("S8 END", 0)])
        summary = json.load(open(os.path.join(b.lab.log.dir, "summary.json")))
        self.assertEqual([x["attempt"] for x in summary["steps"]["S3 A/A line"]], [0, 1, 2])

    def test_end_carries_the_checkers_count_to_the_summary_screen(self):
        """Rehearsal 1, N12: the disc's summary counted status 0 as ok (37 of 37) while the checker passed 3; END's
        params now carry the helper's count of steps done, of all it ran."""
        line = ls.Step("S3 A/A line", 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                       budget=30, retry=False)
        b = self.bench(cfg=disc_cfg(status={"LINE": 3}),
                       plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line, ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        end = [st for st in b.disc.steps.values() if st["probe"] == lw.P_END][0]
        self.assertEqual((end["params"]["done"], end["params"]["steps"]), (1, 2))
        self.assertTrue(end["params"]["lines"][0].startswith("MEASURED"))     # and the measurements (#20 step 2)

    def test_a_retried_line_dials_its_setup_again_first(self):
        dial, line = self.unit()
        b = self.bench(cfg=disc_cfg(status={"LINE": 3}),
                       plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), dial, line,
                             ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 600), b.outcomes())
        names = [n for n, _, _ in b.outcomes()]
        self.assertEqual(names, ["S0 IDENT", "S2 dial ec_off #1", "S2 line ec_off #1"] * 1 +
                         ["S2 dial ec_off #1", "S2 line ec_off #1"] * 2 + ["S8 END"])

    def test_a_dial_that_falls_back_is_not_followed_by_its_line(self):
        dial, line = self.unit()
        b = self.bench(cfg=disc_cfg(dial_fallback=True),
                       plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), dial, line,
                             ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 600), b.outcomes())
        lines = [r for r in b.lab.session.history if r.step is line]
        self.assertEqual([(r.attempt, r.outcome) for r in lines], [(0, "failed"), (1, "failed"), (2, "failed")])
        self.assertTrue(all("fell back" in r.why for r in lines), [r.why for r in lines])
        self.assertFalse(any(st["probe"] == lw.P_LINE for st in b.disc.steps.values()))   # never sent
        dials = [r for r in b.lab.session.history if r.step is dial]
        self.assertEqual(len(dials), 3)
        self.assertTrue(all(r.outcome == "incomplete" and "fell back" in r.why for r in dials))


class Missed(LabCase):
    def test_fields_missed_is_checked_on_a_satiator_console(self):
        """The step's own window after its RESULT cannot explain a miss in a common block frozen before it (review of
        #27, finding 4); IDENT's window before it runs (ACK flag 02) can."""
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                       budget=30)
        b = self.bench(cfg=disc_cfg(missed={"LINE": 5, "IDENT": 3}), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line])
        self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        out = {(n, a): (o, r.why) for (n, a, o), r in zip(b.outcomes(), b.lab.session.history)}
        self.assertEqual(out[("S0 IDENT", 0)][0], "done")
        self.assertEqual(out[("S1 A/A line", 0)][0], "incomplete")
        self.assertIn("5 fields missed outside an SD window", out[("S1 A/A line", 0)][1])
        r = b.lab.session.history[1]
        self.assertEqual([x["inside"] for x in r.helper["sddone"]], [False])     # its own window, after RESULT


    def test_a_dials_own_modem_io_is_exempt_and_nothing_else(self):
        """Rehearsal 1, N1: every DIAL was incomplete for 13-17 fields missed, the polled count stopped inside the
        blocking dial. The disc reports that span (dial_missed) and only a miss beyond it counts; ATD -> CONNECT 0 is
        a time, not "missing"."""
        def dial_out(**cfg):
            dial = ls.Step("S2 dial default", 2, lw.P_DIAL, dict(setup=0, ec=0, comp=0, mod=0, rep=0, cmds=[]),
                           budget=30, expect_drop=True, retry=False)
            b = self.bench(cfg=disc_cfg(**cfg), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), dial])
            self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
            r = b.lab.session.history[1]
            return r.outcome, r.why
        self.assertEqual(dial_out(missed={"DIAL": 14}, dial_missed=14), ("done", ""))
        out, why = dial_out(missed={"DIAL": 15}, dial_missed=14)
        self.assertEqual(out, "incomplete")
        self.assertIn("1 fields missed outside an SD window", why)
        self.assertEqual(dial_out(dial_atd=0), ("done", ""))
        out, why = dial_out(dial_atd=None)
        self.assertEqual(out, "incomplete")
        self.assertIn("no ATD -> CONNECT time", why)


class Ticks(LabCase):
    def test_ticks_per_field_out_of_the_video_range_is_incomplete(self):
        """The common block's ticks per field x16 must be NTSC's or PAL's; 0 only from a step run with irq 0 (R16)."""
        for tpf, ok in ((0, False), (90000, False), (49999, False), (71590, True)):
            b = self.bench(cfg=disc_cfg(tpf16={"XOR": tpf}), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), _xor()])
            self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
            r = b.lab.session.history[1]
            self.assertEqual(r.outcome, "done" if ok else "incomplete", (tpf, r.why))
            if not ok:
                self.assertIn("ticks per field x16 %d out of range" % tpf, r.why)
        # rehearsal 1, N2: END has no field inside it, so no tick to measure; only END may say 0 for that
        b = self.bench(cfg=disc_cfg(tpf16={"END": 0}), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT),
                                                             ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
        self.assertEqual(b.lab.session.history[1].outcome, "done", b.lab.session.history[1].why)
        off = ls.Step("S4 XOR irq off", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10, irq=0), budget=30)
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), off])
        self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
        self.assertEqual(b.lab.session.history[1].outcome, "done", b.lab.session.history[1].why)


class Gate(LabCase):
    def stop_of(self, cfg, secs=60, **opt):
        b = self.bench(cfg=cfg, **opt)
        self.run_until(lambda: b.lab.stopped, secs)
        return b, b.lab.stopped

    def test_an_old_disc_is_stopped_and_sent_no_lab_message(self):
        b, why = self.stop_of(disc_cfg(go_ver=1))
        self.assertEqual(why, "console A: linktest has no lab mode (LT_GO v1): update the card")
        self.run_until(lambda: False, 5)
        self.assertEqual(b.disc.steps, {})
        self.assertIsNone(b.disc.session)

    def test_a_missing_manifest(self):
        b, why = self.stop_of(disc_cfg(manifest=None))
        self.assertEqual(why, "console A: no card manifest: run `python -m omsat …`")
        gate = json.load(open(os.path.join(b.lab.log.dir, "gate.json")))
        self.assertFalse(gate["ok"])

    def test_an_unreadable_manifest(self):
        _, why = self.stop_of(disc_cfg(manifest=b"{not json"))
        self.assertEqual(why, "console A: ONLINE.MAN unreadable: run `python -m omsat …`")
        _, why = self.stop_of(disc_cfg(manifest=json.dumps({"format": 2, "front": "aether"}).encode()))
        self.assertEqual(why, "console A: ONLINE.MAN unreadable: run `python -m omsat …`")
        _, why = self.stop_of(disc_cfg(manifest=b'[1]'))
        self.assertEqual(why, "console A: ONLINE.MAN unreadable: run `python -m omsat …`")

    def test_a_disc_the_pin_has_no_md5_for_is_noted_not_a_stop(self):
        """The pin (a139556) has no Track 01 md5 for SBDAY and SBDEC (no retail source): a card or a MiSTer folder
        holding one of them was a stop ("not the pinned games.json's None"). Such a disc is noted and not checked;
        one of the three the session runs must still match. (A pin with no md5 for SBDAY and SBDEC, as a139556's, is
        made here.)"""
        games = json.loads(json.dumps(GAMES))
        nomd5 = ["SBDAY", "SBDEC"]
        for d in games["discs"]:
            if d["disc"] in nomd5:
                d["track01_md5"] = None
        path = os.path.join(self.tmp, "games.json")
        with open(path, "w") as f:
            json.dump(games, f)
        extra = {d: (PIN[d]["match_id"], "0" * 32) for d in nomd5}
        b, why = self.stop_of(disc_cfg(manifest=good_manifest(**extra)), games_json=path)
        self.assertIsNone(why)
        gate = json.load(open(os.path.join(b.lab.log.dir, "gate.json")))
        self.assertTrue([c for c in gate["checks"] if c["check"] == "disc %s md5" % nomd5[0] and c["ok"] and
                         "not checked" in c["why"]], gate["checks"])

    def test_a_disc_the_plan_does_not_use_is_noted_not_a_stop(self):
        """Rehearsal 3: B's gate hashed every pinned disc in its online folders and stopped on SBVON, an older build
        the session never runs. The discs the plan uses (SBLINK, and each EXIT step's game: SBWH4 and SBBOMB in the
        full plan) must match; any other that differs is noted in gate.json, not a stop."""
        old = {"SBVON": (PIN["SBVON"]["match_id"], "1" * 32)}
        b, why = self.stop_of(disc_cfg(manifest=good_manifest(**old)), plan="full")
        self.assertIsNone(why)
        gate = json.load(open(os.path.join(b.lab.log.dir, "gate.json")))
        noted = [c for c in gate["checks"] if c["check"] == "disc SBVON md5"]
        self.assertTrue(noted and noted[0]["ok"] and "not used by this plan" in noted[0]["why"], noted)
        self.assertEqual(gate["needed"], ["SBBOMB", "SBLINK", "SBWH4"])
        # the short plan runs no game: a wrong SBWH4 is noted too; SBLINK still has to match
        wh = {"SBWH4": (PIN["SBWH4"]["match_id"], "2" * 32)}
        _, why = self.stop_of(disc_cfg(manifest=good_manifest(**wh)))
        self.assertIsNone(why)
        link = {"SBLINK": (PIN["SBLINK"]["match_id"], "3" * 32)}
        _, why = self.stop_of(disc_cfg(manifest=good_manifest(**link)))
        self.assertIn("console A: SBLINK Track 01 md5", why)

    def test_a_stopped_session_is_kept_too(self):
        """--lab-dir is a temp folder (tmpfs on the MiSTer): a session the gate stops (rehearsals 1-3's usual end) is
        copied to --lab-keep as END's is, or a reboot loses its evidence."""
        keep = os.path.join(self.tmp, "keep")
        b, why = self.stop_of(disc_cfg(manifest=None), keep=keep)
        self.assertIn("no card manifest", why)
        kept = os.path.join(keep, os.path.basename(b.lab.log.dir))
        with open(os.path.join(kept, "events.jsonl")) as f:
            self.assertTrue(any(json.loads(x).get("ev") == "stop" for x in f))

    def test_a_disc_md5_is_the_one_build_whatever_the_front(self):
        man = good_manifest(SBWH4=(PIN["SBWH4"]["match_id"], "4" * 32))
        _, why = self.stop_of(disc_cfg(manifest=man), plan="full")
        self.assertIn("console A: SBWH4 Track 01 md5 %s is not the pinned games.json's track01_md5" % ("4" * 32), why)
        for front in ("aether", "switchboard"):
            _, why = self.stop_of(disc_cfg(manifest=good_manifest(front)), plan="full")
            self.assertIsNone(why, front)

    def test_a_disc_with_another_match_id(self):
        md5 = PIN["SBWH4"]["track01_md5"]
        _, why = self.stop_of(disc_cfg(manifest=good_manifest(SBWH4=("SBXXX", md5))), plan="full")
        self.assertEqual(why, "console A: SBWH4 match id SBXXX is not the pinned games.json's %s"
                         % PIN["SBWH4"]["match_id"])

    def test_an_ident_with_no_result_body_stops_and_nothing_after_s0_runs(self):
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                       budget=30)
        b, why = self.stop_of(disc_cfg(status={"IDENT": 3}), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line])
        self.assertEqual(why, "console A: IDENT gave no result (status 3, budget spent): the gate cannot pass")
        self.run_until(lambda: False, 30)
        self.assertEqual([n for n, _, _ in b.outcomes()], ["S0 IDENT"])
        self.assertFalse(any(st["probe"] == lw.P_LINE for st in b.disc.steps.values()))
        self.assertFalse(json.load(open(os.path.join(b.lab.log.dir, "gate.json")))["ok"])

    def test_an_ident_that_fails_twice_stops_the_session(self):
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                       budget=30)
        b, why = self.stop_of(disc_cfg(no_result=("IDENT",)), secs=200,
                              plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=20), line])
        self.assertTrue(why and why.startswith("console A: IDENT failed twice"), why)
        self.assertEqual([(n, a) for n, a, _ in b.outcomes()], [("S0 IDENT", 0), ("S0 IDENT", 1)])
        self.assertFalse(any(st["probe"] == lw.P_LINE for st in b.disc.steps.values()))

    def test_no_step_after_s0_runs_before_the_gate_passes(self):
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT),
                             ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)])
        b.lab.gate.check_clock = lambda: None
        orig = b.lab.gate.on_result
        b.lab.gate.on_result = lambda run, session: None          # IDENT done, but the gate never decides
        self.run_until(lambda: False, 40)
        self.assertEqual([n for n, _, _ in b.outcomes()], ["S0 IDENT"])
        self.assertFalse(any(st["probe"] == lw.P_XOR for st in b.disc.steps.values()))
        b.lab.gate.on_result = orig

    def test_a_required_disc_missing_and_a_wrong_build(self):
        man = json.loads(good_manifest().decode())
        man["discs"] = [d for d in man["discs"] if d["disc"] != "SBBOMB"]
        _, why = self.stop_of(disc_cfg(manifest=json.dumps(man).encode()), plan="full")
        self.assertTrue(why.startswith("console A: SBBOMB is not on the card"), why)
        _, why = self.stop_of(disc_cfg(commit="1111111"))
        self.assertTrue(why.startswith("console A: linktest build %s/1111111 is not the pinned release's"
                                       % GAMES["switchboard"]["version"]), why)

    def test_after_a_stop_the_console_is_told_and_its_record_is_written(self):
        """Rehearsal 1, N7: after the gate stopped, the console still said "S0 IDENT done: ok" and asked for an SD
        window every 4.5 s that never came, so /aether/LAB stayed empty. A stop tells the console (ABORT FFFF, reason
        2) and its pending SDREQ still gets its window."""
        b, why = self.stop_of(disc_cfg(commit="1111111"))
        self.assertTrue(why)
        self.run_until(lambda: False, 30)
        self.assertIn((0xFFFF, 2), b.disc.aborts)
        told = [e for e in b.events() if e.get("ev") == "abort" and e["reason"] == 2]      # O2: logged once, sent
        self.assertEqual([(e["seq"], e["sent"]) for e in told], [(0xFFFF, True)])
        recs = [t for t, _ in lw.records(bytes(b.disc.sd))[0]]
        self.assertIn(lw.R_HEAD, recs)
        self.assertIn(lw.R_RESULT, recs)                    # IDENT's, with the facts the gate stopped on

    def test_a_manifest_over_4096_bytes_is_a_writer_bug(self):
        _, why = self.stop_of(disc_cfg(manifest=good_manifest() + b" " * 4096))
        self.assertEqual(why, "console A: ONLINE.MAN is over 4,096 bytes (status 13): the writer that made it has a "
                              "bug; report it, then run `python -m omsat …`")

    def test_an_empty_md5_never_matches_an_empty_pin(self):
        """Review of #27 (low): a manifest md5 of null against a pinned key of null passed."""
        games = json.loads(json.dumps(GAMES))
        for d in games["discs"]:
            if d["disc"] == "SBWH4":
                d["track01_md5"] = None
        path = os.path.join(self.tmp, "games.json")
        with open(path, "w") as f:
            json.dump(games, f)
        man = good_manifest(SBWH4=(PIN["SBWH4"]["match_id"], None))
        _, why = self.stop_of(disc_cfg(manifest=man), games_json=path, plan="full")
        self.assertTrue(why and "SBWH4 Track 01 md5 None is not" in why, why)

    def test_an_unknown_satiator_is_a_stop_not_no_satiator(self):
        """Review of #27 (low): IDENT's Satiator byte 0 (unknown) took the no-Satiator path and checked the helper's
        own folders instead of the card."""
        _, why = self.stop_of(disc_cfg(satiator_unknown=True))
        self.assertEqual(why, "console A: linktest could not tell whether a Satiator is there: the card cannot be "
                              "checked (reseat it and boot again)")

    def test_the_clock_is_data_not_a_gate(self):
        """#20, 19:43Z: NTP's offset, root distance and jitter are recorded per DreamPi (R2), never checked."""
        for ntp in (lambda: (0.0071, 0.031, "chronyc", 0.0004), lambda: (0.001, 0.0031, "ntpq"), lambda: None):
            b, why = self.stop_of(disc_cfg(), ntp=ntp, secs=20)
            self.assertIsNone(why)
            gate = json.load(open(os.path.join(b.lab.log.dir, "gate.json")))
            self.assertTrue(gate["ok"], gate)
            self.assertFalse([c for c in gate["checks"] if c["check"].startswith("clock")])
        ntp = [e for e in b.events("ntp")]
        self.assertTrue(ntp and ntp[0]["offset_ms"] is None)


class Faults(LabCase):
    def plan(self, *steps):
        return list(steps)

    def test_a_lost_call_mid_step_ends_it_with_status_8_then_it_runs_again(self):
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=600, stamped=1),
                       budget=30)
        b = self.bench(cfg=disc_cfg(drop_call_in="LINE"), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=60), line])
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        self.assertEqual(b.outcomes(), [("S0 IDENT", 0, "done"), ("S1 A/A line", 0, "failed"),
                                        ("S1 A/A line", 1, "done")])
        lost = b.lab.session.history[1]
        self.assertEqual(lost.whole["status"], 8)
        self.assertEqual(b.client.disc.calls, 2)
        recs = [t for t, _ in lw.records(bytes(b.disc.sd))[0]]
        self.assertIn(lw.R_NOTE, recs)

    def test_a_console_lost_mid_session_stops_it_and_writes_its_summary(self):
        """#20 (S0A71D5D, 555 MB): a console that never called back left its session short of END for good, and its
        60 Hz probes, their logging and the lobby's activity stamp ran on. LOST_STOP_S after the loss it stops
        (gate.json, the peer told) and finish() writes summary.json without the console; nothing more is probed."""
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=60000, stamped=1),
                       budget=3000)
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line, ls.Step("S8 END", 8, lw.P_END)])
        self.assertTrue(self.run_until(lambda: b.lab.session is not None and b.lab.session.history, 60))
        b.client.close()
        b.step = lambda: b.srv.step(0)
        s = b.lab.session
        self.run_until(lambda: s.lost_t is not None, ls.CALL_BACK_S + 10, dt=0.25)
        self.assertIsNotNone(s.lost_t)
        self.run_until(lambda: False, lab_mode.LOST_STOP_S - 10, dt=0.25)
        self.assertFalse(s.stopped or s.ended)                  # a call back inside the window still resumes
        self.assertTrue(self.run_until(lambda: s.stopped, 20, dt=0.25))
        self.assertTrue(os.path.exists(os.path.join(b.lab.log.dir, "summary.json")))
        self.assertTrue(os.path.exists(os.path.join(b.lab.log.dir, "gate.json")))
        with open(os.path.join(b.lab.log.dir, "summary.json")) as f:
            self.assertIn("lost", json.load(f)["stopped"])
        self.assertFalse(b.lab.stamps.active())
        self.assertIsNone(b.lab.stamps.next_due())

    def test_after_its_session_is_over_a_peers_probes_are_echoed_not_logged(self):
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT)])
        self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
        sent = []
        b.lab.peer_send_raw = lambda kind, payload: sent.append((kind, payload)) or True
        before = len(b.events("probes"))
        for seq in range(1, 6):
            b.lab.stamps.on_datagram(None, lab_mode.LTD_LAB_PROBE, struct.pack(">IQQ", seq, 1, 2))
        self.assertEqual(len(b.events("probes")), before)
        self.assertEqual([k for k, _ in sent], [lab_mode.LTD_LAB_PROBE_ECHO] * 5)
        self.assertEqual(struct.unpack(">IQQ", sent[0][1][:20]), (1, 1, 2))
        self.assertEqual(len(sent[0][1]), 52)

    def test_a_silent_console_is_found_by_its_pongs_and_retried_at_the_end(self):
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=3600, stamped=1),
                       budget=90)
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=60), line])
        self.run_until(lambda: b.lab.session and b.lab.session.run and b.lab.session.run.state == "running" and
                       b.lab.session.run.step is line, 60)
        b.disc.cfg["silent_from"] = self.clock.t
        self.assertTrue(self.run_until(ended(b), 300), b.outcomes())
        ev = [e["ev"] for e in b.events()]
        self.assertIn("console_silent", ev)
        self.assertEqual(ev.count("pong_missed") % 3, 0)
        self.assertEqual([x[1:] for x in b.outcomes()[1:]], [(0, "failed"), (1, "failed"), (2, "failed")])
        self.assertIn("retries_at_end", ev)
        end = [e for e in b.events() if e.get("ev") == "session_end"][0]
        self.assertEqual(end["not_done"], ["S1 A/A line"] * 3)

    def test_an_sd_window_holds_every_byte_and_an_overrun_is_logged(self):
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=300, stamped=1),
                       budget=30)
        b = self.bench(cfg=disc_cfg(sd_overrun=True), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=60), line])
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        wins = [w for w in b.disc.win_log if w[1] is not None]
        self.assertGreaterEqual(len(wins), 3)
        d = b.disc.cfg["delay_s"]
        for g, done in wins:
            inside = [t for t, n in b.disc.rx_log if g < t < done + 2 * d - 0.001]
            self.assertEqual(inside, [], (g, done))
        sd = [e for e in b.events() if e.get("ev") == "sddone"]
        self.assertTrue(sd and all(e["overrun"] for e in sd))
        self.assertGreaterEqual(min(done - g for g, done in wins), 4.0)    # the window + 1 s, held throughout

    def test_a_step_past_the_helpers_deadline_is_aborted_on_the_disc(self):
        """Rehearsal 1, N5: a LINE that ran past the helper's wait (the console at 10 fields a second: the disc's
        budget is in fields) was failed on the helper and left running on the disc, so the next step was "busy" for
        up to 38 s. The helper aborts it (its RESULT, status 1, is then stale), and the next step runs at once."""
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=1200, stamped=1),
                       budget=100, retry=False)     # past the helper's wait (budget + 10 s, or 1200 fields at 30/s + 30 s)
        xor = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30, retry=False)
        b = self.bench(cfg=disc_cfg(fps=10.0), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line, xor])
        self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        self.assertEqual([x[2] for x in b.outcomes()], ["done", "failed", "done"])
        lr, xr = b.lab.session.history[1], b.lab.session.history[2]
        self.assertIn("no RESULT by the budget", lr.why)
        self.assertIn((lr.seq, 1), b.disc.aborts)
        self.assertEqual(b.disc.steps[lr.seq]["status"], 1)                     # aborted, not run to its budget
        ab = [e for e in b.events() if e.get("ev") == "abort"]               # rehearsal 2, O2: the abort is an event
        self.assertEqual([(e["seq"], e["reason"], e["step"], e["sent"]) for e in ab], [(lr.seq, 1, "S1 A/A line", True)])
        self.assertIn("no RESULT by the budget", ab[0]["why"])
        self.assertLess(b.disc.steps[xr.seq]["t"] - (lr.started + 110.0), 2.0)  # XOR ran at once, not "busy"

    def test_every_attempt_has_a_check_entry_and_the_counts_are_labelled(self):
        """Rehearsal 2, O4: the summary screen said "18 of 25" while check.jsonl had 19 of 23 ok: the three S8 lines
        that timed out with no RESULT had no check entry, and END's own was in it. Every attempt now has one (ok is
        its outcome done), so the entries before END are the screen's count; summary.json lists the three counts,
        each labelled."""
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=1200, stamped=1),
                       budget=100, retry=False)     # past the helper's wait (budget + 10 s, or 1200 fields at 30/s + 30 s)
        b = self.bench(cfg=disc_cfg(fps=10.0), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line,
                                                     ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)])
        self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        self.assertEqual([x[2] for x in b.outcomes()], ["done", "failed", "done"])
        checks = b.events("check")
        self.assertEqual([(c["step"], c["ok"]) for c in checks], [("S0 IDENT", True), ("S1 A/A line", False),
                                                                  ("S8 END", True)])
        self.assertFalse(checks[1]["checked"])                       # no RESULT: the checker never saw it
        self.assertIn("no RESULT by the budget", checks[1]["problems"][0])
        end = b.lab.session.history[-1]
        self.assertEqual((end.params["done"], end.params["steps"]), (1, 2))  # the screen's: the check entries before END
        summ = json.load(open(os.path.join(b.lab.log.dir, "summary.json")))
        t = summ["before_end"]
        self.assertEqual(t["helper"], dict(attempts=2, passed=1))
        self.assertEqual(t["disc"], dict(ran=end.result["steps"], status_ok=end.result["ok"]))
        self.assertIn("status 0", t["what"]["disc"])
        self.assertIn("checker", t["what"]["helper"])

    def test_a_dial_with_a_refused_command_fails_with_bad_params(self):
        dial = ls.Step("S2 dial bad", 2, lw.P_DIAL, dict(setup=0, ec=0, comp=0, mod=0, rep=0, cmds=[(1, "AT& W")]),
                       budget=30, expect_drop=True)
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), dial])
        self.assertTrue(self.run_until(ended(b), 60))
        self.assertEqual([x[1:] for x in b.outcomes()[1:]], [(0, "failed"), (1, "failed"), (2, "failed")])
        self.assertIn("bad params", b.lab.session.history[1].why)

    def test_ends_bytes_waiting_are_what_its_own_window_writes(self):
        """Rehearsal 2, O3: END's "bytes still waiting" (A 212 B, B 68 B) while both records read whole. It is what
        was buffered when END's body was made (the last window's SDW record, END's own STEP record, and a stale
        RESULT if a step was aborted), and END's own window writes it with END and its RESULT (A: 212 + 25 + 68 =
        305 B, the window's SDDONE). The checker holds it to that; a window that wrote less left bytes off the card."""
        xor = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)
        end = lambda: ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)      # noqa: E731
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), xor, end()])
        self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
        self.assertEqual([x[2] for x in b.outcomes()], ["done"] * 3, b.outcomes())
        r = b.lab.session.history[-1]
        recs, off = lw.records(bytes(b.disc.sd))
        self.assertEqual(off, len(b.disc.sd))
        self.assertEqual([t for t, _ in recs[-4:]], [lw.R_SDW, lw.R_STEP, lw.R_END, lw.R_RESULT])
        waiting = sum(7 + len(p) for _, p in recs[-4:-2])           # the SDW and END's STEP: buffered at END
        self.assertEqual(r.result["pending"], waiting)
        self.assertEqual(r.helper["sddone"][-1]["bytes"], waiting + sum(7 + len(p) for _, p in recs[-2:]))
        b2 = self.bench(cfg=disc_cfg(end_window_short=10), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), end()])
        self.assertTrue(self.run_until(ended(b2), 60), b2.outcomes())
        self.assertEqual(b2.outcomes()[-1][2], "incomplete")
        self.assertIn("END's window wrote", b2.lab.session.history[-1].why)

    def test_an_unsupported_probe_is_skipped_not_retried(self):
        xor = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)
        b = self.bench(cfg=disc_cfg(unsupported=("XOR",)), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), xor])
        self.assertTrue(self.run_until(ended(b), 60))
        self.assertEqual(b.outcomes()[1:], [("S4 XOR", 0, "skipped")])

    def test_s5_logs_the_consoles_field_rate(self):
        """Rehearsal 1, N4 (logging only): S5 stalled with the emulators at ~25 fields a second against wall-clock
        deadlines. Each window logs the console's field rate (its common block's fields over the window's time), and
        once a second the console's run, the runs released and the queue, so "console too slow" can be told from the
        helper's release logic."""
        seat = lab_seats.seat_step(None, SES, "good", 600)
        b = self.bench(cfg=disc_cfg(fps=25.0), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT),
                                                     ls.Step(seat.name, 5, lw.P_SEAT, seat.params, budget=40,
                                                             raw_s=seat.raw_s, blobs=seat.blobs, meta=seat.meta,
                                                             retry=False)])
        self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        h = b.lab.session.history[1].helper["seats"]
        self.assertAlmostEqual(h["console_fps"], 25.0, delta=2.0)
        self.assertTrue(h["console_slow"])
        rates = [e for e in b.events("seats") if e.get("ev") == "rate"]
        self.assertGreaterEqual(len(rates), 5)
        self.assertTrue(all({"run", "released", "queue", "runs_per_s"} <= set(e) for e in rates), rates[:2])
        end = [e for e in b.events("seats") if e.get("ev") == "console_rate"]
        self.assertEqual(len(end), 1)
        self.assertEqual(b.lab.session.history[1].why.count("console"), 0)    # logged, never a check

    def test_a_wrong_seat_hash_is_incomplete_and_repeats(self):
        seat = lab_seats.seat_step(None, SES, "good", 1300)
        b = self.bench(cfg=disc_cfg(seat_hash_bad=True), plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat])
        self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        self.assertEqual([x[1:] for x in b.outcomes()[1:]], [(0, "incomplete"), (1, "incomplete"),
                                                             (2, "incomplete")])
        self.assertIn("W6", b.lab.session.history[1].why)

    def test_exit_grants_its_window_then_the_console_comes_back_and_is_identified_again(self):
        ex = ls.Step("S6 EXIT to SBWH4", 6, lw.P_EXIT, dict(why=6), budget=60, expect_drop=True)
        xor = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), ex, xor])
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        self.assertEqual([x[0] for x in b.outcomes()], ["S0 IDENT", "S6 EXIT to SBWH4", "S0 IDENT again", "S4 XOR"])
        self.assertTrue(all(x[2] == "done" for x in b.outcomes()))
        notes = [p for t, p in lw.records(bytes(b.disc.sd))[0] if t == lw.R_NOTE]
        self.assertIn(8, [p[0] for p in notes])                    # the EXIT note, written in its window
        self.assertEqual(b.client.disc.calls, 2)


class Peers(LabCase):
    """Two helpers linked (the lab peer): the gate's comparison, B7, H1 and S5 with both real seats."""

    def pair(self, plan, cfg_b=None, md5_b=None, cfg_a=None, plan_b=None, **opt):
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        la.set_local(name="ALICE", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        a = self.bench(links=la, plan=plan, role="A", cfg=cfg_a, **opt)
        b = self.bench(links=lb, plan=plan if plan_b is None else plan_b, role="B", cfg=cfg_b, **opt)
        if md5_b:
            b.lab.helper_md5 = md5_b
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.run_until(lambda: a.lab.peer() is not None and b.lab.peer() is not None, 10, dt=0.01)
        self.assertIsNotNone(a.lab.peer())
        return a, b

    def test_two_consoles_line_s5_and_probes(self):
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT),        # noqa: E731
                        ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=600,
                                                                  stamped=1), budget=30, meta=dict(sync=True))]
        a, b = self.pair(plan())
        a.lab.opts.plan = plan() + [lab_seats.seat_step(a.lab, SES, "good", 1300)]
        b.lab.opts.plan = plan() + [lab_seats.seat_step(b.lab, SES, "good", 1300)]     # B plays seat 1, as in a lab
        a.lab.session = b.lab.session = None
        # the plans are made when the session starts: restart both on a fresh call
        for x in (a, b):
            x.client.close()
            x.client = fake.Client(x.srv.addr[1], clock=self.clock, cfg=disc_cfg(), sb=sb)
            x.disc = x.client.disc
        a.lab.opts.plan = plan() + [lab_seats.seat_step(a.lab, SES, "good", 1300)]
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 300), (a.outcomes(), b.outcomes()))
        self.assertEqual(b.lab.sid, SES)                            # B took the session A picked
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done"] * 3, x.outcomes())
        ga = json.load(open(os.path.join(a.lab.log.dir, "gate.json")))
        self.assertTrue(ga["ok"] and ga["peer"]["md5"] == ga.get("peer", {}).get("md5"))
        line = a.lab.session.history[1].helper["line"]
        self.assertGreater(line["rx"], 100)                         # hop 6: B5s saying what the Saturn read last
        self.assertGreater(line["fwd"], 100)
        self.assertGreater(line["peer_out"], 100)                   # B's B5s reached A's Saturn as B7
        self.assertTrue(any(e.get("ev") == "peer_in" and e["delivered"] for e in a.events("stamps")))
        echoes = [e for e in a.events("probes") if e.get("ev") == "echo"]
        self.assertGreater(len(echoes), 100)                        # H1 at 60 Hz, four stamps each
        self.assertTrue(all("rtt_ns" in e and "offset_ns" not in e and "ab_ns" not in e for e in echoes))
        a.lab.finish()
        summ = json.load(open(os.path.join(a.lab.log.dir, "summary.json")))
        self.assertTrue(summ["valid"], summ)
        self.assertEqual(summ["h1"]["samples"], len(echoes))
        self.assertLess(abs(summ["h1"]["drift_ppm"]), 1.0)
        sa = a.lab.session.history[2].helper["seats"]
        sbb = b.lab.session.history[2].helper["seats"]
        self.assertTrue(sa["has_peer"] and sbb["has_peer"])
        self.assertEqual(sa["crcs"], sbb["crcs"])                   # W6: both consoles got the same runs
        self.assertEqual(sa["watcher_waits"], 0)                    # W4

    def test_two_consoles_input_stress_every_change_in_order_and_on_time(self):
        n = lab_seats.stress_tail_run(lab_seats.STRESS_DELAY) + 60           # the script, and a second past it
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), lab_seats.stress_step(None, SES, n)],
                         plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), lab_seats.stress_step(Lab_B, SES, n)])
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        for x, me in ((a, 0), (b, 1)):
            checks = [(c["step"], c.get("attempt"), c.get("problems")) for c in x.events("check")]
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"],
                             "console %s: %s; why %s; check %s" % (x.name, x.outcomes(),
                                                                   [r.why for r in x.lab.session.history], checks))
            rep = x.lab.session.history[1].helper["seats"]["stress"]
            self.assertTrue(rep["intact"], rep)
            self.assertEqual(rep["max_changes_per_s"], 60, json.dumps(rep)[:3000])
            self.assertEqual([s["seat"] for s in rep["seats"]], [me, 1 - me])
            for s in rep["seats"]:
                self.assertEqual(s["applied"], s["changes"])
                self.assertNotIn("delay_runs", s)                       # always the delay under lockstep
            self.assertEqual(rep["seats"][0]["delay_fields"]["median"], lab_seats.STRESS_DELAY)
            self.assertNotIn("delay_fields", rep["seats"][1])           # no clock of the peer's read here
        # B's compact numbers go out when its step ends (Lab._send_mine), a datagram: A may end before it is in (step
        # 4's flake hunt: with the fake discs' reads a step late now and then, 2 runs in 4 read A's copy as None)
        self.assertTrue(self.run_until(lambda: ((a.lab.peer_state.get("mine") or {}).get("stress") or {}).get("intact")
                                       is not None, 10), a.lab.peer_state.get("mine"))
        self.assertEqual(a.lab.peer_state["mine"]["label"], "B")
        self.assertTrue(a.lab.peer_state["mine"]["stress"]["intact"])
        self.assertTrue(any(l.startswith("INPUT B ") for l in lab_summary.screen(a.lab)))

    def test_the_input_stress_goes_on_when_our_consoles_first_pad_never_reached_us(self):
        """R11's flake (#20 19:01Z, B0 = A: "SEAT applied 8 runs ... B's seat 0 played as a virtual seat from run 8"),
        and B in S92161FE's real stress window ("run 8 waited 2.0 s", peer_max -1): the lockstep step takes our own pad
        only from our console's packet for that run, and the console's first ones came before the window opened here
        (its ACK later), so sample 0 (run 8, the delay) was never decided and our release stopped there for good. A
        sample our console moved past with no packet for it plays the pad before it, as lsnet.h's v2 and the room's
        relay do."""
        n = lab_seats.stress_tail_run(lab_seats.STRESS_DELAY) + 60
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), lab_seats.stress_step(None, SES, n)],
                         plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), lab_seats.stress_step(Lab_B, SES, n)],
                         cfg_a=disc_cfg(ack_delay_s=0.5))            # A's window opens here 0.5 s after its console's
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"],
                             "console %s: %s" % (x.name, [r.why for r in x.lab.session.history]))

    def test_a_delay_over_the_round_trip_leaves_the_console_no_wait(self):
        """#20 S92161FE (R11 21:01Z): the lab sent at most QUEUE = 7 bundles ahead of the console (a v1 hook's 8) while
        SBLINK's hook holds LS_QN 32 and the host model is told LS_QUEUE2: a round trip over 7 fields left the console
        waiting on every run whatever the delay, and every wait after a lowering put it back. At a fixed delay over
        the round trip the console has its bundles in time."""
        seat = lab_seats.seat_step(None, SES, "good", 1800, seats=4, mode="fixed", delay=22, name="S5 4 seats fixed 22")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1800, seats=4, mode="fixed", delay=22, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b],
                         cfg_a=disc_cfg(delay_s=0.125), cfg_b=disc_cfg(delay_s=0.005))
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        res = a.lab.session.history[1].result
        self.assertLess(res["stalls"], res["runs"] * 0.05, (res["stalls"], res["runs"]))

    def s5_pair(self, seat, start=None, cfg=None):
        """Both consoles in one S5 window (A the lab host); start: LS_DELAY for an adaptive one's first delay; cfg: both
        fake discs' faults."""
        m = seat.meta
        seat_b = lab_seats.seat_step(Lab_B, SES, m["profile"], seat.params["fields"], seats=m["seats"], mode=m["mode"],
                                     delay=m["delay"] or lab_seats.DELAY, name=seat.name)   # B plays seat 1, as in a lab
        plan = lambda s: [ls.Step("S0 IDENT", 0, lw.P_IDENT), s]          # noqa: E731
        old = sb.LS_DELAY
        if start is not None:
            sb.LS_DELAY = start
        try:
            a, b = self.pair(plan(seat), plan_b=plan(seat_b), cfg_a=disc_cfg(**cfg) if cfg else None,
                             cfg_b=disc_cfg(**cfg) if cfg else None)
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        finally:
            sb.LS_DELAY = old
        return a, b

    def test_the_periodic_copy_of_our_numbers_is_not_recomputed_in_the_loop(self):
        """Step 4 (#20, S92161FE, B's stamps): every 15 s (PEER_MINE_S) B's helper stopped reading for 0.8 s at 12:58,
        1.5 s at 13:34 and 3.4 s at 15:02 (A's datagrams came in bursts, each that late): _send_mine recomputed
        lab_summary.mine, whose modem leg sorts every PING and LINE sample of the session, in the helper's loop, on a
        DreamPi. It is computed when a step ends (it changes then); the periodic resend repeats that copy."""
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT),               # noqa: E731
                        ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=6000,
                                                                  stamped=1), budget=200, meta=dict(sync=True))]
        a, b = self.pair(plan())
        calls = []
        real = lab_summary.mine

        def counted(lab):
            calls.append(lab.label)
            return real(lab)
        lab_summary.mine = counted
        try:
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 300), (a.outcomes(), b.outcomes()))
            n = calls.count("A")
            sent = [e for e in b.events() if e.get("ev") == "peer" and e.get("op") == "mine"]
            steps = len(a.lab.session.history)
            self.assertLessEqual(n, steps + 2, "mine() computed %d times for %d steps" % (n, steps))
            self.assertGreater(len(sent), steps)                # the copy still goes every PEER_MINE_S
        finally:
            lab_summary.mine = real

    def test_a_paired_line_one_console_redoes_is_redone_by_both(self):
        """Step 4 (#20, S92161FE): each console redid only the lines that failed for it, so B redid "S2 line comp_off
        #1" attempt 1 alone (A had it done at attempt 0) and fell 7-9 minutes behind; every redo ran with no peer. A
        paired (sync) line one console redoes, both redo: the other is told and queues the same attempt."""
        line = lambda: ls.Step("S3 A/A line", 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120,   # noqa
                                                                  stamped=1), budget=30, meta=dict(sync=True))
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT), line(), ls.Step("S8 END", 8, lw.P_END, retry=False)]  # noqa
        a, b = self.pair(plan(), plan_b=plan(), cfg_b=disc_cfg(status={"LINE": 3}))
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        line_a = [(n, at) for n, at, _ in a.outcomes() if n == "S3 A/A line"]
        line_b = [(n, at) for n, at, _ in b.outcomes() if n == "S3 A/A line"]
        self.assertEqual(line_a, line_b)
        self.assertEqual([at for _, at in line_a], [0, 1, 2])

    def test_a_peer_waiting_at_an_earlier_steps_start_is_behind(self):
        """Step 4 (#20, S92161FE, 13:32-13:33): B waited at the start of "S2 line comp_off #1" (its "where" said no
        step), so A's barrier for S3 did not take B as behind and ran S3 alone after PEER_WAIT_S. A peer waiting to
        start an earlier step of the plan is behind: its "where" names that step."""
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT),                   # noqa: E731
                        ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                                budget=30, meta=dict(sync=True), retry=False),
                        ls.Step("S3 A/A line", 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=120, stamped=1),
                                budget=30, meta=dict(sync=True))]
        a, b = self.pair(plan(), plan_b=plan())
        b.lab._barrier = lambda step, attempt=0: step.name != "S1 A/A line"     # B holds at S1's start
        self.assertTrue(self.run_until(lambda: any(n == "S1 A/A line" for n, _, _ in a.outcomes()), 120))
        self.run_until(lambda: False, lab_mode.PEER_WAIT_S + 20)      # A at S3's start, B still at S1's
        self.assertFalse([n for n, _, _ in a.outcomes() if n == "S3 A/A line"], a.outcomes())
        self.assertFalse(b.outcomes()[1:], b.outcomes())

    def test_a_line_whose_peer_was_in_another_step_is_not_done(self):
        """Step 4 (#20, S92161FE): A's barrier for "S3 A/A line" ran out (peer_not_there) and A ran it alone, but B's
        Saturn was in its own redo of an S2 line, so B5s from it came and A's S3 counted as done, paired with a
        different line of B's. A paired line run without the lab peer in the same step is not done."""
        line = lambda n: ls.Step(n, 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=600, stamped=1),  # noqa
                                 budget=30, meta=dict(sync=True), retry=False)
        old = lab_mode.PEER_WAIT_S
        lab_mode.PEER_WAIT_S = 3.0
        try:
            a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), line("S3 A/A line")],
                             plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line("S2 line x #1")])
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 200), (a.outcomes(), b.outcomes()))
        finally:
            lab_mode.PEER_WAIT_S = old
        self.assertTrue([e for e in a.events() if e.get("ev") == "peer_not_there"])
        r = [x for x in a.lab.session.history if x.step.name == "S3 A/A line"][0]
        self.assertNotEqual(r.outcome, "done", r.why)
        self.assertIn("not in this step", r.why)

    def test_a_console_away_in_a_running_session_keeps_its_lab_peer(self):
        """Step 4 (#20, S92161FE, B's journal): 11 times "left the lobby (our Saturn has been away 2 minutes): hung up
        on 1", the lab peer, while B's Saturn was slow to come back from an S2 redial, mid-session. A console away in
        a running lab session is the session's to judge (a DIAL's budget, console lost): the lobby's away rule never
        hangs up the lab peer then."""
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        b = self.bench(links=lb, plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT),
                                       ls.Step("S3 A/A line", 3, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0,
                                                                                  fields=60000, stamped=1),
                                               budget=3000)])
        self.assertTrue(self.run_until(lambda: b.lab.session is not None and b.lab.session.history, 60))
        L = b.srv.helper.links
        b.client.close()                                        # our Saturn is away (a redial slow to come back)
        b.step = lambda: b.srv.step(0)
        self.run_until(lambda: not L.present, 10)
        L.lobby_on, L.in_lobby, L.online = True, True, True
        L.absent_since = self.clock.t - (sb.GONE_LEAVE_S - 5)   # away almost 2 minutes, and on past them
        self.assertIsNone(b.lab.session.stopped)
        self.run_until(lambda: False, 30.0)
        self.assertTrue(L.in_lobby)

    def test_the_dreampi_service_switch_runs_off_the_helpers_loop(self):
        """Step 4 (#20, S92161FE, B's journal 12:46:46-53): `sudo sh dreampi_lab.sh stop` ran inside the helper's loop
        for 7 s, and every datagram of the lab peer waited (7.3 s late). The switch runs on its own thread; the loop
        notes it (and writes the wrapper's control file after a switch to it) once it is done."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)

        class Log:
            def __init__(self):
                self.rows = []

            def write(self, stream, **kw):
                self.rows.append(kw)

        class Opts:
            service_cmd = staticmethod(lambda mode: time.sleep(0.5))

        class Lab:
            opts, log, service_pending, service_mode = Opts(), Log(), "wrapper", "dreampi"
            pending_ctl = (os.path.join(tmp, "ctl.json"), dict(setup="S2-x"))
        lab = Lab()
        t0 = time.monotonic()
        lab_matrix.service_switch(lab)
        self.assertLess(time.monotonic() - t0, 0.2)                     # the loop goes on
        end = time.monotonic() + 5
        while time.monotonic() < end and not [r for r in lab.log.rows if r.get("ev") == "service"]:
            lab_matrix.service_poll(lab)
            time.sleep(0.02)
        self.assertEqual([r.get("done") for r in lab.log.rows if r.get("ev") == "service"], [True])
        self.assertEqual(lab.service_mode, "wrapper")
        self.assertTrue(os.path.exists(os.path.join(tmp, "ctl.json")))

    def test_a_dials_late_result_and_the_saturns_dial_record_are_kept(self):
        """Step 4 (#20, S92161FE): B's slow dials ended "no RESULT by the budget + 10 s"; the disc's DIAL RESULT came
        later ("result_again", seq only) and was dropped, with its commands, CONNECT and ATD time. A RESULT for a step
        already over is decoded and logged whole; and each call's LT_GO dial record ("N3 AT? Z no answer") is
        logged with it."""
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S8 END", 8, lw.P_END, retry=False)])
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        self.assertTrue(all("dial" in e for e in b.events() if e.get("ev") == "lt_go"))
        body = lw.dial_result(2, [(0, "OK", "ATZ"), (0, "none", "AT?")], "CONNECT 14400", 125)
        com = lw.common_block()
        payload = struct.pack(">IHBBBBBB", SES, 777, 2, lw.P_DIAL, 0, 0, 0, 1) + com + body
        b.lab.session.on_msg(lw.parse(lw.T_RESULT, payload))
        late = [e for e in b.events() if e.get("ev") == "result_late"]
        self.assertEqual(len(late), 1, late)
        self.assertEqual(late[0]["seq"], 777)
        self.assertEqual(late[0]["result"]["connect"], "CONNECT 14400")
        self.assertEqual(late[0]["result"]["atd_fields"], 125)
        self.assertEqual([c["text"] for c in late[0]["result"]["commands"]], ["ATZ", "AT?"])

    def test_a_lab_seat_datagram_lost_on_the_internet_is_sent_again(self):
        """Step 4 (#20, S92161FE, S5 4 seats fixed 12 attempt 0): B's release stopped at run 5355 for 2.0 s while A's
        LAB_SEAT datagrams kept coming (quiet_ms 24.1, peer_max 8009): run 5355's value alone never came. Each run's
        value rides in the datagram that decided it and the REDUNDANT after it; a run whose copies were all lost was
        never sent again, so B played A's seat as a virtual seat from 5355 and the rows were not paired. A run the
        lab peer has passed but we lack is asked for, and sent again."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12,
                                   name="S5 4 seats fixed 12")
        m = seat.meta
        seat_b = lab_seats.seat_step(Lab_B, SES, m["profile"], 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        plan = lambda s: [ls.Step("S0 IDENT", 0, lw.P_IDENT), s]          # noqa: E731
        a, b = self.pair(plan(seat), plan_b=plan(seat_b))
        send, LOST = a.lab.peer_send_raw, 600
        dropped = []

        def lossy(kind, payload):
            if kind == 0x14 and len(payload) >= 7:
                lo, n = struct.unpack(">IB", payload[2:7])
                if lo <= LOST < lo + n and len(dropped) < 1 + lab_seats.REDUNDANT:
                    dropped.append(lo)
                    return True                                 # every copy of run 600 lost on the internet
            return send(kind, payload)
        a.lab.peer_send_raw = lossy
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        self.assertTrue(dropped)
        self.assertFalse([e for e in b.events("seats") if e.get("ev") == "peer_seat"])
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], [r.why for r in x.lab.session.history])

    def test_s5_four_seats_two_real_two_virtual(self):
        """#20, 19:03Z: a 4-seat config (2 real + 2 virtual) beside the 10-seat one. The disc hashes all 10 of
        lsnet's seats every run (labseat.c), so the helper's W6 hash pads the 4-seat row with six zero pads."""
        a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12,
                                                name="S5 4 seats fixed 12"))
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], x.outcomes())
            r = x.lab.session.history[1]
            self.assertEqual(len(r.result["presses"]), 4)
            self.assertEqual(r.helper["seats"]["seats"], 4)
            self.assertEqual(r.helper["seats"]["delay_runs"].keys(), {12})
            self.assertFalse(r.helper["seats"]["delay_changes"])
        self.assertEqual(a.lab.session.history[1].helper["seats"]["crcs"],
                         b.lab.session.history[1].helper["seats"]["crcs"])
        rows = [e for e in a.events("seats")]
        self.assertTrue(rows and all((e["seats"], e["delay_mode"], e["delay"]) == (4, "fixed", 12) for e in rows),
                        [e for e in rows if (e.get("seats"), e.get("delay_mode")) != (4, "fixed")][:3])

    def test_a_running_lab_session_is_not_idle_in_the_lobby(self):
        """R11's rerun (#20, 11:32Z): "left the lobby (idle for 10 minutes)" during S5, on both helpers: the lobby
        counts only POLLs, HELLOs and a lockstep game as touches, and a lab step is none of them, so the lab peer's link
        was hung up and the session lost S6-S8. A running lab session is activity; once it ends, idleness counts
        again."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, name="S5 x")
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat])
        raw = lambda x: x.lab.session and x.lab.session.run and x.lab.session.run.state == "raw"   # noqa: E731
        self.assertTrue(self.run_until(lambda: raw(a) and raw(b), 60), (a.outcomes(), b.outcomes()))
        for x in (a, b):
            x.srv.helper.links.last_touch = self.clock.t - 2 * sb.IDLE_LEAVE_S
        self.run_until(lambda: False, 1.0)
        for x in (a, b):
            self.assertLess(self.clock.t - x.srv.helper.links.last_touch, 0.5, x.name)
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 120), (a.outcomes(), b.outcomes()))
        self.run_until(lambda: False, 3.0)
        for x in (a, b):
            self.assertGreaterEqual(self.clock.t - x.srv.helper.links.last_touch, 2.5, x.name)

    def test_a_waits_for_the_peers_saturn_not_only_its_helper(self):
        """Mixed session (#20, B5F9598): B was a DreamPi helper, up and linked while its Saturn sat in Aether's menu.
        A's IDENT waited only for B's helper's HELLO, so A ran S0 and S1 alone. A now waits until B's HELLO says its
        Saturn is in the link test."""
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        la.set_local(name="ALICE", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S8 END", 8, lw.P_END, retry=False)]
        a = self.bench(links=la, plan=plan, role="A")
        b = self.bench(links=lb, plan=plan, role="B")
        b.client.close()                                # B's Saturn is not on its helper yet
        b.step = lambda: b.srv.step(0)
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.assertTrue(self.run_until(lambda: a.lab.peer_state.get("hello"), 20, dt=0.01))
        self.run_until(lambda: False, 30)
        self.assertFalse(a.lab.session.history, "A ran %s before B's Saturn came" % a.outcomes())
        b.client = fake.Client(b.srv.addr[1], clock=self.clock, cfg=disc_cfg(), sb=sb)
        b.disc = b.client.disc
        del b.step
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 120), (a.outcomes(), b.outcomes()))
        self.assertEqual([o for _, _, o in a.outcomes()], ["done", "done"])

    def test_b_runs_the_plan_a_was_given(self):
        """Step 4 (#20, F5C2E51): A ran §10.2's plan file, B (no --lab-plan) built the full plan from the same session
        id, so B was at "S2 line v14 #1" while A was at "S3 dial default": B's lines had no peer. The runbook's "B takes
        the session and the plan from A" now holds: A's HELLO carries its plan, and B builds that."""
        path = os.path.join(self.tmp, "plan.json")
        with open(path, "w") as fh:
            json.dump(["S0 IDENT", "S0 modem probe", "S3 dial default", "S3 A/A line",
                       {"step": "S5 10 seats adaptive", "seats": 4}, "S8 END"], fh)
        a, b = self.pair(path, plan_b="full")
        self.assertTrue(self.run_until(lambda: a.lab.session is not None and b.lab.session is not None, 30))
        self.assertEqual(a.lab.plan_names, ["S0 IDENT", "S0 modem probe", "S3 dial default", "S3 A/A line",
                                            "S5 10 seats adaptive", "S8 END"])
        self.assertEqual(b.lab.plan_names, a.lab.plan_names)
        self.assertEqual(b.lab.plan_steps[4].meta["seats"], 4)

    def test_a_console_waiting_for_its_lab_peer_is_not_idle_in_the_lobby(self):
        """Step 4 (#20, 2026-12-08 03:55Z): B ran SBLINK first and waited for A; B has no session until A's HELLO,
        so the touch above never ran, and after 10 minutes B's helper left room 97's lobby ("idle for 10 minutes"):
        A's look found nobody waiting. Waiting for the lab peer in link test is activity too."""
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        b = self.bench(links=lb, plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT)], role="B")
        self.assertTrue(self.run_until(lambda: b.lab.ltgo is not None, 30))
        self.assertIsNone(b.lab.session)                            # B: no session before A's HELLO
        b.srv.helper.links.last_touch = self.clock.t - 2 * sb.IDLE_LEAVE_S
        self.run_until(lambda: False, 1.0)
        self.assertLess(self.clock.t - b.srv.helper.links.last_touch, 0.5)

    def test_s5_never_sends_more_than_a_fifo_in_a_field_and_a_half(self):
        """Our pair after the go-back (#20 fix round): 126 overruns in one 18,000-field window, the go-backs' resends
        overrunning again. S5 gave 16 bytes at each of its own field edges: 16 just before an edge and 16 just after
        it reach a FIFO read once a field together, and a console under 60 fields a second reads less than that. As
        the room's sender does (LS_FIFO bytes in any LS_FIFO_WIN_S), S5 never writes more than a FIFO (16 bytes a
        read) in a field and a half."""
        sent = {}
        orig = lab_seats.SeatRunner.raw_tick

        def tick(self_, run, session, now):
            port = self_.lab.port
            if not getattr(port, "_t", None):
                raw = port.raw

                def counted(data, _raw=raw, _lab=self_.lab):
                    ok = _raw(data)
                    if ok:
                        sent.setdefault(_lab.label, []).append((_lab.clock(), len(data)))
                    return ok
                port.raw, port._t = counted, True
            return orig(self_, run, session, now)
        lab_seats.SeatRunner.raw_tick = tick
        try:
            self.s5_pair(lab_seats.seat_step(None, SES, "typical", 1300, mode="adaptive", name="S5 10 seats adaptive"))
        finally:
            lab_seats.SeatRunner.raw_tick = orig
        win = sb.LS_FIFO_WIN_S
        for who, w in sent.items():
            worst = max(sum(n for t, n in w[i:] if t - w[i][0] < win - 1e-9) for i in range(len(w)))
            self.assertLessEqual(worst, lab_seats.FIFO_READ, who)

    def test_s5_sends_a_lost_bundle_again(self):
        """R11's rerun (#20, 11:32Z): 10 of 12 tries ended under 1,000 fields: a bundle lost on the modem leg (an
        overrun) left the console waiting for it, the helper held the runs after it for the console's queue, and the
        disc ended the window on 180 fields of silence. The room's lockstep goes back to a run the console still
        asks for (LS_STALL) once it was sent LS_NAK_S ago; S5 does too, and counts it."""
        a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12,
                                                name="S5 4 seats fixed 12"),
                            cfg=dict(seat_fifo=True, seat_lose=(5, 200, 201, 900)))
        for x in (a, b):
            r = x.lab.session.history[1]
            self.assertEqual(r.outcome, "done", (x.name, r.why))
            self.assertGreater(r.result["runs"], 1150, x.name)          # the window is 1,300 fields; each loss waits
            self.assertGreaterEqual(r.helper["seats"]["gobacks"], 4, (x.name, r.helper["seats"]["gobacks_first"]))
            self.assertTrue([e for e in x.events("seats") if e["ev"] == "goback"], x.name)
        self.assertEqual(a.lab.session.history[1].helper["seats"]["crcs"],
                         b.lab.session.history[1].helper["seats"]["crcs"])

    def test_s5_goes_back_at_labseats_stall_cadence(self):
        """R11's pair (#20, 12-05 18:06Z) asked whether the go-back holds at labseat.c's real cadence: stall() sends
        LS_STALL as its wait begins, then one every 0x2000 spins (195-200 ms apart on the MiSTer), never every 2
        fields as our fake disc did. The first STALL comes before LS_NAK_S has passed since the bundle went; the next
        ones do not. A lost bundle is sent again by the third STALL at the latest, well inside the 180 silent fields
        that would end the window."""
        a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12,
                                                name="S5 4 seats fixed 12"), cfg=dict(seat_lose=(300,)))
        for x in (a, b):
            self.assertEqual(x.disc.cfg["stall_every_s"], 0.2)
            r = x.lab.session.history[1]
            self.assertEqual(r.outcome, "done", (x.name, r.why))
            gb = [e for e in x.events("seats") if e["ev"] == "goback"]
            self.assertEqual([e["run"] for e in gb], [300], (x.name, gb))
            self.assertGreaterEqual(gb[0]["sent_ms_ago"], 1000 * sb.LS_NAK_S)
            self.assertLess(gb[0]["sent_ms_ago"], 1000 * sb.LS_NAK_S + 250)       # one STALL period past the NAK age
            lost = [s for s in r.result["stall_list"] if s["run"] == 300]
            self.assertTrue(lost and lost[0]["fields"] < 60, (x.name, lost))
        self.assertEqual(a.lab.session.history[1].helper["seats"]["crcs"],
                         b.lab.session.history[1].helper["seats"]["crcs"])

    def test_s5_plays_on_when_the_lab_peers_console_is_gone(self):
        """R11's pair (#20, 12-05 18:06Z): every S5 try on A ended "incomplete: SEAT applied N runs of 18000 fields",
        N the delay, with no go-back. B's console was lost (no PONG) while B's helper stayed linked, so A's seat 1
        stayed B's: the release stopped at run N, the first run that needs B's pad (released N, peer_max -1), and A's
        console ended the window on 180 silent fields. No bundle was lost; none was ever sent. A seat whose lab peer
        sends no pad for PEER_SEAT_S plays on as a virtual seat, and the step says so. Review of d3b0f40: it then said
        "done", a window A played alone; it is incomplete, and its why names the seat."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        self.assertTrue(self.run_until(lambda: b.lab.session is not None and b.outcomes()[:1] == [
            ("S0 IDENT", 0, "done")], 60), b.outcomes())
        b.disc.cfg["silent_from"] = self.clock.t           # B's console is gone; its helper stays linked
        with self.assertLogs("sbhelper", level="INFO") as cm:
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        self.assertEqual(a.outcomes()[:2], [("S0 IDENT", 0, "done"), ("S5 4 seats fixed 12", 0, "incomplete")],
                         [r.why for r in a.lab.session.history])
        self.assertTrue(all(o != "done" for _, _, o in a.outcomes()[1:]), a.outcomes())
        r = a.lab.session.history[1]
        self.assertIn("seat 1 played as a virtual seat from run 12", r.why)
        h = r.helper["seats"]
        self.assertGreater(r.result["runs"], 1100)
        self.assertEqual((h["peer_virtual"]["seat"], h["peer_virtual"]["run"], h["peer_virtual"]["peer_max"]),
                         (1, 12, -1))
        self.assertEqual(h["gobacks"], 0)
        self.assertTrue([e for e in a.events("seats") if e["ev"] == "peer_seat" and e["run"] == 12])
        self.assertTrue([m for m in cm.output if "seat 1 is a virtual seat from run 12" in m], cm.output)
        self.assertTrue(all(o == "failed" for _, _, o in b.outcomes()[1:]), b.outcomes())

    def test_s5_adaptive_b_plays_on_when_the_lab_hosts_console_is_gone(self):
        """Review of d3b0f40: in adaptive mode B releases no run at or past the lab host's horizon, which starts at the
        first delay and moves only with A's datagrams once A's console runs. A's console lost after IDENT (its helper
        up) held B at run d0 for good: released 4, horizon_held 1, peer_virtual None, every attempt incomplete on "no
        rows from the lab peer". The horizon hold is a wait on the lab peer's seat too: after PEER_SEAT_S B's seat 0
        plays as a virtual seat, B decides its own delay from then on, and B's console plays the window out."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="adaptive", name="S5 4 seats adaptive")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="adaptive", name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        self.assertTrue(self.run_until(lambda: a.lab.session is not None and a.outcomes()[:1] == [
            ("S0 IDENT", 0, "done")], 60), a.outcomes())
        a.disc.cfg["silent_from"] = self.clock.t           # A's console is gone; its helper stays linked
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 600), (a.outcomes(), b.outcomes()))
        rb = [r for r in b.lab.session.history if r.step.name == seat.name]
        self.assertTrue(rb, b.outcomes())
        h = rb[0].helper["seats"]
        self.assertGreater(rb[0].result["runs"], 1100, (h.get("released"), h.get("horizon_held"), rb[0].why))
        self.assertEqual(h["peer_virtual"]["seat"], 0, h["peer_virtual"])
        self.assertTrue([e for e in b.events("seats") if e["ev"] == "peer_seat" and e["seat"] == 0])
        self.assertNotIn("no rows from the lab peer", rb[0].why)
        self.assertEqual(rb[0].outcome, "incomplete", rb[0].why)       # B played the window alone: not a paired one
        self.assertIn("seat 0 played as a virtual seat from run %d" % h["peer_virtual"]["run"], rb[0].why)

    def _s5_hiccup(self, hold_s, drop):
        """A 4-seat fixed 30 pair whose B-to-A LAB_SEAT datagrams stop for hold_s from A's run 600: held and then
        delivered in order (a link that stalls), or dropped (drop)."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=30, name="S5 4 seats fixed 30")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=30, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        orig, held, win = a.lab.seats.on_datagram, [], {}

        def hiccup(p, body):
            st = a.lab.seats.st
            if st is not None and a.lab.seats.tag == lab_seats.seat_tag(seat.name, 0) and "t" not in win and \
                    st["sat_run_full"] >= 600:
                win["t"] = self.clock.t
            if "t" in win and self.clock.t - win["t"] < hold_s:
                if not drop:
                    held.append((p, body))
                return
            while held:
                orig(*held.pop(0))
            orig(p, body)
        a.lab.seats.on_datagram = hiccup
        old = lab_seats.QUEUE
        lab_seats.QUEUE = 7     # A's release 7 runs ahead of its console, so B's pads are ~20 runs ahead of it (the
        try:                    # scenario: a stall shorter than those runs plus PEER_SEAT_S is no virtual seat)
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        finally:
            lab_seats.QUEUE = old
        return seat, a, b

    def test_s5_peer_seat_is_timed_from_the_first_run_that_waits_on_it(self):
        """Review of d3b0f40: PEER_SEAT_S ran from the lab peer's last pad (from raw_start before its first), not from
        when a run first waited on its seat, so a link that stalled about 2 s while the peer's pads were still ahead of
        our release turned the seat virtual for good, and the pair's rows differed from there. A run that waits on the
        peer seat starts the clock; here B's pads are ~20 runs ahead of A's release, and a 2.15 s stall is then a 1.8 s
        wait: the seat stays B's."""
        seat, a, b = self._s5_hiccup(2.15, drop=False)
        ha = a.lab.session.history[1].helper["seats"]
        self.assertIsNone(ha["peer_virtual"], ha["peer_virtual"])
        for x in (a, b):
            self.assertEqual(x.outcomes()[1:], [(seat.name, 0, "done")], [r.why for r in x.lab.session.history])
        self.assertEqual(ha["crcs"], b.lab.session.history[1].helper["seats"]["crcs"])

    def test_s5_rows_that_differ_name_a_peer_seat_that_went_virtual(self):
        """Review of d3b0f40: one side's peer seat went virtual, the other stayed paired, and both failed "rows differ"
        with no word of the switch. The rows message carries the switch, and the verdict names it."""
        seat, a, b = self._s5_hiccup(3.5, drop=True)
        ha = a.lab.session.history[1].helper["seats"]
        self.assertEqual(ha["peer_virtual"]["seat"], 1, ha["peer_virtual"])
        self.assertGreaterEqual(ha["peer_virtual"]["waited_ms"], 1000 * lab_seats.PEER_SEAT_S)
        for x in (a, b):
            r0 = x.lab.session.history[1]
            self.assertEqual(r0.outcome, "incomplete", (x.name, r0.why))
            self.assertIn("A's seat 1 played as a virtual seat from run %d" % ha["peer_virtual"]["run"], r0.why)

    def test_s5_run_alone_has_no_peer_seat_and_feeds_no_later_attempt(self):
        """R11's rerun (#20, 12-05 18:06Z, session 3): A's console came 80 s late, so B's helper waited PEER_WAIT_S at
        S5's barrier and ran the step alone, yet with A's seat a peer seat: B stopped at run 4 (peer_max -1). Its pads
        went to A's helper all the same, kept for "an attempt not yet begun", and A's own attempt 0, 27 s later,
        played them: 142 runs with no B in the window, then a stop. A step that runs alone has no peer seat and sends
        none of its pads. Review of d3b0f40: A's barrier then passed on B's "at" for the attempt B had already run
        alone, and A's step said "done" with its seat 1 virtual from run 12. B tells A it ran that attempt alone, and
        A runs it alone too, at once."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        slow = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=900, stamped=1),
                       budget=30)                       # A only, not a sync step: A comes to S5 15 s after B
        old = lab_mode.PEER_WAIT_S
        lab_mode.PEER_WAIT_S = 8.0
        try:
            a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), slow, seat],
                             plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        finally:
            lab_mode.PEER_WAIT_S = old
        self.assertEqual([(e["step"], e["attempt"]) for e in b.events() if e.get("ev") == "peer_not_there"],
                         [(seat.name, 0)])
        hb = b.lab.session.history[1].helper["seats"]
        self.assertEqual(b.lab.session.history[1].outcome, "done", b.lab.session.history[1].why)
        self.assertFalse(hb["has_peer"])                   # seat 0 is a virtual seat from the start
        ra = [r for r in a.lab.session.history if r.step.name == seat.name]
        self.assertEqual([r.outcome for r in ra], ["done"], [r.why for r in ra])
        ha = ra[0].helper["seats"]
        self.assertFalse(ha["has_peer"])                   # A knew B had run it alone
        self.assertIsNone(ha["peer_virtual"])
        self.assertEqual([(e["step"], e["attempt"]) for e in a.events() if e.get("ev") == "peer_ran_alone"],
                         [(seat.name, 0)])
        self.assertFalse([e for e in a.events() if e.get("ev") == "peer_not_there"])     # no PEER_WAIT_S wait

    def test_s5_a_lost_alone_notice_is_not_a_paired_done(self):
        """Review of d3b0f40: a side that ran an attempt alone answers the cross-check with ok None, and the paired side
        took that as a pass. With B's word that it ran alone lost, A's attempt 0 runs paired on B's stale "at"; its seat
        1 goes virtual and B's answer is "ran this attempt alone": the attempt is incomplete, and its retry runs alone."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        slow = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=900, stamped=1),
                       budget=30)
        old = lab_mode.PEER_WAIT_S
        lab_mode.PEER_WAIT_S = 8.0
        try:
            a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), slow, seat],
                             plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
            send = b.lab._peer_send
            b.lab._peer_send = lambda m: None if m.get("op") == "alone" else send(m)     # B's notices are lost
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        finally:
            lab_mode.PEER_WAIT_S = old
        ra = [r for r in a.lab.session.history if r.step.name == seat.name]
        self.assertEqual(ra[0].outcome, "incomplete", ra[0].why)
        self.assertIn("ran this attempt alone", ra[0].why)
        self.assertIn("seat 1 played as a virtual seat", ra[0].why)
        self.assertEqual(ra[0].helper["seats"]["xcheck"]["ok"], None)
        self.assertEqual(ra[-1].outcome, "done", [r.why for r in ra])
        self.assertFalse(ra[-1].helper["seats"]["has_peer"])

    def test_the_cross_check_needs_most_of_the_steps_runs(self):
        """Review of d3b0f40: the cross-check compared the rows both sides released, so a side whose peer released
        none (m 0: ok) or a few hundred passed with its own runs far past them. The verdict is a pass only with at least
        XCHECK_SHARE of the step's fields compared, and says how many were."""
        sent = []

        class Lab:
            label = "A"
            log = None
            _peer_send = staticmethod(sent.append)
        r = lab_seats.SeatRunner(Lab())
        finals = []
        r._x_final = lambda x, v: finals.append(v)
        fields = 1300
        at = list(range(fields))
        need = int(math.ceil(lab_seats.XCHECK_SHARE * fields))
        for theirs_n, ok in ((0, False), (100, False), (need - 1, False), (need, True), (fields, True)):
            x = dict(key=("S5 x", 0), verdict=None, final=False, crc_at=at, fields=fields,
                     rows=lab_seats.rows_msg("S5 x", 0, at, fields),
                     peer=lab_seats.rows_msg("S5 x", 0, at[:theirs_n], fields))
            r._x_judge(x)
            v = finals[-1]
            self.assertEqual(v["ok"], ok, (theirs_n, v))
            if not ok:
                self.assertIn("compared %d of %d" % (theirs_n, fields), v["why"])

    def test_a_console_that_began_again_is_idented_again(self):
        """R11's rerun (#20, 12-05 18:06Z, sessions 1 and 3): B waited at a sync step's barrier for A; its Saturn went
        silent, and ~20 s later sent HELLO in the link test stream with "call already up" (it began again with the
        call up). The disc ignores every lab message but an IDENT until it has a session, so B's PINGs went unanswered
        from then on and every later step on B failed "lost console (no PONG)". After a re-attach the next step is
        IDENT again; B then runs S5 with A."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        slow = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=900, stamped=1),
                       budget=30, retry=None)           # A only: B waits at S5's barrier meanwhile
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), slow, seat],
                         plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        self.assertTrue(self.run_until(lambda: b.outcomes()[:1] == [("S0 IDENT", 0, "done")] and
                                       b.lab.at_since, 60), b.outcomes())
        b.disc.cfg["silent_from"] = self.clock.t       # B's Saturn begins again: silent, then HELLO on the same call
        self.run_until(lambda: False, 6.0)
        b.client.begin_again()
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        self.assertTrue([e for e in b.events() if e.get("ev") == "call_closed" and e["why"] == "our Saturn re-attached"])
        self.assertEqual(b.outcomes(), [("S0 IDENT", 0, "done"), ("S0 IDENT again", 0, "done"), (seat.name, 0, "done")],
                         [r.why for r in b.lab.session.history])
        ra = [r for r in a.lab.session.history if r.step.name == seat.name]
        self.assertEqual([r.outcome for r in ra], ["done"], [r.why for r in ra])
        self.assertIsNone(ra[0].helper["seats"]["peer_virtual"])          # B was in the window with A
        self.assertEqual(ra[0].helper["seats"]["crcs"], b.lab.session.history[2].helper["seats"]["crcs"])

    def test_a_console_that_begins_again_in_a_raw_window_ends_that_step_at_once(self):
        """Our pair (#20 fix round): B's Beetle reset in S5's raw window re-attached at once, but B's helper held the
        step until its raw window ran out (905 s there) and never sent the console anything meanwhile. The window is
        gone with the disc's state: the step fails at the re-attach, IDENT comes again, and the step's retry runs."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        raw = lambda x: x.lab.session and x.lab.session.run and x.lab.session.run.state == "raw"   # noqa: E731
        self.assertTrue(self.run_until(lambda: raw(b) and b.lab.seats.st and b.lab.seats.st["next_run"] > 100, 60))
        b.client.begin_again()
        t0 = self.clock.t
        self.assertTrue(self.run_until(lambda: len(b.outcomes()) >= 2, 5), b.outcomes())
        self.assertLess(self.clock.t - t0, 1.0)
        self.assertEqual(b.outcomes()[1], (seat.name, 0, "failed"))
        self.assertIn("re-attach", b.lab.session.history[1].why)
        self.assertIsNone(b.lab.seats.st)
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        self.assertEqual(b.outcomes()[2:], [("S0 IDENT again", 0, "done"), (seat.name, 1, "done")],
                         [r.why for r in b.lab.session.history])
        # A played attempt 0 on with B's seat virtual from the reset: not a paired window (review of d3b0f40), so it
        # is incomplete, and A's retry runs with B's
        self.assertEqual(a.outcomes()[1:], [(seat.name, 0, "incomplete"), (seat.name, 1, "done")],
                         [r.why for r in a.lab.session.history])
        self.assertIn("seat 1 played as a virtual seat", a.lab.session.history[1].why)
        h1 = a.lab.session.history[2].helper["seats"]
        self.assertTrue(h1["has_peer"] and h1["peer_virtual"] is None and h1["xcheck"]["ok"], h1.get("xcheck"))
        self.assertEqual(h1["crcs"], b.lab.session.history[3].helper["seats"]["crcs"])

    def test_s5_adaptive_raises_and_lowers_on_both_consoles_at_the_same_run(self):
        """#20, 22:58Z: S5's adaptive delay (#28's ask on the lab timeline). The lab host decides, B follows its
        schedule; both consoles' rows stay the same (W6), and every seats row says the mode and the delay."""
        for start, way in ((2, "raise"), (20, "lower")):
            a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 1500, mode="adaptive",
                                                    name="S5 10 seats adaptive"), start=start)
            ha = a.lab.session.history[1].helper["seats"]
            hb = b.lab.session.history[1].helper["seats"]
            self.assertEqual((ha["delay_mode"], ha["delay_start"]), ("adaptive", start))
            ch = ha["delay_changes"]
            self.assertTrue(ch, way)
            self.assertTrue(ch[0]["delay"] > start if way == "raise" else ch[0]["delay"] < start, (way, ch))
            if way == "lower":
                self.assertEqual(ch[0]["skip"], start - ch[0]["delay"])
            self.assertEqual([(c["sample"], c["delay"]) for c in hb["delay_changes"]],
                             [(c["sample"], c["delay"]) for c in ch])            # B followed the host's schedule
            self.assertEqual(ha["crcs"], hb["crcs"], way)                       # the same rows on both
            self.assertTrue(ha["crcs"])
            for x in (a, b):
                self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], (way, x.outcomes()))
                rows = x.events("seats")
                self.assertTrue(all(e.get("delay_mode") == "adaptive" and isinstance(e.get("delay"), int) and
                                    e.get("seats") == 10 for e in rows), [e for e in rows if not e.get("delay")][:2])
                self.assertTrue([e for e in rows if e["ev"] == "delay"])
            for x in self.benches:
                x.close()
            self.benches = []

    def test_s5_adaptive_change_takes_effect_at_the_same_run_when_b_runs_ahead(self):
        """Our pair (run27, S5 10 seats adaptive): A's and B's hashes differed from hash 1 on, both "done". A lowered
        the delay from sample 715 (its console at 655 + DELAY_AHEAD); B's console was already at 728, 73 runs ahead,
        and B had released the rows from 728 with the old delay (delay_late). As the game's host does (LsRelay: a change
        is made at the next frame it bundles, and no console plays a frame it has not bundled), B never releases a run
        the lab host's schedule is not fixed for: A says how far it is fixed with its pads. Here A's console runs at
        32 fields a second, so B runs ahead of it."""
        seat = lab_seats.seat_step(None, SES, "typical", 2400, mode="adaptive", name="S5 10 seats adaptive")
        m = seat.meta
        seat_b = lab_seats.seat_step(Lab_B, SES, m["profile"], 2400, seats=m["seats"], mode=m["mode"],
                                     delay=lab_seats.DELAY, name=seat.name)
        old = sb.LS_DELAY
        sb.LS_DELAY = 20
        try:
            # 32, not 30: 30 lands exactly on SEAT_RUN_SHARE's 1200 runs of 2400 fields, 1199 under load
            a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat],
                             plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b], cfg_a=disc_cfg(fps=32.0))
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        finally:
            sb.LS_DELAY = old
        ha = a.lab.session.history[1].helper["seats"]
        hb = b.lab.session.history[1].helper["seats"]
        self.assertTrue(ha["delay_changes"])
        self.assertEqual([(c["sample"], c["delay"]) for c in hb["delay_changes"]],
                         [(c["sample"], c["delay"]) for c in ha["delay_changes"]])
        n = min(len(ha["crcs"]), len(hb["crcs"]))
        self.assertGreater(n, 0)
        self.assertEqual(ha["crcs"][:n], hb["crcs"][:n])            # the same rows on both, every hash
        self.assertFalse([e for e in b.events("seats") if e["ev"] == "delay_late"])
        self.assertGreater(hb["horizon_held"], 0)                   # B waited for the host's schedule
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], [r.why for r in x.lab.session.history])
            self.assertTrue(x.lab.session.history[1].helper["seats"]["xcheck"]["ok"], x.name)

    def test_s5_cross_check_waits_for_a_slower_peer_still_in_its_window(self):
        """Our pair (run43, S5 10 seats fixed 12): A's console at 44.7 fields/s and B's at 51.5 ended the same 18,002
        fields 54 s apart. B waited XCHECK_WAIT_S (30 s) from its own end for A's rows, gave up 24 s before A's window
        ended, and both failed with rows that were the same. The wait counts from the lab peer's end (its LAB_SEAT
        traffic says it is still in the window), within the step's cap.
        R11's step 1 review, 3: with seat_step's own timing (no scaled raw_s or budget, as this test had) a console
        under ~59 fields/s failed S5 at raw_until + 5 s: the window is judged in fields, its wall-clock cap
        proportional to them (RAW_MIN_FPS)."""
        seat = lab_seats.seat_step(None, SES, "good", 4200, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 4200, seats=4, mode="fixed", delay=12, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b],
                         cfg_a=disc_cfg(fps=40.0, seat_fps=True))
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 600), (a.outcomes(), b.outcomes()))
        ends = {}
        for x in (a, b):
            h = x.lab.session.history[1].helper["seats"]
            ends[x.name] = h["window_s"]
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], (x.name, h.get("xcheck")))
            self.assertTrue(h["xcheck"]["ok"], (x.name, h["xcheck"]))
            self.assertEqual(x.lab.session.history[1].attempt, 0)
        self.assertGreater(abs(ends[a.name] - ends[b.name]), lab_seats.XCHECK_WAIT_S, ends)

    def test_s5_fails_on_both_consoles_when_their_rows_differ(self):
        """Our pair (run27): S5's checker compared each disc with its own helper only, so A and B both said "done"
        with different rows from hash 1 on. The two helpers compare their rows on the runs both released (a CRC of
        every row up to the shorter one's last); rows that differ fail the step on both consoles, the step's end row
        says where, and the retry runs on both."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, mode="fixed", delay=12, name="S5 4 seats fixed 12")
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, mode="fixed", delay=12, name=seat.name)
        a, b = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b])
        orig = b.lab.seats._virtual

        def flipped(seat_, s, r, now):                  # B's helper only, attempt 0 only: one virtual pad at run 700
            pad, t = orig(seat_, s, r, now)
            if r == 700 and s == 2 and b.lab.seats.tag == lab_seats.seat_tag(seat.name, 0):
                pad ^= 0x0100
            return pad, t
        b.lab.seats._virtual = flipped
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 400), (a.outcomes(), b.outcomes()))
        for x in (a, b):
            self.assertEqual(x.outcomes()[1:], [(seat.name, 0, "incomplete"), (seat.name, 1, "done")],
                             [r.why for r in x.lab.session.history])
            r0 = x.lab.session.history[1]
            self.assertIn("differ from the lab peer's", r0.why)
            xc = r0.helper["seats"]["xcheck"]
            self.assertFalse(xc["ok"])
            self.assertEqual(xc["first_rows"], [660, 719], xc)          # 700 is in the CRC points' 12th block
            ends = [e for e in x.events("seats") if e["ev"] == "end"]
            self.assertEqual(len(ends), 2, x.name)
            self.assertFalse(ends[0]["xcheck"]["ok"])
            self.assertEqual(ends[0]["xcheck"]["first_rows"], [660, 719])
            self.assertTrue(ends[1]["xcheck"]["ok"])
            self.assertEqual((ends[0]["seats"], ends[0]["delay_mode"], ends[0]["delay"]), (4, "fixed", 12))

    def test_the_cross_check_fits_in_a_datagram_the_lab_peer_reads(self):
        """Our pair (run28, first try): every S5 step on both consoles failed "no rows from the lab peer": an 18,000-field
        window's CRC at every 60 runs was 300 points, a 3.4 KB datagram, and a helper reads 2048 bytes of one at most
        (Links.on_readable), so none came. A message has XPOINTS points at most, the same on both helpers."""
        for fields in (600, 1300, 18000, 36000, 100000):
            at = list(range(0xF0000000, 0xF0000000 + fields))
            m = lab_seats.rows_msg("S5 10 seats adaptive", 2, at, fields)
            body = json.dumps(dict(m, op="seat_rows")).encode("utf-8")
            self.assertLess(len(body) + 64, 2048, (fields, len(body)))     # 64: the datagram's header and tag
            self.assertEqual(m["block"], lab_seats.x_block(fields))
            self.assertEqual(int(m["blocks"][:8], 16), at[m["block"] - 1])
            self.assertEqual(m["crc"], at[-1])
        self.assertEqual(lab_seats.x_block(1300), 60)

    def test_a_late_delay_change_is_one_whose_first_row_was_released(self):
        """The late test compared the change's sample with B's console run, so it fired when no row had changed yet
        (and B's console run is not what B released). A change from sample N with the delay at d first changes row
        N + d: it is late when B released that row already, and the step cannot be done."""
        rows = []

        class Log:
            def write(self, stream, **rec):
                rows.append(rec)

        class Lab:
            label = "B"
            log = Log()
            clock = staticmethod(lambda: 1.0)

            class sb:
                class log:
                    info = staticmethod(lambda *k: None)
        r = lab_seats.SeatRunner(Lab())
        r.tag = b"\x00\x01"
        r.peer_runs = r.peer_by_tag[r.tag] = {}

        def dgram(entries, horizon=0):              # the lab host's end with its horizon and schedule count
            return r.tag + struct.pack(">IB", 50, 0) + struct.pack(">BB", 0xFF, len(entries)) + \
                b"".join(struct.pack(">IBB", *e) for e in entries) + struct.pack(">IH", horizon, len(entries))
        for sat, released, late in ((310, 315, False), (300, 321, True)):
            rows.clear()
            r.st = dict(sched=[(0, 20, 0)], decider=False, sat_run_full=sat, next_run=released, peer_ask=None,
                        ask=None, delay=20, changes=[], nseats=10, mode="adaptive", step="S5 x", delay_late=[],
                        peer_horizon=0, delay0=20)
            r.on_datagram(None, dgram([(0, 20, 0), (300, 12, 8)]))      # first row changed: 300 + 20 = 320
            self.assertEqual(bool([x for x in rows if x["ev"] == "delay_late"]), late, (sat, released, rows))
            self.assertEqual(len(r.st["delay_late"]), int(late))
            self.assertEqual(r.st["sched"][-1], (300, 12, 8))

    def test_b_never_skips_a_lost_schedule_entry(self):
        """Review of d3b0f40: B took any entry past its last, so one it missed (the lab host repeats its last
        SCHED_SENT) was skipped for good: B's schedule then lacked a change A's had, and its horizon (taken only when
        the counts match) never moved again. Each entry's place is the count less the entries sent: a missed one that is
        still repeated is taken in order; one that is not is logged (sched_lost), named, and B decides its own delay
        from then on (its rows from there are its own, and the step says so)."""
        rows = []

        class Log:
            def write(self, stream, **rec):
                rows.append(rec)

        class Lab:
            label = "B"
            log = Log()
            clock = staticmethod(lambda: 1.0)

            class sb:
                class log:
                    info = staticmethod(lambda *k: None)
        r = lab_seats.SeatRunner(Lab())
        r.tag = b"\x00\x01"
        r.peer_runs = r.peer_by_tag[r.tag] = {}

        def dgram(entries, n, horizon=500):
            return (r.tag + struct.pack(">IB", 50, 0) + struct.pack(">BB", 0xFF, len(entries)) +
                    b"".join(struct.pack(">IBB", *e) for e in entries) + struct.pack(">IH", horizon, n))

        def fresh():
            rows.clear()
            r.st = dict(sched=[(0, 20, 0)], decider=False, sat_run_full=100, next_run=105, peer_ask=None, ask=None,
                        delay=20, changes=[], nseats=10, mode="adaptive", step="S5 x", delay_late=[], peer_horizon=80,
                        delay0=20, has_peer=True, sched_lost=None)
        e1, e2, e3 = (200, 24, 0), (300, 18, 6), (400, 22, 0)
        fresh()                                         # e1's datagrams lost; e2's repeats e1: both taken, in order
        r.on_datagram(None, dgram([e1, e2], 3))
        self.assertEqual(r.st["sched"], [(0, 20, 0), e1, e2])
        self.assertEqual(r.st["peer_horizon"], 500)
        self.assertIsNone(r.st["sched_lost"])
        fresh()                                         # e1 no longer repeated: not skipped, logged and named
        r.on_datagram(None, dgram([e2, e3], 4))
        self.assertEqual(r.st["sched"], [(0, 20, 0)])
        self.assertEqual(r.st["peer_horizon"], 80)
        self.assertEqual(r.st["sched_lost"]["entries"], [1, 1], r.st["sched_lost"])
        self.assertTrue(r.st["decider"])                # B decides its own delay from here on
        lost = [x for x in rows if x["ev"] == "sched_lost"]
        self.assertEqual(len(lost), 1, rows)
        self.assertIn("entry 1", lost[0]["why"])
        r.on_datagram(None, dgram([e2, e3], 4))         # A's later entries are not B's any more
        self.assertEqual(r.st["sched"], [(0, 20, 0)])
        self.assertEqual(len([x for x in rows if x["ev"] == "sched_lost"]), 1)

    def test_s5_adaptive_says_its_delay_changes_in_the_helper_log(self):
        """R11's rerun (#20, 11:32Z): no "input delay N -> M" line in any lab sbhelper.log. S5's adaptive delay is the
        lab's model of #28's ask (lab_seats), not the lockstep's, so its changes were only seats.jsonl's delay rows;
        each change is a helper log line too, as the lockstep's are."""
        with self.assertLogs("sbhelper", level="INFO") as cm:
            a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 1500, mode="adaptive",
                                                    name="S5 10 seats adaptive"), start=2)
        lines = [m for m in cm.output if "input delay" in m]
        ch = a.lab.session.history[1].helper["seats"]["delay_changes"]
        self.assertTrue(ch)
        self.assertEqual(len([m for m in lines if "lab A S5 10 seats adaptive" in m]), len(ch), lines)
        self.assertIn("input delay 2 -> %d" % ch[0]["delay"], lines[0])

    def test_s5_trace_loading_never_blocks_a_loop_pass(self):
        """R11's rehearsal 3 (#20, 04:39Z): B's helper read S5's 8 trace files (18,064 packets each) inside raw_start,
        4.6 s on the MiSTer (15.4 s the first time, when it made them): its console saw 180 fields of silence and
        ended, A waited for B's seat, and the 15.4 s silence dropped the helper link. The traces are loaded before the
        step's barrier, a slice a loop pass; no pass may hold the loop for long."""
        seat = lab_seats.seat_step(None, SES, "typical", 18000)
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT), seat]          # noqa: E731
        a, b = self.pair(plan(), traces=os.path.join(self.tmp, "traces"))
        longest, wall = {}, {}          # a pass's own CPU time (its work) and its wall time (work, waits, preemption)
        for x in (a, b):
            def timed(f=x.srv.step, who=x.name):
                def g(*k, **kw):
                    t, c = time.perf_counter(), time.thread_time()
                    try:
                        return f(*k, **kw)
                    finally:
                        longest[who] = max(longest.get(who, 0.0), time.thread_time() - c)
                        wall[who] = max(wall.get(who, 0.0), time.perf_counter() - t)
                return g
            x.srv.step = timed()
        raw = lambda x: x.lab.session and x.lab.session.run and x.lab.session.run.state == "raw"   # noqa: E731
        self.assertTrue(self.run_until(lambda: raw(a) and raw(b), 120), (a.outcomes(), b.outcomes()))
        self.run_until(lambda: False, 5)                    # 5 s into the window: both consoles are being fed
        for x in (a, b):
            st = x.lab.seats.st
            self.assertIsNotNone(st, x.name)
            self.assertGreater(st["next_run"], 200, x.name)
        # the work a pass does stays a slice (WARM_SLICE_S); wall time only bounds a blocking read: a busy host's
        # scheduler can hold a pass for longer than 0.06 s
        self.assertLess(max(longest.values()), 0.06, (longest, wall))
        self.assertLess(max(wall.values()), 0.5, (longest, wall))

    def test_a_sync_step_waits_for_a_lab_peer_still_in_an_earlier_step(self):
        """Step 2's short smoke: A's console at ~36 fields/s took 80 s longer than B's over S1's 10,800-field line, so
        B waited PEER_WAIT_S (60 s) at the next LINE's barrier and ran it alone, and A, there 20 s later, ran its own
        alone: every S2 line after was unpaired. A lab peer that says it is still in an earlier step of the plan is
        waited for (its "where", every PEER_WHERE_S), up to PEER_BEHIND_MAX_S."""
        def line(name, fields):
            return ls.Step(name, 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=fields, stamped=1),
                           budget=int(fields / 20) + 20, meta=dict(sync=True))
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT), line("S1 A/A line", 1200), line("S3 A/A line", 300)]  # noqa
        old = lab_mode.PEER_WAIT_S
        lab_mode.PEER_WAIT_S = 8.0
        try:
            a, b = self.pair(plan(), cfg_a=disc_cfg(fps=30.0))          # A's 1200 fields: 40 s against B's 20 s
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 300), (a.outcomes(), b.outcomes()))
        finally:
            lab_mode.PEER_WAIT_S = old
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done"] * 3, (x.name, x.outcomes()))
            self.assertFalse([e for e in x.events() if e.get("ev") == "peer_not_there"], x.name)
        self.assertGreater(b.lab.session.history[2].helper["line"]["peer_in"], 50)  # A's B5s came during B's line

    def test_a_retried_sync_step_waits_for_the_peers_same_attempt(self):
        """Rehearsal 3: the barrier kept attempt 0's "at", so A's retry of an S5 step started at once, while B was still
        in attempt 0 (A 731-735 s against B's attempt 0 until 762 s): no two attempts ran together after the first.
        A retry waits for the lab peer's same attempt; only that one's "at" lets it start."""
        seat = lab_seats.seat_step(None, SES, "good", 1300, seats=4, name="S5 x")
        # B plays seat 1, as in a lab (lab_matrix: Lab_B's seat_step). With both in seat 0, A's rows (its own pad
        # first) and B's (B's first) agreed only while the two pads did, which depends on the run each press lands
        # in: A's attempt 0 failed the cross-check ("rows differ ... (A's verdict)") 3 times in 8 (R11, #20) and every
        # time with the fake discs' reads a few steps late (step 4's flake hunt)
        seat_b = lab_seats.seat_step(Lab_B, SES, "good", 1300, seats=4, name="S5 x")
        end = lambda: ls.Step("S8 END", 8, lw.P_END, retry=False)          # noqa: E731
        plan = lambda: [ls.Step("S0 IDENT", 0, lw.P_IDENT), seat, end()]   # noqa: E731
        old = lab_mode.PEER_WAIT_S
        lab_mode.PEER_WAIT_S = 8.0
        try:
            a, b = self.pair(plan(), cfg_b=disc_cfg(seat_hash_bad=True),     # B's attempts are incomplete: B retries
                             plan_b=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat_b, end()])
            self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 200), (a.outcomes(), b.outcomes()))
        finally:
            lab_mode.PEER_WAIT_S = old
        self.assertEqual([x[1] for x in b.outcomes()[1:-1]], [0, 1, 2], (b.outcomes(), [r.why for r in b.lab.session.history]))
        # step 4 (S92161FE, agreed on #20 16:01Z): A redoes B's attempts with it, so no attempt runs alone
        self.assertEqual([x[1] for x in a.outcomes()[1:-1]], [0, 1, 2], a.outcomes())
        self.assertFalse([e for e in b.events() if e.get("ev") == "peer_not_there"])

    def test_s5_adaptive_does_not_count_a_run_held_by_the_consoles_queue_as_late(self):
        """Rehearsal 3, 4 seats adaptive: A's modem round trip (125 ms, 7.5 fields) was over the QUEUE runs the helper
        sends ahead, so every run released was "late", though its every value was in early: the delay went to the cap
        (30) and every lowering was put back while A's own ask was 15-16. A run is late when its last player's value
        came in after its due time; one the console's queue held is not the delay's to fix."""
        a, b = None, None
        orig = lab_seats.SeatRunner.raw_start

        def slow_line(self_, run, session, now):
            self_.start_rtt = lambda: (0.125, "line")       # the window starts from a 125 ms modem round trip
            orig(self_, run, session, now)
        lab_seats.SeatRunner.raw_start = slow_line
        try:
            a, b = self.s5_pair(lab_seats.seat_step(None, SES, "good", 3000, seats=4, mode="adaptive",
                                                    name="S5 4 seats adaptive"), start=12)
        finally:
            lab_seats.SeatRunner.raw_start = orig
        ha = a.lab.session.history[1].helper["seats"]
        start = next(e for e in a.events("seats") if e.get("ev") == "start")
        self.assertEqual((start["rtt_ms"], start["rtt_src"]), (125.0, "line"))
        self.assertLess(max([12] + [c["delay"] for c in ha["delay_changes"]]), lab_seats.DELAY_CAP, ha["delay_changes"])
        self.assertFalse([e for e in a.events("seats") if e.get("ev") == "delay" and "put back" in e.get("why", "")])
        self.assertLess(ha["late_runs"], 100, ha["late_first"][:5])

    def test_s5_cpu_a_run_does_not_grow_with_the_run(self):
        """Rehearsal 3: the MiSTer's helper sat at ~100% of its CPU through S5. Per release it took the max of every
        peer run so far, sorted the 600 loop samples, scanned the slack window, and walked each seat's pad script
        from the top: the cost of a run grew with the run (64 ms/s of helper CPU at the start of a 10-seat window on
        a PC, 106 at its end). It must stay flat: the last 1,200 runs cost no more than the first 1,200 after them."""
        spent = {}
        orig = {k: getattr(lab_seats.SeatRunner, k) for k in ("raw_tick", "raw_in", "on_datagram")}

        def timed(name):
            def g(self_, *k):
                t = time.perf_counter()
                try:
                    return orig[name](self_, *k)
                finally:
                    st = self_.st
                    if st is not None and self_.lab.label == "A":
                        span = "early" if 600 <= st["next_run"] < 1800 else "late" if st["next_run"] >= 6000 else None
                        if span:
                            spent[span] = spent.get(span, 0.0) + time.perf_counter() - t
            return g
        for k in orig:
            setattr(lab_seats.SeatRunner, k, timed(k))
        try:
            a, b = self.s5_pair(lab_seats.seat_step(None, SES, "typical", 7200, mode="adaptive",
                                                    name="S5 10 seats adaptive"))
        finally:
            for k, f in orig.items():
                setattr(lab_seats.SeatRunner, k, f)
        self.assertEqual(a.lab.session.history[1].outcome, "done")
        self.assertLess(spent["late"], 1.4 * spent["early"], spent)

    def test_the_cpu_log_has_the_helpers_own_share(self):
        """Rehearsal 3: cpu.jsonl's busy_pct is the whole machine's (/proc/stat): 99% on the MiSTer through LINE steps
        too, with its main process beside the helper, so it could not say what the helper used. Each sample also
        gives the helper process's own CPU over the last interval (os.times: any OS, the Mac's too)."""
        st = lab_stamps.Stamps.__new__(lab_stamps.Stamps)
        rows = []

        class Log:
            def write(self, stream, **rec):
                rows.append(rec)

        class Lab:
            log = Log()
            clock = staticmethod(time.monotonic)
        st.lab, st.cpu_prev = Lab(), None
        st.sample_cpu()
        t = time.perf_counter()
        while time.perf_counter() - t < 0.3:
            pass                                # busy: the helper's share is high
        st.sample_cpu()
        self.assertIn("helper_pct", rows[1], rows)
        self.assertGreater(rows[1]["helper_pct"], 50.0, rows)

    def test_lab_seat_datagrams_from_another_attempt_are_not_this_ones(self):
        """Rehearsal 3: LAB_SEAT carried no step or attempt, so a peer still in its attempt 0 could feed our attempt 1,
        and prepare() wiped pads the peer sent before our step began. Each datagram is tagged with its step and
        attempt: another's are kept apart, and ours that came early are kept."""
        sent = []

        class Lab:
            label = "B"
            clock = staticmethod(lambda: 1.0)

            def peer_send_raw(self, kind, payload):
                sent.append(payload)
        step = lab_seats.seat_step(None, SES, "good", 600, seats=4, name="S5 x")
        a, b = lab_seats.SeatRunner(Lab()), lab_seats.SeatRunner(Lab())
        run0, run1 = ls.Run(step, 1, 0, 0.0), ls.Run(step, 2, 1, 0.0)
        a.prepare(run1, None)
        a.st = dict(seats=[dict(decided={k: (k, 0.0) for k in range(100)})], my=0, delay0=4, decider=False,
                    sched=[(0, 4, 0)], ask=None)
        a._send_peer(a.st, 10, 19)                  # attempt 1's pads for runs 10-19
        early = sent.pop()
        b.on_datagram(None, early)                  # before B's attempt 1 began: kept for it
        a.prepare(run0, None)
        a._send_peer(a.st, 20, 29)                  # the same step's attempt 0 (stale)
        b.on_datagram(None, sent.pop())
        b.prepare(run1, None)
        self.assertEqual(sorted(b.peer_runs), list(range(10, 20)))
        """Rehearsal 2, O1: a linked helper used a whole core. LinkTest's own spin is #33's; lab mode's was its peer
        resend, due at once for ever while no lab peer was linked (one console alone, or before the other links)."""
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT)], links=sb.Links(port=0, host="127.0.0.1",
                                                                                 clock=self.clock,
                                                                                 broadcast_ports=()))
        self.assertTrue(self.run_until(ended(b), 60), b.outcomes())
        self.run_until(lambda: False, 2.0)
        self.assertIsNone(b.lab.peer())
        self.assertGreaterEqual(b.lab.next_due(), 0.5)
        for x in self.benches:
            x.close()
        self.benches = []
        a, c = self.pair([ls.Step("S0 IDENT", 0, lw.P_IDENT)])
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(c)(), 60))
        self.run_until(lambda: False, 2.0)
        for x in (a, c):
            self.assertGreater(x.lab.next_due(), 0.05, x.lab.label)

    def test_a_release_that_waits_for_the_watcher_is_measured_and_fails_w4(self):
        """Review of #27 (low): W4 was a hard-coded 0. Make the release wait for the watcher's value (the bug W4
        guards against) and the measured count must catch it."""
        orig = getattr(lab_seats.SeatRunner, "_watcher_val", None)
        lab_seats.SeatRunner._watcher_val = lambda self, st, r, w, now: w if w[1] <= now else None
        try:
            seat = lab_seats.seat_step(None, SES, "good", 1300)
            b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat])
            self.assertTrue(self.run_until(ended(b), 200), b.outcomes())
        finally:
            lab_seats.SeatRunner._watcher_val = orig
        r = b.lab.session.history[1]
        self.assertGreater(r.helper["seats"]["watcher_waits"], 0)
        self.assertIn("W4", r.why)

    def test_a_line_with_no_hop_4_to_6_data_from_the_lab_peer_is_incomplete(self):
        """Review of #27 (medium): a session must not pass the checker with no hop 5-6 data for a setup."""
        line = ls.Step("S1 A/A line", 1, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=600, stamped=1),
                       budget=30)
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        la.set_local(name="ALICE", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        lb.set_local(name="BOB", game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        a = self.bench(links=la, plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), line], role="A")
        b = self.bench(links=lb, plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT)], role="B")   # its console runs no LINE
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 300), (a.outcomes(), b.outcomes()))
        r = a.lab.session.history[1]
        self.assertEqual(r.outcome, "incomplete")
        self.assertIn("no B5 from the lab peer's Saturn reached this helper", r.why)
        self.assertNotIn("hop 6", r.why)                         # its own echoes still say what it read

    def trio(self, peer=None):
        links = []
        for nm in ("ALICE", "BOB", "CAROL"):
            L = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
            L.set_local(name=nm, game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
            links.append(L)
        a = self.bench(links=links[0], plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT)], role="A", peer=peer)
        a.client.disc.connect_at = self.clock() + 1e9           # its console calls once both peers are linked
        for k, L in enumerate(links[1:], 1):                    # one direct find at a time
            self.benches.append(_LinksOnly(L))
            links[0].start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", L.port))
            L.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", links[0].port))
            self.run_until(lambda: sum(1 for p in links[0].peers.values() if p.state == "linked" and p.name) == k,
                           20, dt=0.01)
        a.client.disc.connect_at = self.clock()
        return a

    def test_an_ambiguous_lab_peer_fails_the_gate(self):
        """Review of #27 (medium): with two helpers linked and no --lab-peer, the lab peer is not silently none."""
        a = self.trio()
        self.assertTrue(self.run_until(lambda: a.lab.stopped, 60))
        self.assertEqual(a.lab.stopped, "console A: 2 helpers are linked and --lab-peer names none of them: "
                                        "the lab peer is not known")
        self.assertFalse(json.load(open(os.path.join(a.lab.log.dir, "gate.json")))["ok"])

    def test_a_named_lab_peer_resolves_it(self):
        a = self.trio(peer="BOB")                # BOB runs no lab mode: no hello, so IDENT waits PEER_JOIN_S first
        self.assertTrue(self.run_until(lambda: a.lab.gate.passed, lab_mode.PEER_JOIN_S + 60, dt=0.05), a.lab.stopped)
        self.assertEqual(a.lab.peer().name, "BOB")

    def test_the_lab_peer_can_be_named_by_its_helper_id(self):
        """R11's step 4 approval, F6: two homes over the internet may share a player name; --lab-peer also takes the
        peer helper's id (16 hex digits, as its log's "identity" line says)."""
        a = self.trio(peer="BOB")
        bob = next(p for p in a.lab.helper.links.peers.values() if p.name == "BOB")
        for v in (bob.hid.hex(), bob.hid.hex().upper()):
            a.lab.opts.peer = v
            self.assertIs(a.lab.peer(), bob, v)
            self.assertIsNone(a.lab.peer_problem(), v)
        a.lab.opts.peer = "00" * 8
        self.assertIsNone(a.lab.peer())

    def test_a_named_lab_peer_that_is_not_linked_fails_the_gate(self):
        a = self.trio(peer="DAVE")
        self.assertTrue(self.run_until(lambda: a.lab.stopped, lab_mode.PEER_JOIN_S + 60, dt=0.05))
        self.assertEqual(a.lab.stopped, "console A: the lab peer DAVE (--lab-peer) is not linked")

    def test_the_console_that_starts_first_waits_for_the_other(self):
        """Rehearsal 1, N8 (labrun2: whichever console starts first waits for the other): A ran S0 before B's helper
        had linked, stopped, and B never joined. IDENT waits until the named lab peer's helper has said hello."""
        la = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        lb = sb.Links(port=0, host="127.0.0.1", clock=self.clock, broadcast_ports=())
        for k, (L, nm) in enumerate(((la, "ALICE"), (lb, "BOB"))):
            os.makedirs(os.path.join(self.tmp, "B%d" % k), exist_ok=True)
            with open(os.path.join(self.tmp, "B%d" % k, "player.txt"), "w") as f:
                f.write(nm + "\n")                       # the helper's player name, as linked
            L.set_local(name=nm, game=sb.LT_MATCH, title="LINK TEST", where=sb.W_SWITCHBOARD)
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8,
                                                                                         groups=10))]
        a = self.bench(links=la, plan=list(plan), role="A", peer="BOB")
        b = self.bench(links=lb, plan=list(plan), role="B", peer="ALICE")
        self.run_until(lambda: False, 30, dt=0.01)                 # B's helper is up, not linked yet
        self.assertEqual(a.disc.steps, {})                          # A's console is up; no IDENT yet
        self.assertIn("waiting_for_peer", [e["ev"] for e in a.events()])
        la.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", lb.port))
        lb.start_find(None, sb.ROLE_DIRECT, ("127.0.0.1", la.port))
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 200), (a.outcomes(), b.outcomes()))
        self.assertEqual(b.lab.sid, SES)                            # B joined A's session
        for x in (a, b):
            self.assertEqual([o for _, _, o in x.outcomes()], ["done", "done"], x.outcomes())

    def test_the_gate_handshake_settles_when_the_other_gate_comes_first(self):
        """Rehearsal 1, N10: B resent its gate every second for the whole session (A got 497 in 529 s). A's own
        gate went out after B's had come in, but without have_yours, and A never sent another."""
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8,
                                                                                         groups=10))]
        a, b = self.pair(plan)
        a.disc.cfg["sd_write_s"] = 4.0                            # A's IDENT window is slow: B's gate comes first
        self.assertTrue(self.run_until(lambda: ended(a)() and ended(b)(), 120), (a.outcomes(), b.outcomes()))
        self.run_until(lambda: False, 30)
        got = [len([e for e in x.events() if e.get("ev") == "peer" and e.get("op") == "gate"]) for x in (a, b)]
        self.assertLess(max(got), 6, got)
        self.assertTrue(a.lab.peer_state["gate"].get("have_yours") and b.lab.peer_state["gate"].get("have_yours"))

    def test_a_different_helper_on_the_other_side_stops_both(self):
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8,
                                                                                         groups=10))]
        a, b = self.pair(plan, md5_b="0" * 32)
        self.run_until(lambda: a.lab.stopped and b.lab.stopped, 60)
        self.assertIn("the two consoles differ: sbhelper.py md5", a.lab.stopped)
        self.assertTrue(b.lab.stopped)


class Measure(LabCase):
    """#20 step 2: the long-pause hold, the input stress, the legs apart, connect time and the END screen."""

    def test_the_short_plan_measures_hold_stress_legs_and_connect_and_shows_them_at_end(self):
        b = self.bench()
        with open(os.path.join(b.dir, "out.jsonl"), "w") as f:     # the answer wrapper's ATA -> CONNECT for S3's call
            for ev, t in (("answer", 100.0), ("answered", 114.5)):
                f.write(json.dumps(dict(ev=ev, setup="S3-default", t=t, connect=True)) + "\n")
        self.assertTrue(self.run_until(ended(b), 500), b.outcomes())
        got = {n: o for n, a, o in b.outcomes()}
        self.assertEqual((got.get("S4 HOLD x1"), got.get("S5 input stress")), ("done", "done"), b.outcomes())
        m = json.load(open(os.path.join(b.lab.log.dir, "summary.json")))["measure"]
        # the hold: the fake path holds every byte, so each rate step is HOLD, and what the disc read after the pause
        # is what the helper sent in it (and the bytes still on the modem leg when it began), the helper silent after
        h = m["hold"][0]
        self.assertEqual((h["reads"], h["verdicts"]), (1, ["HOLD"]), h)
        for k, row in enumerate(h["steps"]):
            rate = row["offered_per_field"]
            self.assertGreater(row["sent_before"], 0)
            # every byte sent is read: before the pause, or after it (the pause's, and those still on the way)
            self.assertEqual(row["read_before"] + row["held"], row["sent_before"] + row["sent_pause"], row)
            self.assertTrue(row["sent_pause"] <= row["held"] <= row["sent_pause"] + 8 * rate, row)
            self.assertEqual(row["intact"], row["held"])
        self.assertEqual(h["path_held_up_to"], max(r["held"] for r in h["steps"]))
        # the input stress (alone: seat 1 plays its script as a virtual seat): our changes at the fixed delay
        st = m["stress"]
        own = next(x for x in st["seats"] if x["own"])
        self.assertEqual((own["delay_fields"]["median"], st["delay"]), (lab_seats.STRESS_DELAY, lab_seats.STRESS_DELAY))
        self.assertEqual(own["levels"][0], dict(n=11, applied=11, skipped=0, never=0, late=0))
        self.assertTrue(st["sent"]["n"] > 0 and sum(lv["never"] for lv in own["levels"]) > 0, st)
        self.assertFalse(st["intact"])              # 900 fields: the later levels never came
        # the legs: the modem leg's round trip all session (PONGs and LINE's echoes), and LINE's split by direction
        leg = m["legs"]["modem"]["A"]
        # two clocks, never pooled (R11's step 2 review, 4): PING to PONG on the helper's, LINE's echoes on the
        # console's field clock; each apart, and their medians' difference
        self.assertTrue(leg["pong"]["samples"] > 0 and leg["line"]["samples"] > 100, leg)
        for k in ("pong", "line"):
            self.assertTrue(60 <= leg[k]["rtt_ms"]["p50"] <= 110, leg[k]["rtt_ms"])     # the fake's 40 ms each way
            self.assertTrue(leg[k]["over_time"] and leg[k]["jitter_ms"] is not None)
        self.assertAlmostEqual(leg["diff_p50_ms"], leg["pong"]["rtt_ms"]["p50"] - leg["line"]["rtt_ms"]["p50"], 2)
        self.assertNotIn("rtt_ms", leg)
        self.assertIn("up_var_ms", leg["line_split"])
        pongs = [e for e in b.events() if e.get("ev") == "pong" and e.get("rtt_ms") is not None]
        self.assertTrue(pongs and all(60 <= e["rtt_ms"] <= 110 for e in pongs), pongs[:3])
        # connect: each DIAL's rate and ATD -> CONNECT
        self.assertTrue(m["connect"] and all(c["rate"] == 14400 and abs(c["atd_s"] - 1500 * 1001 / 60000.0) < 0.01
                                             for c in m["connect"]), m["connect"])
        self.assertEqual([c["answer_s"] for c in m["connect"] if c["answer_s"] is not None], [14.5])
        # END carried the screen's lines to the disc (and so to its SD record)
        end = next(x for x in b.disc.steps.values() if x["probe"] == lw.P_END)
        lines = end["params"]["lines"]
        self.assertTrue(lines[0].startswith("MEASURED S0123ABC") and len(lines) <= 20, lines)
        # the whole path's backlog (R11's step 2 review, 6): never to be read as the NetLink's own capacity
        at = lines.index("PATH HELD (ring+DreamPi+socket+helper)")
        self.assertTrue(lines[at + 1].startswith(" A x1 "), lines)
        self.assertTrue(any(l.startswith(" modem A ") for l in lines), lines)
        self.assertTrue(all(len(l) <= 38 for l in lines))
        self.assertTrue(any(t == lw.R_STEP and b"PATH HELD" in p for t, p in lw.records(bytes(b.disc.sd))[0]))

    def test_a_dropping_path_is_drop_with_the_intact_bytes_before_the_first_gap(self):
        res = dict(steps=[dict(taken=900, lost=0, overruns=0, overrun_fields=0, most=17,
                               hold=dict(before=400, after=500, intact=500, first=48, drain=12)),
                          dict(taken=700, lost=30, overruns=2, overrun_fields=2, most=48,
                               hold=dict(before=400, after=300, intact=16, first=16, drain=None))])

        class R:
            pass
        r = R()
        r.step = ls.Step("S4 HOLD x2", 4, lw.P_FIFO, dict(lab_matrix.HOLD, reads=2), meta=dict(hold=True))
        r.params, r.result, r.outcome = r.step.params, res, "done"
        r.helper = dict(fifo_hold=dict(sent_before=[400, 400], sent_pause=[500, 900], slow_ms=[0, 80.0],
                                       slowed_at=[None, 75.0], shed=[0, 0]))

        class L:
            session = type("S", (), dict(history=[r]))
        rows = lab_summary.hold_rows(L)
        self.assertEqual([x["verdict"] for x in rows[0]["steps"]], ["HOLD", "DROP"])
        self.assertEqual((rows[0]["path_held_up_to"], rows[0]["drops_after"], rows[0]["slowed"]), (500, 16, True))
        self.assertEqual(rows[0]["steps"][1]["offered_per_field"], round((960 + 528) / 60.0, 1))

    def test_the_stress_report_judges_each_level_alone(self):
        """R11's step 2 review, 3: "max changes/s" said when the first stall came (the levels ran in a row, and the
        first unclean one ended the count). Each level is judged alone: clean when every change of both seats was
        applied (none lost or merged: the CRCs) and none of ours came late (a stall before it); the most changes a
        second is the highest clean level. The peer seat's changes are not timed (no clock of the peer's read), and
        the runs (always the delay under lockstep) are not reported."""
        mine, lv = lab_seats.stress_script(SES, 0)
        theirs, lv1 = lab_seats.stress_script(SES, 1)
        self.assertTrue(len(mine) - 1 <= lab_seats.STRESS_LOG and max(r for r, _ in mine) < lab_seats.STRESS_FIELDS)
        self.assertEqual(sorted(set(lv)), list(range(len(lab_seats.STRESS_LEVELS))))
        vals0, vals1 = [v for _, v in mine[1:]], [v for _, v in theirs[1:]]
        self.assertNotEqual(vals0, vals1)
        D = 8
        log0 = [(D, D)] * len(vals0)
        log1 = [(D, D)] * len(vals1)
        first4 = lv1.index(4)
        log1[first4] = (lw.STRESS_SKIPPED,) * 2             # level 4 (15/s): one change merged away
        log0[lv.index(3) + 2] = (D + 2, D)                  # level 3 (10/s): one of ours after a 2-field stall
        log1[lv1.index(6) + 1] = (D + 9, D)                 # the peer's change "late" here: not timed, not judged
        res = dict(stress=dict(sent_crc=lw.change_crc(vals0), sent_n=len(vals0), seats=[
            dict(seat=0, crc=lw.change_crc(vals0), applied=len(vals0), bad=0, log=log0),
            dict(seat=1, crc=lw.change_crc(vals1[:first4] + vals1[first4 + 1:]), applied=len(vals1) - 1, bad=0,
                 log=log1)]))
        rep = lab_seats.stress_report(res, SES, D)
        self.assertEqual(rep["clean_levels"], [True, True, True, False, False, True, True, True])
        self.assertEqual(rep["max_changes_per_s"], 60)      # the highest clean level, not the first stall
        self.assertFalse(rep["intact"])
        self.assertEqual([x["intact"] for x in rep["seats"]], [True, False])
        self.assertEqual((rep["seats"][1]["levels"][4]["skipped"], rep["seats"][0]["levels"][3]["late"]), (1, 1))
        self.assertNotIn("late", rep["seats"][1]["levels"][6])
        self.assertNotIn("delay_fields", rep["seats"][1])
        self.assertTrue(all("delay_runs" not in x for x in rep["seats"]))
        self.assertEqual(rep["seats"][0]["delay_fields"]["median"], D)
        log0[lv.index(7) + 5] = (D + 1, D)                  # the top level late too: 30 is the most
        rep = lab_seats.stress_report(res, SES, D)
        self.assertEqual(rep["max_changes_per_s"], 30)
        bad = [(D + 3, D)] * len(vals0)                     # every level late: none clean, 0
        rep = lab_seats.stress_report(dict(res, stress=dict(res["stress"], seats=[dict(res["stress"]["seats"][0],
                                                                                         log=bad)])), SES, D)
        self.assertEqual(rep["max_changes_per_s"], 0)
        never = [(lw.STRESS_NONE,) * 2] * len(vals0)
        rep = lab_seats.stress_report(dict(res, stress=dict(res["stress"], seats=[dict(res["stress"]["seats"][0],
                                                                                         log=never)])), SES, D)
        # R11's step 4 approval, F2: a level whose every change was never applied (the link dead for the whole run)
        # was measured and is not clean: 0, not unknown. Only a log with no change at all says nothing (None).
        self.assertEqual(rep["max_changes_per_s"], 0)
        self.assertEqual((rep["measured_levels"], rep["clean_levels"]), ([True] * 8, [False] * 8))
        rep = lab_seats.stress_report(dict(res, stress=dict(res["stress"], seats=[dict(s, log=[])
                                                                                  for s in res["stress"]["seats"]])),
                                      SES, D)
        self.assertIsNone(rep["max_changes_per_s"])

    def test_the_end_screen_fits_and_says_each_number_once(self):
        """Step 2's short smoke: four fixed-delay windows ran the STALL line off the screen's 38 characters, and "max
        none clean, changes/s" read badly. A line per seat config, and the stress line says when no level was clean."""
        me = dict(label="A", modem=dict(line=[109, 139], ping=[244, 296], jitter=12.0), loss=0.0, up=998, down=1011,
                  connect=[[14400, 21.3, None]], hold={"x1": [7713, None, False], "x2": [None, 3005, False]},
                  stress=dict(max=0, intact=True, own=[8, 10], stalls=308),
                  stalls=[["fixed", 12, 0.25, 10], ["fixed", 15, 0.256, 10], ["fixed", 12, 0.265, 4],
                          ["fixed", 15, 0.27, 4], ["adaptive", 18, 0.3, 10]], fps=49.0)

        class L:
            sid, label, peer_state = 0xC487AAF, "A", {}
        lines = lab_summary.screen(L, me, dict(me, label="B", stress=dict(me["stress"], max=30)),
                                   dict(rtt_ms=dict(p50=21, p95=40, p99=55), jitter_ms=0.5))
        self.assertTrue(all(len(l) <= 38 for l in lines) and len(lines) <= 20, lines)
        for want in ("STALL 10 seats d12 25.0% d15 25.6%", "STALL 4 seats d12 26.5% d15 27.0%",
                     "  no level clean, intact YES", "  max 30 changes/s, intact YES", " A x1 7713B x2 drop@3005B",
                     " modem A L 109/139 P 244/296 j12.0", "CONNECT A 14400 21.3s  B 14400 21.3s"):
            self.assertIn(want, lines)

    def test_stalls_are_split_into_network_late_and_pace(self):
        """Step 2's smoke: stall_not_pred_late was 10,078 (A) and 11,776 (B) of ~17,000 runs in the 10-seat adaptive
        window, and 1,990 / 2,254 of ~3,400 at fixed 15, while the network prediction said late for only 54 / 47: two
        Beetles at ~49 and ~55 fields/s, so the faster one waits for the slower's pads (more unpredicted stalls on B,
        the faster, in every window; A logged 5,161 slips). The prediction models only the network. Each window's
        stalls are now split, nothing recounted: network-late (predicted late and stalled) and pace (stalled, not
        network-late: console speed or clock drift), with each console's rate and the H1 drift beside them, and one
        END screen line."""
        st = dict(stall_runs={1, 2, 3, 4, 5, 6, 7, 8, 9, 10}, pred_late={2, 20})
        self.assertEqual(lab_seats.stall_split(st), dict(net=1, pace=9))
        self.assertEqual(lab_seats.stall_split({}), dict(net=0, pace=0))

        class R:
            pass
        r = R()
        r.step = ls.Step("S5 x", 5, lw.P_SEAT, dict(fields=600))
        r.result = dict(runs=600, stall_fields=30, stalls=10)
        r.helper = dict(seats=dict(delay_mode="fixed", delay=15, seats=10, console_fps=55.0, stalls_net=1,
                                   stalls_pace=9))

        class S:
            history = [r]

        class L:
            session, sid, label, peer_state = S(), 0xC487AAF, "A", {}
        row = lab_summary.stall_rows(L)[0]
        self.assertEqual((row["stalls_net"], row["stalls_pace"], row["console_fps"]), (1, 9, 55.0))
        self.assertEqual(lab_summary.stall_split_of([row]), [1, 9])
        me = dict(label="A", modem=dict(line=[109, 139], ping=[244, 296], jitter=12.0), loss=0.0, up=998, down=1011,
                  connect=[], hold={}, stress=None, stalls=[], split=[1, 9], fps=49.0)
        lines = lab_summary.screen(L, me, dict(me, label="B", split=[0, 0], fps=55.0), dict(drift_ppm=2.5))
        self.assertIn("STALL net/pace A 10/90% B --", lines)
        self.assertIn("FPS A 49.0  B 55.0  drift 2.5ppm", lines)

    def test_the_stress_line_with_no_own_seat_says_its_stalls_are_unknown(self):
        """R11's step 4 approval, F3: a stress report with no own seat printed "0 late"; it says unknown."""
        st = dict(max_changes_per_s=None, intact=False, seats=[dict(own=False, levels=[dict(late=3)])])
        c = lab_summary.stress_compact(st)
        self.assertEqual((c["stalls"], c["own"]), (None, [None, None]))
        me = dict(label="A", modem=dict(line=[109, 139], ping=[244, 296], jitter=12.0), loss=0.0, up=998, down=1011,
                  connect=[], hold={}, stress=c, stalls=[], fps=49.0)

        class L:
            sid, label, peer_state = 0xC487AAF, "A", {}
        self.assertIn("INPUT A press->play --/-- f, -- late", lab_summary.screen(L, me, dict(me, label="B"), {}))
        own = dict(own=True, delay_fields=dict(median=8, p95=10), levels=[dict(late=2), dict(late=1)])
        self.assertEqual(lab_summary.stress_compact(dict(st, seats=[own]))["stalls"], 3)

    def test_nothing_measured_reads_unknown_never_0(self):
        """R11's step 2 review, 5: loss and throughput read 0 with no packets or bytes, a missing common block took
        the planned field count, and a stall rate with no runs read 0."""
        class R:
            pass

        def run(probe, result, params, whole=None, name="x"):
            r = R()
            r.step = ls.Step(name, 1, probe, params)
            r.params, r.result, r.whole, r.helper, r.outcome = params, result, whole, {}, "failed"
            return r
        line = run(lw.P_LINE, dict(rtt256={}), dict(fields=600))             # no counts, no common block
        seat = run(lw.P_SEAT, dict(hist=[0] * 64), dict(fields=600))          # no runs
        good = run(lw.P_LINE, dict(rtt256={}, up_packets=100, lost=1, up_bytes=1000, down_bytes=500), dict(fields=600),
                   dict(common=dict(start=(0, 0), end=(60, 0))))

        class L:
            session = type("S", (), dict(history=[line, seat, good]))
        rows = lab_summary.line_rows(L)
        self.assertEqual((rows[0]["loss"], rows[0]["up_Bps"], rows[0]["down_Bps"]), (None, None, None))
        self.assertEqual((rows[1]["loss"], rows[1]["up_Bps"]), (0.01, int(1000 / (60 * 1001 / 60000.0))))
        self.assertIsNone(lab_summary.stall_rows(L)[0]["stall_rate"])

    def test_a_console_under_55_fields_a_second_is_flagged(self):
        """R11's step 2 review, 8: the console's field rate was shown, never judged. Under FPS_FLOOR (55; NTSC is
        59.94) in a window it is a flag in summary.json (the session's numbers are not a real Saturn's), not a fail."""
        class R:
            pass

        def seat(name, fps):
            r = R()
            r.step = ls.Step(name, 5, lw.P_SEAT, dict(fields=600))
            r.params, r.result, r.whole, r.outcome = r.step.params, dict(runs=600, stall_fields=0), None, "done"
            r.helper = dict(seats=dict(console_fps=fps, delay_mode="fixed", delay=12))
            return r

        class L:
            label = "A"
            session = type("S", (), dict(history=[seat("S5 a", 59.9), seat("S5 b", 48.2), seat("S5 c", None)]))
        self.assertEqual(lab_summary.FPS_FLOOR, 55.0)
        self.assertEqual(lab_summary.fps_flags(L), ["console A ran S5 b at 48.2 fields/s, under 55"])
        self.assertEqual((lab_seats.LOOP_SAMPLES, lab_seats.LOOP_SHARE, lab_seats.DELAY_CAP),
                         (sb.LS_LOOP_RUNS, sb.LS_LOOP_Q, sb.LS_QUEUE2 - 2))     # main's own, not copies

    def test_h1_and_the_modem_leg_give_p95_jitter_and_the_distribution_over_time(self):
        t = [i * 50_000_000 for i in range(4000)]               # 200 s at 20 Hz
        v = [(20 + (i % 7)) * 1_000_000 for i in range(4000)]
        out = lab_stamps.leg_stats(t, v)
        self.assertEqual(out["rtt_ms"]["p95"], 26.0)
        self.assertAlmostEqual(out["jitter_ms"], sum(abs(v[i] - v[i - 1]) for i in range(1, 4000)) / 3999 / 1e6, 3)
        self.assertEqual([r[0] for r in out["over_time"]], [0, 60, 120, 180])
        self.assertEqual(out["over_time"][0][1], 1200)
        h1 = lab_stamps.h1_analysis((x, x + 5_000_000, x + 5_100_000, x + y) for x, y in zip(t, v))
        self.assertIn("p95", h1["rtt_ms"])
        self.assertTrue(h1["over_time"] and h1["jitter_ms"] is not None)


class _LinksOnly:
    """A linked helper with no console: its Links stepped by run_until."""

    def __init__(self, links):
        self.links = links

    def step(self):
        import select
        L = self.links
        if select.select([L.udp], [], [], 0)[0]:
            L.on_readable(L.udp)
        L.tick()

    def close(self):
        self.links.close()


class Grant(unittest.TestCase):
    """Review of #27 (low): a RESULT sent again while its SD window is open gets no second GRANT (the disc is inside
    an SD command with its UART unpolled)."""

    def test_no_second_grant_inside_an_open_window(self):
        t = [100.0]
        sent = []

        class P:
            def send(self, pkt):
                sent.append(pkt)
                return True

            def now(self):
                return t[0]

            def hstamp(self):
                return bytes(16)

            def log(self, kind, **kw):
                pass
        step = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)
        s = ls.Session(P(), SES, [step])
        s.call_open()
        s.idented = True
        s.tick()
        seq = s.run.seq
        s.on_msg(lw.parse(lw.T_ACK, lw.ack_body(SES, seq, lw.P_XOR, 0, (0, 0))))
        com = lw.common_block((1, 0), (2, 0), 0, 59660, 40, 1200)
        pkts = lw.result_packets(SES, seq, 4, lw.P_XOR, 0, 0, com, lw.xor_result((1, 1, 1), 0, 10, 10))
        msg = lw.parse(lw.T_RESULT, sb.LtParser(lw.LAB_MIN).feed(pkts[0])[0][1][1:])

        def grants():
            return sum(1 for p in sent if sb.LtParser(lw.LAB_MIN).feed(p)[0][1][0] == lw.T_GRANT)
        s.on_msg(msg)
        self.assertEqual((s.run.state, grants()), ("sd", 1))
        t[0] += 1.0
        s.on_msg(msg)                                   # sent again: our GRANT crossed it
        self.assertEqual(grants(), 1)


class DialBody(unittest.TestCase):
    def test_a_dial_that_lost_its_call_keeps_its_commands(self):
        """#20 (0FF11EF, B): the disc sent S0's probe answers with status 8, and the helper recorded result {}."""
        p = _Port()
        step = ls.Step("S0 modem probe", 0, lw.P_DIAL, dict(setup=0, ec=0, comp=0, mod=0, rep=0,
                                                            cmds=[(0, "AT%L")]), budget=90, expect_drop=True)
        s = ls.Session(p, SES, [step])
        s.call_open()
        s.idented = True
        s.tick()
        seq = s.run.seq
        s.on_msg(lw.parse(lw.T_ACK, lw.ack_body(SES, seq, lw.P_DIAL, 0, (0, 0))))
        text = b"AT%L\n043\nOK\n"
        body = bytes([0, 1, 0, 1, len(text)]) + text + b"\x02OK" + struct.pack(">HBh", 1812, 0, 1812)
        com = lw.common_block((1, 0), (2, 0), 1812, 59660, 40, 1200)
        pkts = lw.result_packets(SES, seq, 0, lw.P_DIAL, 0, 8, com, body)
        s.on_msg(lw.parse(lw.T_RESULT, sb.LtParser(lw.LAB_MIN).feed(pkts[0])[0][1][1:]))
        self.assertEqual([c["text"] for c in s.run.result["commands"]], ["AT%L\n043\nOK\n"])
        self.assertEqual((s.run.result["connect"], s.run.result["atd_fields"]), ("OK", 1812))


class _Port:
    """A Session's port with nothing behind it: what it sends, on a clock the test moves."""

    def __init__(self, t=100.0):
        self.t = t
        self.sent = []

    def send(self, pkt):
        self.sent.append(pkt)
        return True

    def now(self):
        return self.t

    def hstamp(self):
        return bytes(16)

    def log(self, kind, **kw):
        pass

    def types(self, since=0):
        return [sb.LtParser(lw.LAB_MIN).feed(p)[0][1][0] for p in self.sent[since:]]


def _xor(name="S4 XOR"):
    return ls.Step(name, 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=30)


def _result_msg(seq, probe=lw.P_XOR):
    com = lw.common_block((1, 0), (2, 0), 0, 59660, 40, 1200)
    pkts = lw.result_packets(SES, seq, 4, probe, 0, 0, com, lw.xor_result((1, 1, 1), 0, 10, 10))
    return lw.parse(lw.T_RESULT, sb.LtParser(lw.LAB_MIN).feed(pkts[0])[0][1][1:])


class RawCap(unittest.TestCase):
    """R11's step 1 review, 3: a raw window ends on the disc's own field count, so the helper waits for its RESULT by
    a wall-clock cap proportional to the window's fields (a console down to RAW_MIN_FPS), not raw_s + 5 s."""

    def test_a_raw_windows_cap_follows_its_fields(self):
        p = _Port()
        seat = lab_seats.seat_step(None, SES, "good", 18000, seats=10, mode="fixed", delay=12)
        fifo = ls.Step("S4 HOLD x1", 4, lw.P_FIFO, dict(lab_matrix.HOLD, reads=1, second_at=0), budget=164,
                       raw_s=72.0)
        for step, fields in ((seat, 18000), (fifo, 6 * 720)):
            s = ls.Session(p, SES, [step])
            r = ls.Run(step, 1, 0, p.now())
            r.ack = dict(flags=lw.ACK_RAW)
            s.run = r
            s._begin_running(r)
            self.assertEqual(r.raw_until, p.now() + step.raw_s)
            self.assertAlmostEqual(r.deadline - p.now(), fields / ls.RAW_MIN_FPS + ls.RAW_CAP_S, places=6)
            self.assertGreater(r.deadline - p.now(), fields / 51.0)       # a console at 51 fields/s gets there
        line = lab_matrix.plan(None, "full", SES)
        line = next(st for st in line if st.name == "S1 A/A line")       # 10,800 fields: a LINE ends on them too
        s = ls.Session(p, SES, [line])
        r = ls.Run(line, 1, 0, p.now())
        r.ack = dict(flags=0)
        s._begin_running(r)
        self.assertAlmostEqual(r.deadline - p.now(), 10800 / ls.RAW_MIN_FPS + ls.RAW_CAP_S, places=6)
        x = ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=10), budget=60, raw_s=2.0)
        s = ls.Session(p, SES, [x])
        r = ls.Run(x, 1, 0, p.now())
        r.ack = dict(flags=lw.ACK_RAW)
        s._begin_running(r)
        self.assertEqual(r.deadline - p.now(), 2.0 + ls.RAW_GRACE_S)    # no field count: as before


class BlobPing(unittest.TestCase):
    def test_no_ping_is_missed_behind_a_steps_blobs(self):
        """Our Beetle pair: the input stress's two scripts (9 KB) took ~6 s down the line, the PINGs behind them went
        unanswered three times, and the console was "lost (no PONG)". No PING goes until the line has carried them."""
        p = _Port()
        step = lab_seats.stress_step(None, SES)
        s = ls.Session(p, SES, [step])
        s.connected = True
        s.ping_out = (7, p.now())
        r = ls.Run(step, 1, 0, p.now())
        s._send_blobs(r)
        total = sum(len(b) for b in step.blobs.values())
        self.assertGreater(total, 8000)
        self.assertIsNone(s.ping_out)
        self.assertAlmostEqual(s.last_tx, p.now() + total / ls.BLOB_LINE_BPS)


class Holds(unittest.TestCase):
    """The scheduler's own holds, each by itself (review of #27, low: the SD hold had no direct test, and the raw
    window's and SDREQ's were covered only by guards elsewhere). Interface section 2: in an SD window, and in a raw
    window, nothing goes to the console but the window's own bytes."""

    def session(self, plan):
        port = _Port()
        s = ls.Session(port, SES, plan)
        s.call_open()
        s.idented = True
        s.tick()
        return s, port

    def ack(self, s, flags=0, probe=lw.P_XOR):
        s.on_msg(lw.parse(lw.T_ACK, lw.ack_body(SES, s.run.seq, probe, 0, (0, 0), flags)))

    def test_a_stop_inside_an_sd_window_sends_no_abort_into_it(self):
        s, port = self.session([_xor()])
        self.ack(s)
        s.on_msg(_result_msg(s.run.seq))
        self.assertEqual((s.run.state, port.types()[-1]), ("sd", lw.T_GRANT))
        n = len(port.sent)
        s.stop("the other console stopped")
        self.assertEqual(port.types(n), [])                 # the window holds the ABORT too
        self.assertEqual(s.history[-1].outcome, "stopped")

    def test_a_stale_result_inside_a_raw_window_is_not_granted_into_it(self):
        fifo = ls.Step("S4 FIFO x1", 4, lw.P_FIFO, dict(reads=1, second_at=0, most=48, start_bps=480, step_bps=120,
                                                        steps=1, fields_per_step=120), budget=30, raw_s=2.0)
        s, port = self.session([fifo])
        self.ack(s, lw.ACK_RAW, lw.P_FIFO)
        self.assertTrue(s.in_raw())
        n = len(port.sent)
        s.on_msg(_result_msg((s.run.seq + 100) & 0xFFFF))      # a step long over, sent again
        self.assertEqual(port.types(n), [])

    def test_a_stale_result_inside_an_sd_window_is_not_granted_into_it(self):
        s, port = self.session([_xor()])
        self.ack(s)
        seq = s.run.seq
        s.on_msg(_result_msg(seq))
        self.assertEqual(s.run.state, "sd")
        n = len(port.sent)
        port.t += 0.5
        s.on_msg(_result_msg((seq + 100) & 0xFFFF))          # an older step's RESULT, crossing our GRANT
        self.assertEqual(port.types(n), [])
        s.on_msg(lw.parse(lw.T_SDDONE, lw.sddone_body(SES, 0, 100, 2, 20)))
        s.on_msg(_result_msg((seq + 100) & 0xFFFF))          # sent again after the window: granted then
        self.assertEqual(port.types(n), [lw.T_GRANT])

    def test_an_sdreq_is_granted_before_the_next_step_and_holds_it(self):
        """R4: a pending SDREQ gets its window (GRANT seq 0) between steps; the next step waits for SDDONE."""
        port = _Port()
        s = ls.Session(port, SES, [_xor()])
        s.call_open()
        s.idented = True
        s.on_msg(lw.parse(lw.T_SDREQ, lw.sdreq_body(SES, 300)))
        s.tick()
        self.assertEqual(port.types()[-1:], [lw.T_GRANT])     # (a PING may go first: the window is not open yet)
        n = len(port.sent)
        g = lw.parse_h2s(lw.T_GRANT, sb.LtParser(lw.LAB_MIN).feed(port.sent[-1])[0][1][1:])
        self.assertEqual((g["seq"], g["ms"]), (0, ls.SD_WINDOW_MS))
        port.t += 1.0
        s.tick()
        self.assertEqual(port.types(n), [])                   # no STEP, no PING inside the window
        s.on_msg(lw.parse(lw.T_SDDONE, lw.sddone_body(SES, 0, 300, 2, 30)))
        s.tick()
        self.assertIn(lw.T_STEP, port.types(n))


class RawWindow(LabCase):
    """A raw window end to end: only the probe's stream goes down, and the parser restarts at the RESULT's head."""

    def fifo(self, steps):
        p = dict(reads=1, second_at=0, most=48, start_bps=480, step_bps=120, steps=steps, fields_per_step=120)
        return ls.Step("S4 FIFO x1", 4, lw.P_FIFO, p, budget=steps * 2 + 20, raw_s=steps * 2.0)

    def test_nothing_but_the_probes_stream_goes_down_in_a_raw_window(self):
        """The link test's own control (its HREPORT every 4 s) is held too: lab_mode.holding() is raw or SD."""
        fifo = self.fifo(3)                                 # 6 s: an HREPORT falls due inside it
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), fifo])
        orig, down = b.lab.lt.deliver, []

        def deliver(data):
            ok = orig(data)
            if ok and b.lab.session is not None and b.lab.session.in_raw():
                down.append(bytes(data))
            return ok
        b.lab.lt.deliver = deliver
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        self.assertGreater(fifo.raw_s, sb.LT_REPORT_S)
        r = next(x for x in b.lab.session.history if x.step is fifo)
        got = b"".join(down)
        self.assertTrue(got and all(0x30 <= c <= 0x6F for c in got), got[:40])
        self.assertEqual(len(got), sum(r.helper["fifo_sent"]))

    def test_a_raw_step_waits_for_the_path_down_to_drain_before_its_step(self):
        """#20 step 2's smoke: S4 HOLD x2's first rate step read 6,957 (A) and 1,485 (B) bytes "lost", and took 239 and
        53 bytes more than the helper sent. HOLD x1 left its tail in the path, so x2's STEP came seconds late and the
        helper resent it every second (A 3 times, B once); the resends, in the path behind the first, came into the
        raw window as if they were the pattern. Before a FIFO step's STEP the helper now sends a PING and waits for its
        PONG (DRAIN_MAX_S at most): the path down is empty then, so one STEP goes and nothing else comes inside."""
        plan = [ls.Step("S0 IDENT", 0, lw.P_IDENT), self.fifo(1), self.fifo(1)]
        plan[2].name = "S4 FIFO x2"
        b = self.bench(plan=plan, cfg=disc_cfg(backlog_after=dict(FIFO=8.0)))
        self.assertTrue(self.run_until(ended(b), 120), b.outcomes())
        r = next(x for x in b.lab.session.history if x.step is plan[2])
        self.assertEqual(r.outcome, "done", r.why)
        self.assertNotIn("step_resends", r.helper)
        self.assertGreater(r.helper["drain_s"], 2.0)          # the PONG came behind the backlog
        taken = sum(s["taken"] for s in r.result["steps"])
        self.assertLessEqual(taken, sum(r.helper["fifo_sent"]))  # nothing but the pattern in the window (before: the
        #                                                         two resent STEPs' 84 bytes more than the helper sent)

    def test_bytes_that_look_like_a_long_packet_do_not_swallow_the_result(self):
        """lsnet bytes before the RESULT are not the stream: a parser fed B4 00 03 FF would wait for 1,023 bytes and
        take the RESULT in with them, so the step would end only once its resends filled that."""
        b = self.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), self.fifo(1)])
        self.assertTrue(self.run_until(lambda: b.lab.session is not None and b.lab.session.in_raw(), 60))
        b.lab.lt.from_saturn(b"\xb4\x00\x03\xff")
        sent = []
        orig = b.disc._complete

        def complete(seq, status=None, send=True):
            sent.append(self.clock.t)
            return orig(seq, status, send)
        b.disc._complete = complete
        self.assertTrue(self.run_until(lambda: not b.lab.session.in_raw(), 30))
        self.assertIsNotNone(b.lab.session.history[-1].whole if b.lab.session.run is None else b.lab.session.run.whole)
        self.assertLess(self.clock.t - sent[0], 0.5)          # on its first send, not a resend a second later


class Window(unittest.TestCase):
    """B6 and B7 go through the link test's own line window: a stamped line over the CONNECT rate is cut back, not
    queued without end in a DreamPi's netlink.py (design.md, Link test)."""

    def test_echoes_past_the_window_are_not_sent(self):
        tmp = tempfile.mkdtemp()
        try:
            clock = Clock()
            h = sb.Helper(os.path.join(tmp, "p.txt"), clock=clock)
            lab = lab_mode.attach(sb, h, lab_mode.Options(dir=None, session=SES, plan=[]))
            out = []
            h.lt.deliver = lambda b: out.append(b) or True
            h.saturn_caps = lw.CAP_LAB
            h.lt.begin(lw.go_body(b"CONNECT 2400", b"", build=b"x"))         # 240 B/s: a 512-byte window
            for k in range(150):
                lab.stamps.on_up(sb.LtParser(lw.LAB_MIN).feed(lw.b5(k, (k, 0), total=16))[0][1], 16)
            echoes = [p for p in out if p[0] == lw.B6]
            self.assertEqual(len(echoes[0]), 5)                    # B6 is the 5-byte minimum
            self.assertLessEqual(len(echoes), sb.LT_WIN_PKTS)      # nothing unacknowledged past the window
            self.assertEqual(h.lt.tot["dropped"], 150 - len(echoes))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Off(unittest.TestCase):
    """Lab mode off: the helper says no lab cap, sends a lab disc no lab message, and its link test runs as today."""

    def test_no_cap_no_lab_messages(self):
        tmp = tempfile.mkdtemp()
        try:
            clock = Clock()
            srv = sb.Server(sb.Helper(os.path.join(tmp, "p.txt"), clock=clock), "127.0.0.1", 0, clock=clock)
            c = fake.Client(srv.addr[1], clock=clock, cfg=disc_cfg(), sb=sb)
            s = None
            for _ in range(500):
                clock.t += 0.01
                c.pump()
                srv.step(0)
            self.assertTrue(srv.helper.lt.active)
            self.assertIsNone(srv.helper.lab)
            self.assertEqual(c.disc.steps, {})
            hello = c.disc.hello_frames()[0]
            s = socket.create_connection(srv.addr)
            s.sendall(hello)
            s.settimeout(0.05)
            got = b""
            for _ in range(10):
                srv.step(0.01)
                try:
                    got += s.recv(4096)
                except socket.timeout:
                    pass
            caps = struct.unpack(">I", sb.Decoder().feed(got)[0][2][1:5])[0]
            self.assertFalse(caps & lw.CAP_LAB)
            s.close()
            c.close()
            srv.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_with_lab_mode_the_welcome_says_so(self):
        tmp = tempfile.mkdtemp()
        try:
            h = sb.Helper(os.path.join(tmp, "p.txt"))
            lab_mode.attach(sb, h, lab_mode.Options(dir=None))
            out = h.handle(h.new_call(), sb.T_HELLO, 1, fake.FakeDisc(time.monotonic, {}, sb).hello_frames()[0][4:-2])
            caps = struct.unpack(">I", sb.Decoder().feed(out)[0][2][1:5])[0]
            self.assertTrue(caps & lw.CAP_LAB)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class AdaptRules(unittest.TestCase):
    """S5's adaptive delay is the room host's own sbhelper.Lockstep._adapt_delay (lab_seats.HostModel; R11's step 1
    review), on the lab's two consoles: an ask is remeasured only on a wait, a console's highest recent ask is a floor
    under any lowering, a console faster than the session counts less the margin unless the helper waits on it as
    often as it is late (with hysteresis), only a judged console's wait puts a lowering back, and B's waits (with its
    own wait run), late runs and LEAD reach the lab host in its report."""

    R = 1000                                        # the run each look is made at

    def runner(self, label="A"):
        rows = []

        class Log:
            def write(self, stream, **rec):
                rows.append(rec)

        class Lab:
            log = Log()
            clock = staticmethod(lambda: 1.0)
        Lab.label, Lab.sb = label, sb
        r = lab_seats.SeatRunner(Lab())
        r.rows = rows
        return r

    def st(self, r, have=12, own=None, peer=None, paced=None):
        """own / peer: dict(late=runs late of the last LS_LOWER_RUNS, last=runs last in, spare (LEAD: held = spare +
        1, over a whole window), ask, waits, wait_run); no peer: B is not in the window. The host model's share
        histories start a window back at 0, so the counts are the window's."""
        import collections
        n = sb.LS_LOWER_RUNS
        R = self.R
        own = dict(dict(late=0, last=0, spare=None, ask=None, waits=0, wait_run=None), **(own or {}))
        late_win = collections.deque((R - n + 1 + i, i < own["late"]) for i in range(n))
        slack = collections.deque((R - n + 1 + i, 50.0) for i in range(n)) if own["spare"] is not None else \
            collections.deque()
        r.st = dict(sched=[(0, have, 0)], sat_run_full=R, delay=have, delay0=have, changes=[], nseats=4,
                    mode="adaptive", step="S5 x", decider=True, ask=own["ask"], waits=own["waits"],
                    wait_run=own["wait_run"], late_win=late_win, late_n=own["late"], late_total=own["late"],
                    last_total=collections.Counter(own=own["last"], peer=(peer or {}).get("last", 0)), slack=slack,
                    slack_min=collections.deque([(R, float(own["spare"]))] if own["spare"] is not None else []),
                    slack_from=R - n if own["spare"] is not None else None,
                    has_peer=peer is not None, peer_ask=(peer or {}).get("ask"),
                    peer_rep=None if peer is None else dict(
                        waits=peer.get("waits", 0), late=peer.get("late"), late_total=peer.get("late", 0),
                        held=None if peer.get("spare") is None else peer["spare"] + 1, held_from=R - n),
                    peer_wait_run=(peer or {}).get("wait_run"), paced=paced, delay_late=[], sid=1)
        h = r.st["host"] = lab_seats.HostModel(r, r.st, 1.0)
        for c in (0, 1):
            h.stall_hist[c] = collections.deque([(R - n, 0)])
            h.last_hist[c] = collections.deque([(R - n, 0)])
        if paced is not None:
            h.paced = [h.NAMES.index(x) for x in paced]
        return r.st

    def look(self, r, at=None):
        r._adapt(r.st, self.R if at is None else at, 1.0)
        return r.st["sched"][-1][1]

    def test_the_peer_link_is_not_reported_before_bs_first_report(self):
        """R11's step 4 approval, F4: before B's first report the lab host fed the model a peer link of waits 0, need
        0 and wait run 0, a console that never waited. Main's _console_links says "not reported" (None) while a
        played console has no link, and the host then moves nothing; the lab leaves B's link out until it reports."""
        r = self.runner()
        st = self.st(r, own=dict(ask=20, waits=3, wait_run=self.R - 5), peer=dict(ask=9, waits=1))
        st["peer_rep"] = st["peer_ask"] = st["peer_wait_run"] = None       # B in the window, no report yet
        r._feed(st, st["host"], self.R)
        consoles, links = st["host"]._console_links()
        self.assertIsNone(consoles)
        self.assertNotIn(1, links)
        self.assertEqual(self.look(r), 12)          # nothing moves on our console's ask alone
        st = self.st(r, own=dict(ask=20, waits=3, wait_run=self.R - 5), peer=dict(ask=9, waits=1))
        r._feed(st, st["host"], self.R)
        self.assertEqual(st["host"]._console_links()[0], [0, 1])

    def test_s5_starts_from_the_measured_modem_leg_and_its_waits_move_it_by_the_hosts_rule(self):
        """R11, #20 22:01Z: S5's adaptive model takes the modem leg's round trip as measured all session, not the LINE
        step's one value: a window starts from its recent median (the PONGs and LINE echoes before it), and each wait
        of the console moves it as the room host's _waited does (sbhelper): 0.8/0.2 smoothing, a wait over
        LS_SPIKE_X round trips a spike kept out until such waits have gone on LS_SPIKE_S, and after LS_RTT_STALE_S
        the lower of the two."""
        r = self.runner()
        now_ns = [500 * 10 ** 9]

        r.lab.mono_ns = lambda: now_ns[0]
        r.lab.stamps = lab_stamps.Stamps(r.lab)
        r.lab.line_rtt_s = 0.2
        self.assertEqual(r.start_rtt(), (0.2, "line"))                  # nothing measured yet: the LINE step's
        for i in range(lab_seats.RTT_RECENT_N):                         # long ago: not the recent ones
            r.lab.stamps.modem.extend((now_ns[0] - (2000 - i) * 10 ** 9, 900 * 10 ** 6, 0))
        for i in range(lab_seats.RTT_RECENT_N):                         # the last ones, 90-110 ms
            r.lab.stamps.modem.extend((now_ns[0] - (300 - i) * 10 ** 9, (90 + i % 21) * 10 ** 6, 0))
        rtt, src = r.start_rtt()
        self.assertEqual((round(rtt, 3), src), (0.1, "measured"))
        del r.lab.line_rtt_s
        r.lab.stamps.modem = lab_stamps.array.array("q")
        for i in range(lab_seats.RTT_RECENT_N):                         # LINE's echoes are the console's clock: not
            r.lab.stamps.modem.extend((now_ns[0], 50 * 10 ** 6, 1))     # the helper-side value S5 is seeded with
        self.assertEqual(r.start_rtt(), (lab_seats.RTT_S, "default"))
        st = r.st = dict(rtt=0.1, rtt_t=10.0, spike=None, spikes=0, rtt_n=0, sent_at={50: 10.0}, waiting=50,
                         step="S5 x", nseats=4, mode="adaptive", sched=[(0, 12, 0)], sat_run_full=60)
        r._rtt_waited(st, 10.12)                                        # an ordinary wait: smoothed in
        self.assertAlmostEqual(st["rtt"], 0.8 * 0.1 + 0.2 * 0.12)
        self.assertIsNone(st["waiting"])
        base = st["rtt"]
        for t in (11.0, 11.4, 11.8):                                    # spike waits, under LS_SPIKE_S: kept out
            st["sent_at"][60] = t - 0.3
            st["waiting"] = 60
            r._rtt_waited(st, t)
            self.assertEqual(st["rtt"], base)
        self.assertEqual(st["spikes"], 3)
        st["sent_at"][61] = 12.1 - 0.3                                  # still slow past LS_SPIKE_S: the line is slow
        st["waiting"] = 61
        r._rtt_waited(st, 12.1)
        self.assertAlmostEqual(st["rtt"], 0.8 * base + 0.2 * 0.3)
        slow = st["rtt"]
        st["sent_at"][70] = 30.0 - 0.09                                 # LS_RTT_STALE_S later: the lower of the two
        st["waiting"] = 70
        r._rtt_waited(st, 30.0)
        self.assertAlmostEqual(st["rtt"], 0.8 * min(slow, 0.09) + 0.2 * 0.09)
        self.assertEqual(st["rtt_n"], 3)

    def test_a_quiet_window_never_lowers_under_a_consoles_ask_until_it_lapses(self):
        r = self.runner()
        self.st(r, have=14, own=dict(ask=10, waits=1, wait_run=self.R - 50, spare=9))
        r.st["host"].asked[0] = 1                   # its wait was looked at: the ask is a floor, not a raise
        self.assertEqual(self.look(r), 10)          # the spare alone (9) would take it to 14 - 8 = 6
        self.st(r, have=14, own=dict(ask=10, waits=1, wait_run=self.R - sb.LS_FLOOR_RUNS, spare=9))
        r.st["host"].asked[0] = 1
        self.assertEqual(self.look(r), 14 - (9 - sb.LS_LOWER_SPARE))    # no wait for LS_FLOOR_RUNS: it lapsed

    def test_a_fresh_ask_raises_whichever_console_waited(self):
        r = self.runner()
        self.st(r, have=6, own=dict(spare=0), peer=dict(ask=11, waits=1, wait_run=self.R - 1, spare=0))
        self.assertEqual(self.look(r), 11)          # B's wait, not ours: main raises on any console's fresh ask
        r = self.runner()
        self.st(r, have=6, own=dict(ask=11, waits=0, wait_run=None, spare=0))
        r.st["host"].asked[0] = 0                   # its waits as last looked at: none since
        self.assertEqual(self.look(r), 6)           # an ask with no wait behind it moves nothing

    def test_a_console_faster_than_the_session_asks_less_the_margin(self):
        r = self.runner()
        self.st(r, have=6, own=dict(spare=0), peer=dict(ask=11, waits=1, wait_run=self.R - 1, late=30, last=0,
                                                         spare=0))
        self.assertEqual(self.look(r), 11 - sb.LS_DELAY_MARGIN)
        self.assertEqual(r.st["paced"], ["own"])
        self.assertTrue([x for x in r.rows if x["ev"] == "pace" and x["faster"] == ["peer"]], r.rows)

    def test_a_console_the_helper_waits_on_as_often_as_it_is_late_is_not_faster(self):
        """R11's #34 review: a line late on 3% of runs and last in on those is past LS_PACE_STALLS, under any fixed
        share of runs; its own late runs are the measure."""
        r = self.runner()
        self.st(r, have=6, own=dict(spare=0), peer=dict(ask=11, waits=1, wait_run=self.R - 1, late=9, last=9,
                                                         spare=0))
        self.assertEqual((self.look(r), r.st["paced"]), (11, ["own", "peer"]))

    def test_one_counted_faster_stays_so_until_waited_on_as_often_as_it_is_late(self):
        """#34 review B: hysteresis. Late on 10%, last in on 6%: past LS_PACE_LAST (half) of its late runs, under
        LS_PACE_LAST_KEEP (all of them)."""
        for paced, want in ((["own"], 11 - sb.LS_DELAY_MARGIN), (["own", "peer"], 11)):
            r = self.runner()
            self.st(r, have=6, own=dict(spare=0), peer=dict(ask=11, waits=1, wait_run=self.R - 1, late=30, last=18,
                                                             spare=0), paced=paced)
            self.assertEqual(self.look(r), want, paced)

    def test_with_nobody_setting_the_pace_every_ask_counts(self):
        r = self.runner()
        self.st(r, have=6, own=dict(ask=14, waits=1, wait_run=self.R - 1, late=150, spare=0),
                peer=dict(ask=5, waits=1, wait_run=self.R - 1, late=150, last=0, spare=0))
        self.assertEqual((self.look(r), r.st["paced"]), (14, ["own", "peer"]))

    def test_a_faster_consoles_spare_does_not_hold_a_lowering_back(self):
        r = self.runner()
        self.st(r, have=14, own=dict(spare=6), peer=dict(late=30, last=0, spare=1, waits=0))
        r.st["host"].asked.update({0: 0, 1: 0})
        self.assertEqual(self.look(r), 14 - (6 - sb.LS_LOWER_SPARE))   # B's 1 spare is its clock's, not the line's
        r = self.runner()
        self.st(r, have=14, own=dict(spare=6), peer=dict(late=0, last=0, spare=1, waits=0))
        r.st["host"].asked.update({0: 0, 1: 0})
        self.assertEqual(self.look(r), 14)          # B sets the pace beside us: its 1 spare holds it

    def test_bs_wait_puts_a_lowering_back(self):
        r = self.runner()
        self.st(r, have=10, own=dict(spare=0), peer=dict(ask=8, waits=3, wait_run=self.R - 1, spare=0))
        r.st["host"].asked.update({0: 0, 1: 2})
        r.st["host"].lowered = (self.R - 100, 4)
        self.assertEqual(self.look(r), 14)          # back to 10 + 4, though B asks only 8
        self.assertEqual(r.st["lower_after"], 1.0 + sb.LS_LOWER_BACKOFF_S[0])
        self.assertEqual(r.st["backoff"], 2 * sb.LS_LOWER_BACKOFF_S[0])
        self.assertTrue([x for x in r.rows if x["ev"] == "delay" and "put back" in x["why"]], r.rows)

    def test_a_faster_consoles_wait_never_puts_a_lowering_back(self):
        """R11's step 1 review: the lab put a lowering back on any fresh wait (judged or faster), where the host checks
        only judged consoles: a faster B waiting after a 10 -> 6 lowering took it to 14 in the lab, 10 on main."""
        r = self.runner()
        self.st(r, have=6, own=dict(spare=0), peer=dict(ask=8, waits=3, wait_run=self.R - 1, late=30, last=0,
                                                         spare=0))
        r.st["host"].asked.update({0: 0, 1: 2})
        r.st["host"].lowered = (self.R - 100, 4)
        r.st["host"].paced = [0]
        self.assertEqual(self.look(r), 8 - sb.LS_DELAY_MARGIN if 8 - sb.LS_DELAY_MARGIN > 6 else 6)
        self.assertEqual(r.st["host"].lowered, (self.R - 100, 4))      # not put back: B is faster, not judged
        self.assertEqual(r.st["backoff"], sb.LS_LOWER_BACKOFF_S[0])

    def test_a_lowering_is_dated_at_the_run_it_takes_effect(self):
        """R11's step 2 review, 2: the lowering was dated at the run it was decided (rel.next) though it lands at the
        horizon, past both consoles' runs, plus the delay: a wait while the old delay still played put it back, and
        "held" was judged ~230 runs after the real change. Main's `changed` is the frame a change lands."""
        r = self.runner()
        self.st(r, have=14, own=dict(spare=6))
        r.st["host"].asked[0] = 0
        k = 6 - sb.LS_LOWER_SPARE
        self.assertEqual(self.look(r), 14 - k)
        n = r.st["sched"][-1][0]
        self.assertEqual(n, self.R + lab_seats.DELAY_AHEAD)
        self.assertEqual((r.st["host"].lowered, r.st["host"].relay.changed), ((n + 14, k), n + 14))
        r.st.update(waits=1, wait_run=self.R + 30, ask=5)               # a wait while the old delay still plays
        self.assertEqual(self.look(r, at=self.R + 31), 14 - k)          # not put back
        self.assertEqual((r.st["host"].lowered, r.st["backoff"]), ((n + 14, k), sb.LS_LOWER_BACKOFF_S[0]))

    def test_the_lab_runs_the_hosts_own_adapt_delay(self):
        """The decision is sbhelper's code, not a copy: a change to Lockstep._adapt_delay is the lab's."""
        r = self.runner()
        self.st(r, have=6, own=dict(spare=0), peer=dict(ask=11, waits=1, wait_run=self.R - 1, spare=0))
        called = []
        orig = sb.Lockstep._adapt_delay

        def spy(self_):
            called.append(self_)
            return orig(self_)
        sb.Lockstep._adapt_delay = spy
        try:
            self.assertEqual(self.look(r), 11)
        finally:
            sb.Lockstep._adapt_delay = orig
        self.assertEqual(called, [r.st["host"]])

    def test_an_ask_is_remeasured_only_on_a_wait_the_console_reports(self):
        """R11's step 1 review, 2 (`if late:` -> `if True:` was caught by nothing), and step 2's, 1: a wait is the
        console's own (its LS_STALL, over when its next run comes in), dated by that run, as the hook's waits reach
        main's host; a run the helper only predicted late (its queue may cover it) moves no ask, and how often the
        two disagree is counted apart."""
        import collections
        r = self.runner()
        st = r.st = dict(sched=[(0, 12, 0)], delay0=12, anchor=0.0, rtt=0.05, loops=collections.deque(maxlen=600),
                         loops_sorted=[], slack=collections.deque(), slack_min=collections.deque(), slack_from=None,
                         late_win=collections.deque(), late_n=0, late_total=0, last_win=collections.deque(),
                         last_n=collections.Counter(), last_total=collections.Counter(), waits=0, wait_run=None,
                         ask=None, mode="fixed", decider=True, sat_run_full=0, step="S5 x", nseats=4,
                         waiting=None, sent_at={}, spike=None, spikes=0, rtt_n=0, rtt_t=0.0)
        for k in range(50):                                             # in time: needs of 3.4 fields, no ask
            r._loop_sample(st, 100 + k, (100 + k - 12 + 3.4) * lab_seats.FIELD_S - 0.05, 0.0, False)
        r._loop_sample(st, 150, (150 - 12 + 9.4) * lab_seats.FIELD_S - 0.05, 0.0, True)     # predicted late only
        self.assertEqual((st["ask"], st["waits"], st["wait_run"], st["late_total"]), (None, 0, None, 0))
        st["waiting"], st["sent_at"][140] = 140, 0.0                    # the console's own wait, at run 140
        r._rtt_waited(st, 0.1)
        self.assertEqual((st["waits"], st["wait_run"], st["late_total"]), (1, 140, 1))
        self.assertEqual(st["ask"], 4 + sb.LS_DELAY_MARGIN)             # the 95th percentile of the 51 samples (3.4)
        self.assertEqual((st["pred_late"] - st["stall_runs"], st["stall_runs"] - st["pred_late"]), ({150}, {140}))

    def test_last_in_counts_only_a_run_the_helper_waited_on(self):
        """R11's step 1 review, 2: last in (#34) is the console whose value completed a row after the run before it
        went (the helper waited on it); a row whose last value came before that waited on nobody."""
        r = self.runner()
        st = dict(seats=[dict(kind="own"), dict(kind="peer"), dict(kind="virtual")], released_at={99: 10.0}, t0=0.0)
        self.assertEqual(r._last_in(st, 100, 1, 10.5), "peer")         # came after run 99 went: waited on
        self.assertEqual(r._last_in(st, 100, 0, 10.2), "own")
        self.assertIsNone(r._last_in(st, 100, 1, 9.9))                  # in before run 99 went: no wait
        self.assertIsNone(r._last_in(st, 100, 2, 10.5))                 # a virtual seat is no console
        self.assertIsNone(r._last_in(st, 100, None, None))

    def test_a_delay_change_starts_the_spare_again(self):
        """R11's step 1 review, 2: LEAD counts from a change on (the host's held_from): _set_delay empties the spare
        window, so no lowering, here or in B's report, rests on runs played at the old delay."""
        import collections
        a, b = self.runner("A"), self.runner("B")
        st = self.st(b, have=10, own=dict(spare=3, ask=9, waits=5, wait_run=self.R))
        self.assertEqual(b._held(st), (4, self.R - sb.LS_LOWER_RUNS))
        b._set_delay(st, (self.R + 60, 12, 0), "test")
        self.assertEqual((list(st["slack"]), list(st["slack_min"]), st["slack_from"]), ([], [], None))
        self.assertEqual(b._held(st), (None, 0))
        for k in range(sb.LS_LOWER_RUNS):                               # a whole window after the change: LEAD again
            st["slack"].append((self.R + 1 + k, 2.0))
        st["slack_min"] = collections.deque([(self.R + 1, 2.0)])
        st["slack_from"] = self.R + 1
        self.assertEqual(b._held(st), (None, 0))                        # one run short of a window
        st["slack"].append((self.R + 1 + sb.LS_LOWER_RUNS, 2.0))
        self.assertEqual(b._held(st), (3, self.R + 1))
        del a

    def test_the_cross_check_wait_never_runs_past_its_cap(self):
        """R11's step 1 review, 2: nothing covered the cap. The wait for the lab peer's rows runs XCHECK_WAIT_S past the
        later of our window's end and its last LAB_SEAT, but never past `until`, however long the peer keeps sending."""
        import collections
        r = self.runner()
        tag = b"\x00\x01"
        r.peer_seen = collections.OrderedDict([(tag, 100.0)])
        x = dict(t=100.0, tag=tag, until=200.0, final=False, peer_virtual=None, peer=None)
        self.assertEqual(r._x_due(x), 100.0 + lab_seats.XCHECK_WAIT_S)
        r.peer_seen[tag] = 150.0                                        # still in its window: the wait follows it
        self.assertEqual(r._x_due(x), 150.0 + lab_seats.XCHECK_WAIT_S)
        r.peer_seen[tag] = 190.0
        self.assertEqual(r._x_due(x), 200.0)                            # ... up to the cap
        ended = []
        r._x_final = lambda x_, v: ended.append(v)
        self.assertFalse(r._x_timeout(x, 199.9))
        self.assertTrue(r._x_timeout(x, 200.0))
        self.assertFalse(ended[0]["ok"])

    def test_the_stress_windows_idle_tail_is_no_virtual_seat_failure(self):
        """Our Beetle pair: each console ends the stress window on its own fields; A, with fewer stalls, played on alone
        past B's end, its peer seat virtual from run 3688, and the step failed with rows that agreed. Past every
        seat's last change (stress_tail_run) the peer seat is idle either way: no failure there, one before it is."""
        tail = lab_seats.stress_tail_run(8)
        self.assertEqual(tail, max(r for r, _ in lab_seats.stress_script(0, 0)[0]) + 9)
        for pv_run, ok in ((tail + 700, True), (tail - 1, False)):
            r = self.runner()
            sent, ended = [], []
            r.lab._peer_send = sent.append
            r._x_final = lambda x_, v: ended.append(v)
            crc = list(range(1, 4001))
            rows = lab_seats.rows_msg("S5 input stress", 0, crc, 4200, dict(seat=1, run=pv_run))
            peer = lab_seats.rows_msg("S5 input stress", 0, crc[:3700], 4200)
            x = dict(key=("S5 input stress", 0), verdict=None, final=False, rows=rows, peer=peer, crc_at=crc,
                     fields=4200, tail=tail)
            r._x_judge(x)
            self.assertEqual(ended[0]["ok"], ok, ended[0])

    def test_bs_report_reaches_the_lab_host(self):
        sent = []
        a, b = self.runner("A"), self.runner("B")
        b.lab.peer_send_raw = lambda kind, payload: sent.append(payload)
        for x in (a, b):
            x.tag = b"\x00\x01"
            x.peer_runs = x.peer_by_tag[x.tag] = {}
        self.st(a, have=10, own=dict(spare=0), peer=dict())
        a.st["peer_rep"] = None
        a.st.update(next_run=777, peer_t=0.0, peer_max=-1)
        st = self.st(b, have=10, own=dict(late=12, spare=3, ask=9, waits=5, wait_run=self.R))
        st.update(decider=False, seats=[dict(decided={k: (k, 0.0) for k in range(100)})], my=0, delay0=4)
        b._send_peer(st, 10, 19)
        a.on_datagram(None, sent.pop())
        self.assertEqual(a.st["peer_rep"], dict(waits=5, late=12, held=4, held_from=self.R - sb.LS_LOWER_RUNS,
                                                late_total=12))
        # its wait is dated by B's own run, as D_LS_IN carries it (R11's step 1 review: not when the report came)
        self.assertEqual((a.st["peer_ask"], a.st["peer_wait_run"]), (9, self.R))
        st["late_win"].clear()                      # no window yet: none, never 0
        st["slack"].clear()
        b._send_peer(st, 10, 19)
        a.on_datagram(None, sent.pop())
        self.assertEqual(a.st["peer_rep"], dict(waits=5, late=None, held=None, held_from=0, late_total=12))
        self.assertEqual(a.st["peer_wait_run"], self.R)     # the same wait


class Pieces(unittest.TestCase):
    def test_the_modem_plan_asks_the_netlink_first_then_dials_each_setting_between_two_defaults(self):
        steps = lab_matrix.plan(None, "modem", SES)
        self.assertEqual((steps[0].probe, steps[-1].probe), (lw.P_IDENT, lw.P_END))
        ident = steps[1]
        self.assertEqual(ident.params["cmds"], [(2, c) for c in lab_matrix.NETLINK_IDENT_AT])
        self.assertNotIn("ATI2", lab_matrix.NETLINK_IDENT_AT)               # the NetLink's ROM test
        dials = [s for s in steps[2:] if s.probe == lw.P_DIAL]
        self.assertEqual([d.meta["knob"] for d in dials], list(lab_matrix.MODEM_PLAN))
        self.assertEqual((dials[0].meta["knob"], dials[-1].meta["knob"]), ("report", "report"))   # the A/A pair
        for d in [ident] + dials:
            self.assertIn("AT+MR=2", d.meta["answer_at"])
            self.assertEqual(d.meta["stats_at"], lab_matrix.ANSWER_STATS_AT)
            self.assertLessEqual(len(d.params["cmds"]), 16)
            self.assertFalse(any(lw.dial_refused(c) for _, c in d.params["cmds"]))
        v34 = next(d for d in dials if d.meta["knob"] == "v34")
        self.assertEqual((v34.params["mod"], v34.params["ec"]), (4, 0))     # the disc's +MS=V34 (or +MS=11) too
        lines = [s for s in steps if s.probe == lw.P_LINE]
        self.assertEqual([s.lead for s in lines], dials)

    def test_the_full_plan_matches_the_agreed_session(self):
        steps = lab_matrix.plan(None, "full", SES)
        lines = [s for s in steps if s.probe == lw.P_LINE]
        self.assertTrue(lines and all(s.meta.get("sync") for s in lines))      # both consoles' LINEs together
        # L7: line level and EQM after each call, each probed in S0 (the firmware proposal, 17:24Z)
        dials = [s for s in steps if s.probe == lw.P_DIAL]
        probe = next(s for s in dials if s.name == "S0 modem probe")
        self.assertTrue({"AT%L", "AT%Q"} <= {c for _, c in probe.params["cmds"]})
        for d in dials:
            if d is not probe:
                self.assertTrue({"AT%L", "AT%Q", "AT&V"} <= {c for f, c in d.params["cmds"] if f == 2}, d)
                self.assertTrue({"AT%L", "AT%Q"} <= set(d.meta["stats_at"]))
            self.assertLessEqual(len(d.params["cmds"]), 16)               # the disc's DIAL_CMDS
        by = {}
        for s in steps:
            by.setdefault(s.sstep, []).append(s)
        self.assertEqual(sorted(by), list(range(9)))
        s2 = [s for s in by[2] if s.probe == lw.P_DIAL]
        self.assertEqual(len(s2), len(lab_matrix.MATRIX) * 2 + 1)
        order_a = [s.name for s in lab_matrix.plan(None, "full", SES)]
        self.assertEqual(order_a, [s.name for s in steps])          # the same session: the same shuffle
        self.assertNotEqual(order_a, [s.name for s in lab_matrix.plan(None, "full", SES + 1)])
        # S5 (#20, 19:03Z and 22:58Z): 10 seats then 4, each adaptive, fixed 12, fixed 15, all on the same lines; then
        # the input stress (#20 step 2): both real consoles alone in a 2-seat window, lockstep, at a fixed delay
        stress = by[5].pop()
        self.assertEqual((stress.name, stress.params["seats"], stress.meta["delay"], stress.meta["lockstep"]),
                         ("S5 input stress", 2, lab_seats.STRESS_DELAY, True))
        self.assertEqual(stress.params["stress"]["peer"], 1)
        self.assertEqual(sorted(stress.blobs), [lab_seats.BLOB_SEAT, lab_seats.BLOB_PEER])
        # S4's long pause (#20 step 2): x1 and x2, 16 to 60 B a field
        hold = [s for s in by[4] if s.meta.get("hold")]
        self.assertEqual([s.name for s in hold], ["S4 HOLD x1", "S4 HOLD x2"])
        for s in hold:
            p = s.params
            self.assertEqual((p["start_bps"] / 60, (p["start_bps"] + (p["steps"] - 1) * p["step_bps"]) / 60), (16, 60))
            self.assertTrue(p["pause"] >= 180 and p["pause_at"] + p["pause"] < p["fields_per_step"])
        self.assertEqual([s.name for s in by[5]], ["S5 10 seats adaptive", "S5 10 seats fixed 12",
                                                   "S5 10 seats fixed 15", "S5 4 seats adaptive",
                                                   "S5 4 seats fixed 12", "S5 4 seats fixed 15"])
        self.assertEqual([(s.params["seats"], s.meta["mode"], s.meta["delay"]) for s in by[5]],
                         [(10, "adaptive", None), (10, "fixed", 12), (10, "fixed", 15), (4, "adaptive", None),
                          (4, "fixed", 12), (4, "fixed", 15)])
        self.assertEqual({s.meta["profile"] for s in by[5]}, {"typical"})
        self.assertTrue(all(s.params["fields"] == 300 * 60 for s in by[5]))
        self.assertEqual([s.probe for s in by[6] + by[7]], [lw.P_EXIT, lw.P_EXIT])
        self.assertEqual(by[8][-1].probe, lw.P_END)
        unstamped = [s for s in by[2] if s.probe == lw.P_LINE and not s.params["stamped"]]
        self.assertEqual(len(unstamped), 1)
        for s in steps:                                            # every step's params encode and parse back
            got = lw.parse_params(s.probe, ls.encode_params(s.probe, s.params))
            for k, v in s.params.items():
                self.assertEqual(got.get(k), [tuple(c) for c in v] if k == "cmds" else v, (s.name, k))
            if s.probe in (lw.P_FIFO, lw.P_DECODE, lw.P_XOR):
                self.assertEqual(got["irq"], s.params.get("irq", 1), s.name)
        off = [s.name for s in by[4] if s.params.get("irq") == 0]
        self.assertEqual(off, ["S4 FIFO x1 irq off", "S4 DECODE irq off", "S4 XOR irq off"])     # C4 both ways (R16)
        for s in steps:
            for _, cmd in s.params.get("cmds", []):
                self.assertFalse(lw.dial_refused(cmd), cmd)         # nothing the disc refuses (R17)

    def test_a_plan_file_keeps_steps_and_sets_each_s5_steps_own(self):
        """Rehearsal 2's gap: the plan file only named steps, so an S5 step's seats and delay could not be set from
        it. Names keep steps (the full plan's order); an S5 object sets that step's seats, mode, delay and profile,
        or adds an S5 step after the full plan's; anything else is an error that names the entry."""
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "plan.json")

            def load(entries):
                with open(path, "w") as f:
                    json.dump(entries, f)
                return lab_matrix.plan(None, path, SES)
            got = load(["S8 END", {"step": "S5 4 seats fixed 12", "profile": "bad", "delay": 9}, "S0 IDENT",
                        {"step": "S5 extra", "seats": 4, "mode": "adaptive"}, "S5 10 seats adaptive"])
            self.assertEqual([s.name for s in got], ["S0 IDENT", "S5 10 seats adaptive", "S5 4 seats fixed 12",
                                                     "S5 extra", "S8 END"])
            s4 = got[2]
            self.assertEqual((s4.params["seats"], s4.meta["mode"], s4.meta["delay"], s4.meta["profile"]),
                             (4, "fixed", 9, "bad"))
            self.assertEqual((got[3].params["seats"], got[3].meta["mode"]), (4, "adaptive"))
            for bad, why in ((["S9 nothing"], "no step"), ([{"step": "S0 IDENT", "seats": 4}], "not an S5 step"),
                             ([{"step": "S5 10 seats adaptive", "seats": 6}], "seats 6"),
                             ([{"step": "S5 10 seats adaptive", "mode": "breaks"}], "mode breaks"),
                             ([{"step": "S5 10 seats adaptive", "speed": 2}], "not a step name"), ({}, "JSON list")):
                with self.assertRaises(ValueError) as cm:
                    load(bad)
                self.assertIn(why, str(cm.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_delay_schedule_repeats_on_a_raise_and_skips_on_a_lowering(self):
        r = lab_seats.SeatRunner(None)
        r.st = dict(sched=[(0, 4, 0), (100, 7, 0), (200, 5, 2)], delay0=4)
        self.assertEqual([r.play_of(n) for n in (0, 99, 100, 199, 200, 201, 202)], [4, 103, 107, 206, None, None,
                                                                                    207])
        self.assertEqual([r.sample_of(x) for x in (3, 103, 104, 106, 107, 206, 207)], [-1, 99, 99, 99, 100, 199,
                                                                                         202])
        self.assertEqual([r.delay_at(n) for n in (5, 150, 300)], [4, 7, 5])

    def test_a_virtual_seats_pad_does_not_depend_on_the_helpers_clock(self):
        """R11's pair (#20, 12-06 02:20Z): every S5 try's rows differed from the lab peer's at the same runs whatever
        the delay (565-677 with 10 seats, 8701-8813 with 4), with identical traces on both. Seat 5's sample 646 and
        seat 3's 8761 reach their owner exactly at the deadline (modem 30.0 over a 5.0 floor: 25.0 ms = JITTER fields),
        and the float compare of anchor + ... on each helper's own clock broke that tie by its magnitude: the MiSTer's
        (~7.7e5 s) read it late, the Mac's (~7.0e6 s) in time. A virtual seat's pad is the same on every helper."""
        n, d = 646, 12
        rows = [(30.0, 20.0, "-")] * 1000
        rows[0] = (5.0, 20.0, "-")                      # the floor
        script = [(0, lab_seats.IDLE), (n, 0x0100)]     # the pad changes at sample n: a tie decides it
        pads = set()
        for anchor in (769186.3, 769186.7, 7019355.1, 7019355.6, 12345.5, 0.0):
            r = lab_seats.SeatRunner(None)
            r.st = dict(sched=[(0, d, 0)], delay0=d, anchor=anchor, t0=anchor)
            seat = dict(kind="virtual", rows=rows, floor=5.0, script=script, runs=[x[0] for x in script],
                        moved1=0, moved_more=0)
            pads.add((anchor, r._virtual(seat, 5, n + d, anchor)[0]))
        self.assertEqual({p for _, p in pads}, {0x0100}, sorted(pads))  # at the deadline is in time, on every clock

    def test_aa_compare(self):
        def line(med, lost=0):
            return dict(rtt256=dict(median=med), lost=lost, up_packets=1000)
        self.assertTrue(lab_matrix.aa_compare(dict(S1=line(2560), S3=line(2600), S8=line(2500)))["ok"])
        r = lab_matrix.aa_compare(dict(S1=line(2560), S3=line(3000), S8=line(2500)))
        self.assertFalse(r["ok"])
        self.assertIn("S3", r["why"])
        self.assertFalse(lab_matrix.aa_compare(dict(S1=line(2560), S3=line(2560, 30), S8=line(2560)))["ok"])

    def test_traces_round_trip_and_are_made_once(self):
        d = tempfile.mkdtemp()
        try:
            rows, path = lab_seats.trace_for(d, "bad", 3, 500, SES)
            self.assertEqual(len(rows), 500)
            again, _ = lab_seats.trace_for(d, "bad", 3, 10, SES)            # the file is read back, not remade
            self.assertEqual(again, lab_seats.read_trace(path))
            self.assertEqual(again[0][2] in "-MI", True)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_a_made_trace_is_for_its_session_and_a_given_one_is_kept(self):
        """Step 4 (#20, 900A3D3): A's helper read the traces it had made in session F5C2E51 (the files' names carry no
        session), B's DreamPi made its own for 900A3D3: different up legs for every virtual seat, so the two helpers
        moved different presses (moved1 A 127/131/142..., B 123/130/146...) and S5's rows differed from runs 0-112 on
        both attempts, while the stress step (no virtual seat) agreed. Each helper decides the virtual seats from its
        own trace, so a trace made from the profiles is the session's own: one made for another session is made again.
        A trace someone gave (write_trace's, no session in it) is kept as it is: both labs must hold the same one."""
        d = tempfile.mkdtemp()
        try:
            lab_seats.trace_for(d, "typical", 2, 300, SES)
            rows, _ = lab_seats.trace_for(d, "typical", 2, 300, SES + 1)
            self.assertEqual(rows, lab_seats.make_trace("typical", 2, 300, SES + 1))
            given = [(10.0, 20.0, "-")] * 5
            lab_seats.write_trace(os.path.join(d, "typical.3.trace"), given, "recorded")
            rows, _ = lab_seats.trace_for(d, "typical", 3, 300, SES)
            self.assertEqual(rows, given)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_decode_blob_is_what_the_hooks_take(self):
        st = lab_seats.decode_step(SES)
        blob = st.blobs[lab_seats.BLOB_DECODE]
        rows = sb.LsDownParser(10, 2).feed(blob)
        crc = 0
        for _, r in rows:
            import zlib
            crc = zlib.crc32(r, crc)
        self.assertEqual(crc & 0xFFFFFFFF, st.meta["expect_crc"])
        self.assertEqual(len(rows), 600)

    def test_the_pinned_games_json_defaults_to_the_repos(self):
        """Rehearsal 1, N9: --lab-games-json defaulted to games.json beside sbhelper.py, where a checkout has none (it
        is at the repo root), so a helper run from a checkout stopped with "no pinned games.json". Beside the script
        when one is there (an install), else the checkout's."""
        import types
        a = types.SimpleNamespace(lab_dir=None, lab_role="A", lab_plan="full",
                                  lab_games_json=None, lab_commit=None, lab_ctl="c", lab_wrapper_out="o",
                                  lab_peer=None, lab_traces=None, lab_recordings=None, lab_service_cmd=None,
                                  lab_capture=None, lab_keep=None)
        here = os.path.join(REPO, "helper")
        self.assertFalse(os.path.exists(os.path.join(here, "games.json")))
        o = lab_mode.options_from_args(a, here, os.path.join(here, "state.json"))
        self.assertEqual(os.path.abspath(o.games_json), os.path.join(REPO, "games.json"))
        tmp = tempfile.mkdtemp()
        try:
            open(os.path.join(tmp, "games.json"), "w").close()            # an install: beside the script
            o = lab_mode.options_from_args(a, tmp, os.path.join(tmp, "state.json"))
            self.assertEqual(o.games_json, os.path.join(tmp, "games.json"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_lab_log_is_buffered_and_lands_on_a_fast_disk_then_is_kept(self):
        """Rehearsal 3: the MiSTer mounts its SD sync; lab mode wrote every record with a line-buffered write, and with
        --lab-dir on the SD B's helper stalled (its console went silent 6-70 s into S1). Records are kept in memory and
        written at a step's end, every LOG_FLUSH_S outside raw windows, or past LOG_FLUSH_BYTES; --lab-dir defaults to
        the system's temp folder (tmpfs on the MiSTer), and END copies the session to --lab-keep (lab/ beside the
        state file, where recordings stay by default)."""
        import types
        tmp = tempfile.mkdtemp()
        try:
            a = types.SimpleNamespace(lab_dir=None, lab_role="A", lab_plan="full", lab_games_json=None,
                                      lab_commit=None, lab_ctl="c", lab_wrapper_out="o", lab_peer=None,
                                      lab_traces=None, lab_recordings=None, lab_service_cmd=None, lab_capture=None,
                                      lab_keep=None)
            o = lab_mode.options_from_args(a, tmp, os.path.join(tmp, "state.json"))
            self.assertTrue(os.path.abspath(o.dir).startswith(os.path.abspath(tempfile.gettempdir())), o.dir)
            self.assertEqual(o.keep, os.path.join(tmp, "lab"))
            self.assertEqual(o.recordings, os.path.join(tmp, "lab", "recordings"))
            log = lab_mode.LabLog(os.path.join(tmp, "fast"), time.monotonic, time.monotonic_ns, time.time_ns)
            log.open(0x123)
            path = os.path.join(log.dir, "events.jsonl")
            for i in range(100):
                log.write("events", ev="x", i=i)
            self.assertFalse(os.path.exists(path) and os.path.getsize(path))      # nothing written per record
            log.flush()
            with open(path) as f:
                self.assertEqual([json.loads(x)["i"] for x in f], list(range(100)))
            log.write("events", ev="y")
            log.keep(os.path.join(tmp, "keep"))                                  # END: flushed, then copied
            with open(os.path.join(tmp, "keep", "S0000123", "events.jsonl")) as f:
                self.assertEqual(len(f.readlines()), 101)
            log.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_bad_plan_file_stops_the_helper_at_its_start(self):
        import types
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "plan.json")
            with open(path, "w") as f:
                json.dump(["S0 IDENT", {"step": "S5 10 seats adaptive", "seats": 7}], f)
            a = types.SimpleNamespace(lab_dir=tmp, lab_role="A", lab_plan=path, lab_games_json=None, lab_commit=None,
                                      lab_ctl="c", lab_wrapper_out="o", lab_peer=None, lab_traces=None,
                                      lab_recordings=None, lab_service_cmd=None, lab_capture=None, lab_keep=None)
            with self.assertRaises(SystemExit) as cm:
                lab_mode.options_from_args(a, tmp, os.path.join(tmp, "state.json"))
            self.assertIn("--lab-plan", str(cm.exception))
            self.assertIn("seats 7", str(cm.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_ntp_readers(self):
        self.assertEqual(lab_stamps.parse_chronyc(
            "System time     : 0.000012345 seconds fast of NTP time\nRMS offset      : 0.000020000 seconds\n"
            "Root delay      : 0.002000 seconds\nRoot dispersion : 0.000500 seconds\n"),
            (0.000012345, 0.0015, 0.00002))
        off, dist, jit = lab_stamps.parse_ntpq("offset=-0.512, sys_jitter=0.1, rootdelay=3.0, rootdisp=0.25")
        self.assertAlmostEqual(off, -0.000512)
        self.assertAlmostEqual(dist, 0.00175)
        self.assertAlmostEqual(jit, 0.0001)
        for got, want in zip(lab_stamps.parse_timedatectl("Offset: +812us\nRoot distance: 1.4ms\nJitter: 90us\n"),
                             (0.000812, 0.0014, 0.00009)):
            self.assertAlmostEqual(got, want)
        self.assertIsNone(lab_stamps.parse_chronyc("nothing"))


class Medium(LabCase):
    """The review of #27's medium findings."""

    def test_w_is_the_realtime_clock_not_monotonic_plus_an_offset(self):
        b = self.bench()                    # the helper's clock is virtual (5000 s), as monotonic is unrelated to W
        w = b.lab.real_ns() / 1e9
        self.assertLess(abs(w - time.time()), 2.0)
        real = time.time_ns
        try:
            time.time_ns = lambda: real() + 3600 * 10 ** 9      # chrony steps the clock after the helper started
            self.assertLess(abs(b.lab.real_ns() / 1e9 - time.time() - 3600), 2.0)
        finally:
            time.time_ns = real

    def test_every_late_run_joins_the_stalls_not_only_the_first_64(self):
        b = self.bench()
        late = [(r, 5.0, 1, "internet") for r in range(0, 200, 2)]
        run = ls.Run(lab_seats.seat_step(None, SES, "good", 1300), 1, 0, 0.0)
        run.helper["seats"] = dict(late_first=late[:64], late_all=[x[0] for x in late])
        run.result = dict(stall_list=[dict(run=150, field=0, fields=1), dict(run=151, field=0, fields=1)])
        b.lab.seats.on_result(run, None)
        self.assertEqual(run.helper["seats"]["stall_legs"], {"internet": 1, "modem": 1})
        self.assertNotIn("late_all", run.helper["seats"])        # used for the join, not logged


class H1(unittest.TestCase):
    """#20, 19:43Z: H1 gives the round trip and each direction's variation (one-way less its own minimum, a linear
    drift removed), valid with any constant offset; the drift rate between the Pis over 50 ppm flags the run."""

    def samples(self, offset_ns, drift_ppm, n=6000, seed=7):
        import random
        rnd = random.Random(seed)
        out = []
        for i in range(n):
            t = i * 16666667                                    # A's H at the send, 60 Hz
            off = offset_ns + drift_ppm * 1e-6 * t              # B's clock less A's
            up = 9000000 + int(rnd.expovariate(1 / 2e6))        # the true one-way delays, queueing on top
            down = 11000000 + int(rnd.expovariate(1 / 3e6))
            h2 = t + up + off                                   # B's H at the receive, and at its echo 50 us later
            h3 = h2 + 50000
            h4 = t + up + 50000 + down                          # A's H back
            out.append((t, int(h2), int(h3), h4))
        return out

    def test_a_constant_offset_of_any_size_changes_neither_the_variation_nor_the_verdict(self):
        a = lab_stamps.h1_analysis(self.samples(0, 0))
        for off in (123456789, -987654321012, 5 * 10 ** 15):
            b = lab_stamps.h1_analysis(self.samples(off, 0))
            self.assertEqual(a["valid"], b["valid"])
            for k in ("up_var_ms", "down_var_ms", "rtt_ms"):
                for q in a[k]:
                    self.assertAlmostEqual(a[k][q], b[k][q], places=3)
            self.assertAlmostEqual(a["drift_ppm"], b["drift_ppm"], places=3)
        self.assertTrue(a["valid"])
        self.assertNotIn("one_way", json.dumps(a))              # no absolute one-way delay is claimed
        self.assertLess(a["up_var_ms"]["p50"], 3.0)

    def test_a_drift_over_50_ppm_flags_the_run_and_under_it_does_not(self):
        ok = lab_stamps.h1_analysis(self.samples(42, 20))
        self.assertTrue(ok["valid"])
        self.assertAlmostEqual(ok["drift_ppm"], 20, delta=2)
        bad = lab_stamps.h1_analysis(self.samples(42, 80))
        self.assertFalse(bad["valid"])
        self.assertAlmostEqual(bad["drift_ppm"], 80, delta=2)
        self.assertIn("drift", bad["why"])
        # the drift is removed: the variation is the queueing, not 80 ppm over 100 s (8 ms)
        self.assertLess(bad["up_var_ms"]["p50"], 3.0)

    def test_too_few_probes_is_no_verdict(self):
        r = lab_stamps.h1_analysis(self.samples(0, 0, n=3))
        self.assertIsNone(r["valid"])


class Bundle(unittest.TestCase):
    def test_one_archive_with_a_file_list_and_sha256s(self):
        d = tempfile.mkdtemp()
        try:
            ses = os.path.join(d, "lab", "S0123ABC")
            os.makedirs(ses)
            for n in ("events.jsonl", "results.jsonl", "gate.json"):
                with open(os.path.join(ses, n), "w") as f:
                    f.write('{"x": 1}\n')
            nl = os.path.join(d, "netlink.log")
            with open(nl, "w") as f:
                f.write("netlink says hi\n")
            out = os.path.join(d, "bundle.tar.gz")
            rc = lab_bundle.main(["--lab-dir", os.path.join(d, "lab"), "--session", "0123ABC", "--out", out,
                                  "--netlink-log", nl, "--wrapper-out", os.path.join(d, "absent.jsonl"),
                                  "--no-journal", "--no-system"])
            self.assertEqual(rc, 0)
            with tarfile.open(out) as t:
                names = t.getnames()
                man = json.load(t.extractfile([n for n in names if n.endswith("MANIFEST.json")][0]))
            self.assertTrue(any(n.endswith("session/events.jsonl") for n in names))
            self.assertTrue(any(n.endswith("netlink/netlink.log") for n in names))
            files = {f["path"]: f for f in man["files"]}
            self.assertTrue(all(len(f["sha256"]) == 64 for f in files.values()))
            self.assertIn("wrapper results: absent", " ".join(man["notes"]))
            self.assertIn("capture", " ".join(man["notes"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_on_a_dreampi_its_journals_and_its_scripts_md5s_are_kept(self):
        """Step 4 (#20, R11 16:3xZ): the slow connects need DreamPi's side of each call. On a DreamPi the bundle keeps
        the dreampi and sb-lab-dreampi journals for the session (short-iso) and the md5 of its dreampi.py and
        netlink.py; anywhere else it says so and goes on."""
        import hashlib
        from unittest import mock
        d = tempfile.mkdtemp()
        try:
            ses = os.path.join(d, "lab", "S0123ABC")
            os.makedirs(ses)
            with open(os.path.join(ses, "events.jsonl"), "w") as f:
                f.write('{"x": 1}\n')
            dp = os.path.join(d, "dreampi")
            os.makedirs(dp)
            for n in ("dreampi.py", "netlink.py"):
                with open(os.path.join(dp, n), "wb") as f:
                    f.write(("# %s\n" % n).encode())
            calls = []

            def run(cmd, timeout=60):
                calls.append(cmd)
                return 0, ("journal of %s\n" % cmd[cmd.index("-u") + 1]).encode()
            out = os.path.join(d, "b.tar.gz")
            with mock.patch.object(lab_bundle.shutil, "which", lambda n: "/bin/" + n),                     mock.patch.object(lab_bundle, "_run", run):
                self.assertEqual(lab_bundle.main(["--lab-dir", os.path.join(d, "lab"), "--session", "0123ABC",
                                                  "--out", out, "--dreampi-dir", dp, "--no-system"]), 0)
            with tarfile.open(out) as t:
                names = {n.split("/", 1)[1]: n for n in t.getnames() if "/" in n}
                md5 = json.load(t.extractfile(names["system/dreampi_md5.json"]))
                self.assertIn(b"journal of dreampi", t.extractfile(names["system/journal-dreampi.txt"]).read())
                self.assertIn(b"journal of sb-lab-dreampi",
                              t.extractfile(names["system/journal-sb-lab-dreampi.txt"]).read())
            self.assertEqual(md5["dreampi.py"], hashlib.md5(b"# dreampi.py\n").hexdigest())
            self.assertEqual(md5["netlink.py"], hashlib.md5(b"# netlink.py\n").hexdigest())
            self.assertTrue(any("short-iso" in c for c in calls))
            out2 = os.path.join(d, "c.tar.gz")                      # not a DreamPi: noted, and the bundle is made
            self.assertEqual(lab_bundle.main(["--lab-dir", os.path.join(d, "lab"), "--session", "0123ABC",
                                              "--out", out2, "--dreampi-dir",
                                              os.path.join(d, "none"), "--no-journal", "--no-system"]), 0)
            with tarfile.open(out2) as t:
                man = json.load(t.extractfile([n for n in t.getnames() if n.endswith("MANIFEST.json")][0]))
            self.assertIn("not a DreamPi", " ".join(man["notes"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_bundle_names_its_session_and_never_takes_an_aborted_one(self):
        """#20 (0FF11EF): `lab_bundle.py --lab-dir /home/pi/sblab/out` took "latest" = S49DB1E2, an aborted start,
        because 0FF11EF lived only in the live --lab-dir. A session is named (or "latest" asked for, which skips one
        with no summary.json), and --lab-dir may be given for the live folder and the kept one."""
        import time as _t
        d = tempfile.mkdtemp()
        try:
            keep, live = os.path.join(d, "keep"), os.path.join(d, "live")
            for root, sid, done in ((keep, "0AAAAAA", True), (keep, "0BBBBBB", False), (live, "0CCCCCC", True)):
                ses = os.path.join(root, "S" + sid)
                os.makedirs(ses)
                with open(os.path.join(ses, "events.jsonl"), "w") as f:
                    f.write('{"x": 1}\n')
                if done:
                    with open(os.path.join(ses, "summary.json"), "w") as f:
                        f.write("{}")
            old = _t.time() - 3600
            os.utime(os.path.join(keep, "S0AAAAAA"), (old, old))
            args = ["--no-journal", "--no-system", "--dreampi-dir", os.path.join(d, "none")]
            self.assertEqual(lab_bundle.main(["--lab-dir", keep, "--out", os.path.join(d, "x.tar.gz")] + args), 2)
            self.assertFalse(os.path.exists(os.path.join(d, "x.tar.gz")))
            out = os.path.join(d, "l.tar.gz")
            self.assertEqual(lab_bundle.main(["--lab-dir", keep, "--session", "latest", "--out", out] + args), 0)
            with tarfile.open(out) as t:
                self.assertTrue(t.getnames()[0].split("/")[0].startswith("lab-"))
                self.assertIn("-S0AAAAAA-", t.getnames()[0])
            out = os.path.join(d, "c.tar.gz")
            self.assertEqual(lab_bundle.main(["--lab-dir", keep, "--lab-dir", live, "--session", "0CCCCCC",
                                              "--out", out] + args), 0)
            with tarfile.open(out) as t:
                self.assertIn("-S0CCCCCC-", t.getnames()[0])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_member_names_use_slashes_on_any_os(self):
        """Rehearsal 1, N13: on Windows a member's prefix was joined with a backslash (lab-...Z, backslash,
        session/check.jsonl)."""
        import ntpath
        from unittest import mock
        d = tempfile.mkdtemp()
        try:
            b = lab_bundle.Bundle("lab-host-S0123ABC-20261204T000000Z")
            b.add_bytes("session/check.jsonl", b"{}")
            out = os.path.join(d, "b.tar.gz")
            with mock.patch.object(lab_bundle.os.path, "join", ntpath.join):      # as on Windows
                b.write(out)
            with tarfile.open(os.path.join(d, "b.tar.gz")) as t:
                names = t.getnames()
            self.assertIn("lab-host-S0123ABC-20261204T000000Z/session/check.jsonl", names)
            self.assertFalse(any(chr(92) in n for n in names), names)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_s5s_traces_are_logged_with_their_sha256_and_bundled(self):
        """Review of #27 (low): S5's virtual seats must be reproducible from the bundle."""
        tmp = tempfile.mkdtemp()
        try:
            clock = Clock()
            traces = os.path.join(tmp, "traces")
            lab_seats.write_trace(os.path.join(traces + "-old.trace"), [(1.0, 2.0, "-")], "x")
            case = LabCase("run_until")
            case.tmp, case.clock, case.benches = tmp, clock, []
            seat = lab_seats.seat_step(None, SES, "good", 600)
            b = case.bench(plan=[ls.Step("S0 IDENT", 0, lw.P_IDENT), seat], traces=traces)
            self.assertTrue(case.run_until(ended(b), 200), b.outcomes())
            start = [e for e in b.events("seats") if e.get("ev") == "start"][0]
            import hashlib
            for s, t in start["traces"].items():
                with open(t["path"], "rb") as f:
                    self.assertEqual(t["sha256"], hashlib.sha256(f.read()).hexdigest())
            out = os.path.join(tmp, "bundle.tar.gz")
            self.assertEqual(lab_bundle.main(["--lab-dir", os.path.join(b.dir, "lab"), "--session", "%07X" % SES,
                                              "--out", out, "--no-journal", "--no-system"]), 0)
            with tarfile.open(out) as t:
                names = t.getnames()
            names = [n.replace("\\", "/") for n in names]
            got = sorted(n.split("/traces/")[1] for n in names if "/traces/" in n)
            self.assertEqual(got, sorted(os.path.basename(t["path"]) for t in start["traces"].values()))
            for x in case.benches:
                x.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
