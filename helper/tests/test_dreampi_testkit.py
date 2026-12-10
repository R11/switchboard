#!/usr/bin/env python3
"""dreampi_testkit.py: the tester kit's DreamPi wrapper. Only dial code 7926 is routed (in memory) to the kit's helper
and answered by the switchboard's answer; every other code behaves exactly as DreamPi's own. The upstream here is a
stand-in of DreamPi's netlink.Netlink with the parts the kit touches: servers from read_config, check_number trying
servers first, netlink_server looking the code up. NETLINK_PY=path/to/netlink.py also runs the real one.
python3 -m unittest -v test_dreampi_testkit"""

import configparser
import hashlib
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.dirname(HERE)
sys.path.insert(0, HELPER)
import dreampi_answer  # noqa: E402
import dreampi_lab  # noqa: E402
import dreampi_testkit as kit  # noqa: E402

INI = textwrap.dedent("""\
    [Serial Port]
    port = /dev/ttyUSB0
    [server:199410]
    host = homebrew.example
    port = 20410
    handler = transparent
    name = Saturn homebrew
    [server:199469]
    host = 127.0.0.1
    port = 20069
    handler = transparent
    name = Aether Online
    """)
INI_WITH_7926 = INI + "[server:7926]\nhost = 10.0.0.9\nport = 20011\nhandler = transparent\nname = Switchboard helper\n"

# every kind of number DreamPi tells apart: homebrew server codes, matchmaking, XBAND, IP dialling, the hard-coded
# Sega Rally 2 server, a Dreamcast's PPP number, and the empty "silence" report
OTHER_CODES = ["199410", "199469", "0", "00", "#012#", "#1*2*3*4*1#", "#192*168*1*2#", "#192168001002#",
               "0352002700", "5551234", "", "79260", "926"]


class Port(object):
    """A modem port: ATA gets CONNECT, anything else OK."""

    def __init__(self):
        self.tx, self.rx = [], b""

    def write(self, b):
        self.tx.append(b)
        self.rx += b"CONNECT 14400\r\n" if b.strip() == b"ATA" else b"OK\r\n"

    def read(self, n=1):
        c, self.rx = self.rx[:n], self.rx[n:]
        return c


def upstream(ini_path, noauto=False):
    """A stand-in netlink module (what DreamPi's netlink.py does with the parts the kit touches)."""
    m = types.ModuleType("netlink")

    class Modem(object):
        def __init__(self, ser):
            self._serial = ser

    class Netlink(object):
        def __init__(self, modem):
            self.modem, self.dial_string, self.mode, self.calls = modem, "", "idle", []
            self.servers = {}
            self.read_config()
            self.servers["0352002700"] = {"host": "shumania.ddns.net", "port": "21330", "handler": "transparent",
                                          "name": "SegaRally2"}

        def read_config(self):
            if noauto:                               # /boot/noautoupdates.txt: the config is never read
                return
            cfg = configparser.ConfigParser()
            cfg.read(ini_path)
            for section in cfg.sections():
                if section.startswith("server:"):
                    self.servers[section.split(":", 1)[1]] = dict(cfg.items(section))

        def check_number(self, raw):
            if raw in ("0", "00"):
                self.mode, self.dial_string = "netlink", raw
            elif raw in self.servers:
                self.mode, self.dial_string = "netlink_server", raw
            elif raw.startswith("#") and raw.endswith("#"):
                d = raw.replace("#", "")
                self.mode = "xband_connect" if len(d.split("*")) == 5 else "netlink"
                self.dial_string = d
            elif raw:
                self.mode, self.dial_string = "PPP", raw
            else:
                self.mode = "idle"
            return {"client": self.mode, "dial_string": raw}

        def netlink_server(self):
            server = self.servers.get(self.dial_string) if self.servers else None
            self.calls.append(("server", None if server is None else
                               (server.get("host"), server.get("port"), server.get("handler"))))

        def modem_answer(self):
            self.calls.append("stock answer")
            return True

        def reset(self):
            self.calls.append("reset")

    m.Modem, m.Netlink = Modem, Netlink
    return m


