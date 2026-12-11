#!/usr/bin/env python3
"""
Several sbhelper processes on this Mac, each with its own ports and a fake Saturn on its TCP side,
against a local matchmaker (match_service.php semantics) and a local STUN server.
/usr/bin/python3 -m unittest -v test_e2e   (about 1 minute; nothing leaves the machine except the
same-NAT test's HELLOs to 203.0.113.7, a documentation address)
"""

import http.server
import importlib.util
import json
import os
import random
import re
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)
sb.START_COUNT_S = 0          # a room's Start loads at once here; test_room_rules.Countdown runs the countdown
NETLINK_VENDOR = os.environ.get("NETLINK_VENDOR", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/"
                                                  "bridge/vendor")

DIE_HARD, LAST_BRONX = 0xA007FED9, 0x299ABC16


class Matchmaker:
    """saturn.dreampipe.net/match_service.php as measured (notes/matchmaker-behaviour.md): one waiting row per client
    IP across every room; FIFO per room; match pops the oldest waiter and leaves a sticky matched record on it; wait
    moves the IP's row (latest port, back of the queue) and wipes its matched records in every room; status, match
    and timeout are per room; a waiter expires after `expire` seconds. Replies are the server's, byte for byte."""

    EXPIRE_S = 900.0

    @staticmethod
    def valid_room(gid):
        """The live server's gameID check as observed: exactly two characters that PHP reads as a number."""
        try:
            float(gid)
        except (TypeError, ValueError):
            return False
        return len(gid) == 2

    def __init__(self, bind=("127.0.0.1", 0), expire=EXPIRE_S, clock=time.monotonic):
        self.rows = {}              # client ip12 -> [room, port, since, seq]
        self.matched = {}           # (room, ip12) -> [ip12, port]
        self.log, self.expire, self.clock, self.seq = [], expire, clock, 0
        self.lock = threading.Lock()
        mm = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("User-Agent", "").startswith("Python-urllib"):
                    self.send_error(406)        # what saturn.dreampipe.net answers urllib's default
                    return
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                q["t"] = mm.clock()
                with mm.lock:
                    mm.log.append(q)
                    body = mm.answer(q)
                data = b"\r\n" + json.dumps(body, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=UTF-8")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.srv = socketserver.ThreadingTCPServer(bind, H)
        self.url = "http://%s:%d/match_service.php" % (bind[0], self.srv.server_address[1])
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def answer(self, q):
        act, gid, ip = q.get("action"), q.get("gameID"), q.get("client_ip")
        if not Matchmaker.valid_room(gid):
            return {"status": "invalid input"}
        now = self.clock()
        for k in [k for k, r in self.rows.items() if now - r[2] >= self.expire]:
            del self.rows[k]
        if act == "wait":
            for key in [k for k in self.matched if k[1] == ip]:
                del self.matched[key]
            self.seq += 1
            self.rows[ip] = [gid, int(q["port"]), now, self.seq]
            return {"status": "waiting for a match"}
        if act == "status":
            m = self.matched.get((gid, ip))
            return {"status": "matched", "opponent ip_address": m} if m else \
                {"status": "match not found", "opponent ip_address": "None"}
        if act == "match":
            waiting = sorted((r[3], k) for k, r in self.rows.items() if r[0] == gid)
            if not waiting:
                return {"status": "match not found"}
            k = waiting[0][1]
            r = self.rows.pop(k)
            self.matched[(gid, k)] = [ip, int(q["port"])]
            return {"status": "found opponent", "opponent ip_address": [k, r[1]]}
        if act == "timeout":
            if ip in self.rows and self.rows[ip][0] == gid:
                del self.rows[ip]
            self.matched.pop((gid, ip), None)
            return {"status": "cleared"}
        return {"status": "invalid input"}

    def requests(self, port=None, action=None):
        return [q for q in list(self.log) if (port is None or q.get("port") == str(port)) and
                (action is None or q.get("action") == action)]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Stun:
    """Binding responses; the mapped address is the sender's, or a fixed public IP (same NAT)."""

    def __init__(self, public_ip=None, bind=("127.0.0.1", 0)):
        self.public_ip = public_ip
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(bind)
        self.port = self.sock.getsockname()[1]
        self.stop = False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        self.sock.settimeout(0.2)
        while not self.stop:
            try:
                data, addr = self.sock.recvfrom(512)
            except OSError:
                continue
            if len(data) < 20 or data[:2] != b"\x00\x01":
                continue
            ip = socket.inet_aton(self.public_ip or addr[0])
            xip = bytes(a ^ b for a, b in zip(ip, struct.pack(">I", sb.STUN_MAGIC)))
            attr = struct.pack(">HHBBH", 0x0020, 8, 0, 1, addr[1] ^ 0x2112) + xip
            self.sock.sendto(struct.pack(">HHI", 0x0101, len(attr), sb.STUN_MAGIC) + data[8:20] + attr, addr)

    def close(self):
        self.stop = True
        self.sock.close()


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HelperProc:
    def __init__(self, tag, d, mm, stun, name, args=(), udp=None):
        self.tag, self.args = tag, list(args)
        self.port, self.udp = free_port(), udp or free_port(socket.SOCK_DGRAM)
        self.pf = os.path.join(d, tag + ".txt")
        with open(self.pf, "w") as f:
            f.write(name + "\n")
        self.state = os.path.join(d, tag + ".json")
        self.log_path = os.path.join(d, tag + ".log")
        self.mm, self.stun = mm, stun
        self.start()

    def start(self):
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(self.port), SBHELPER_PLAYER_FILE=self.pf,
                   SBHELPER_UDP_PORT=str(self.udp), SBHELPER_STATE_FILE=self.state, PYTHONDONTWRITEBYTECODE="1")
        if "--web-port" not in self.args:
            env["SBHELPER_WEB_PORT"] = "0"
        if "--udp-host" not in self.args:       # off the real LAN: links and announces on loopback
            env.update(SBHELPER_UDP_HOST="127.0.0.1", SBHELPER_LAN_ADDR="127.0.0.1")
        with open(self.log_path, "a") as out:
            self.p = subprocess.Popen([sys.executable, SUT, "--matchmaker", self.mm.url, "--stun",
                                       "127.0.0.1:%d" % self.stun.port] + self.args, env=env, stdout=out,
                                      stderr=subprocess.STDOUT)

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def relay_totals(self):
        """[(sent, received, late)] from the log's relay-ended lines, in order."""
        out = []
        for m in re.finditer(r"relay \w+ to .* ended \(.*\): sent (\d+) B, received (\d+) B, \d+ payloads lost, "
                             r"(\d+) B after", self.log()):
            out.append(tuple(int(x) for x in m.groups()))
        return out

    def stop(self, sig=signal.SIGTERM):
        if self.p.poll() is None:
            self.p.send_signal(sig)
            self.p.wait(5)


