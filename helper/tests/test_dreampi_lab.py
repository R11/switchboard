#!/usr/bin/env python3
"""dreampi_lab.py: the lab-only answer wrapper (#20). Upstream is a stand-in of DreamPi's netlink on a fake clock,
under dreampi_answer's patch as dreampi_lab.py's hook applies it.
python3 -m unittest -v test_dreampi_lab"""

import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import dreampi_answer  # noqa: E402
import dreampi_lab as lab  # noqa: E402


UID = os.getuid() if hasattr(os, "getuid") else None   # the test files are ours, not root's


class Clock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Port(object):
    """A modem port: each written command gets the scripted reply lines (default OK); ATA gets CONNECT."""

    def __init__(self, replies=None):
        self.tx, self.rx, self.replies = [], b"", dict(replies or {})

    def write(self, b):
        self.tx.append(b)
        cmd = b.strip().decode("ascii")
        if cmd == "ATA":
            self.rx += (self.replies.get(cmd, "CONNECT 14400") + "\r\n").encode("ascii")
        else:
            self.rx += (self.replies.get(cmd, "OK") + "\r\n").encode("ascii")

    def read(self, n=1):
        c, self.rx = self.rx[:n], self.rx[n:]
        return c

    @property
    def in_waiting(self):
        return len(self.rx)


def upstream():
    m = types.ModuleType("netlink")

    class Modem(object):
        def __init__(self, ser):
            self._serial = ser

    class Netlink(object):
        def __init__(self, ser, dial):
            self.modem, self.dial_string, self.resets = Modem(ser), dial, 0

        def modem_answer(self):
            return True

        def reset(self):
            self.resets += 1

    m.Modem, m.Netlink = Modem, Netlink
    return m


