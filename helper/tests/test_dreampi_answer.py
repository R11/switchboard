#!/usr/bin/env python3
"""dreampi_answer.py: DreamPi's answer to the switchboard's code frees the line before the Saturn calls again. The modem and DreamPi's
netlink.py are stand-ins on a fake clock; the stand-in's modem_answer waits as DreamPi's does (60 s, CONNECT only).
/usr/bin/python3 -m unittest -v test_dreampi_answer"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

try:
    import builtins
except ImportError:
    import __builtin__ as builtins

HERE = os.path.dirname(os.path.abspath(__file__))
SHIM = os.environ.get("DREAMPI_ANSWER_UNDER_TEST") or os.path.join(os.path.dirname(HERE), "dreampi_answer.py")

# DreamPi's netlink.modem_answer and dreampi.Modem.query_modem as they read on 2026-12-01 (v202610071802), on CLOCK
UPSTREAM = textwrap.dedent('''
    import time
    CLOCK = time.time

    class Modem(object):
        def __init__(self, ser):
            self._serial = ser

        def query_modem(self, command, timeout=3, response="CONNECT"):
            self._serial.write(command + b"\\r\\n")
            start = CLOCK()
            line = b""
            while True:
                new_data = self._serial.readline().strip()
                if not new_data:
                    if CLOCK() - start < timeout:
                        continue
                    raise IOError()
                line = line + new_data
                if response.encode() in line:
                    return

    class Netlink(object):
        def __init__(self, ser, dial_string):
            self.modem = Modem(ser)
            self.dial_string = dial_string

        def modem_answer(self):
            try:
                self.modem.query_modem(b"ATA", timeout=60, response="CONNECT")
            except IOError:
                return False
            return True
''')


class Clock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Modem(object):
    """DreamPi's modem port (timeout 0): what the modem says, each line at a time on the clock."""

    def __init__(self, clock, script=()):
        self.clock, self.rx, self.tx = clock, [], b""
        for at, data in script:
            self.rx += [(clock.t + at, data[i:i + 1]) for i in range(len(data))]

    def _ready(self):
        if self.rx and self.rx[0][0] <= self.clock.t:
            return self.rx.pop(0)[1]
        self.clock.t += 0.01            # a non-blocking read that finds nothing still takes time
        return b""

    def read(self, n=1):
        return self._ready()

    def readline(self):
        out = b""
        while True:
            c = self._ready()
            if not c:
                return out
            out += c
            if c == b"\n":
                return out

    def write(self, data):
        self.tx += data

    def unread(self):
        return b"".join(c for _, c in self.rx)


def load_shim():
    spec = importlib.util.spec_from_file_location("dreampi_answer_t", SHIM)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Base(unittest.TestCase):
    def setUp(self):
        self.shim = load_shim()
        self.clock = Clock()
        self.shim.now, self.shim.pause = self.clock, self.clock.sleep
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def timed(self, fn):
        t0 = self.clock.t
        r = fn()
        return r, self.clock.t - t0


class Answer(Base):
    def test_connect_returns_at_once_and_leaves_the_saturns_bytes(self):
        m = Modem(self.clock, [(13.0, b"\r\nCONNECT 14400\r\n"), (13.2, b"\xa5\xa5HELLO")])
        r, took = self.timed(lambda: self.shim.answer(m))
        self.assertEqual((r, m.tx), (True, b"ATA\r\n"))
        self.assertLess(took, 13.5)
        self.assertEqual(m.unread(), b"\xa5\xa5HELLO")

    def test_ok_before_connect_is_not_an_answer(self):
        m = Modem(self.clock, [(0.1, b"OK\r\n"), (14.0, b"CONNECT\r\n")])
        self.assertEqual(self.shim.answer(m), True)

    def test_no_carrier_frees_the_line_at_once(self):
        m = Modem(self.clock, [(24.8, b"\r\nNO CARRIER\r\n")])
        r, took = self.timed(lambda: self.shim.answer(m))
        self.assertEqual(r, False)
        self.assertLess(took, 25.5)

    def test_a_silent_answer_gives_up_in_time_for_the_saturns_next_call_and_cuts_the_handshake(self):
        """The Saturn's dial gives up about 22-25 s after DreamPi's ATA and dials again about 29 s after it; DreamPi
        listens 1.4 s after an answer ends."""
        m = Modem(self.clock, [(40.0, b"\r\nNO CARRIER\r\n")])
        r, took = self.timed(lambda: self.shim.answer(m))
        self.assertEqual((r, m.tx), (False, b"ATA\r\n\r"))
        self.assertGreaterEqual(took, self.shim.ANSWER_S)
        self.assertLessEqual(took + 1.4, 28.0)


