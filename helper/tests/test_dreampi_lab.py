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
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import dreampi_answer  # noqa: E402
import dreampi_lab as lab  # noqa: E402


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
            self.rx += b"CONNECT 14400\r\n"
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
        return lab.patch_lab(m, self.ctl, self.out, self.clock, self.clock.sleep)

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

    def test_no_control_is_the_plain_answer(self):          # the A/A control's wrapper half
        m = upstream()
        self.wrap(m)
        port = Port()
        m.Netlink(port, "7926").modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"ATA"])

    def test_expired_control_is_ignored(self):
        self.write_ctl(deadline=self.clock.t - 1)
        m = upstream()
        self.wrap(m)
        port = Port()
        m.Netlink(port, "7926").modem_answer()
        self.assertEqual([b.strip() for b in port.tx], [b"ATA"])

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
    """lab/dreampi_lab.sh with systemctl and systemd-run stubbed on PATH."""

    def run_sh(self, *args, **fail):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        log = os.path.join(d, "calls").replace(os.sep, "/")
        for tool in ("systemctl", "systemd-run"):
            p = os.path.join(d, tool)
            with open(p, "wb") as f:
                f.write(('#!/bin/sh\necho "%s $*" >> \'%s\'\nexit %d\n'
                         % (tool, log, fail.get(tool.replace("-", "_"), 0))).encode("ascii"))
            os.chmod(p, 0o755)
        import subprocess
        sh = os.path.join(os.path.dirname(HERE), "lab", "dreampi_lab.sh")
        rc = subprocess.call(["sh", sh] + list(args), env=dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"]))
        with open(log) as f:
            return rc, f.read().splitlines()

    def test_start_stops_dreampi_and_runs_a_bounded_unit_that_restarts_it(self):
        rc, calls = self.run_sh("start", "600")
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0], "systemctl stop dreampi.service")
        self.assertTrue(calls[1].startswith("systemd-run --unit=sb-lab-dreampi"))
        self.assertIn("RuntimeMaxSec=600", calls[1])
        self.assertIn("ExecStopPost=/bin/systemctl start dreampi.service", calls[1])
        self.assertIn("dreampi_lab.py --no-daemon", calls[1])
        self.assertIn("--collect", calls[1])             # a timed-out unit does not block the next start
        self.assertEqual(len(calls), 2)

    def test_a_unit_that_does_not_start_starts_dreampi_again(self):
        rc, calls = self.run_sh("start", systemd_run=1)
        self.assertNotEqual(rc, 0)
        self.assertIn("RuntimeMaxSec=7200", calls[1])
        self.assertEqual(calls[-1], "systemctl start dreampi.service")


if __name__ == "__main__":
    unittest.main()