class Core(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.ctl, self.out = os.path.join(self.d, "ctl.json"), os.path.join(self.d, "out.jsonl")
        self.clock = Clock()
        saved = dreampi_answer.now, dreampi_answer.pause
        self.addCleanup(setattr, dreampi_answer, "pause", saved[1])
        self.addCleanup(setattr, dreampi_answer, "now", saved[0])
        dreampi_answer.now, dreampi_answer.pause = self.clock, self.clock.sleep

    def wrap(self, m):
        """As dreampi_lab's hook does: dreampi_answer's patch, then the lab's on top."""
        dreampi_answer.patch(m)
        return lab.patch_lab(m, self.ctl, self.out, self.clock, self.clock.sleep, UID)

    def write_ctl(self, **kw):
        c = dict(setup="ec_off", answer_at=["AT\\N0", "AT%C0"], stats_at=["AT&V1"], deadline=self.clock.t + 600)
        c.update(kw)
        with open(self.ctl, "w") as f:
            json.dump(c, f)

    def events(self):
        with open(self.out) as f:
            return [json.loads(line) for line in f]

    def test_setup_commands_go_alone_before_ata_and_are_recorded(self):
        self.write_ctl()
        m = upstream()
        self.assertTrue(self.wrap(m))
        port = Port({"AT%C0": "ERROR"})
        self.assertTrue(m.Netlink(port, "7926").modem_answer())
        self.assertEqual([b.strip() for b in port.tx], [b"AT\\N0", b"AT%C0", b"ATA"])
        ev = [e for e in self.events() if e["ev"] == "answer_at"]
        self.assertEqual([(e["cmd"], e["result"]) for e in ev], [("AT\\N0", "OK"), ("AT%C0", "ERROR")])
        self.assertEqual(ev[0]["setup"], "ec_off")

    def test_the_answer_is_timed_from_ata_to_connect(self):
        """#20 step 2: the modem's connect time on the DreamPi's side, ATA to CONNECT (its training), beside the
        disc's ATD to CONNECT; logged for a lab setup's call only."""
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port()
        orig = port.write

        def write(b):                           # the answering modem trains 14 s before CONNECT
            if b.strip() == b"ATA":
                self.clock.t += 14.0
            orig(b)
        port.write = write
        self.assertTrue(m.Netlink(port, "7926").modem_answer())
        ev = [e for e in self.events() if e["ev"] in ("answer", "answered")]
        self.assertEqual([e["ev"] for e in ev], ["answer", "answered"])
        self.assertEqual((ev[1]["connect"], ev[0]["setup"]), (True, "ec_off"))
        self.assertEqual(ev[1]["lines"], ["CONNECT 14400"])
        self.assertGreaterEqual(ev[1]["t"] - ev[0]["t"], 14.0)

    def test_the_modulation_the_answer_reported_is_recorded(self):
        self.write_ctl(setup="report", answer_at=["AT+MR=2"])
        m = upstream()
        self.wrap(m)
        port = Port({"ATA": "+MCR: V32B\r\n+MRR: 14400\r\nCONNECT 14400"})
        self.assertTrue(m.Netlink(port, "7926").modem_answer())
        ans = [e for e in self.events() if e["ev"] == "answered"][0]
        self.assertEqual(ans["lines"], ["+MCR: V32B", "+MRR: 14400", "CONNECT 14400"])

    def test_no_control_is_the_plain_answer(self):          # the A/A control's wrapper half
        m = upstream()
        self.wrap(m)
        port = Port()
        m.Netlink(port, "7926").modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"AT+MS=" + dreampi_answer.MS.encode("ascii"), b"ATA"])

    def test_a_live_setup_replaces_the_default_modulation(self):
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port()
        n = m.Netlink(port, "7926")
        n.modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"AT\\N0", b"AT%C0", b"ATA"])
        os.remove(self.ctl)
        port.tx = []
        n.modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"AT+MS=" + dreampi_answer.MS.encode("ascii"), b"ATA"])

    def test_expired_control_is_ignored(self):
        self.write_ctl(deadline=self.clock.t - 1)
        m = upstream()
        self.wrap(m)
        port = Port()
        m.Netlink(port, "7926").modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"AT+MS=" + dreampi_answer.MS.encode("ascii"), b"ATA"])

    def test_other_dial_codes_are_untouched(self):
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port()
        self.assertTrue(m.Netlink(port, "1234").modem_answer())
        self.assertEqual(port.tx, [])                       # upstream's own answer (the stand-in writes nothing)

    def test_after_a_lab_call_stats_then_atz_then_dreampi_reset(self):
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port({"AT&V1": "TERMINATION REASON.......... LOSS OF CARRIER\r\nOK"})
        n = m.Netlink(port, "7926")
        n.modem_answer()
        port.tx = []
        n.reset()
        self.assertEqual([b.strip() for b in port.tx], [b"AT&V1", b"ATZ"])
        self.assertEqual(n.resets, 1)
        st = [e for e in self.events() if e["ev"] == "stats"]
        self.assertEqual(st[0]["cmd"], "AT&V1")
        self.assertIn("TERMINATION REASON.......... LOSS OF CARRIER", st[0]["lines"])
        self.assertEqual([e["result"] for e in self.events() if e["ev"] == "restore"], ["OK"])
        port.tx = []
        n.reset()                                           # the next reset, with no lab call before it, is DreamPi's
        self.assertEqual((port.tx, n.resets), ([], 2))

    def test_a_plain_call_resets_as_dreampi_alone(self):
        m = upstream()
        self.wrap(m)
        port = Port()
        n = m.Netlink(port, "7926")
        n.modem_answer()
        port.tx = []
        n.reset()
        self.assertEqual(port.tx, [])
        self.assertEqual(n.resets, 1)

    def test_check_fails_closed(self):
        m = upstream()
        del m.Netlink.reset
        self.assertIn("reset", lab.check(m))
        m = upstream()
        m.Netlink.modem_answer = lambda self, x: True
        self.assertIn("modem_answer", lab.check(m))
        self.assertIn("Netlink", lab.check(types.ModuleType("netlink")))
        self.assertIsNone(lab.check(upstream()))

    def test_dreampi_reset_runs_even_if_the_lab_half_fails(self):
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port()
        n = m.Netlink(port, "7926")
        n.modem_answer()

        def broken(b):
            raise IOError("port gone")
        port.write = broken
        with self.assertLogs("dreampi", "ERROR"):
            n.reset()
        self.assertEqual(n.resets, 1)

    def test_a_setup_that_fails_part_way_still_answers_and_is_restored(self):
        self.write_ctl()
        m = upstream()
        self.wrap(m)
        port = Port()
        write = port.write

        def flaky(b):
            if b.strip() == b"AT%C0":
                raise IOError("write failed")
            write(b)
        port.write = flaky
        n = m.Netlink(port, "7926")
        with self.assertLogs("dreampi", "ERROR"):
            self.assertTrue(n.modem_answer())
        port.tx = []
        n.reset()
        self.assertEqual([b.strip() for b in port.tx], [b"AT&V1", b"ATZ"])   # AT\N0 went through: it is undone
        self.assertEqual(n.resets, 1)


