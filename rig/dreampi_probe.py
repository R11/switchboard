#!/usr/bin/env python3
"""A scripted Saturn on a DreamPi: calls the installed helper, names itself, says its game, finds players,
and prints the switchboard's player list until it sees WANT (or the time runs out).

  python3 dreampi_probe.py NAME [--want MISTERNAME] [--secs 180] [--find auto|wait|join|none] [--via tcp|netlink]

--via tcp: straight to the helper's port, as the transparent handler's socket would.
--via netlink: dial CODE through upstream netlink.py itself (Python 2, as dreampi runs it): its own config
parser and check_number route the digits, and its transparent relay pipes a pty standing in for the modem
line. Only the DTMF capture and ATA answer are skipped; the live config file is read, never written."""

import argparse
import importlib.util
import os
import pty
import select
import socket
import struct
import subprocess
import sys
import time
import tty

GAMES = {"dh": (0xA007FED9, b"DIE HARD ARCADE"), "lb": (0x299ABC16, b"LAST BRONX")}
WHERE = {0: "connecting", 1: "switchboard", 2: "with me", 3: "with other", 4: "away", 5: "lost", 6: "gone",
         7: "switching"}

NETLINK_RELAY = r"""
import logging, sys
sys.path.insert(0, sys.argv[1])
import requests
def offline(*a, **k):
    raise requests.exceptions.RequestException("probe: config download skipped")
requests.get = offline                  # read_config then only reads the live file, never rewrites it
import new, serial, netlink
nl = new.instance(netlink.Netlink)     # an old-style class under Python 2; skip __init__'s serial and modem setup
nl.logger = logging.getLogger("dreampi")
h = logging.StreamHandler(sys.stdout)
h.setFormatter(logging.Formatter("%(asctime)s netlink.py %(message)s"))
nl.logger.addHandler(h)
nl.logger.setLevel(logging.INFO)
nl.osName, nl.servers, nl.mode = nl.get_platform(), {}, "idle"
nl.usb_serial_port, nl.usb_baud, nl.usb_timeout, nl.dcnet, nl.dcnet_path = None, 115200, 0.1, False, "/nonexistent"
nl.read_config()
r = nl.check_number(sys.argv[2])
nl.logger.info("check_number(%r) -> %r, route %r", sys.argv[2], r, nl.servers.get(sys.argv[2]))
if r["client"] != "netlink_server":
    sys.exit(3)
ser = serial.Serial(sys.argv[3], 115200, timeout=0.05)
nl.netlink_server(ser)
nl.logger.info("relay ended")
"""


class Line:
    def __init__(self, a):
        self.proc = None
        if a.via == "tcp":
            self.s = socket.create_connection(("127.0.0.1", a.port), timeout=5)
            self.fd = self.s.fileno()
            return
        master, slave = pty.openpty()
        tty.setraw(master)
        self.s, self.fd = None, master
        self.proc = subprocess.Popen(["python2", "-B", "-c", NETLINK_RELAY, a.dreampi, a.code, os.ttyname(slave)],
                                     stdout=sys.stdout, stderr=subprocess.STDOUT)
        time.sleep(3)
        if self.proc.poll() is not None:
            raise SystemExit("netlink.py did not route %s (exit %s)" % (a.code, self.proc.returncode))

    def send(self, data):
        if self.s:
            self.s.sendall(data)
        else:
            os.write(self.fd, data)

    def recv(self, secs):
        r, _, _ = select.select([self.fd], [], [], secs)
        if not r:
            return b""
        data = self.s.recv(4096) if self.s else os.read(self.fd, 4096)
        if not data:
            raise SystemExit("the call ended")
        return data

    def close(self):
        if self.s:
            self.s.close()
            return
        self.send(b"+++")           # what a Saturn's modem hang-up looks like to the relay
        time.sleep(1.2)
        self.send(b"ATH0\r")
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        os.close(self.fd)


class Saturn:
    def __init__(self, sb, line):
        self.sb, self.line, self.seq, self.dec = sb, line, 0, sb.Decoder()

    def ask(self, t, body=b""):
        self.seq = (self.seq + 1) & 0xFF
        self.line.send(self.sb.encode(t, self.seq, body))
        end = time.monotonic() + 5
        while time.monotonic() < end:
            for f in self.dec.feed(self.line.recv(0.5)):
                if f[1] == self.seq:
                    return f
        raise SystemExit("no answer to frame type %02X" % t)

    def poll(self):
        t, _, b = self.ask(self.sb.T_POLL)
        if t != self.sb.T_STATE:
            return t, {}
        rows = {}
        for i in range(b[1]):
            r = b[2 + 20 * i:22 + 20 * i]
            rows[r[8:20].rstrip(b"\0").decode()] = (WHERE.get(r[1], r[1]), "%08X" % struct.unpack(">I", r[2:6])[0])
        return b[0], rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--want", default="")
    ap.add_argument("--secs", type=float, default=180)
    ap.add_argument("--hold", type=float, default=0, help="stay in the switchboard this long after WANT appears")
    ap.add_argument("--find", choices=["auto", "wait", "join", "none"], default="auto")
    ap.add_argument("--game", choices=sorted(GAMES), default="dh")
    ap.add_argument("--via", choices=["tcp", "netlink"], default="tcp")
    ap.add_argument("--port", type=int, default=20011)
    ap.add_argument("--code", default="7926")
    ap.add_argument("--dreampi", default="/home/pi/dreampi")
    ap.add_argument("--helper", default="/home/pi/sbhelper/sbhelper.py", help="sbhelper.py, for its framing")
    a = ap.parse_args()
    spec = importlib.util.spec_from_file_location("sbhelper", a.helper)
    sb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sb)

    line = Line(a)
    try:
        sat = Saturn(sb, line)
        game, title = GAMES[a.game]
        t, _, b = sat.ask(sb.T_HELLO, bytes([sb.VERSION]) + struct.pack(">II", 0x1F, game) + bytes([len(title)]) + title)
        print("HELLO -> %s %r" % ("WELCOME" if t == sb.T_WELCOME else "%02X" % t, b), flush=True)
        name = a.name.upper().encode()
        print("SET_NAME %s -> %02X" % (a.name, sat.ask(sb.T_SET_NAME, bytes([len(name)]) + name)[0]), flush=True)
        print("MY_GAME %s -> %02X" % (title.decode(), sat.ask(sb.T_MY_GAME, struct.pack(">I", game) +
                                                              bytes([len(title)]) + title)[0]), flush=True)
        if a.find != "none":
            role = {"auto": sb.ROLE_AUTO, "wait": sb.ROLE_WAIT, "join": sb.ROLE_JOIN}[a.find]
            print("FIND %s -> %02X" % (a.find, sat.ask(sb.T_FIND, b"\0\0" + bytes([role]))[0]), flush=True)
        last, end, seen = None, time.monotonic() + a.secs, None
        while time.monotonic() < end:
            flags, rows = sat.poll()
            if (flags, rows) != last:
                print("%s STATE flags %02X %s" % (time.strftime("%H:%M:%S"), flags, rows or "(nobody)"), flush=True)
                last = (flags, rows)
            if a.want and a.want.upper() in rows and seen is None:
                seen = time.monotonic()
                print("found %s" % a.want.upper(), flush=True)
            if seen is not None and time.monotonic() - seen >= a.hold:
                return 0
            time.sleep(1)
        return 0 if not a.want else 1
    finally:
        line.close()


if __name__ == "__main__":
    sys.exit(main())