def call(mod, code):
    """What DreamPi does with code: its check_number, the answer, then the server it would connect to."""
    port = Port()
    n = mod.Netlink(mod.Modem(port))
    servers = dict((k, dict(v)) for k, v in n.servers.items())
    got = n.check_number(code)
    answered = n.modem_answer()
    if n.mode == "netlink_server":
        n.netlink_server()
    return dict(check=got, mode=n.mode, answered=answered, calls=n.calls, tx=port.tx, servers=servers)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.ini = os.path.join(self.d, "netlink_config.ini")
        with open(self.ini, "w") as f:
            f.write(INI)
        self.ctl, self.out = os.path.join(self.d, "ctl.json"), os.path.join(self.d, "out.jsonl")

    def patched(self, ini=None, noauto=False, host="127.0.0.1", port=20011):
        m = upstream(ini or self.ini, noauto)
        self.assertTrue(kit.patch(m, host, port, ctl_path=self.ctl, out_path=self.out))
        return m


class Route(Base):
    def test_only_7926_is_added_to_the_servers(self):
        before = call(upstream(self.ini), "")["servers"]
        after = call(self.patched(), "")["servers"]
        self.assertEqual(set(after) - set(before), {"7926"})
        self.assertEqual(dict((k, v) for k, v in after.items() if k != "7926"), before)
        self.assertEqual(after["7926"], {"host": "127.0.0.1", "port": "20011", "handler": "transparent",
                                         "name": "sbtest"})

    def test_an_existing_7926_is_overridden_in_memory_only(self):
        with open(self.ini, "w") as f:
            f.write(INI_WITH_7926)
        before = sha(self.ini)
        with self.assertLogs("dreampi", "INFO") as logs:
            r = call(self.patched(port=20079), "7926")
        self.assertEqual(r["servers"]["7926"]["port"], "20079")
        self.assertIn(("server", ("127.0.0.1", "20079", "transparent")), r["calls"])
        self.assertEqual(sha(self.ini), before)
        self.assertTrue(any("10.0.0.9:20011" in line for line in logs.output), logs.output)

    def test_7926_is_routed_even_when_the_config_is_never_read(self):
        r = call(self.patched(noauto=True), "7926")
        self.assertEqual(r["mode"], "netlink_server")
        self.assertIn(("server", ("127.0.0.1", "20011", "transparent")), r["calls"])

    def test_a_read_config_that_raises_is_left_to_raise(self):
        m = upstream(self.ini)

        def broken(self):
            raise ValueError("bad config")
        m.Netlink.read_config = broken
        self.assertTrue(kit.patch(m, "127.0.0.1", 20011, ctl_path=self.ctl, out_path=self.out))
        with self.assertRaises(ValueError):
            m.Netlink(m.Modem(Port()))

    def test_patched_once_when_netlink_is_imported_twice(self):
        m = upstream(self.ini)
        kit._patch_once(m, "127.0.0.1", 20011)
        first = m.Netlink.read_config
        kit._patch_once(m, "127.0.0.1", 20011)
        self.assertIs(m.Netlink.read_config, first)