class Saturn:
    """The switchboard's side of the local call, as frames."""

    caps = 15

    def __init__(self, helper, game, title, hello=True, ver=3):
        self.helper, self.seq, self.game, self.title, self.ver = helper, 0, game, title, ver
        for _ in range(100):
            try:
                self.s = socket.create_connection(("127.0.0.1", helper.port), timeout=3)
                break
            except OSError:
                time.sleep(0.05)
        self.dec = sb.Decoder()
        self.welcome = self.hello() if hello else None

    def hung_up(self, secs):
        """True once the helper has closed this call (the Saturn sees NO CARRIER)."""
        end = time.monotonic() + secs
        self.s.settimeout(0.2)
        try:
            while time.monotonic() < end:
                try:
                    if not self.s.recv(65536):
                        return True
                except socket.timeout:
                    pass
                except OSError:
                    return True
        finally:
            self.s.settimeout(3)
        return False

    def hello(self):
        t, _, body = self.ask(sb.T_HELLO, bytes([self.ver]) + struct.pack(">II", self.caps, self.game) + bytes([len(self.title)]) +
                              self.title)
        assert t == sb.T_WELCOME, t
        return body

    def patch_was(self):
        return struct.unpack(">I", self.welcome[-4:])[0]

    def ask(self, t, body=b""):
        self.seq = (self.seq + 1) & 0xFF
        self.s.sendall(sb.encode(t, self.seq, body))
        while True:
            for f in self.dec.feed(self.s.recv(4096)):
                if f[1] == self.seq:
                    return f

    def poll(self):
        t, _, b = self.ask(sb.T_POLL)
        if t == sb.T_START:
            self.start = b
            return 0, {}
        rows = {}
        self.ready_flags = {}
        for i in range(b[1]):
            r = b[2 + 20 * i:22 + 20 * i]
            nm = r[8:20].rstrip(b"\0").decode()
            rows[nm] = (r[0], r[1], struct.unpack(">I", r[2:6])[0])
            self.ready_flags[nm] = (r[6], r[7])
        return b[0], rows

    def poll_start(self):
        """START fields (idx, game, master, seed, name) if a POLL answers START now, else None."""
        t, _, b = self.ask(sb.T_POLL)
        if t != sb.T_START:
            return None
        idx, game, master, seed = struct.unpack(">BIBI", b[:10])
        return idx, game, master, seed, b[10:22].rstrip(b"\0").decode()

    def wait_start(self, secs=5):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            st = self.poll_start()
            if st:
                return st
            time.sleep(0.2)
        raise AssertionError("no START in %.0fs\n%s" % (secs, self.helper.log()))

    def ready(self, name, game=None):
        idx = self.poll()[1][name][0]
        return self.ask(sb.T_READY, bytes([idx]) + struct.pack(">I", game or self.game))

    def unready(self):
        return self.ask(sb.T_UNREADY, b"\xff")[0]

    def my_game(self, game, title):
        self.game, self.title = game, title
        return self.ask(sb.T_MY_GAME, struct.pack(">I", game) + bytes([len(title)]) + title)[0]

    def go(self, start):
        t, _, _ = self.ask(sb.T_GO, bytes([start[0]]) + struct.pack(">I", start[1]))
        return t

    def raw(self, data):
        self.s.sendall(data)

    def read_raw(self, n, secs=5):
        out, end = bytearray(), time.monotonic() + secs
        self.s.settimeout(0.2)
        try:
            while len(out) < n and time.monotonic() < end:
                try:
                    out += self.s.recv(65536)
                except socket.timeout:
                    pass
        finally:
            self.s.settimeout(3)
        return bytes(out)

    def reattach(self):
        """What the switchboard does after a game: 1.2 s quiet, 8 x A5, HELLO."""
        time.sleep(1.2)
        self.s.settimeout(0.1)
        try:
            while self.s.recv(65536):
                pass
        except (socket.timeout, OSError):
            pass
        self.s.settimeout(3)
        self.s.sendall(b"\xA5" * 8)
        self.dec = sb.Decoder()
        self.welcome = self.hello()

    def find(self, role):
        assert self.ask(sb.T_FIND, b"\0\0" + bytes([role]))[0] == sb.T_OK

    def drop(self, idx):
        return self.ask(sb.T_DROP, bytes([idx]))[0]

    def until(self, cond, secs, what):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            st = self.poll()
            if cond(*st):
                return st
            time.sleep(0.2)
        raise AssertionError("%s: not within %.0fs; last %r\n%s" % (what, secs, st, self.helper.log()))

    def close(self):
        self.s.close()


class E2E(unittest.TestCase):
    public_ip = None
    lobby = False               # the suites written before the lobby drive FIND themselves

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.mm, self.stun = Matchmaker(), Stun(self.public_ip)
        self.helpers, self.saturns = [], []

    def tearDown(self):
        for s in self.saturns:
            s.close()
        for h in self.helpers:          # every helper, even if one will not die (p.kill: SIGKILL, or on Windows,
            try:                        # which has no SIGKILL, TerminateProcess)
                if h.p.poll() is None:
                    h.p.kill()
                    h.p.wait(5)
            except Exception:
                pass
        self.mm.close()
        self.stun.close()
        if os.environ.get("KEEP_E2E"):
            print("logs in", self.dir)
        else:
            shutil.rmtree(self.dir)

    def player(self, tag, name, game=DIE_HARD, title=b"DIE HARD ARCADE", args=(), ver=3):
        args = list(args) + ([] if self.lobby else ["--lobby", "off"])
        h = HelperProc(tag, self.dir, self.mm, self.stun, name, args)
        self.helpers.append(h)
        s = Saturn(h, game, title, ver=ver)
        self.saturns.append(s)
        return h, s


