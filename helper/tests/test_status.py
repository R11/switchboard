#!/usr/bin/env python3
"""The helper's status file (sbhelper_status.json: idle / in call / in game), for a service that updates the helper
only while it is idle; and build_parser. python3 -m unittest -v test_status"""

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sbhelper as sb  # noqa: E402


class HelperStatus(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.srv = sb.Server(sb.Helper(os.path.join(self.dir, "netlink_player.txt")), "127.0.0.1", 0)
        self.srv.status_file = os.path.join(self.dir, sb.STATUS_FILE)

    def tearDown(self):
        self.srv.close()
        shutil.rmtree(self.dir)

    def state(self):
        with open(self.srv.status_file) as f:
            return json.load(f)["state"]

    def test_states(self):
        self.srv.step(0.01)
        self.assertEqual(self.state(), "idle")
        s = socket.create_connection(self.srv.addr, timeout=2)
        for _ in range(20):
            self.srv.step(0.01)
            if self.srv.conn:
                break
        self.assertEqual(self.state(), "in call")
        self.srv.conn["mode"] = "lockstep"
        self.srv.step(0.01)
        self.assertEqual(self.state(), "in game")
        s.close()
        self.srv._close("test")
        self.srv.step(0.01)
        self.assertEqual(self.state(), "idle")
        self.srv.links = types.SimpleNamespace(ls=types.SimpleNamespace(sid=0x1234), patch=None)
        self.srv._write_status(None)
        self.assertEqual(self.state(), "in game")    # a room's game starting, before its GO
        self.srv.links = types.SimpleNamespace(ls=None, patch=object())
        self.srv._write_status(None)
        self.assertEqual(self.state(), "in game")
        self.srv.links = None

    def test_first_step_says_idle(self):
        """A helper with nothing to do waits in select; it has said idle before that, or no update could ever run."""
        t = threading.Thread(target=self.srv.step, daemon=True)
        t.start()
        try:
            for _ in range(50):
                if os.path.exists(self.srv.status_file):
                    break
                time.sleep(0.02)
            seen = self.state() if os.path.exists(self.srv.status_file) else None
        finally:
            socket.create_connection(self.srv.addr, timeout=2).close()     # let the step return
            t.join(5)
        self.assertEqual(seen, "idle")

    def test_off_without_a_path(self):
        self.srv.status_file = None
        self.srv.step(0.01)
        self.assertEqual(os.listdir(self.dir), [])


class Parser(unittest.TestCase):
    def test_defaults_and_the_environment(self):
        for k in ("SBHELPER_PORT", "SBHELPER_UDP_PORT"):
            os.environ.pop(k, None)
        a = sb.build_parser().parse_args([])
        self.assertEqual((a.port, a.udp_port, a.room), (20011, sb.DEFAULT_UDP_PORT, sb.DEFAULT_ROOM))
        os.environ["SBHELPER_PORT"] = "21001"
        try:
            self.assertEqual(sb.build_parser().parse_args([]).port, 21001)
        finally:
            del os.environ["SBHELPER_PORT"]


if __name__ == "__main__":
    unittest.main()