class Gate(Base):
    def test_every_other_code_behaves_exactly_as_dreampi_alone(self):
        for ini in (INI, INI_WITH_7926):
            with open(self.ini, "w") as f:
                f.write(ini)
            for code in OTHER_CODES:
                with self.subTest(code=code, has_7926="7926" in ini):
                    stock, kitted = call(upstream(self.ini), code), call(self.patched(), code)
                    for key in ("check", "mode", "answered", "calls", "tx"):
                        self.assertEqual(kitted[key], stock[key], key)
                    self.assertEqual(kitted["tx"], [])       # nothing reaches the modem before DreamPi's own answer
                    self.assertIn("stock answer", kitted["calls"])

    def test_7926_reaches_the_kit_helper_through_the_switchboard_answer(self):
        r = call(self.patched(), "7926")
        self.assertEqual(r["mode"], "netlink_server")
        self.assertTrue(r["answered"])
        self.assertNotIn("stock answer", r["calls"])          # dreampi_answer's ATA, not DreamPi's 60 s one
        self.assertEqual(r["tx"][-1], b"ATA\r\n")
        self.assertIn(("server", ("127.0.0.1", "20011", "transparent")), r["calls"])

    def test_7926_with_a_live_lab_control_file_sends_its_setup(self):
        import json
        with open(self.ctl, "w") as f:
            json.dump(dict(setup="t", answer_at=["AT\\N0"], stats_at=[], deadline=4e9), f)
        r = call(self.patched(), "7926")
        self.assertEqual(r["tx"], [b"AT\\N0\r\n", b"ATA\r\n"])

    def test_the_answer_codes_are_7926_whatever_the_environment_says(self):
        old = os.environ.get("SB_ANSWER_CODES")
        os.environ["SB_ANSWER_CODES"] = "7926,199410"
        try:
            importlib.reload(dreampi_answer)
            importlib.reload(kit)
            self.assertEqual(dreampi_answer.CODES, {"7926"})
            r = call(self.patched(), "199410")
            self.assertIn("stock answer", r["calls"])
            self.assertEqual(r["tx"], [])
        finally:
            if old is None:
                os.environ.pop("SB_ANSWER_CODES", None)
            else:
                os.environ["SB_ANSWER_CODES"] = old
            importlib.reload(dreampi_answer)
            importlib.reload(kit)


class Check(Base):
    def test_a_netlink_with_everything_passes(self):
        self.assertIsNone(kit.check(upstream(self.ini)))

    def test_a_netlink_without_what_the_kit_needs_is_refused(self):
        for name in ("read_config", "netlink_server", "check_number"):
            with self.subTest(missing=name):
                m = upstream(self.ini)
                delattr(m.Netlink, name)
                self.assertIn(name, kit.check(m))
        m = upstream(self.ini)
        m.Netlink.read_config = lambda self, path: None
        self.assertIn("read_config", kit.check(m))

    def test_a_check_number_that_never_looks_at_servers_is_refused(self):
        m = upstream(self.ini)
        m.Netlink.check_number = lambda self, raw: {"client": "PPP", "dial_string": raw}
        self.assertIn("servers", kit.check(m))

    def test_patch_refuses_and_changes_nothing(self):
        m = upstream(self.ini)
        del m.Netlink.netlink_server
        answer, read = m.Netlink.modem_answer, m.Netlink.read_config
        self.assertFalse(kit.patch(m, "127.0.0.1", 20011, ctl_path=self.ctl, out_path=self.out))
        self.assertIs(m.Netlink.modem_answer, answer)
        self.assertIs(m.Netlink.read_config, read)


GOOD_NETLINK = '''
class Modem(object):
    def __init__(self, ser):
        self._serial = ser


class Netlink(object):
    def __init__(self, modem):
        self.modem, self.servers = modem, {}
        self.read_config()

    def read_config(self):
        pass

    def check_number(self, raw):
        if raw in self.servers:
            self.dial_string = raw

    def netlink_server(self):
        return self.servers.get(self.dial_string)

    def modem_answer(self):
        return True

    def reset(self):
        pass
'''
DREAMPI = '''
import os, sys
import netlink
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ran"), "w").write(repr(netlink._sb_testkit))
'''