class Hook(Base):
    def netlink(self, body=UPSTREAM):
        with open(os.path.join(self.dir, "netlink.py"), "w") as f:
            f.write(body)
        sys.path.insert(0, self.dir)
        self.addCleanup(sys.path.remove, self.dir)
        sys.modules.pop("netlink", None)
        self.addCleanup(sys.modules.pop, "netlink", None)
        old = builtins.__import__
        builtins.__import__ = self.shim._hook
        try:
            import netlink              # as dreampi.py's process() does, after its updater ran
        finally:
            builtins.__import__ = old
        netlink.CLOCK = self.clock
        return netlink

    def test_the_switchboards_code_is_freed_in_time_for_the_saturns_next_call(self):
        nl = self.netlink()
        n = nl.Netlink(Modem(self.clock), "7926")
        r, took = self.timed(n.modem_answer)
        self.assertEqual(r, False)
        self.assertLessEqual(took + 1.4, 28.0)

    def test_without_the_shim_the_same_call_holds_the_line_a_minute(self):
        """The stand-in is DreamPi's own wait: what the test above would see if the hook did not apply."""
        sys.path.insert(0, self.dir)
        self.addCleanup(sys.path.remove, self.dir)
        with open(os.path.join(self.dir, "netlink_plain.py"), "w") as f:
            f.write(UPSTREAM)
        import netlink_plain
        self.addCleanup(sys.modules.pop, "netlink_plain", None)
        netlink_plain.CLOCK = self.clock
        r, took = self.timed(netlink_plain.Netlink(Modem(self.clock, [(25.0, b"NO CARRIER\r\n")]), "7926").modem_answer)
        self.assertEqual(r, False)
        self.assertGreaterEqual(took, 60.0)

    def test_other_codes_keep_dreampis_own_answer(self):
        nl = self.netlink()
        r, took = self.timed(nl.Netlink(Modem(self.clock), "199410").modem_answer)
        self.assertEqual(r, False)
        self.assertGreaterEqual(took, 60.0)

    def test_a_netlink_without_modem_answer_is_left_alone(self):
        nl = self.netlink("class Netlink(object):\n    pass\n")
        self.assertEqual((nl._sb_answer, hasattr(nl.Netlink, "modem_answer")), (False, False))


class Modulation(Base):
    """The switchboard's answer sends AT+MS=<SB_ANSWER_MS> (default V32B) alone, before ATA; no other code does."""
    netlink = Hook.netlink

    def call(self, code, script):
        nl = self.netlink()
        m = Modem(self.clock, script)
        r, took = self.timed(nl.Netlink(m, code).modem_answer)
        return r, took, m

    def test_v32b_goes_before_ata_on_the_switchboards_code(self):
        r, took, m = self.call("7926", [(0.02, b"\r\nOK\r\n"), (13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"AT+MS=V32B\r\nATA\r\n"))
        self.assertLess(took, 13.5)

    def test_other_codes_get_nothing_extra(self):
        r, took, m = self.call("199410", [(0.02, b"\r\nOK\r\n"), (13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"ATA\r\n"))

    def test_an_empty_override_sends_nothing(self):
        self.shim.MS = ""
        r, took, m = self.call("7926", [(13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"ATA\r\n"))

    def test_the_override_is_the_ms_argument(self):
        self.shim.MS = "V34"
        r, took, m = self.call("7926", [(0.02, b"\r\nOK\r\n"), (13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"AT+MS=V34\r\nATA\r\n"))

    def test_error_still_answers(self):
        r, took, m = self.call("7926", [(0.02, b"\r\nERROR\r\n"), (13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"AT+MS=V32B\r\nATA\r\n"))

    def test_no_reply_still_answers_within_the_same_window(self):
        r, took, m = self.call("7926", [(13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((r, m.tx), (True, b"AT+MS=V32B\r\nATA\r\n"))
        r, took, m = self.call("7926", [])
        self.assertEqual((r, m.tx), (False, b"AT+MS=V32B\r\nATA\r\n\r"))
        self.assertLessEqual(took + 1.4, 28.0)

    def test_a_port_that_raises_still_answers(self):
        class Broken(Modem):
            def write(self, data):
                if data.startswith(b"AT+MS"):
                    raise IOError("gone")
                Modem.write(self, data)
        nl = self.netlink()
        m = Broken(self.clock, [(13.0, b"\r\nCONNECT 14400\r\n")])
        self.assertEqual((nl.Netlink(m, "7926").modem_answer(), m.tx), (True, b"ATA\r\n"))

    def test_the_environment_sets_it(self):
        for env, want in (("V22B", "V22B"), ("", ""), (None, "V32B")):
            saved = os.environ.pop("SB_ANSWER_MS", None)
            try:
                if env is not None:
                    os.environ["SB_ANSWER_MS"] = env
                self.assertEqual(load_shim().MS, want)
            finally:
                os.environ.pop("SB_ANSWER_MS", None)
                if saved is not None:
                    os.environ["SB_ANSWER_MS"] = saved


class Main(Base):
    def test_runs_dreampi_as_main_from_its_own_folder_with_its_arguments(self):
        dp = os.path.join(self.dir, "dp")
        os.mkdir(dp)
        with open(os.path.join(dp, "netlink.py"), "w") as f:
            f.write("class Netlink(object):\n    def modem_answer(self):\n        return 'upstream'\n")
        with open(os.path.join(dp, "dreampi.py"), "w") as f:
            f.write(textwrap.dedent('''
                import os, sys
                def process():
                    import netlink
                    here = os.path.dirname(os.path.realpath(sys.argv[0]))
                    print("%s %s %s %s" % (__name__, os.path.realpath(sys.path[0]) == here,
                                           netlink._sb_answer, " ".join(sys.argv[1:])))
                if __name__ == "__main__":
                    process()
                    sys.exit(3)
            '''))
        env = dict(os.environ, SB_DREAMPI=os.path.join(dp, "dreampi.py"), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, SHIM, "--no-daemon"], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        self.assertEqual((r.returncode, r.stdout.decode().strip()), (3, "__main__ True True --no-daemon"))


if __name__ == "__main__":
    unittest.main()
