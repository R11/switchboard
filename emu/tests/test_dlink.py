#!/usr/bin/env python3
"""emu/dlink.py with the real daemon (SBEMU_TEST_NLB: a Saturn_NetLink netlink/bridge folder; skipped without one) and
fake_worker.py for the core: the BIOS folder reaches the worker, and quit ends the worker and dlink.
  SBEMU_TEST_NLB=.../netlink/bridge python -m unittest -v test_dlink"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
EMU = Path(os.environ.get("SBEMU_UNDER_TEST") or TESTS.parent)
NLB = os.environ.get("SBEMU_TEST_NLB")
sys.path.insert(0, str(EMU))
import procs  # noqa: E402


@unittest.skipUnless(NLB and Path(NLB, "at_modem.py").is_file(), "SBEMU_TEST_NLB: the daemon's bridge folder")
class Quit(unittest.TestCase):
    def setUp(self):
        self.tmp = tmp = Path(tempfile.mkdtemp(prefix="dlink-test-"))
        (tmp / "kit").mkdir()
        (tmp / "bios").mkdir()
        (tmp / "d.m3u").write_text("%s\n" % (tmp / "d.cue"))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        env = dict(os.environ, RIG=str(tmp / "kit"), NLB=NLB, PROBE=str(TESTS / "fake_worker.py"),
                   SIM_BIOS=str(tmp / "bios"), PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([sys.executable, str(EMU / "dlink.py"), str(tmp / "d.m3u"), "--out", str(tmp / "out"),
                                   "--control", str(self.port)], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        self.addCleanup(procs.end, self.p)

    def connect(self):
        end = time.monotonic() + 30
        while True:
            try:
                c = socket.create_connection(("127.0.0.1", self.port), timeout=5)
                self.addCleanup(c.close)
                return c.makefile("rw")
            except OSError:
                self.assertLess(time.monotonic(), end, "dlink's control port never opened")
                self.assertIsNone(self.p.poll(), "dlink exited")
                time.sleep(0.3)

    def send(self, f, req):
        f.write(json.dumps(req) + "\n")
        f.flush()

    def worker_ends(self, pid):
        end = time.monotonic() + 10
        while procs.alive(pid) and time.monotonic() < end:
            time.sleep(0.1)
        return not procs.alive(pid)

    def test_quit_ends_the_worker_and_dlink(self):
        f = self.connect()
        for req in (dict(frames=3), dict(status=True)):
            self.send(f, req)
            self.assertIsInstance(json.loads(f.readline()), dict)
        w = json.loads((self.tmp / "out" / "fake_worker.json").read_text())
        self.assertEqual(Path(w["env"]["SIM_BIOS"]), self.tmp / "bios")
        self.assertTrue(procs.alive(w["pid"]))
        self.assertEqual(procs.read_pids(self.tmp / "out" / "pids.json").get("worker"), w["pid"])
        self.send(f, dict(quit=True))
        self.assertEqual(self.p.wait(15), 0)
        self.assertTrue(self.worker_ends(w["pid"]))

    def test_quit_cuts_a_long_hold_short(self):
        f = self.connect()
        self.send(f, dict(frames=1))
        f.readline()
        self.send(f, dict(frames=6000, buttons=[0]))      # 100 s of frames
        time.sleep(1)
        t = time.monotonic()
        self.send(self.connect(), dict(quit=True))
        self.assertEqual(self.p.wait(30), 0)
        self.assertLess(time.monotonic() - t, 5)

if __name__ == "__main__":
    unittest.main()