class Run(unittest.TestCase):
    """dreampi_testkit.py as the kit's unit runs it: DreamPi's own dreampi.py, with netlink patched when imported."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def run_kit(self, netlink_src, *args):
        with open(os.path.join(self.d, "netlink.py"), "w") as f:
            f.write(netlink_src)
        with open(os.path.join(self.d, "dreampi.py"), "w") as f:
            f.write(DREAMPI)
        env = dict(os.environ, SB_DREAMPI=os.path.join(self.d, "dreampi.py"), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, os.path.join(HELPER, "dreampi_testkit.py")] + list(args), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def ran(self):
        p = os.path.join(self.d, "ran")
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return f.read()

    def test_dreampi_runs_with_netlink_patched(self):
        p = self.run_kit(GOOD_NETLINK, "--no-daemon")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.ran(), "True")

    def test_a_netlink_the_kit_cannot_patch_stops_before_dreampi_runs(self):
        p = self.run_kit(GOOD_NETLINK.replace("def netlink_server", "def other_server"), "--no-daemon")
        self.assertEqual(p.returncode, 3)
        self.assertIn("netlink_server", p.stderr)
        self.assertIsNone(self.ran())

    def test_check_mode_never_runs_dreampi_even_when_netlink_imports_it(self):
        importing = "try:\n    import dreampi\nexcept ImportError:\n    pass\n" + GOOD_NETLINK   # as netlink.py:42 does
        p = self.run_kit(importing, "--check")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(self.ran())

    def test_check_mode_says_yes_or_no_and_never_runs_dreampi(self):
        self.assertEqual(self.run_kit(GOOD_NETLINK, "--check").returncode, 0)
        self.assertIsNone(self.ran())
        p = self.run_kit(GOOD_NETLINK.replace("def read_config", "def read_other"), "--check")
        self.assertEqual(p.returncode, 3)
        self.assertIn("read_config", p.stderr)
        self.assertIsNone(self.ran())


@unittest.skipUnless(os.environ.get("NETLINK_PY"), "NETLINK_PY=path/to/DreamPi's netlink.py runs the real one")
class RealNetlink(unittest.TestCase):
    """DreamPi's own netlink.py (its imports stubbed; requests always fails, so read_config never rewrites a file)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        shutil.copy(os.environ["NETLINK_PY"], os.path.join(self.d, "netlink.py"))
        with open(os.path.join(self.d, "netlink_config.ini"), "w") as f:
            f.write(INI)
        self.saved = dict(sys.modules)
        self.addCleanup(self.restore_modules)
        req = types.ModuleType("requests")
        exc = types.ModuleType("requests.exceptions")

        class RequestException(Exception):
            pass

        class SSLError(RequestException):
            pass
        exc.RequestException, exc.SSLError = RequestException, SSLError
        req.exceptions = exc

        def get(*a, **k):
            raise RequestException("offline test")
        req.get = get
        for name in ("serial", "sh", "stun", "dreampi"):
            sys.modules[name] = types.ModuleType(name)
        sys.modules["requests"], sys.modules["requests.exceptions"] = req, exc
        spec = importlib.util.spec_from_file_location("netlink", os.path.join(self.d, "netlink.py"))
        self.nl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.nl)

    def restore_modules(self):
        sys.modules.clear()
        sys.modules.update(self.saved)

    def bare(self):
        import logging

        class Bare(self.nl.Netlink):
            def __init__(self):
                self.servers, self.osName, self.logger = {}, "windows", logging.getLogger("dreampi")
                self.mode, self.dial_string, self.ms, self.vpn = "idle", "", None, False
                self.dial_modifier = {"modifier": None, "modified": 0}
        return Bare()

    def test_the_real_netlink_passes_the_check(self):
        self.assertIsNone(kit.check(self.nl))

    def test_the_real_netlink_routes_7926_and_nothing_else(self):
        ini = os.path.join(self.d, "netlink_config.ini")
        before = sha(ini)
        stock = self.bare()
        stock.read_config()
        self.assertIn("199410", stock.servers)                  # the real read_config read our ini
        self.assertNotIn("7926", stock.servers)
        self.assertTrue(kit.patch(self.nl, "127.0.0.1", 20011, ctl_path=os.path.join(self.d, "c"),
                                  out_path=os.path.join(self.d, "o")))
        n = self.bare()
        n.read_config()
        self.assertEqual(set(n.servers) - set(stock.servers), {"7926"})
        self.assertEqual(dict((k, v) for k, v in n.servers.items() if k != "7926"), stock.servers)
        self.assertEqual(n.check_number("7926")["client"], "netlink_server")
        for code in OTHER_CODES:
            with self.subTest(code=code):
                a, b = self.bare(), self.bare()
                a.servers, b.servers = dict(stock.servers), dict(n.servers)       # b: 7926 routed, as the kit
                self.assertEqual((a.check_number(code), a.mode, a.dial_string),
                                 (b.check_number(code), b.mode, b.dial_string))
        self.assertEqual(sha(ini), before)


if __name__ == "__main__":
    unittest.main()