class Group(E2E):
    def test_group_links_hangup_and_no_redial(self):
        ha, a = self.player("a", "ALICE")
        hb, b = self.player("b", "BOB", LAST_BRONX, b"LAST BRONX")
        hc, c = self.player("c", "CAROL")

        c.find(sb.ROLE_JOIN)                                # nobody waiting yet
        c.until(lambda f, r: f & sb.F_FIND_NONE and not r, 5, "C join with nobody waiting")

        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        fa, ra = a.until(lambda f, r: r.get("BOB", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "A sees BOB")
        fb, rb = b.until(lambda f, r: r.get("ALICE", (0, 0))[1] == sb.W_SWITCHBOARD, 5, "B sees ALICE")
        self.assertEqual((ra["BOB"][2], rb["ALICE"][2]), (LAST_BRONX, DIE_HARD))
        self.assertTrue(fa & sb.F_FIND_FOUND and fb & sb.F_FIND_FOUND, (fa, fb))
        t, _, tb = a.ask(sb.T_TITLE_Q, struct.pack(">I", LAST_BRONX))
        self.assertEqual(tb[4:], b"\x0aLAST BRONX")

        c.find(sb.ROLE_AUTO)                                # nobody waiting: C waits
        c.until(lambda f, r: f & sb.F_FINDING, 3, "C finding")
        time.sleep(1.5)
        a.find(sb.ROLE_JOIN)
        a.until(lambda f, r: "CAROL" in r and "BOB" in r, 10, "A holds BOB and CAROL")
        c.until(lambda f, r: sorted(r) == ["ALICE", "BOB"], 8, "C meets BOB through ALICE")
        b.until(lambda f, r: sorted(r) == ["ALICE", "CAROL"], 3, "B meets CAROL through ALICE")

        b.find(sb.ROLE_WAIT)                                # BOB waits again; ALICE joins: same pair
        time.sleep(1.5)
        a.find(sb.ROLE_JOIN)
        fa, ra = a.until(lambda f, r: f & sb.F_RESULTS, 10, "A find result")
        self.assertEqual(fa & sb.F_RESULTS, sb.F_FIND_KNOWN)
        self.assertEqual(sorted(ra), ["BOB", "CAROL"])
        fb, rb = b.until(lambda f, r: f & sb.F_RESULTS, 5, "B find result")
        self.assertEqual((fb & sb.F_RESULTS, sorted(rb)), (sb.F_FIND_KNOWN, ["ALICE", "CAROL"]))
        self.assertEqual(ha.log().count("linked to "), 2)      # BOB and CAROL, once each

        a.ask(sb.T_MY_GAME, struct.pack(">I", LAST_BRONX) + b"\x0aLAST BRONX")      # disc swap on A
        b.until(lambda f, r: r["ALICE"][2] == LAST_BRONX, 3, "B sees A's new game")
        a.close()                                            # A's local call drops
        b.until(lambda f, r: r["ALICE"][1] == sb.W_AWAY, 3, "B sees A away")
        a = Saturn(ha, LAST_BRONX, b"LAST BRONX")
        self.saturns.append(a)
        b.until(lambda f, r: r["ALICE"][1] == sb.W_SWITCHBOARD, 3, "B sees A back")
        self.assertEqual(sorted(a.poll()[1]), ["BOB", "CAROL"])

        self.assertEqual(b.drop(b.poll()[1]["ALICE"][0]), sb.T_OK)                # BOB hangs up on ALICE
        t0 = time.monotonic()
        a.until(lambda f, r: r["BOB"][1] == sb.W_GONE, 3, "A sees BOB hang up")
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertNotIn("ALICE", b.poll()[1])
        time.sleep(3.0)
        self.assertNotIn("ALICE", b.poll()[1])              # CAROL does not introduce them again

        hc.stop(signal.SIGTERM)                              # CAROL's helper stops cleanly: BYE, kept to relink
        a.until(lambda f, r: r["CAROL"][1] == sb.W_LOST, 3, "A sees CAROL's helper stop")

        log = [(q["action"], q["port"] if "port" in q else "") for q in self.mm.log]
        self.assertNotIn("timeout", [x[0] for x in log[:2]])
        self.assertEqual([q["gameID"] for q in self.mm.log], ["-1"] * len(self.mm.log))
        print("\nmatchmaker requests:", " ".join(x[0] for x in log))


class Games(E2E):
    """A picks Last Bronx on a MiSTer (mock MiSTer_cmd); B on a DreamPi sees the pick, then A on Last Bronx."""

    def test_pick_loads_on_the_mister_and_the_partner_sees_it(self):
        import test_games
        root = os.path.join(self.dir, "Saturn")
        test_games.make_disc(os.path.join(root, "netlink-tests", "SBLB"), "SBLB", LAST_BRONX)
        test_games.make_disc(os.path.join(root, "netlink-tests", "SBDH"), "SBDH", DIE_HARD)
        cmd = os.path.join(self.dir, "MiSTer_cmd")
        open(cmd, "w").close()
        ha, a = self.player("a", "ALICE", args=["--games", root, "--mister-cmd", cmd, "--mgl-dir", self.dir], ver=4)
        hb, b = self.player("b", "BOB", args=["--mister-cmd", os.path.join(self.dir, "none")], ver=4)
        caps = lambda s: struct.unpack(">I", s.welcome[1:5])[0]
        self.assertEqual((caps(a) & sb.CAP_LAUNCH, caps(b) & sb.CAP_LAUNCH), (sb.CAP_LAUNCH, 0))
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        b.until(lambda f, r: r.get("ALICE", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "B sees ALICE")

        for _ in range(20):
            t, _, body = a.ask(sb.T_GAMES_Q, b"\0")
            if not body[1] & sb.F_GAMES_BUSY:
                break
            time.sleep(0.1)
        self.assertEqual((body[2], body[4]), (2, 2))
        self.assertEqual(a.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
        b.until(lambda f, r: r["ALICE"][1:] == (sb.W_SWITCHING, LAST_BRONX), 3, "B sees ALICE picked LB")
        b.ver = 3                                           # a version 3 switchboard is not told
        b.welcome = b.hello()
        self.assertEqual(b.poll()[1]["ALICE"][1:], (sb.W_SWITCHBOARD, DIE_HARD))
        b.ver = 4
        b.welcome = b.hello()
        time.sleep(1.0)
        with open(cmd) as f:
            self.assertEqual(f.read(), "load_core %s\n" % os.path.join(self.dir, sb.MGL_NAME))
        with open(os.path.join(self.dir, sb.MGL_NAME)) as f:
            self.assertIn('path="%s"' % os.path.join(root, "netlink-tests", "SBLB", "SBLB.cue"), f.read())   # outside /media/fat

        a.close()                                           # the core reloads; the call may drop
        b.until(lambda f, r: r["ALICE"][1:] == (sb.W_SWITCHING, LAST_BRONX), 3, "still switching while away")
        a = Saturn(ha, LAST_BRONX, b"LAST BRONX", ver=4)    # the new disc's switchboard
        self.saturns.append(a)
        b.until(lambda f, r: r["ALICE"][1:] == (sb.W_SWITCHBOARD, LAST_BRONX), 3, "B sees ALICE on LB")

        self.assertEqual(b.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x00"))
        a.until(lambda f, r: r["BOB"][1:] == (sb.W_SWITCHING, LAST_BRONX), 3, "A sees BOB picked LB")
        b.close()
        b = Saturn(hb, LAST_BRONX, b"LAST BRONX", ver=4)    # BOB swapped the disc by hand
        self.saturns.append(b)
        a.until(lambda f, r: r["BOB"][1:] == (sb.W_SWITCHBOARD, LAST_BRONX), 3, "A sees BOB on LB")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "none")))


class Menu(E2E):
    """B is a Satiator menu's Online panel (HELLO game 0): A lists it as in a menu, then on the disc it picked."""

    def test_menu_then_pick_then_the_disc(self):
        ha, a = self.player("a", "ALICE", ver=4)
        hb, b = self.player("b", "BOB", 0, b"SATIATOR MENU", args=["--mister-cmd", os.path.join(self.dir, "none")],
                            ver=4)
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: r.get("BOB", (0, 0, 1))[1:] == (sb.W_SWITCHBOARD, 0), 10, "A sees BOB in the menu")
        self.assertIn("BOB in a menu 00000000 'SATIATOR MENU'", ha.log())
        self.assertEqual(b.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x00"))
        a.until(lambda f, r: r["BOB"][1:] == (sb.W_SWITCHING, LAST_BRONX), 3, "A sees BOB picked LB")
        b.close()                                           # the menu launches the disc, whose switchboard calls
        b = Saturn(hb, LAST_BRONX, b"LAST BRONX", ver=4)
        self.saturns.append(b)
        a.until(lambda f, r: r["BOB"][1:] == (sb.W_SWITCHBOARD, LAST_BRONX), 3, "A sees BOB on LB")
        self.assertIn("BOB in the switchboard 299ABC16 'LAST BRONX'", ha.log())


class FakeMain(threading.Thread):
    """MiSTer Main's MiSTer_cmd: after load_core it stops reading for busy_s, exits, and its successor makes a new
    FIFO restart_s later. Lines written to the old FIFO in between are lost, as on the device."""

    def __init__(self, path, busy_s, restart_s):
        super().__init__(daemon=True)
        self.path, self.busy_s, self.restart_s = path, busy_s, restart_s
        self.got, self.halt, self.gen = [], threading.Event(), 0
        self._open()

    def _open(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        os.mkfifo(self.path)
        self.fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        self.gen += 1

    def run(self):
        while not self.halt.is_set():
            try:
                data = os.read(self.fd, 4096).decode()
            except BlockingIOError:
                time.sleep(0.02)
                continue
            for line in data.splitlines():
                self.got.append((self.gen, line))
            if "load_core" in data:
                time.sleep(self.busy_s)
                os.close(self.fd)
                time.sleep(self.restart_s)
                self._open()
        os.close(self.fd)


class Launch(E2E):
    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs a FIFO")
    def test_a_load_waits_for_main_to_come_back(self):
        import test_games
        root = os.path.join(self.dir, "Saturn")
        test_games.make_disc(os.path.join(root, "netlink-tests", "SBLB"), "SBLB", LAST_BRONX)
        cmd = os.path.join(self.dir, "MiSTer_cmd")
        main = FakeMain(cmd, busy_s=2.0, restart_s=2.0)
        main.start()
        try:
            ha, a = self.player("a", "ALICE", args=["--games", root, "--mister-cmd", cmd, "--mgl-dir", self.dir],
                                ver=4)
            for _ in range(50):
                if not a.ask(sb.T_GAMES_Q, b"\0")[2][1] & sb.F_GAMES_BUSY:
                    break
                time.sleep(0.1)
            line = "load_core %s" % os.path.join(self.dir, sb.MGL_NAME)
            self.assertEqual(a.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
            time.sleep(1.0)                                 # the first load_core is in; Main is busy loading
            self.assertEqual(a.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
            end = time.monotonic() + sb.LOAD_SETTLE_S + 5     # a reused inode number waits out the settle time
            while len(main.got) < 2 and time.monotonic() < end:
                time.sleep(0.1)
        finally:
            main.halt.set()
            main.join(10)
        self.assertEqual([l for _, l in main.got], [line, line], ha.log())
        self.assertEqual([g for g, _ in main.got], [1, 2])   # the second went to the new FIFO
        self.assertIn("load_core waits: a core is still loading", ha.log())


class Loss(E2E):
    def test_loss_seen_at_fifteen_seconds(self):
        ha, a = self.player("a", "ALICE")
        hb, b = self.player("b", "BOB")
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: r.get("BOB", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "A sees BOB")
        time.sleep(3.0)
        hb.stop(signal.SIGKILL)                              # no BYE: only silence tells A
        t0 = time.monotonic()
        a.until(lambda f, r: r["BOB"][1] == sb.W_LOST, 20, "A sees BOB lost")
        dt = time.monotonic() - t0
        print("\nloss shown %.2fs after the kill" % dt)
        self.assertGreater(dt, sb.LOSS_S - 1.5)
        self.assertLess(dt, sb.LOSS_S + 1.0)
        self.assertIn("lost BOB", ha.log())


class SameNat(E2E):
    public_ip = "203.0.113.7"                               # both behind one NAT that does not hairpin

    def test_same_public_address_links_over_the_lan(self):
        ha, a = self.player("a", "ALICE")
        hb, b = self.player("b", "BOB")
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: "BOB" in r, 12, "A sees BOB")
        b.until(lambda f, r: "ALICE" in r, 5, "B sees ALICE")
        self.assertIn("via LAN broadcast", ha.log() + hb.log())


def game_bytes(seed, n):
    """Bytes a game might send, A5/7D/2B and +++ included."""
    r = random.Random(seed)
    out = bytearray(r.randrange(256) for _ in range(n))
    out[10:13] = b"+++"
    out[50:58] = b"\xA5" * 8
    return bytes(out)


class Play(E2E):
    def linked(self, game_b=DIE_HARD, title_b=b"DIE HARD ARCADE"):
        ha, a = self.player("a", "ALICE")
        hb, b = self.player("b", "BOB", game_b, title_b)
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: r.get("BOB", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "A sees BOB")
        b.until(lambda f, r: r.get("ALICE", (0, 0))[1] == sb.W_SWITCHBOARD, 5, "B sees ALICE")
        self.mm_after_link = len(self.mm.log)
        return ha, a, hb, b

    def start_both(self, a, b):
        self.assertEqual(a.ready("BOB")[0], sb.T_OK)
        time.sleep(1.5)
        self.assertIsNone(a.poll_start())                # nothing starts on one side's choice
        self.assertEqual(b.ready_flags["ALICE"] if b.poll() else None, (0, 1))
        self.assertEqual(b.ready("ALICE")[0], sb.T_OK)
        sa, sb_ = a.wait_start(), b.wait_start()
        self.assertEqual((sa[1], sb_[1]), (a.game, b.game))
        self.assertEqual(sa[2] + sb_[2], 1)              # one master
        self.assertEqual(sa[3], sb_[3])                  # one seed
        self.assertEqual((sa[4], sb_[4]), ("BOB", "ALICE"))
        self.assertEqual(a.go(sa), sb.T_GO_ACK)
        self.assertEqual(b.go(sb_), sb.T_GO_ACK)
        return sa, sb_

    def relay_round(self, a, b, seed):
        out_a, out_b = game_bytes(seed, 3000), game_bytes(seed + 1, 2000)
        for i in range(0, len(out_a), 200):
            a.raw(out_a[i:i + 200])
            time.sleep(0.01)
        b.raw(out_b)
        self.assertEqual(b.read_raw(len(out_a), secs=12), out_a)     # paced into the Saturn: 640 B/s
        self.assertEqual(a.read_raw(len(out_b), secs=12), out_b)
        return len(out_a), len(out_b)

    def test_start_relay_return_and_again(self):
        ha, a, hb, b = self.linked()
        for rnd in range(2):
            sa, sb_ = self.start_both(a, b)
            na, nb = self.relay_round(a, b, rnd * 10)
            a.reattach()                                 # A quits to its switchboard; B is still in the game
            self.assertEqual(a.patch_was(), DIE_HARD)
            b.raw(b"after A left")
            self.assertEqual(a.read_raw(1, secs=1.0), b"")
            b.reattach()
            self.assertEqual(b.patch_was(), DIE_HARD)
            fa, ra = a.until(lambda f, r: r["BOB"][1] == sb.W_SWITCHBOARD, 3, "A sees B back in the switchboard")
            self.assertEqual(a.ready_flags["BOB"], (0, 0))   # nothing carries over into the next round
            time.sleep(2.0)
            self.assertIsNone(a.poll_start())
            ta, tb = ha.relay_totals()[rnd], hb.relay_totals()[rnd]
            self.assertEqual((ta[0], tb[1] + tb[2]), (na, na))
            self.assertEqual((ta[1], tb[0]), (nb, nb + 12))     # B's 12 B after A left reached A's helper only
            self.assertEqual(ha.log().count("12 B arrived from the peer after it ended"), rnd + 1)
        self.assertEqual(len(self.mm.log), self.mm_after_link)     # no matchmaker after the first contact
        self.assertEqual(ha.log().count("linked to "), 1)
        print("\nrelay totals A %s B %s" % (ha.relay_totals(), hb.relay_totals()))

    def test_a_game_over_takes_both_misters_back_to_the_lobby_disc(self):
        import test_games
        root = os.path.join(self.dir, "Saturn")
        test_games.make_disc(os.path.join(root, "online", "SBDH"), "SBDH", DIE_HARD)
        test_games.make_lobby_disc(os.path.join(root, "online", "SBLOBBY"))
        cmd, mgl = {}, {}
        for tag in "ab":
            mgl[tag] = os.path.join(self.dir, "mgl-" + tag)
            os.mkdir(mgl[tag])
            cmd[tag] = os.path.join(mgl[tag], "MiSTer_cmd")
            open(cmd[tag], "w").close()
        args = lambda t: ["--games", root, "--mister-cmd", cmd[t], "--mgl-dir", mgl[t]]
        ha, a = self.player("a", "ALICE", args=args("a"))
        hb, b = self.player("b", "BOB", args=args("b"))
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: r.get("BOB", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "A sees BOB")
        b.until(lambda f, r: r.get("ALICE", (0, 0))[1] == sb.W_SWITCHBOARD, 5, "B sees ALICE")
        self.start_both(a, b)
        self.relay_round(a, b, 1)
        read = lambda t: Path(cmd[t]).read_text()
        time.sleep(sb.LOBBY_RETURN_S + 1)
        self.assertEqual((read("a"), read("b")), ("", ""))         # nothing while the game runs
        b.reattach()                                    # BOB quits to his switchboard; ALICE is still in the game
        time.sleep(sb.LOBBY_RETURN_S + 1.5)
        for t, h, why in (("b", hb, "re-attach"), ("a", ha, "BOB#\\d+\\([^)]*\\) left the game")):
            self.assertEqual(read(t), "load_core %s\n" % os.path.join(mgl[t], sb.MGL_NAME), t)
            with open(os.path.join(mgl[t], sb.MGL_NAME)) as f:
                self.assertIn('path="%s"' % os.path.join(root, "online", "SBLOBBY", "SBLOBBY.cue"), f.read())
            self.assertRegex(h.log(), r"game A007FED9 over \(%s\): back to the lobby disc" % why)

    def test_a_wrong_rate_reattach_try_in_relay_mode_reaches_the_partner(self):
        from wrongrate import rate_change
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        self.relay_round(a, b, 7)
        time.sleep(1.2)
        hello = b"\xA5" * 8 + sb.encode(sb.T_HELLO, 1, bytes([a.ver]) + struct.pack(">II", a.caps, a.game) +
                                        bytes([len(a.title)]) + a.title)
        junk = rate_change(hello * 4, 4, 8)
        a.raw(junk)
        leaked = b.read_raw(len(junk), secs=2.0)
        a.reattach()
        self.assertEqual(a.patch_was(), DIE_HARD)
        self.assertEqual(ha.log().count("re-attach (HELLO after"), 1)
        self.assertEqual(leaked, junk)          # the relay hold releases it: the partner's game gets the noise

    def test_game_bytes_after_a_silence_still_reach_the_peer(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        time.sleep(1.3)                                  # a loading screen: silent past the re-attach guard
        data = game_bytes(3, 150)                        # A5 runs but no HELLO: held at most 150 ms, then relayed
        t0 = time.monotonic()
        a.raw(data)
        self.assertEqual(b.read_raw(len(data)), data)
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertNotIn("re-attach (HELLO", ha.log())

    def test_relay_into_the_saturn_keeps_the_fifo_window(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        data = game_bytes(5, 400)
        a.raw(data)
        got, stamps, end = bytearray(), [], time.monotonic() + 5
        b.s.settimeout(0.2)
        while len(got) < len(data) and time.monotonic() < end:
            try:
                chunk = b.s.recv(65536)
            except socket.timeout:
                continue
            got += chunk
            stamps.append((time.monotonic(), len(chunk)))
        self.assertEqual(bytes(got), data)
        span = stamps[-1][0] - stamps[0][0]
        self.assertGreater(span, (len(data) / sb.LS_FIFO - 2) * sb.LS_FIFO_WIN_S)
        worst = max(sum(n for t2, n in stamps if t <= t2 < t + sb.LS_FIFO_WIN_S / 2) for t, _ in stamps)
        self.assertLessEqual(worst, 2 * sb.LS_FIFO)

    def test_go_resent_after_a_lost_ack_is_not_game_data(self):
        ha, a, hb, b = self.linked()
        sa, sb_ = self.start_both(a, b)
        a.seq = (a.seq - 1) & 0xFF                       # the same GO again, as sbc.c resends it
        self.assertEqual(a.go(sa), sb.T_GO_ACK)
        a.raw(b"real")
        self.assertEqual(b.read_raw(4), b"real")

    def test_cancel(self):
        ha, a, hb, b = self.linked()
        a.ready("BOB")
        b.until(lambda f, r: b.ready_flags["ALICE"] == (0, 1), 3, "B sees A ready")
        self.assertEqual(a.unready(), sb.T_OK)
        b.until(lambda f, r: b.ready_flags["ALICE"] == (0, 0), 3, "B sees A cancel")
        b.ready("ALICE")
        time.sleep(3.0)
        self.assertIsNone(a.poll_start())
        self.assertIsNone(b.poll_start())
        self.assertEqual(b.unready(), sb.T_OK)
        a.ready("BOB")                                   # ready again, then A's Saturn resets: the choice is gone
        b.until(lambda f, r: b.ready_flags["ALICE"] == (0, 1), 3, "B sees A ready again")
        a.reattach()
        b.until(lambda f, r: b.ready_flags["ALICE"] == (0, 0), 3, "B sees A's choice gone after its reset")
        b.ready("ALICE")
        time.sleep(3.0)
        self.assertIsNone(a.poll_start())
        self.assertNotIn("match with", ha.log() + hb.log())

    def test_mismatched_games(self):
        ha, a, hb, b = self.linked(LAST_BRONX, b"LAST BRONX")
        t, _, body = a.ready("BOB", LAST_BRONX)
        self.assertEqual((t, body[0]), (sb.T_ERROR, sb.E_OTHER_GAME))
        self.assertEqual(a.ready("BOB")[0], sb.T_OK)        # A: Die Hard with BOB
        self.assertEqual(b.ready("ALICE")[0], sb.T_OK)      # B: Last Bronx with ALICE
        time.sleep(3.0)
        self.assertIsNone(a.poll_start())
        self.assertIsNone(b.poll_start())
        self.assertEqual(b.my_game(DIE_HARD, b"DIE HARD ARCADE"), sb.T_OK)   # B swaps discs: its choice is gone
        time.sleep(2.0)
        self.assertIsNone(a.poll_start())
        self.assertEqual(b.ready("ALICE")[0], sb.T_OK)
        self.assertTrue(a.wait_start() and b.wait_start())

    def redial(self, h, s):
        """The game's own redial after carrier loss: a new call to the helper code, raw bytes, no HELLO. Returns once
        its helper has taken the call back (or 5 s): a held relay drops what the peer sends before that."""
        s.close()
        n = h.log().count("the game called back")
        g = Saturn(h, s.game, s.title, hello=False)
        self.saturns.append(g)
        end = time.monotonic() + 5.0
        while time.monotonic() < end and h.log().count("the game called back") == n:
            time.sleep(0.02)
        return g

    def test_game_redial_rejoins_the_same_peer(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        self.relay_round(a, b, 21)
        a.close()                                        # A's carrier drops mid-game
        self.assertTrue(b.hung_up(2.0), hb.log())        # B's helper drops B's call too, as one phone line would
        a2, b2 = self.redial(ha, a), self.redial(hb, b)   # master redials, slave re-waits: both reach their helper
        self.relay_round(a2, b2, 23)
        self.assertEqual(len(self.mm.log), self.mm_after_link)
        self.assertIn("the game called back", ha.log())
        self.assertIn("the game called back", hb.log())
        self.assertNotIn("re-attach", ha.log() + hb.log())
        a2.s.sendall(b"\xA5" * 8)                        # later the game exits to its switchboard on that call
        time.sleep(1.2)
        a2.dec = sb.Decoder()
        a2.welcome = a2.hello()
        self.assertEqual(a2.patch_was(), DIE_HARD)
        a2.until(lambda f, r: r["BOB"][1] == sb.W_WITH_ME, 2, "B still in the game")

    def test_switchboard_dialling_in_after_a_drop_re_attaches(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        a.close()
        self.assertTrue(b.hung_up(2.0))
        a2 = Saturn(ha, DIE_HARD, b"DIE HARD ARCADE")   # a reset instead: the switchboard dials and says HELLO
        self.saturns.append(a2)
        self.assertEqual(a2.patch_was(), DIE_HARD)
        a2.until(lambda f, r: r["BOB"][1] == sb.W_AWAY, 2, "B's held game ends: A left it")
        b2 = self.redial(hb, b)
        b2.raw(b"anyone?")
        self.assertEqual(a2.read_raw(1, secs=1.0), b"")   # a switchboard in control mode gets no game bytes

    def test_peer_frozen_mid_game_both_games_redial_and_rejoin(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        self.relay_round(a, b, 31)
        hb.p.send_signal(signal.SIGSTOP)                 # B's helper stops answering for longer than the loss time
        t0 = time.monotonic()
        self.assertTrue(a.hung_up(sb.LOSS_S + 3), ha.log())
        self.assertGreater(time.monotonic() - t0, sb.LOSS_S - 1.5)
        a2 = self.redial(ha, a)
        time.sleep(1.0)
        hb.p.send_signal(signal.SIGCONT)
        self.assertTrue(b.hung_up(3.0), hb.log())         # B hears of A's drop when it runs again
        b2 = self.redial(hb, b)
        self.relay_round(a2, b2, 33)
        self.assertEqual(len(self.mm.log), self.mm_after_link)
        self.assertEqual(ha.log().count("linked to "), 1)
        self.assertEqual(ha.log().count("held ("), 1)    # one redial per game for one silence
        self.assertEqual(hb.log().count("held ("), 1)

    def test_peer_lost_mid_game_then_relinked(self):
        ha, a, hb, b = self.linked()
        self.start_both(a, b)
        self.relay_round(a, b, 7)
        hb.stop(signal.SIGKILL)
        t0 = time.monotonic()
        a.raw(b"into the void")
        self.assertTrue(a.hung_up(sb.LOSS_S + 3), ha.log())   # carrier loss for A's game: it redials
        self.assertGreater(time.monotonic() - t0, sb.LOSS_S - 1.5)
        a2 = self.redial(ha, a)
        a2.raw(b"redialled")
        time.sleep(1.3)
        a2.s.sendall(b"\xA5" * 8)                        # A's game gave up on its partner
        a2.dec = sb.Decoder()
        a2.welcome = a2.hello()
        self.assertEqual(a2.patch_was(), DIE_HARD)
        a2.until(lambda f, r: r["BOB"][1] == sb.W_LOST, 2, "A shows BOB lost")
        hb.start()                                       # B's helper comes back with its identity
        b2 = Saturn(hb, DIE_HARD, b"DIE HARD ARCADE")
        self.saturns.append(b2)
        a2.until(lambda f, r: r["BOB"][1] == sb.W_SWITCHBOARD, 8, "A relinked to BOB")
        b2.until(lambda f, r: "ALICE" in r, 3, "B relinked to ALICE")
        self.assertEqual(len(self.mm.log), self.mm_after_link)
        self.assertIn("relinked to recent peer", ha.log() + hb.log())

    def test_the_game_goes_to_exactly_one(self):
        ha, a, hb, b = self.linked()
        hc, c = self.player("c", "CAROL")
        c.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        a.find(sb.ROLE_JOIN)
        a.until(lambda f, r: "CAROL" in r, 10, "A holds CAROL too")
        c.until(lambda f, r: "ALICE" in r, 5, "C holds ALICE")
        self.assertEqual(c.ready("ALICE")[0], sb.T_OK)
        self.assertEqual(a.ready("BOB")[0], sb.T_OK)
        self.assertEqual(b.ready("ALICE")[0], sb.T_OK)
        sa = a.wait_start()
        self.assertEqual(sa[4], "BOB")
        self.assertEqual(a.go(sa), sb.T_GO_ACK)
        b.go(b.wait_start())
        time.sleep(1.5)
        self.assertIsNone(c.poll_start())
        c.until(lambda f, r: r["ALICE"][1] == sb.W_WITH_OTHER, 3, "C sees ALICE playing with someone else")
        a.raw(b"for bob only")
        self.assertEqual(b.read_raw(12), b"for bob only")
        self.assertNotIn("match with", hc.log())


def distinct_hosts():
    """127.0.0.N addresses this host can bind (Linux: all of 127/8; macOS: only 127.0.0.1)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.2", 0))
        return True
    except OSError:
        return False


class LobbySaturn(Saturn):
    """A version 5 switchboard: pages STATE, says when it was touched, asks and answers."""

    def __init__(self, helper, game, title, keep=False):
        self.lock = threading.RLock()
        self.keep = None
        super().__init__(helper, game, title, ver=5)
        if keep:
            self.keep_polling()

    def ask(self, t, body=b""):
        with self.lock:
            return super().ask(t, body)

    def state(self, touched=True):
        """({name: (idx, where, game, mine, theirs)}, trailer), or (None, {"start": body}) if a START came."""
        rows, start, total, tr = {}, 0, 1, {}
        with self.lock:
            while start < total:
                t, _, b = self.ask(sb.T_POLL, bytes([start, 1 if touched else 0]))
                if t == sb.T_START:
                    return None, {"start": b}
                if t == 0x38:
                    return None, self.on_load(b)
                n = b[1]
                for i in range(n):
                    r = b[2 + 20 * i:22 + 20 * i]
                    rows[r[8:20].rstrip(b"\0").decode()] = (r[0], r[1], struct.unpack(">I", r[2:6])[0], r[6], r[7])
                o = 2 + 20 * n
                total = b[o]
                tr = dict(flags=b[0], total=total, lobby=b[o + 2], partner=b[o + 3],
                          want=struct.unpack(">I", b[o + 4:o + 8])[0], loading=b[o + 8], games_gen=b[o + 9])
                if n == 0:
                    break
                start += n
        return rows, tr

    def on_load(self, body):
        raise AssertionError("LOAD sent to a switchboard that does not load discs: %r" % body)

    def lobby_until(self, cond, secs, what):
        end, last = time.monotonic() + secs, None
        while time.monotonic() < end:
            last = self.state()
            if last[0] is not None and cond(*last):
                return last
            time.sleep(0.3)
        raise AssertionError("%s: not within %.0fs; last %r\n%s" % (what, secs, last, self.helper.log()[-3000:]))

    def req(self, t, body=b""):
        with self.lock:
            return self.ask(t, body)[0]

    def pending(self):
        """(game, partner name) from WELCOME's trailer, or None."""
        b = self.welcome
        at = 6 + b[5] + 4
        if len(b) < at + 5:
            return None
        return struct.unpack(">I", b[at:at + 4])[0], b[at + 5:at + 5 + b[at + 4]].decode()

    def keep_polling(self):
        """Stay present: the helper counts a Saturn silent for PRESENT_S as away."""
        def run():
            while self.keep:
                try:
                    with self.lock:
                        if self.keep:
                            self.state(touched=False)
                except (OSError, AssertionError, IndexError, struct.error):
                    return
                time.sleep(1.0)
        self.keep = threading.Thread(target=run, daemon=True)
        self.keep.start()

    def stop_polling(self):
        with self.lock:
            self.keep = None

    def close(self):
        self.keep = None
        super().close()


class MenuSaturn(LobbySaturn):
    """A Satiator menu's Online panel: game 0, caps 100 (it loads images itself), sends its own list; it answers a
    LOAD with LOADING, as the real one does before it mounts the image."""
    caps = 0x5F | 0x100

    def __init__(self, helper, games, keep=False):
        self.loads, self.games = [], games
        super().__init__(helper, 0, b"SATIATOR MENU", keep=keep)

    def send_list(self, gen=1):
        rows = [struct.pack(">I", g) + bytes([len(t)]) + t for g, t in self.games]
        for start in range(0, len(rows), 4):
            part = rows[start:start + 4]
            t, _, b = self.ask(0x19, bytes([gen, 0, len(rows), start, len(part)]) + b"".join(part))
            assert (t, b[1]) == (sb.T_OK, start + len(part)), (t, b)

    def on_load(self, body):
        game, why = struct.unpack(">IB", body[:5])
        self.loads.append((game, why, body))
        t, _, _ = self.ask(0x1A, struct.pack(">IB", game, 0))
        assert t == sb.T_OK
        return {"load": body}


class LobbyE2E(E2E):
    lobby = True

    def setUp(self):
        super().setUp()
        self.ports = [free_port(socket.SOCK_DGRAM) for _ in range(sb.MAX_PEERS + 2)]
        self.lan = ["--lan-ports", ",".join(map(str, self.ports))]

    def lplayer(self, tag, name, n, game=DIE_HARD, title=b"DIE HARD ARCADE", args=()):
        host = "127.0.0.%d" % (n + 2) if self.distinct else "127.0.0.1"
        h = HelperProc(tag, self.dir, self.mm, self.stun, name, list(args) + self.lan +
                       (["--udp-host", host] if self.distinct else []), udp=self.ports[n])
        h.host = host
        self.helpers.append(h)
        s = LobbySaturn(h, game, title, keep=True)
        self.saturns.append(s)
        return h, s

    def others(self, rows, me=None):
        return sorted(n for n, r in rows.items() if r[1] not in (sb.W_LOST, sb.W_GONE) and n != me)

    def group(self, n, **kw):
        out = []
        for i in range(n):
            out.append(self.lplayer("p%d" % i, "P%d" % i, i, **kw))
            time.sleep(1.0)
        names = ["P%d" % i for i in range(n)]
        for i, (h, s) in enumerate(out):
            s.lobby_until(lambda r, t: self.others(r) == sorted(set(names) - {"P%d" % i}), 60, "P%d sees all" % i)
        return out


class Lobby(LobbyE2E):
    distinct = False

    def test_six_players_one_lobby_off_and_the_hub_leaving(self):
        g = self.group(6)
        self.assertEqual({q["gameID"] for q in self.mm.log}, {"-1"})
        self.assertTrue({q["action"] for q in self.mm.log} <= {"match", "wait", "status", "timeout"})
        for h, s in g:
            self.assertNotIn("FIND", h.log())
        (h0, s0), (h1, s1) = g[0], g[1]
        s0.stop_polling()
        with s0.lock:                               # P0's Saturn resets: the call stays up, nothing is sent
            time.sleep(sb.PRESENT_S + 2)
            r, _ = s1.state()
            self.assertEqual(r["P0"][1], sb.W_AWAY)
        s0.keep_polling()
        s1.lobby_until(lambda r, t: r["P0"][1] == sb.W_SWITCHBOARD, 5, "P0 back in the menu")
        n = len(self.mm.log)
        h0.stop(signal.SIGTERM)                     # the first one in: every other link was made through it
        for h, s in g[1:]:
            s.lobby_until(lambda r, t: r["P0"][1] == sb.W_LOST, 5, "P0's helper stopped")
        time.sleep(3)
        names = {"P%d" % i for i in range(1, 6)}
        for i, (h, s) in enumerate(g[1:], 1):
            r, _ = s.state()
            self.assertEqual(set(self.others(r)) - {"P0"}, names - {"P%d" % i})
        if self.distinct:
            self.assertIn("timeout", [q["action"] for q in self.mm.log[n:] if q["client_ip"] == sb.ip12(h0.host)])

    def test_ask_decline_accept_and_one_pick_starts_both_with_no_menu(self):
        import test_games
        cmds = []
        for tag in "ab":
            root = os.path.join(self.dir, tag + "-games")
            test_games.make_disc(os.path.join(root, "SBLB"), "SBLB", LAST_BRONX, "LAST BRONX")
            test_games.make_disc(os.path.join(root, "SBDH"), "SBDH", DIE_HARD, "DIE HARD ARCADE")
            cmd = os.path.join(self.dir, tag + "-MiSTer_cmd")
            open(cmd, "w").close()
            cmds.append((root, cmd))
        args = lambda i: ["--games", cmds[i][0], "--mister-cmd", cmds[i][1], "--mgl-dir", os.path.dirname(cmds[i][0])
                          if False else cmds[i][0]]
        ha, a = self.lplayer("a", "ALICE", 0, args=args(0))
        time.sleep(1.0)
        hb, b = self.lplayer("b", "BOB", 1, args=args(1))
        ra, _ = a.lobby_until(lambda r, t: "BOB" in r, 30, "A sees B")
        b.lobby_until(lambda r, t: "ALICE" in r, 5, "B sees A")
        self.assertEqual(a.req(sb.T_ASK, bytes([ra["BOB"][0]])), sb.T_OK)
        rb, _ = b.lobby_until(lambda r, t: r["ALICE"][4] & sb.R_THEY_ASKED, 5, "B sees the ask")
        self.assertEqual(b.req(sb.T_ANSWER, bytes([rb["ALICE"][0], 0])), sb.T_OK)       # DECLINE
        a.lobby_until(lambda r, t: r["BOB"][4] & sb.R_DECLINED and not r["BOB"][3] & sb.R_ASKED, 5, "A declined")
        a.req(sb.T_ASK, bytes([ra["BOB"][0]]))
        rb, _ = b.lobby_until(lambda r, t: r["ALICE"][4] & sb.R_THEY_ASKED, 5, "B sees the second ask")
        self.assertEqual(b.req(sb.T_ANSWER, bytes([rb["ALICE"][0], 1])), sb.T_OK)       # ACCEPT
        a.lobby_until(lambda r, t: r["BOB"][3] & sb.R_PARTNER and t["partner"] == ra["BOB"][0], 5, "partners")
        end = time.monotonic() + 8
        while time.monotonic() < end:
            t, _, games = a.ask(sb.T_GAMES_Q, b"\0")
            rows, off = [], 5
            for _ in range(games[4]):
                rows.append(struct.unpack(">IB", games[off:off + 5]))
                off += 6 + games[off + 5]
            if {g for g, fl in rows if fl & sb.GAME_PLAYABLE} == {DIE_HARD, LAST_BRONX}:
                break
            time.sleep(0.5)
        self.assertEqual({g for g, fl in rows if fl & sb.GAME_PLAYABLE}, {DIE_HARD, LAST_BRONX})     # B's list came
        t, _, body = a.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))                    # one pick, on A
        self.assertEqual((t, body), (sb.T_OK, b"\x00\x01"))
        time.sleep(2.0)
        for root, cmd in cmds:                                                         # both systems load it
            with open(cmd) as f:
                self.assertIn("load_core", f.read())
        a.close()                                                                       # both cores reload
        b.close()
        time.sleep(3)
        a2 = LobbySaturn(ha, LAST_BRONX, b"LAST BRONX")
        b2 = LobbySaturn(hb, LAST_BRONX, b"LAST BRONX")
        self.saturns += [a2, b2]
        self.assertEqual((a2.pending(), b2.pending()), ((LAST_BRONX, "BOB"), (LAST_BRONX, "ALICE")))
        sa, sb_ = a2.wait_start(8), b2.wait_start(8)                                    # no READY from anyone
        self.assertEqual((sa[1], sb_[1], sa[3] == sb_[3], sa[2] + sb_[2]), (LAST_BRONX, LAST_BRONX, True, 1))
        self.assertEqual((a2.go(sa), b2.go(sb_)), (sb.T_GO_ACK, sb.T_GO_ACK))
        a2.raw(b"from alice")
        self.assertEqual(b2.read_raw(10), b"from alice")
        for h in (ha, hb):
            self.assertNotIn("READY for", h.log())
        a2.reattach()
        b2.reattach()
        self.assertEqual((a2.pending(), b2.pending()), (None, None))                    # the pick is used up
        time.sleep(2)
        self.assertEqual(a2.state()[1]["want"], 0)

    def test_an_old_switchboard_still_plays(self):
        ha, a = self.lplayer("a", "ALICE", 0)
        time.sleep(1.0)
        hb = HelperProc("b", self.dir, self.mm, self.stun, "OLDIE", self.lan + (["--udp-host", "127.0.0.9"] if
                                                                           self.distinct else []), udp=self.ports[1])
        self.helpers.append(hb)
        b = LobbySaturn.__new__(LobbySaturn)
        b.lock, b.keep = threading.RLock(), None
        Saturn.__init__(b, hb, DIE_HARD, b"DIE HARD ARCADE", ver=4)
        b.keep_polling = lambda: None
        self.saturns.append(b)
        stop = []

        def old_poll():
            while not stop:
                with b.lock:
                    try:
                        Saturn.poll(b)
                    except (OSError, IndexError):
                        return
                time.sleep(1.0)
        threading.Thread(target=old_poll, daemon=True).start()
        self.addCleanup(stop.append, 1)
        ra, _ = a.lobby_until(lambda r, t: "OLDIE" in r, 30, "A sees the old switchboard")
        b.until(lambda f, r: "ALICE" in r, 5, "the old switchboard sees A")
        self.assertEqual(b.ready("ALICE")[0], sb.T_OK)                                 # its READY is an ask
        a.lobby_until(lambda r, t: r["OLDIE"][4] & sb.R_THEY_ASKED, 5, "A sees it asked")
        a.req(sb.T_ASK, bytes([ra["OLDIE"][0]]))
        self.assertEqual(a.ask(sb.T_PICK, struct.pack(">I", DIE_HARD))[:2], (sb.T_OK, a.seq))
        stop.append(1)
        a.stop_polling()
        sa, sb_ = a.wait_start(8), b.wait_start(8)
        self.assertEqual(sa[3], sb_[3])

    def test_a_satiator_menu_gets_the_partners_pick_and_loads_it_itself(self):
        import test_games
        root = os.path.join(self.dir, "b-games")
        for stem, gid, title in (("SBLB", LAST_BRONX, "LAST BRONX"), ("SBDH", DIE_HARD, "DIE HARD ARCADE")):
            test_games.make_disc(os.path.join(root, stem), stem, gid, title)
        cmd = os.path.join(self.dir, "b-MiSTer_cmd")
        open(cmd, "w").close()
        h = HelperProc("a", self.dir, self.mm, self.stun, "MENU", self.lan + ["--mister-cmd", os.path.join(
            self.dir, "none")] + (["--udp-host", "127.0.0.2"] if self.distinct else []), udp=self.ports[0])
        h.host = "127.0.0.2" if self.distinct else "127.0.0.1"
        self.helpers.append(h)
        a = MenuSaturn(h, [(LAST_BRONX, b"LAST BRONX"), (DIE_HARD, b"DIE HARD ARCADE"), (0x5155, b"ONLY ON THE SD")])
        self.saturns.append(a)
        self.assertTrue(struct.unpack(">I", a.welcome[1:5])[0] & 0x80)
        a.send_list()
        a.keep_polling()
        time.sleep(1.0)
        hb, b = self.lplayer("b", "BOB", 1, args=["--games", root, "--mister-cmd", cmd, "--mgl-dir", root])
        ra, _ = a.lobby_until(lambda r, t: "BOB" in r, 30, "the menu sees BOB")
        rb, _ = b.lobby_until(lambda r, t: "MENU" in r, 5, "BOB sees the menu")
        self.assertEqual(rb["MENU"][1:3], (sb.W_SWITCHBOARD, 0))
        a.req(sb.T_ASK, bytes([ra["BOB"][0]]))
        rb, _ = b.lobby_until(lambda r, t: r["MENU"][4] & sb.R_THEY_ASKED, 5, "BOB sees the ask")
        b.req(sb.T_ANSWER, bytes([rb["MENU"][0], 1]))
        b.lobby_until(lambda r, t: t["partner"], 5, "partners")
        end = time.monotonic() + 8
        while time.monotonic() < end:                       # BOB's pair list is built from the menu's list
            fl = {g: f for g, f, _ in test_games.games_rows(b.ask(sb.T_GAMES_Q, b"\0")[2])}
            if fl.get(0x5155) == sb.GAME_THEIRS:
                break
            time.sleep(0.5)
        self.assertEqual((fl.get(0x5155), fl.get(LAST_BRONX, 0) & sb.GAME_PLAYABLE), (sb.GAME_THEIRS, sb.GAME_PLAYABLE))
        self.assertEqual(b.ask(sb.T_PICK, struct.pack(">I", LAST_BRONX))[::2], (sb.T_OK, b"\x00\x01"))
        b.stop_polling()
        end = time.monotonic() + 5
        while not a.loads and time.monotonic() < end:       # no key press on the menu
            time.sleep(0.2)
        self.assertEqual(a.loads[:1], [(LAST_BRONX, 2, struct.pack(">IB", LAST_BRONX, 2) + b"\x0aLAST BRONX\x03BOB")])
        b2 = LobbySaturn(hb, LAST_BRONX, b"LAST BRONX", keep=True)       # BOB's MiSTer core came back on LB
        self.saturns.append(b2)
        b2.lobby_until(lambda r, t: r["MENU"][1:3] == (sb.W_LOADING, LAST_BRONX), 5, "BOB sees the menu LOADING")
        a.close()                                           # the menu boots the image: its switchboard re-attaches
        b.close()
        a2 = LobbySaturn(h, LAST_BRONX, b"LAST BRONX")
        self.saturns.append(a2)
        self.assertEqual(a2.pending(), (LAST_BRONX, "BOB"))
        b2.stop_polling()
        sa, sb_ = a2.wait_start(8), b2.wait_start(8)
        self.assertEqual((sa[1], sb_[1], sa[3] == sb_[3], sa[2] + sb_[2]), (LAST_BRONX, LAST_BRONX, True, 1))
        self.assertIn("MY_GAMES: 3 games from the Saturn", h.log())
        self.assertFalse(os.path.exists(os.path.join(self.dir, "none")))

    def test_twenty_links(self):
        g = [self.lplayer("p%02d" % i, "P%02d" % i, i) for i in range(sb.MAX_PEERS + 1)]
        for h, s in g:
            s.keep_polling()
        names = {"P%02d" % i for i in range(sb.MAX_PEERS + 1)}
        end = time.monotonic() + 120
        while time.monotonic() < end:
            done = [set(self.others(s.state()[0])) == names - {"P%02d" % i} for i, (h, s) in enumerate(g)]
            if all(done):
                break
            time.sleep(2)
        self.assertTrue(all(done), done)
        r, t = g[0][1].state()
        self.assertEqual((t["total"], t["lobby"]), (sb.MAX_PEERS, sb.LB_FULL))


@unittest.skipUnless(distinct_hosts(), "needs 127.0.0.N (Linux; run helper/tests/py37.sh)")
class LobbyDistinct(Lobby):
    """The same, each helper on its own address: one matchmaker entry each, no household."""
    distinct = True


class Restart(E2E):
    def test_restarted_helper_keeps_its_links(self):
        ha, a = self.player("a", "ALICE")
        hb, b = self.player("b", "BOB")
        a.find(sb.ROLE_WAIT)
        time.sleep(1.0)
        b.find(sb.ROLE_JOIN)
        a.until(lambda f, r: r.get("BOB", (0, 0))[1] == sb.W_SWITCHBOARD, 10, "A sees BOB")
        n = len(self.mm.log)
        hid = re.search(r"id ([0-9a-f]{16})", hb.log()).group(1)
        hb.stop(signal.SIGTERM)
        a.until(lambda f, r: r["BOB"][1] == sb.W_LOST, 3, "A shows BOB's helper stopped")
        hb.start()
        b2 = Saturn(hb, DIE_HARD, b"DIE HARD ARCADE")
        self.saturns.append(b2)
        a.until(lambda f, r: r["BOB"][1] == sb.W_SWITCHBOARD, 8, "A relinked")
        b2.until(lambda f, r: r.get("ALICE", (0, 0))[1] == sb.W_SWITCHBOARD, 3, "B relinked")
        self.assertEqual(re.findall(r"links on UDP \d+ id ([0-9a-f]{16})", hb.log()), [hid, hid])
        self.assertEqual(len(self.mm.log), n)
        self.assertEqual(len(a.poll()[1]), 1)


class Room(unittest.TestCase):
    """The default room is one the server takes and no Saturn dial string (#0xx#, #1xx#) can reach."""

    def test_default_room(self):
        self.assertIsNone(re.fullmatch(r"\d\d", sb.DEFAULT_ROOM))
        mm = Matchmaker()
        try:
            m = sb.HttpMatchmaker(mm.url)
            self.assertFalse(m.wait("9999", "10.0.0.60", 20011))
            self.assertTrue(m.wait(sb.DEFAULT_ROOM, "10.0.0.60", 20011))
            self.assertEqual(m.match(sb.DEFAULT_ROOM, "10.0.0.22", 20012), ("10.0.0.60", 20011))
            self.assertEqual(m.status(sb.DEFAULT_ROOM, "10.0.0.60"), ("10.0.0.22", 20012))
        finally:
            mm.close()


class NetlinkPath(unittest.TestCase):
    """The default matchmaker client: the installed netlink.py's own request code."""

    def test_netlink_py_requests(self):
        if not os.path.isfile(os.path.join(NETLINK_VENDOR, "netlink.py")):
            self.skipTest("no netlink.py at %s" % NETLINK_VENDOR)
        mm = Matchmaker()
        code = """
import sys, requests
sys.path.insert(0, %r)
import sbhelper
real = requests.get
requests.get = lambda url, *a, **k: real(url.replace("https://saturn.dreampipe.net/match_service.php", %r), *a, **k)
m = sbhelper.NetlinkMatchmaker(%r)
print(m.wait("-1", "10.0.0.60", 20011), m.status("-1", "10.0.0.60"))
print(m.match("-1", "10.0.0.22", 20012), m.status("-1", "10.0.0.60"), m.match("-1", "10.0.0.22", 20012))
m.timeout("-1", "10.0.0.22")
""" % (os.path.dirname(SUT), mm.url, NETLINK_VENDOR)
        try:
            env = dict(os.environ, PYTHONPATH=os.path.join(NETLINK_VENDOR, "pylib"), PYTHONDONTWRITEBYTECODE="1")
            out = subprocess.run([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=60).stdout.decode()
        finally:
            mm.close()
        lines = [l for l in out.splitlines() if l.startswith(("True", "("))]
        self.assertEqual(lines, ["True None", "('10.0.0.60', 20011) ('10.0.0.22', 20012) None"], out)
        self.assertEqual([q["action"] for q in mm.log], ["wait", "status", "match", "status", "match", "timeout"])
        self.assertEqual(mm.log[0]["client_ip"], "010000000060")


if __name__ == "__main__":
    unittest.main()