class Guards(unittest.TestCase):
    """The control file is trusted only from root (or the lab user) and never asks for AT&W."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.ctl = os.path.join(self.d, "ctl.json")

    def write(self, answer_at, stats_at=()):
        with open(self.ctl, "w") as f:
            json.dump(dict(setup="s", answer_at=list(answer_at), stats_at=list(stats_at), deadline=2e9), f)
        os.chmod(self.ctl, 0o600)

    def test_at_w_anywhere_refuses_the_whole_file(self):
        for bad in (["AT&W"], ["AT\\N0&w0"], ["at&W1"]):
            self.write(bad)
            self.assertIsNone(lab.read_control(self.ctl, 1000.0, UID), bad)
        self.write(["AT\\N0"], ["at&w"])
        self.assertIsNone(lab.read_control(self.ctl, 1000.0, UID))
        self.write(["AT\\N0", "AT%C0"], ["AT&V1"])
        self.assertIsNotNone(lab.read_control(self.ctl, 1000.0, UID))

    def test_no_command_that_changes_the_modem_for_good(self):
        for bad in ("AT&Y0", "at&z0=123", "AT**", "AT%!0AFF01", "ATS0=1%!0a0f", "AT& W", "AT* *", "AT%!0A 1234", "AT	&	w"):
            self.assertTrue(lab.refused(bad), bad)
        for ok in ("AT%!0A", "AT%L", "AT%Q", "AT&V1", "AT%C0", "ATZ"):
            self.assertFalse(lab.refused(ok), ok)

    @unittest.skipUnless(hasattr(os, "getuid"), "owners and modes are POSIX")
    def test_a_group_or_world_writable_file_is_refused(self):
        self.write(["AT\\N0"])
        os.chmod(self.ctl, 0o666)
        self.assertIsNone(lab.read_control(self.ctl, 1000.0, UID))

    @unittest.skipUnless(hasattr(os, "getuid") and os.getuid() != 0, "needs a non-root owner")
    def test_a_file_from_another_user_is_refused(self):
        self.write(["AT\\N0"])
        self.assertIsNone(lab.read_control(self.ctl, 1000.0, None))     # only root trusted without the lab uid


class Entry(unittest.TestCase):
    def run_lab(self, netlink_src):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, "netlink.py"), "w") as f:
            f.write(netlink_src)
        with open(os.path.join(d, "dreampi.py"), "w") as f:
            f.write("import sys, netlink\nprint('%s %s' % ('WRAPPED' if getattr(netlink, '_sb_lab', False) else 'PLAIN',"
                    " ' '.join(sys.argv[1:])))\n")
        env = dict(os.environ, SB_DREAMPI=os.path.join(d, "dreampi.py"), SB_LAB_CTL=os.path.join(d, "c"),
                   SB_LAB_OUT=os.path.join(d, "o"), PYTHONDONTWRITEBYTECODE="1")
        import subprocess
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "dreampi_lab.py"), "--no-daemon"],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                           timeout=30)
        return p.returncode, p.stdout, p.stderr

    def test_wraps_a_matching_netlink(self):
        rc, out, _ = self.run_lab(textwrap.dedent('''
            class Netlink(object):
                def modem_answer(self): return True
                def reset(self): pass
        '''))
        self.assertEqual((rc, out.strip()), (0, "WRAPPED --no-daemon"))

    def test_refuses_a_changed_netlink(self):
        rc, out, err = self.run_lab("class Netlink(object):\n    def modem_answer(self, x): return True\n")
        self.assertEqual(rc, 3)
        self.assertIn("lab:", err)
        self.assertNotIn("PLAIN", out)


class Runner(unittest.TestCase):
    """lab/dreampi_lab.sh with systemctl, systemd-run, chown and id stubbed on PATH. systemctl answers is-active with
    `active` (exit 0 when active=1, else 3) and `show -p Environment` with env; every call is logged except those
    two queries."""

    def run_sh(self, *args, **opt):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        log = os.path.join(d, "calls").replace(os.sep, "/")
        open(log, "w").close()
        hang = opt.get("hang", "")          # a unit whose stop hangs until it is killed (with a call up, #20)
        stubs = {
            "systemctl": ('case "$1" in is-active) exit %d ;; show) echo "%s"; exit 0 ;; esac\n'
                          'echo "systemctl $*" >> "%s"\n'
                          'if [ "$1" = kill ]; then touch "%s.killed"; fi\n'
                          'if [ "$1 $2" = "stop %s" ] && [ ! -e "%s.killed" ]; then exec sleep 30; fi\n'
                          % (0 if opt.get("active") else 3, opt.get("env", ""), log, log, hang, log)),
            "timeout": 'exec perl -e \'alarm shift; exec @ARGV or exit 127\' "$@"\n',
            "systemd-run": 'echo "systemd-run $*" >> "%s"\nexit %d\n' % (log, opt.get("systemd_run", 0)),
            "chown": 'echo "chown $*" >> "%s"\n' % log,
            "id": 'echo 1000\n',
        }
        for tool, body in stubs.items():
            p = os.path.join(d, tool)
            with open(p, "wb") as f:
                f.write(("#!/bin/sh\n" + body).encode("ascii"))
            os.chmod(p, 0o755)
        import subprocess
        sh = os.path.join(os.path.dirname(HERE), "lab", "dreampi_lab.sh")
        env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], SB_LAB_DIR=os.path.join(d, "lab").replace(os.sep, "/"),
                   SB_LAB_STOP_S="1")
        t0 = time.monotonic()
        rc = subprocess.call(["sh", sh] + list(args), env=env, timeout=25)
        self.secs = time.monotonic() - t0
        with open(log) as f:
            return rc, [c for c in f.read().splitlines() if not c.startswith("chown ")]

    def test_a_second_start_is_refused_while_the_lab_runs(self):
        rc, calls = self.run_sh("start", active=1)
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [])                      # dreampi.service untouched, no second DreamPi on the modem

    def test_dreampis_own_environment_is_passed_through(self):
        rc, calls = self.run_sh("start", env="SB_DREAMPI=/home/pi/dreampi/dreampi.py SB_ANSWER_CODES=7926 OTHER=1")
        self.assertEqual(rc, 0)
        self.assertIn("--setenv=SB_ANSWER_CODES=7926", calls[1])
        self.assertIn("--setenv=SB_DREAMPI=/home/pi/dreampi/dreampi.py", calls[1])
        self.assertNotIn("OTHER=1", calls[1])
        self.assertIn("--setenv=SB_LAB_UID=1000", calls[1])

    def test_start_stops_dreampi_and_runs_a_bounded_unit_that_restarts_it(self):
        rc, calls = self.run_sh("start", "600")
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0], "systemctl stop dreampi.service")
        self.assertTrue(calls[1].startswith("systemd-run --unit=sb-lab-dreampi"))
        self.assertIn("RuntimeMaxSec=600", calls[1])
        self.assertIn("ExecStopPost=/bin/systemctl --no-block start dreampi.service", calls[1])
        self.assertIn("dreampi_lab.py --no-daemon", calls[1])
        self.assertIn("--collect", calls[1])             # a timed-out unit does not block the next start
        self.assertEqual(len(calls), 2)

    def test_a_dreampi_that_hangs_on_stop_is_killed_within_the_bound(self):
        """#20 (B, 2026-12-09): `systemctl restart dreampi` with a call up hung ~72 min. Every stop is bounded
        (SB_LAB_STOP_S), then the unit is killed and stopped again."""
        rc, calls = self.run_sh("start", "600", hang="dreampi.service")
        self.assertEqual(rc, 0)
        self.assertLess(self.secs, 10)
        self.assertEqual(calls[:3], ["systemctl stop dreampi.service", "systemctl kill -s KILL dreampi.service",
                                     "systemctl stop dreampi.service"])
        self.assertTrue(calls[3].startswith("systemd-run --unit=sb-lab-dreampi"))

    def test_the_lab_unit_stops_within_a_bound_and_never_waits_on_dreampis_start(self):
        rc, calls = self.run_sh("stop", hang="sb-lab-dreampi.service")
        self.assertEqual(rc, 0)
        self.assertLess(self.secs, 10)
        self.assertEqual(calls, ["systemctl stop sb-lab-dreampi.service", "systemctl kill -s KILL sb-lab-dreampi.service",
                                 "systemctl stop sb-lab-dreampi.service"])
        rc, calls = self.run_sh("start", "600")
        self.assertIn("ExecStopPost=/bin/systemctl --no-block start dreampi.service", calls[1])
        self.assertIn("TimeoutStopSec=", calls[1])

    def test_a_unit_that_does_not_start_starts_dreampi_again(self):
        rc, calls = self.run_sh("start", systemd_run=1)
        self.assertNotEqual(rc, 0)
        self.assertIn("RuntimeMaxSec=7200", calls[1])
        self.assertEqual(calls[-1], "systemctl --no-block start dreampi.service")


if __name__ == "__main__":
    unittest.main()
