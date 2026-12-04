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
    def test_quit_ends_the_worker_and_dlink(self):
        tmp = Path(tempfile.mkdtemp(prefix="dlink-test-"))
        (tmp / "kit").mkdir()
        (tmp / "bios").mkdir()
        (tmp / "d.m3u").write_text("%s\n" % (tmp / "d.cue"))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        env = dict(os.environ, RIG=str(tmp / "kit"), NLB=NLB, PROBE=str(TESTS / "fake_worker.py"),
                   SIM_BIOS=str(tmp / "bios"), PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.Popen([sys.executable, str(EMU / "dlink.py"), str(tmp / "d.m3u"), "--out", str(tmp / "out"),
                              "--control", str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            end = time.monotonic() + 30
            while True:
                try:
                    c = socket.create_connection(("127.0.0.1", port), timeout=5)
                    break
                except OSError:
                    self.assertLess(time.monotonic(), end, "dlink's control port never opened")
                    self.assertIsNone(p.poll(), "dlink exited")
                    time.sleep(0.3)
            f = c.makefile("rw")
            for req in (dict(frames=3), dict(status=True)):
                f.write(json.dumps(req) + "\n")
                f.flush()
                self.assertIsInstance(json.loads(f.readline()), dict)
            w = json.loads((tmp / "out" / "fake_worker.json").read_text())
            self.assertEqual(Path(w["env"]["SIM_BIOS"]), tmp / "bios")
            self.assertTrue(procs.alive(w["pid"]))
            f.write('{"quit":true}\n')
            f.flush()
            self.assertEqual(p.wait(15), 0)
            end = time.monotonic() + 10
            while procs.alive(w["pid"]) and time.monotonic() < end:
                time.sleep(0.1)
            self.assertFalse(procs.alive(w["pid"]))
            c.close()
        finally:
            procs.end(p)


if __name__ == "__main__":
    unittest.main()
