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

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)
NETLINK_VENDOR = os.environ.get("NETLINK_VENDOR", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/"
                                                  "bridge/vendor")

DIE_HARD, LAST_BRONX = 0xA007FED9, 0x299ABC16


class Matchmaker:
    """saturn.dreampipe.net/match_service.php as netlink.py's client code uses it."""

    def __init__(self, bind=("127.0.0.1", 0)):
        self.waiting, self.matched, self.log = {}, {}, []
        mm = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                mm.log.append(q)
                act, gid, body = q.get("action"), q.get("gameID"), {}
                if act == "wait":
                    mm.waiting[gid] = (q["client_ip"], q["port"])
                elif act == "status":
                    body = {"status": "matched", "opponent ip_address": mm.matched.pop(gid)} \
                        if gid in mm.matched else {"status": "waiting"}
                elif act == "match":
                    if gid in mm.waiting:
                        mm.matched[gid] = (q["client_ip"], q["port"])
                        body = {"status": "found opponent", "opponent ip_address": mm.waiting.pop(gid)}
                    else:
                        body = {"status": "no opponent"}
                elif act == "timeout":
                    mm.waiting.pop(gid, None)
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.srv = socketserver.ThreadingTCPServer(bind, H)
        self.url = "http://%s:%d/match_service.php" % (bind[0], self.srv.server_address[1])
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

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
    def __init__(self, tag, d, mm, stun, name):
        self.tag = tag
        self.port, self.udp = free_port(), free_port(socket.SOCK_DGRAM)
        self.pf = os.path.join(d, tag + ".txt")
        with open(self.pf, "w") as f:
            f.write(name + "\n")
        self.log_path = os.path.join(d, tag + ".log")
        env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(self.port), SBHELPER_PLAYER_FILE=self.pf,
                   SBHELPER_UDP_PORT=str(self.udp), PYTHONDONTWRITEBYTECODE="1")
        with open(self.log_path, "w") as out:
            self.p = subprocess.Popen([sys.executable, SUT, "--matchmaker", mm.url, "--stun",
                                       "127.0.0.1:%d" % stun.port, "--room", "79"], env=env, stdout=out,
                                      stderr=subprocess.STDOUT)

    def log(self):
        with open(self.log_path) as f:
            return f.read()

    def stop(self, sig=signal.SIGTERM):
        if self.p.poll() is None:
            self.p.send_signal(sig)
            self.p.wait(5)


class Saturn:
    """The switchboard's side of the local call, as frames."""

    def __init__(self, helper, game, title):
        self.helper, self.seq = helper, 0
        for _ in range(100):
            try:
                self.s = socket.create_connection(("127.0.0.1", helper.port), timeout=3)
                break
            except OSError:
                time.sleep(0.05)
        self.dec = sb.Decoder()
        t, _, body = self.ask(sb.T_HELLO, bytes([1]) + struct.pack(">II", 7, game) + bytes([len(title)]) + title)
        assert t == sb.T_WELCOME, t

    def ask(self, t, body=b""):
        self.seq = (self.seq + 1) & 0xFF
        self.s.sendall(sb.encode(t, self.seq, body))
        while True:
            for f in self.dec.feed(self.s.recv(4096)):
                if f[1] == self.seq:
                    return f

    def poll(self):
        _, _, b = self.ask(sb.T_POLL)
        rows = {}
        for i in range(b[1]):
            r = b[2 + 20 * i:22 + 20 * i]
            rows[r[8:20].rstrip(b"\0").decode()] = (r[0], r[1], struct.unpack(">I", r[2:6])[0])
        return b[0], rows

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

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.mm, self.stun = Matchmaker(), Stun(self.public_ip)
        self.helpers, self.saturns = [], []

    def tearDown(self):
        for s in self.saturns:
            s.close()
        for h in self.helpers:
            h.stop(signal.SIGKILL)
        self.mm.close()
        self.stun.close()
        if os.environ.get("KEEP_E2E"):
            print("logs in", self.dir)
        else:
            shutil.rmtree(self.dir)

    def player(self, tag, name, game=DIE_HARD, title=b"DIE HARD ARCADE"):
        h = HelperProc(tag, self.dir, self.mm, self.stun, name)
        self.helpers.append(h)
        s = Saturn(h, game, title)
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
        c.until(lambda f, r: list(r) == ["ALICE"], 5, "C sees only ALICE")
        self.assertEqual(list(b.poll()[1]), ["ALICE"])     # introductions are phase 5

        b.find(sb.ROLE_WAIT)                                # BOB waits again; ALICE joins: same pair
        time.sleep(1.5)
        a.find(sb.ROLE_JOIN)
        fa, ra = a.until(lambda f, r: f & sb.F_RESULTS, 10, "A find result")
        self.assertEqual(fa & sb.F_RESULTS, sb.F_FIND_KNOWN)
        self.assertEqual(sorted(ra), ["BOB", "CAROL"])
        fb, rb = b.until(lambda f, r: f & sb.F_RESULTS, 5, "B find result")
        self.assertEqual((fb & sb.F_RESULTS, list(rb)), (sb.F_FIND_KNOWN, ["ALICE"]))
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
        self.assertEqual(b.poll()[1], {})

        hc.stop(signal.SIGTERM)                              # CAROL's helper stops cleanly: BYE
        a.until(lambda f, r: r["CAROL"][1] == sb.W_GONE, 3, "A sees CAROL's helper stop")

        log = [(q["action"], q["port"] if "port" in q else "") for q in self.mm.log]
        self.assertNotIn("timeout", [x[0] for x in log[:2]])
        self.assertEqual([q["gameID"] for q in self.mm.log], ["79"] * len(self.mm.log))
        print("\nmatchmaker requests:", " ".join(x[0] for x in log))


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
print(m.wait("79", "10.0.0.60", 20011), m.status("79", "10.0.0.60"))
print(m.match("79", "10.0.0.22", 20012), m.status("79", "10.0.0.60"), m.match("79", "10.0.0.22", 20012))
m.timeout("79", "10.0.0.22")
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
