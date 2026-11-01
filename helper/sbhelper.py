#!/usr/bin/env python3
"""
sbhelper: the switchboard's helper (notes/design.md). Listens where the dial code's transparent
route points, speaks the Saturn's control channel, and holds UDP links to peer helpers.
Phase 3: name, game, peer links, ready/start and the relay of one game to one peer.
Phase 5: a game that redials (carrier loss) reaches this helper and rejoins the same relay.

Environment (the daemon's launch contract): SBHELPER_HOST, SBHELPER_PORT, SBHELPER_PLAYER_FILE,
SBHELPER_NETLINK (directory holding netlink.py, for the matchmaker calls), SBHELPER_UDP_PORT,
SBHELPER_STATE_FILE (identity and recent peers; default beside the player file).
Python 3.5+, stdlib only (netlink.py brings its own imports).
"""

import argparse
import collections
import json
import logging
import os
import queue
import random
import re
import selectors
import signal
import socket
import struct
import sys
import threading
import time
import types

VERSION = 3
MIN_SATURN_VERSION = 1
CAP_NAME = 0x01
CAP_GAME = 0x02
CAP_PEERS = 0x04
CAP_PLAY = 0x08
CAPS = CAP_NAME | CAP_GAME | CAP_PEERS | CAP_PLAY

SYNC = 0xA5
ESC = 0x7D
PLUS = 0x2B
STUFFED = (SYNC, ESC, PLUS)
MIN_LEN = 2         # LEN covers TYPE..BODY
MAX_LEN = 128

T_HELLO, T_WELCOME, T_BYE = 0x01, 0x02, 0x03
T_SET_NAME, T_MY_GAME, T_POLL, T_STATE, T_TITLE_Q, T_TITLE = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15
T_FIND, T_CANCEL_FIND, T_DROP = 0x20, 0x21, 0x22
T_READY, T_UNREADY, T_START, T_GO, T_GO_ACK = 0x30, 0x31, 0x32, 0x33, 0x34
T_OK, T_ERROR = 0x7E, 0x7F

E_VERSION, E_BAD_NAME, E_NEED_HELLO, E_BAD_BODY, E_STORE, E_NO_PEER, E_NO_LINKS, E_FULL = 1, 2, 3, 4, 5, 6, 7, 8
E_OTHER_GAME, E_BUSY, E_NO_MATCH = 9, 10, 11

# STATE flags: a find in progress, and how the last one ended
F_FINDING, F_ROOM_BUSY, F_FIND_NONE, F_FIND_ERROR, F_FIND_KNOWN, F_FIND_FOUND = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
F_RESULTS = F_FIND_NONE | F_FIND_ERROR | F_FIND_KNOWN | F_FIND_FOUND

# where a peer is (STATE and INFO); INFO carries W_PLAYING plus the partner's helper id
W_CONNECTING, W_SWITCHBOARD, W_WITH_ME, W_WITH_OTHER, W_AWAY, W_LOST, W_GONE = 0, 1, 2, 3, 4, 5, 6
W_PLAYING = W_WITH_ME

ROLE_WAIT, ROLE_JOIN, ROLE_AUTO, ROLE_DIRECT = 0, 1, 2, 3

DGRAM = b"SBL1"
D_HELLO, D_INFO, D_INTRO, D_GO, D_BYE, D_DATA, D_HANGUP = 1, 2, 3, 4, 5, 6, 7
HELLO_REPLY = 0x01
GO_REPLY = 0x01
BYE_HANGUP, BYE_STOPPING = 0, 1     # stopping: the helper means to come back, so keep it as a recent peer
NO_HID = bytes(8)

DEFAULT_UDP_PORT = 20011
DEFAULT_ROOM = "79"         # provisional; must stay a room no stock game waits on
DEFAULT_STUN = ("stun.l.google.com", 19302)
INFO_S = 1.0
LOSS_S = 15.0
HELLO_S = 0.5
CANDIDATE_S = 10.0
FIND_S = 120.0
STUN_S = 5.0
LOST_KEEP_S = 60.0
GONE_KEEP_S = 30.0
MAX_PEERS = 6               # STATE holds 6 x 20 bytes
STUN_MAGIC = 0x2112A442
GO_RESEND_S = 0.5
DATA_CHUNK = 240            # 5 x (6 + 240) + 4 stays under one 1472-byte UDP payload
DATA_HISTORY = 5            # upstream's: each datagram resends the last 5 payloads, and goes twice
EARLY_MAX = 4096            # peer bytes held for our Saturn between START and its GO
DONE_KEEP = 4
REATTACH_QUIET_S = 1.0      # design 2: HELLO after this much Saturn silence may be a re-attach
HOLD_S = 0.15
HOLD_MAX = 192
GO_RETRY_S = 3.0
HELD_S = 150.0              # the H2H library redials for up to two minutes
RECENT_S = 3600.0           # a peer linked this recently is relinked without the matchmaker
RECENT_MAX = 16
RELINK_FAST_S, RELINK_SLOW_S, RELINK_FAST_FOR = 2.0, 10.0, 60.0
SAVE_S = 30.0

NAME_RE = re.compile(r"[A-Z0-9 .!?_-]{1,12}")   # same rule as the daemon's front_door.Session
TITLE_MAX = 24

log = logging.getLogger("sbhelper")


def crc16(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection."""
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def encode(ftype, seq, body=b""):
    raw = bytes([len(body) + 2, ftype, seq & 0xFF]) + bytes(body)
    if not MIN_LEN <= raw[0] <= MAX_LEN:
        raise ValueError("body too long")
    c = crc16(raw)
    out = bytearray([SYNC])
    for b in raw + bytes([c >> 8, c & 0xFF]):
        if b in STUFFED:
            out += bytes([ESC, b ^ 0x20])
        else:
            out.append(b)
    return bytes(out)


class Decoder:
    """Stream to frames. A5 starts a frame anywhere; a raw 2B or a bad escape ends one."""

    def __init__(self):
        self.buf = None
        self.esc = False
        self.plus_run = 0
        self.stats = dict(frames=0, bad_crc=0, bad_len=0, aborted=0, garbage=0, escapes=0)

    def _abort(self):
        self.stats["aborted"] += 1
        self.buf = None
        self.esc = False

    def feed(self, data):
        out = []
        for b in data:
            if b == SYNC:
                if self.buf:
                    self._abort()
                self.buf = bytearray()
                self.esc = False
                self.plus_run = 0
                continue
            if self.buf is None:
                self.stats["garbage"] += 1
                self.plus_run = self.plus_run + 1 if b == PLUS else 0
                if self.plus_run == 3:
                    self.stats["escapes"] += 1
                    log.info("+++ from the Saturn (a hang-up follows)")
                continue
            if b == PLUS:
                self._abort()
                self.plus_run = 1
                continue
            if self.esc:
                self.esc = False
                b ^= 0x20
                if b not in STUFFED:
                    self._abort()
                    continue
            elif b == ESC:
                self.esc = True
                continue
            self.buf.append(b)
            if len(self.buf) == 1 and not MIN_LEN <= b <= MAX_LEN:
                self.stats["bad_len"] += 1
                self.buf = None
                continue
            if len(self.buf) == self.buf[0] + 3:
                raw, self.buf = bytes(self.buf), None
                if crc16(raw[:-2]) != (raw[-2] << 8 | raw[-1]):
                    self.stats["bad_crc"] += 1
                    continue
                self.stats["frames"] += 1
                out.append((raw[1], raw[2], raw[3:-2]))
        return out


def _lenstr(body, off, limit):
    """(bytes, next offset) for a len+bytes field, or (None, off) if it does not fit."""
    if off >= len(body) or body[off] > limit or off + 1 + body[off] > len(body):
        return None, off
    n = body[off]
    return bytes(body[off + 1:off + 1 + n]), off + 1 + n


def _pack_str(s, limit):
    b = s.encode("ascii", "replace")[:limit]
    return bytes([len(b)]) + b


def _ascii(raw):
    return raw.decode("ascii", "replace")


def ip12(ip):
    """The matchmaker's address form: 10.0.0.22 -> 010000000022."""
    return "".join(x.zfill(3) for x in ip.split("."))


def ip_from12(s):
    return ".".join(str(int(s[i:i + 3])) for i in range(0, 12, 3))


# ---- STUN binding (RFC 5389), sent from the link socket so the mapping is the one peers reach ----

def stun_request(txid):
    return struct.pack(">HHI", 0x0001, 0, STUN_MAGIC) + txid


def stun_parse(data):
    """(txid, (ip, port)) for a binding success response, else None."""
    if len(data) < 20:
        return None
    mtype, mlen, cookie = struct.unpack(">HHI", data[:8])
    if mtype != 0x0101 or cookie != STUN_MAGIC or 20 + mlen > len(data):
        return None
    txid, off, mapped = data[8:20], 20, None
    while off + 4 <= 20 + mlen:
        at, al = struct.unpack(">HH", data[off:off + 4])
        val = data[off + 4:off + 4 + al]
        if at == 0x0020 and len(val) >= 8 and val[1] == 1:
            port = struct.unpack(">H", val[2:4])[0] ^ (STUN_MAGIC >> 16)
            ip = bytes(a ^ b for a, b in zip(val[4:8], struct.pack(">I", STUN_MAGIC)))
            return txid, (socket.inet_ntoa(ip), port)
        if at == 0x0001 and len(val) >= 8 and val[1] == 1:
            mapped = (socket.inet_ntoa(val[4:8]), struct.unpack(">H", val[2:4])[0])
        off += 4 + ((al + 3) & ~3)
    return (txid, mapped) if mapped else None


# ---- matchmaker clients: saturn.dreampipe.net through netlink.py, or a URL speaking the same API ----

class NetlinkMatchmaker:
    """Calls the installed netlink.py's own register/get_status/get_match/timed_out."""

    def __init__(self, netlink_dir=None):
        if netlink_dir:
            sys.path.insert(0, netlink_dir)
            sys.path.append(os.path.join(netlink_dir, "pylib"))
        import netlink
        self.N = netlink.Netlink
        self.shim = types.SimpleNamespace(logger=logging.getLogger("sbhelper.netlink"))
        log.info("matchmaker: netlink.py from %s", os.path.dirname(os.path.abspath(netlink.__file__)))

    def wait(self, room, ip, port):
        return bool(self.N.register(self.shim, room, ip12(ip), port))

    def status(self, room, ip):
        ok, opp = self.N.get_status(self.shim, room, ip12(ip))
        return opp if ok else None

    def match(self, room, ip, port):
        ok, opp = self.N.get_match(self.shim, room, ip12(ip), port)
        return opp if ok else None

    def timeout(self, room, ip):
        self.N.timed_out(self.shim, room, ip12(ip))


class HttpMatchmaker:
    """The same match_service.php requests by URL, stdlib only (tests, or a mirror)."""

    KEY = "mySuperSecretSaturnKey1234"

    def __init__(self, url):
        self.url = url

    def _get(self, **params):
        import json
        import urllib.parse
        import urllib.request
        params["key"] = self.KEY
        with urllib.request.urlopen(self.url + "?" + urllib.parse.urlencode(params), timeout=10) as r:
            data = r.read()
        return json.loads(data.decode() or "{}") if data else {}

    def _opp(self, r, want):
        if r.get("status") != want:
            return None
        addr, port = r["opponent ip_address"]
        return ip_from12(addr), int(port)

    def wait(self, room, ip, port):
        self._get(action="wait", gameID=room, client_ip=ip12(ip), port=port)
        return True

    def status(self, room, ip):
        return self._opp(self._get(action="status", gameID=room, client_ip=ip12(ip)), "matched")

    def match(self, room, ip, port):
        return self._opp(self._get(action="match", gameID=room, client_ip=ip12(ip), port=port), "found opponent")

    def timeout(self, room, ip):
        self._get(action="timeout", gameID=room, client_ip=ip12(ip))


# ---- the peer link layer ----

class Peer:
    def __init__(self, idx, hid, addr, now):
        self.idx, self.hid, self.addr = idx, hid, addr
        self.state = "linked"           # linked, lost, gone
        self.name, self.game, self.title, self.where = "", 0, "", W_CONNECTING
        self.last_rx = self.since = now
        self.gen = 0                    # the find that made this link
        self.next_info = now
        self.ext_port = 0
        self.ready_for = set()          # helper ids this peer chose to start its game with
        self.epoch = 0
        self.partner = NO_HID
        self.go = None                  # its last GO: (game, its epoch, our epoch as it saw it, nonce)

    def label(self):
        return "%s#%d(%s %s:%d)" % (self.name or "?", self.idx, self.hid.hex()[:8], self.addr[0], self.addr[1])


class Patch:
    """One game relayed between our Saturn and one peer; pending until our Saturn's GO."""

    def __init__(self, hid, idx, name, game, master, seed, pid, my_go):
        self.hid, self.idx, self.name, self.game = hid, idx, name, game
        self.master, self.seed, self.pid, self.my_go = master, seed, pid, my_go
        self.active = False
        self.early = bytearray()
        self.tx_seq = 0
        self.hist = collections.deque(maxlen=DATA_HISTORY)
        self.rx_next = 0
        self.tx_bytes = self.rx_bytes = self.lost = self.late = self.dropped = 0
        self.late_logged = 0
        self.last_late = 0.0
        self.theirs = 0
        self.held_since = None          # our Saturn's call dropped mid-game; waiting for the game to call back
        self.drops = self.peer_drops = self.resumes = 0
        self.lost_drop = False          # we dropped our call because the link went silent: the peer did too
        self.peer_joined = False        # its INFO has said it plays this game with us

    def summary(self):
        return "sent %d B, received %d B, %d payloads lost, %d B after it ended, %d B dropped" % (
            self.tx_bytes, self.rx_bytes, self.lost, self.late, self.dropped)


class Find:
    def __init__(self, room, role, gen):
        self.room, self.role, self.gen = room, role, gen
        self.stop = threading.Event()
        self.thread = None


class Candidate:
    def __init__(self, addr, now, lan_target=0):
        self.addr, self.deadline, self.next_hello = addr, now + CANDIDATE_S, now
        self.lan_target = lan_target    # peer's external port: also broadcast HELLO on the LAN


class Links:
    """Peer links on one UDP socket; driven by the Server's loop (tick + on_readable)."""

    def __init__(self, port=DEFAULT_UDP_PORT, host="0.0.0.0", room=DEFAULT_ROOM, matchmaker=None,
                 stun=DEFAULT_STUN, clock=time.monotonic, broadcast_ports=(DEFAULT_UDP_PORT,), state_file=None,
                 wall=time.time):
        self.clock = clock
        self.wall = wall
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.udp.bind((host, port))
        self.udp.setblocking(False)
        self.port = self.udp.getsockname()[1]
        self.state_file = state_file
        self.recent = {}                # helper id -> {"addr", "name", "seen" (wall clock)}
        self.hid = self._load_state()
        self.room = room
        self.matchmaker = matchmaker        # an object, or a callable returning one (lazy import)
        self.stun_host = stun
        self.broadcast_ports = broadcast_ports
        self.peers = {}
        self.cands = []
        self.next_idx = 1
        self.local = {"name": "", "game": 0, "title": "", "where": W_AWAY, "partner": NO_HID}
        self.ready_for = None           # the one peer (helper id) our Saturn chose to start with
        self.epoch = 0
        self.go_sent = None             # (key, nonce, next send) while both sides look ready
        self.patch = None               # Patch, pending or active
        self.done = collections.OrderedDict()
        self.deliver = lambda data: False
        self.hangup = lambda: None      # drop our Saturn's call: its game sees carrier loss and redials
        self.next_save = clock() + SAVE_S
        self.started = clock()
        self.relink_next = {}
        self.info_seq = 0
        self.flags = 0
        self.find = None
        self.gen = 0
        self.ext = None
        self.events = queue.Queue()
        self.wake_r, self.wake_w = socket.socketpair()
        self.wake_r.setblocking(False)
        self.stun_wait = {}
        self.stats = dict(tx=0, rx=0, info_tx=0, info_rx=0, hello_tx=0, bye_tx=0, ignored=0, go_tx=0, data_tx=0,
                          data_rx=0, relinks=0)

    # -- identity and recent peers, kept across restarts --

    def _load_state(self):
        try:
            with open(self.state_file) as f:
                d = json.load(f)
            hid = bytes.fromhex(d["id"])
            if len(hid) != 8:
                raise ValueError("id")
            for k, v in d.get("peers", {}).items():
                self.recent[bytes.fromhex(k)] = {"addr": (str(v["addr"][0]), int(v["addr"][1])),
                                                 "name": str(v.get("name", "")), "seen": float(v["seen"])}
            log.info("identity %s from %s; %d recent peers", hid.hex(), self.state_file, len(self.recent))
            return hid
        except (OSError, TypeError, ValueError, KeyError, IndexError) as e:
            hid = os.urandom(8)
            if self.state_file:
                log.info("new identity %s (%s: %s)", hid.hex(), self.state_file, e)
            self.hid = hid
            self._save_state()
            return hid

    def _save_state(self):
        now = self.wall()
        for p in self.peers.values() if hasattr(self, "peers") else ():
            if p.state == "linked":
                self.recent[p.hid] = {"addr": p.addr, "name": p.name, "seen": now}
        keep = sorted(self.recent.items(), key=lambda kv: -kv[1]["seen"])[:RECENT_MAX]
        self.recent = dict(keep)
        if not self.state_file:
            return
        d = {"id": self.hid.hex(), "peers": {k.hex(): {"addr": list(v["addr"]), "name": v["name"], "seen": v["seen"]}
                                             for k, v in self.recent.items()}}
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(d, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.state_file)
        except OSError as e:
            log.warning("cannot write %s: %s", self.state_file, e)

    def _is_recent(self, hid):
        r = self.recent.get(hid)
        return r is not None and self.wall() - r["seen"] < RECENT_S

    def _forget_recent(self, hid):
        if self.recent.pop(hid, None) is not None:
            self._save_state()

    # -- sending --

    def _send(self, dtype, body, addr):
        try:
            self.udp.sendto(DGRAM + bytes([dtype]) + self.hid + body, addr)
            self.stats["tx"] += 1
        except OSError as e:
            log.debug("send to %s:%d: %s", addr[0], addr[1], e)

    def _hello(self, addr, reply=False, target=0):
        ext = self.ext[1] if self.ext else 0
        self._send(D_HELLO, struct.pack(">BBHH", VERSION, HELLO_REPLY if reply else 0, target, ext), addr)
        self.stats["hello_tx"] += 1

    def _info(self, p):
        self.info_seq += 1
        L = self.local
        ready = [self.ready_for] if self.ready_for else []
        body = (struct.pack(">IBII", self.info_seq, L["where"], L["game"], self.epoch) + _pack_str(L["name"], 12) +
                _pack_str(L["title"], TITLE_MAX) + bytes([len(ready)]) + b"".join(ready) + L["partner"])
        self._send(D_INFO, body, p.addr)
        self.stats["info_tx"] += 1
        p.next_info = self.clock() + INFO_S

    def _bye(self, p, reason=BYE_HANGUP):
        for _ in range(3):
            self._send(D_BYE, bytes([reason]), p.addr)
        self.stats["bye_tx"] += 3

    def _info_all(self):
        for p in self.peers.values():
            if p.state in ("linked", "lost"):
                self._info(p)

    def set_local(self, **kw):
        changed = {k: v for k, v in kw.items() if self.local.get(k) != v}
        if not changed:
            return
        self.local.update(changed)
        self._info_all()
        self._try_match()

    # -- the Saturn's requests --

    def active(self):
        return [p for p in self.peers.values() if p.state != "gone"]

    def listed(self):
        return sorted(self.peers.values(), key=lambda p: p.idx)

    def state_body(self):
        rows = b""
        shown = self.listed()[:MAX_PEERS]
        for p in shown:
            where = {"lost": W_LOST, "gone": W_GONE}.get(p.state, p.where)
            if where == W_PLAYING and p.partner != self.hid:
                where = W_WITH_OTHER
            nm = p.name.encode("ascii", "replace")[:12]
            rows += struct.pack(">BBIBB", p.idx, where, p.game, int(self.ready_for == p.hid),
                                int(self._they_ready(p))) + nm + bytes(12 - len(nm))
        return bytes([self.flags, len(shown)]) + rows

    def title_for(self, game):
        if game == self.local["game"]:
            return self.local["title"]
        for p in self.peers.values():
            if p.game == game and p.title:
                return p.title
        return ""

    def drop(self, idx):
        hit = [p for p in self.peers.values() if idx == 0xFF or p.idx == idx]
        for p in hit:
            if p.state != "gone":
                self._bye(p)
            self._peer_ended(p, "we hung up")
            del self.peers[p.hid]
            self._forget_recent(p.hid)
            log.info("hung up on %s", p.label())
        return bool(hit)

    def full(self):
        return len(self.active()) >= MAX_PEERS

    def start_find(self, room, role, addr=None):
        """False when every peer slot is taken."""
        self.cancel_find(quiet=True)
        if self.full():
            log.info("FIND refused: %d peers already", MAX_PEERS)
            return False
        room = room or self.room
        self.flags = (self.flags & ~F_RESULTS) | F_FINDING
        self.gen += 1
        self.find = Find(room, role, self.gen)
        if role == ROLE_DIRECT:
            log.info("FIND direct %s:%d", addr[0], addr[1])
            self._add_candidate(addr)
            return True
        log.info("FIND room %s role %s", room, ("wait", "join", "auto")[role])
        f = self.find
        f.thread = threading.Thread(target=self._find_run, args=(f,), daemon=True)
        f.thread.start()
        return True

    def cancel_find(self, quiet=False):
        if self.find:
            self.find.stop.set()
            if not quiet:
                log.info("FIND cancelled")
        self.find = None
        self.cands = []
        self.flags &= ~F_FINDING

    def shutdown(self):
        if self.find:
            self.find.stop.set()
        self.end_patch("helper stopping")
        self._save_state()
        for p in self.peers.values():
            if p.state != "gone":
                self._bye(p, BYE_STOPPING)
        log.info("links closed: %s", " ".join("%s %d" % kv for kv in sorted(self.stats.items())))

    # -- the find worker (blocking HTTP lives here, never in the loop) --

    def _post(self, *ev):
        self.events.put(ev)
        try:
            self.wake_w.send(b"x")
        except OSError:
            pass

    def _mm(self):
        if callable(self.matchmaker) and not hasattr(self.matchmaker, "match"):
            self.matchmaker = self.matchmaker()
        return self.matchmaker

    def _stun(self, f):
        try:
            host = socket.gethostbyname(self.stun_host[0])
        except OSError as e:
            log.warning("STUN %s: %s", self.stun_host[0], e)
            return None
        for _ in range(3):
            holder, ev = {}, threading.Event()
            self._post("stun", (host, self.stun_host[1]), holder, ev)
            if ev.wait(1.5) and holder.get("addr"):
                return holder["addr"]
            if f.stop.is_set():
                return None
        log.warning("STUN %s:%d: no answer", host, self.stun_host[1])
        return None

    def _find_run(self, f):
        result, registered, ext, mm = F_FIND_NONE, False, None, None
        try:
            mm = self._mm()
            ext = self._stun(f)
            if not ext:
                result = F_FIND_ERROR
                return
            log.info("STUN: link port %d is %s:%d outside", self.port, ext[0], ext[1])
            self._post("ext", ext)
            deadline = time.monotonic() + FIND_S
            mode = "wait" if f.role == ROLE_WAIT else "join"
            last_stun = time.monotonic()
            until = deadline
            while not f.stop.is_set() and time.monotonic() < deadline:
                if mode == "join":
                    opp = mm.match(f.room, ext[0], ext[1])
                    log.info("matchmaker match room %s -> %s", f.room, "%s:%d" % opp if opp else "nobody waiting")
                    if opp:
                        self._post("candidate", f, opp, ext)
                        result = None
                        return
                    if f.role == ROLE_JOIN:
                        return
                    mode = "wait"
                    until = min(deadline, time.monotonic() + random.uniform(10, 20))
                    continue
                if not registered:
                    registered = mm.wait(f.room, ext[0], ext[1])
                    log.info("matchmaker wait room %s as %s:%d -> %s", f.room, ext[0], ext[1],
                             "registered" if registered else "failed")
                    if not registered:
                        f.stop.wait(1.0)
                        continue
                opp = mm.status(f.room, ext[0])
                if opp:
                    registered = False
                    log.info("matchmaker status room %s -> matched %s:%d", f.room, opp[0], opp[1])
                    self._post("candidate", f, opp, ext)
                    result = None
                    return
                if time.monotonic() - last_stun > STUN_S:
                    last_stun = time.monotonic()
                    now_ext = self._stun(f)
                    if now_ext and now_ext != ext:
                        log.info("STUN: mapping moved to %s:%d; registering again", now_ext[0], now_ext[1])
                        mm.timeout(f.room, ext[0])
                        registered, ext = False, now_ext
                        self._post("ext", ext)
                if f.role == ROLE_AUTO and time.monotonic() > until:
                    mm.timeout(f.room, ext[0])
                    log.info("matchmaker timeout room %s (trying a match again)", f.room)
                    registered, mode = False, "join"
                    continue
                f.stop.wait(1.0)
        except Exception as e:
            log.warning("FIND failed: %s: %s", type(e).__name__, e)
            result = F_FIND_ERROR
        finally:
            if registered and mm is not None and ext:
                try:
                    mm.status(f.room, ext[0])     # consume a match the peer's HELLO beat us to
                    mm.timeout(f.room, ext[0])
                    log.info("matchmaker timeout room %s (deregistered)", f.room)
                except Exception as e:
                    log.info("matchmaker timeout room %s failed: %s", f.room, e)
            if result is not None:
                self._post("find_end", f, result)

    # -- the loop side --

    def _add_candidate(self, addr, lan_target=0):
        now = self.clock()
        for p in self.active():
            if p.addr == addr:
                self._resolve(p)
                return
        self.cands.append(Candidate(addr, now, lan_target))

    def _resolve(self, p):
        """The current find reached p: new since it started, or a peer we already had."""
        if not self.find:
            return
        known = p.gen < self.find.gen
        log.info("FIND reached %s%s", p.label(), " (already linked: no new link)" if known else "")
        self.find.stop.set()
        self.find = None
        self.cands = []
        self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | (F_FIND_KNOWN if known else F_FIND_FOUND)

    def _accepting(self, hid):
        return self.find is not None or self._is_recent(hid)

    def _events(self):
        try:
            while self.wake_r.recv(256):
                pass
        except OSError:
            pass
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                return
            kind = ev[0]
            if kind == "stun":
                _, addr, holder, done = ev
                txid = os.urandom(12)
                self.stun_wait[txid] = (holder, done)
                try:
                    self.udp.sendto(stun_request(txid), addr)
                except OSError as e:
                    log.debug("STUN send: %s", e)
            elif kind == "ext":
                self.ext = ev[1]
            elif kind == "candidate":
                _, f, opp, ext = ev
                if f is not self.find:
                    continue
                lan = opp[1] if opp[0] == ext[0] else 0     # same public address: no hairpin assumed
                self._add_candidate(tuple(opp), lan)
            elif kind == "find_end":
                _, f, result = ev
                if f is self.find:
                    self.find = None
                    self.cands = []
                    self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | result
                    log.info("FIND ended: %s", "error" if result == F_FIND_ERROR else "nobody found")

    def on_readable(self, sock):
        if sock is self.wake_r:
            self._events()
            return
        while True:
            try:
                data, addr = self.udp.recvfrom(2048)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                log.debug("recv: %s", e)
                return
            self._datagram(data, addr)

    def _datagram(self, data, addr):
        now = self.clock()
        if data[:4] != DGRAM:
            got = stun_parse(data)
            if got and got[0] in self.stun_wait:
                holder, done = self.stun_wait.pop(got[0])
                holder["addr"] = got[1]
                done.set()
            else:
                self.stats["ignored"] += 1
            return
        if len(data) < 13:
            self.stats["ignored"] += 1
            return
        dtype, hid, body = data[4], bytes(data[5:13]), bytes(data[13:])
        if hid == self.hid:
            return
        self.stats["rx"] += 1
        p = self.peers.get(hid)
        if dtype == D_HELLO:
            self._on_hello(hid, addr, body, p, now)
            return
        if p is None or p.state == "gone":
            self.stats["ignored"] += 1
            return
        p.last_rx = now
        if p.addr != addr:
            log.info("%s moved to %s:%d", p.label(), addr[0], addr[1])
            p.addr = addr
        if p.state == "lost":
            log.info("%s is back after %.1fs", p.label(), now - p.since)
            p.state, p.since = "linked", now
            self._back(p)
        if dtype == D_INFO:
            self._on_info(p, body)
        elif dtype == D_GO:
            self._on_go(p, body)
        elif dtype == D_DATA:
            self._on_data(p, body)
        elif dtype == D_HANGUP:
            self._on_hangup(p, body)
        elif dtype == D_BYE:
            if body[:1] == bytes([BYE_STOPPING]):
                if p.state == "linked":
                    p.state, p.since = "lost", now
                    p.last_rx = now - LOSS_S
                    log.info("%s: its helper is stopping (BYE); kept to relink", p.label())
                    self._peer_ended(p, "its helper stopped")
                return
            p.state, p.since = "gone", now
            log.info("%s hung up (BYE)", p.label())
            self._peer_ended(p, "it hung up")
            self._forget_recent(p.hid)

    def _on_hello(self, hid, addr, body, p, now):
        if len(body) < 6:
            return
        ver, flags, target, ext_port = struct.unpack(">BBHH", body[:6])
        if target and (self.ext is None or target != self.ext[1]):
            return                      # a LAN broadcast for another helper
        if p is not None and p.state != "gone":
            p.last_rx = now
            if p.addr != addr:
                log.info("%s moved to %s:%d", p.label(), addr[0], addr[1])
                p.addr = addr
            if p.state == "lost":
                log.info("%s is back after %.1fs", p.label(), now - p.since)
                p.state, p.since = "linked", now
                self._back(p)
            if self.find:
                self._resolve(p)
        else:
            if not self._accepting(hid):
                self.stats["ignored"] += 1
                log.debug("HELLO from %s:%d ignored: not finding", addr[0], addr[1])
                return
            if self.full():
                log.info("HELLO from %s:%d refused: %d peers already", addr[0], addr[1], MAX_PEERS)
                return
            if p is not None:
                del self.peers[hid]
            idx = self._new_idx()
            p = self.peers[hid] = Peer(idx, hid, addr, now)
            relink = self.find is None
            p.gen = 0 if relink or self._is_recent(hid) else self.gen
            if hid in self.recent:
                p.name = self.recent[hid]["name"]
            if relink:
                self.stats["relinks"] += 1
            log.info("%s %s (helper ver %d%s)", "relinked to recent peer" if relink else "linked to", p.label(), ver,
                     ", via LAN broadcast" if target else "")
            self._resolve(p)
            self._save_state()
            p.next_info = now           # after the reply below: INFO before HELLO would be dropped
        p.ext_port = ext_port
        if not flags & HELLO_REPLY:
            self._hello(addr, reply=True)
        if now >= p.next_info:
            self._info(p)

    def _new_idx(self):
        used = {p.idx for p in self.peers.values()}
        while self.next_idx in used or self.next_idx in (0, 0xFF):
            self.next_idx = self.next_idx % 254 + 1
        idx = self.next_idx
        self.next_idx = idx % 254 + 1
        return idx

    def _on_info(self, p, body):
        if len(body) < 13:
            return
        _seq, where, game, epoch = struct.unpack(">IBII", body[:13])
        name, off = _lenstr(body, 13, 12)
        title, off = _lenstr(body, off, TITLE_MAX)
        if name is None or title is None:
            return
        n = body[off] if off < len(body) else 0
        if off + 1 + 8 * n > len(body):
            return
        ready = {bytes(body[off + 1 + 8 * i:off + 9 + 8 * i]) for i in range(n)}
        off += 1 + 8 * n
        partner = bytes(body[off:off + 8]) if off + 8 <= len(body) else NO_HID
        self.stats["info_rx"] += 1
        name, title = _ascii(name), _ascii(title)
        they = self.hid in ready
        if (name, where, game, title, partner, they) != (p.name, p.where, p.game, p.title, p.partner,
                                                         self.hid in p.ready_for):
            what = {W_CONNECTING: "connecting", W_SWITCHBOARD: "in the switchboard", W_AWAY: "away",
                    W_PLAYING: "playing with us" if partner == self.hid else "playing with someone else"}
            log.info("%s: %s %s %08X %r%s", p.label(), name, what.get(where, where), game, title,
                     "; ready to start with us" if they else "")
        p.name, p.where, p.game, p.title = name, where, game, title
        p.ready_for, p.epoch, p.partner = ready, epoch, partner
        pt = self.patch
        if pt and pt.hid == p.hid:
            if where == W_PLAYING and partner == self.hid:
                pt.peer_joined = True
            elif pt.peer_joined and pt.held_since is not None:
                self._end_held("it left the game")
        self._try_match()

    # -- ready, the match latch (design 4, decision 4) and the relay --

    def _peer_by_idx(self, idx):
        for p in self.peers.values():
            if p.idx == idx and p.state != "gone":
                return p
        return None

    def ready(self, idx, game):
        """0, or the E_ code that refuses it. One peer at a time: a new READY replaces the last."""
        p = self._peer_by_idx(idx)
        if p is None or p.state != "linked":
            return E_NO_PEER
        if game != self.local["game"]:
            return E_OTHER_GAME
        if self.patch:
            return E_BUSY
        if self.ready_for != p.hid:
            self.ready_for = p.hid
            self.epoch += 1
            self.go_sent = None
            log.info("ready to start %08X with %s (epoch %d)", game, p.label(), self.epoch)
            self._info_all()
        self._try_match()
        return 0

    def unready(self):
        if self.patch:
            return E_BUSY
        self.clear_ready("UNREADY")
        return 0

    def clear_ready(self, why):
        """READY is gone and a pending start with it (MY_GAME, HELLO, UNREADY, call end)."""
        if self.patch and not self.patch.active:
            self.end_patch(why)
        if self.ready_for is not None:
            log.info("ready cleared (%s)", why)
        self.ready_for = None
        self.go_sent = None
        self.epoch += 1
        self._info_all()

    def _they_ready(self, p):
        """p chose to start its game with us, or is already in that game with us."""
        if p.state != "linked":
            return False
        return (p.where == W_SWITCHBOARD and self.hid in p.ready_for) or (p.where == W_PLAYING and p.partner == self.hid)

    def _go_body(self, game, mine, theirs, nonce):
        return struct.pack(">IIII", game, mine, theirs, nonce)

    def _send_go(self, p, body, reply=False):
        self._send(D_GO, body + bytes([GO_REPLY if reply else 0]), p.addr)
        self.stats["go_tx"] += 1

    def _try_match(self):
        if self.patch or self.ready_for is None or self.local["where"] != W_SWITCHBOARD:
            return
        p = self.peers.get(self.ready_for)
        game = self.local["game"]
        if p is None or not self._they_ready(p) or p.game != game:
            self.go_sent = None
            return
        key = (p.hid, game, self.epoch, p.epoch)
        now = self.clock()
        if self.go_sent is None or self.go_sent[0] != key:
            self.go_sent = [key, struct.unpack(">I", os.urandom(4))[0] | 1, now]
        if now >= self.go_sent[2]:
            self.go_sent[2] = now + GO_RESEND_S
            self._send_go(p, self._go_body(game, self.epoch, p.epoch, self.go_sent[1]))
        g = p.go
        if g and g[0] == game and g[2] == self.epoch and g[1] == p.epoch:
            self._commit(p, game, self.go_sent[1], g[3])

    def _commit(self, p, game, mine, theirs):
        master = (mine, self.hid) > (theirs, p.hid)
        seed = mine if master else theirs
        body = self._go_body(game, self.epoch, p.epoch, mine)
        self.patch = Patch(p.hid, p.idx, p.name, game, master, seed, (mine ^ theirs) or 1, body)
        self.patch.theirs = theirs
        self.go_sent = None
        self._send_go(p, body)
        log.info("match with %s in %08X: %s, seed %08X, relay %08X; START waits for our Saturn's POLL", p.label(),
                 game, "master" if master else "slave", seed, self.patch.pid)

    def _on_go(self, p, body):
        if len(body) < 16:
            return
        g = struct.unpack(">IIII", body[:16])
        pt = self.patch
        if pt and pt.hid == p.hid:
            if g[3] == pt.theirs and not body[16:17] == bytes([GO_REPLY]):
                self._send_go(p, pt.my_go, reply=True)  # it has not seen ours yet; a reply is never answered
            return
        p.go = g
        self._try_match()

    def start_body(self):
        """START for our Saturn's POLL while a match waits for its GO, else None."""
        pt = self.patch
        if not pt or pt.active:
            return None
        nm = pt.name.encode("ascii", "replace")[:12]
        return struct.pack(">BIBI", pt.idx, pt.game, int(pt.master), pt.seed) + nm + bytes(12 - len(nm))

    def go(self, idx, game):
        pt = self.patch
        if not pt or pt.active or pt.idx != idx or pt.game != game or pt.hid not in self.peers:
            return False
        pt.active = True
        self.ready_for = None
        log.info("relay %08X to %s begins (our Saturn's GO)", pt.pid, self.peers[pt.hid].label())
        self.set_local(where=W_PLAYING, partner=pt.hid)
        return True

    def flush_early(self):
        pt = self.patch
        if pt and pt.active and pt.early:
            data, pt.early = bytes(pt.early), bytearray()
            if not self.deliver(data):
                pt.dropped += len(data)

    def relay_out(self, data):
        """Our Saturn's bytes to the patched peer; dropped (and counted) when there is none."""
        pt = self.patch
        p = self.peers.get(pt.hid) if pt and pt.active else None
        if p is None or p.state == "gone":
            self.stats["relay_dropped"] = self.stats.get("relay_dropped", 0) + len(data)
            return
        for i in range(0, len(data), DATA_CHUNK):
            chunk = bytes(data[i:i + DATA_CHUNK])
            pt.hist.appendleft((pt.tx_seq, chunk))
            pt.tx_seq += 1
            pt.tx_bytes += len(chunk)
            body = struct.pack(">I", pt.pid) + b"".join(struct.pack(">IH", q, len(c)) + c for q, c in pt.hist)
            for _ in range(2):
                self._send(D_DATA, body, p.addr)
            self.stats["data_tx"] += 2

    def _on_data(self, p, body):
        if len(body) < 4:
            return
        pid = struct.unpack(">I", body[:4])[0]
        entries, off = [], 4
        while off + 6 <= len(body):
            q, n = struct.unpack(">IH", body[off:off + 6])
            if off + 6 + n > len(body):
                break
            entries.append((q, bytes(body[off + 6:off + 6 + n])))
            off += 6 + n
        pt = self.patch if self.patch and self.patch.pid == pid and self.patch.hid == p.hid else None
        old = self.done.get(pid) if pt is None else None
        if old is not None and old.hid != p.hid:
            old = None
        target = pt or old
        if target is None:
            self.stats["ignored"] += 1
            return
        self.stats["data_rx"] += 1
        for q, payload in sorted(entries):
            if q < target.rx_next:
                continue
            target.lost += q - target.rx_next
            target.rx_next = q + 1
            if old is not None:
                old.late += len(payload)
                old.last_late = self.clock()
            elif pt.active:
                pt.rx_bytes += len(payload)
                if not self.deliver(payload):
                    pt.dropped += len(payload)
            elif len(pt.early) + len(payload) <= EARLY_MAX:
                pt.rx_bytes += len(payload)
                pt.early += payload
            else:
                pt.dropped += len(payload)

    def end_patch(self, why):
        """Ends the relay (or the pending start); returns its game, or 0."""
        pt, self.patch = self.patch, None
        if pt is None:
            return 0
        p = self.peers.get(pt.hid)
        log.info("relay %08X to %s ended (%s): %s", pt.pid, p.label() if p else pt.name, why, pt.summary())
        self.done[pt.pid] = pt
        while len(self.done) > DONE_KEEP:
            self.done.popitem(last=False)
        if pt.active:
            self.local["partner"] = NO_HID
            self._info_all()
        return pt.game

    def hold_patch(self, why, tell=True, hang_up=False, lost=False):
        """Our Saturn's call is down mid-game: keep the relay for the game's redial. tell: the peer mirrors it."""
        pt = self.patch
        if not pt or not pt.active or pt.held_since is not None:
            return
        pt.held_since = self.clock()
        if tell:
            pt.drops += 1
            pt.lost_drop = lost
            self._send_hangup(pt)
        log.info("relay %08X held (%s): waiting up to %.0fs for the game to call back", pt.pid, why, HELD_S)
        if hang_up:
            self.hangup()

    def _send_hangup(self, pt):
        p = self.peers.get(pt.hid)
        if p and p.state != "gone":
            for _ in range(3):
                self._send(D_HANGUP, struct.pack(">IHB", pt.pid, pt.drops, int(pt.lost_drop)), p.addr)

    def resume_patch(self):
        """A new local call while the relay is live: the game's redial. Returns the game."""
        pt = self.patch
        if not pt or not pt.active:
            return 0
        p = self.peers.get(pt.hid)
        held = " after %.1fs" % (self.clock() - pt.held_since) if pt.held_since is not None else ""
        pt.held_since = None
        pt.resumes += 1
        log.info("relay %08X to %s: the game called back%s; relay resumed (call-back %d)", pt.pid,
                 p.label() if p else pt.name, held, pt.resumes)
        return pt.game

    def _on_hangup(self, p, body):
        if len(body) < 7:
            return
        pid, n, lost = struct.unpack(">IHB", body[:7])
        pt = self.patch
        if not pt or not pt.active or pt.pid != pid or pt.hid != p.hid or n <= pt.peer_drops:
            return
        pt.peer_drops = n
        if lost and pt.lost_drop:
            pt.lost_drop = False
            log.info("relay %08X: %s dropped its call for the same silence; ours is already down", pid, p.label())
            return
        log.info("relay %08X: %s's call dropped (%d); dropping ours so both games redial", pid, p.label(), n)
        self.hold_patch("its call dropped", tell=False, hang_up=True)

    def _back(self, p):
        pt = self.patch
        if pt and pt.active and pt.hid == p.hid and pt.drops:
            self._send_hangup(pt)       # it may have missed our call dropping while it was lost

    def _end_held(self, why):
        held = self.patch is not None and self.patch.held_since is not None
        self.end_patch(why)
        if held:
            self.set_local(where=W_AWAY, partner=NO_HID)

    def _peer_ended(self, p, why):
        if self.patch and self.patch.hid == p.hid:
            self.end_patch(why)
        if self.ready_for == p.hid:
            self.clear_ready(why)

    def tick(self):
        now = self.clock()
        for c in list(self.cands):
            if now >= c.deadline:
                self.cands.remove(c)
                log.info("candidate %s:%d did not answer HELLO in %.0fs: not a switchboard", c.addr[0], c.addr[1],
                         CANDIDATE_S)
                if self.find and not self.cands:
                    f = self.find
                    self.find = None
                    self.flags = (self.flags & ~(F_FINDING | F_RESULTS)) | F_FIND_NONE
                    if f.role != ROLE_DIRECT and self.ext:
                        threading.Thread(target=self._deregister, args=(f.room, self.ext[0]), daemon=True).start()
                continue
            if now >= c.next_hello:
                c.next_hello = now + HELLO_S
                self._hello(c.addr)
                if c.lan_target:
                    for port in set(self.broadcast_ports) | {c.lan_target}:
                        self._hello(("255.255.255.255", port), target=c.lan_target)
        for p in list(self.peers.values()):
            if p.state == "linked" and now - p.last_rx > LOSS_S:
                p.state, p.since = "lost", now
                log.info("lost %s: silent for %.1fs", p.label(), now - p.last_rx)
                self._save_state()
                if self.patch and self.patch.active and self.patch.hid == p.hid:
                    self.hold_patch("peer lost", hang_up=True, lost=True)
                    if self.ready_for == p.hid:
                        self.clear_ready("peer lost")
                else:
                    self._peer_ended(p, "peer lost")
            elif p.state == "lost" and now - p.since > LOST_KEEP_S:
                if self.patch and self.patch.hid == p.hid:
                    self._end_held("peer forgotten")
                del self.peers[p.hid]
                log.info("forgot %s", p.label())
                continue
            elif p.state == "gone" and now - p.since > GONE_KEEP_S:
                del self.peers[p.hid]
                continue
            if p.state != "gone" and now >= p.next_info:
                self._info(p)
        pt = self.patch
        if pt and pt.held_since is not None and now - pt.held_since > HELD_S:
            self._end_held("the game did not call back")
        self._relink(now)
        self._try_match()
        for pt in self.done.values():
            if pt.late != pt.late_logged and now - pt.last_late > 2.0:
                pt.late_logged = pt.late
                log.info("relay %08X: %d B arrived from the peer after it ended", pt.pid, pt.late)
        if now >= self.next_save:
            self.next_save = now + SAVE_S
            if any(p.state == "linked" for p in self.peers.values()):
                self._save_state()

    def _relink(self, now):
        """HELLO to recent peers we hold no link to (a restart on either side), as the matchmaker's answer would."""
        if self.full():
            return
        for hid, r in self.recent.items():
            p = self.peers.get(hid)
            if (p is not None and p.state == "linked") or not self._is_recent(hid):
                continue
            if now < self.relink_next.get(hid, 0):
                continue
            fast = now - self.started < RELINK_FAST_FOR or (p is not None and now - p.since < RELINK_FAST_FOR)
            self.relink_next[hid] = now + (RELINK_FAST_S if fast else RELINK_SLOW_S)
            self._hello(p.addr if p is not None else r["addr"])

    def _deregister(self, room, ip):
        try:
            self._mm().timeout(room, ip)
            log.info("matchmaker timeout room %s (deregistered)", room)
        except Exception as e:
            log.info("matchmaker timeout room %s failed: %s", room, e)

    def next_due(self):
        now = self.clock()
        due = [p.next_info for p in self.peers.values() if p.state != "gone"]
        due += [c.next_hello for c in self.cands] + [c.deadline for c in self.cands]
        if self.peers or self.recent:
            due.append(now + 0.25)
        return max(0.0, min(due) - now) if due else None

    def close(self):
        self.udp.close()
        self.wake_r.close()
        self.wake_w.close()


def parse_address(raw, default_port=DEFAULT_UDP_PORT):
    """"10.0.0.22", "10.0.0.22:20011" or the disc's "#10*0*0*22#" -> (ip, port), or None."""
    s = raw.strip().strip("#").replace("*", ".")
    host, _, port = s.partition(":")
    try:
        parts = [int(x) for x in host.split(".")]
        port = int(port) if port else default_port
    except ValueError:
        return None
    if len(parts) != 4 or not all(0 <= x <= 255 for x in parts) or not 0 < port < 65536:
        return None
    return ".".join(str(x) for x in parts), port


class PlayerFile:
    """The stored name, in the daemon's netlink_player.txt format: the name and a newline."""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path) as f:
                name = f.read().strip().upper()
        except (OSError, TypeError):
            return ""
        return name if NAME_RE.fullmatch(name) else ""

    def save(self, name):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            f.write(name + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)


class Helper:
    """Control-mode answers; one instance outlives every local call."""

    KNOWN = (T_SET_NAME, T_MY_GAME, T_POLL, T_BYE, T_TITLE_Q, T_FIND, T_CANCEL_FIND, T_DROP, T_READY, T_UNREADY, T_GO)

    def __init__(self, player_file, links=None):
        self.player = PlayerFile(player_file)
        self.links = links
        self.game = 0
        self.title = ""
        if links:
            links.set_local(name=self.player.load())

    def new_call(self):
        return {"hello": False, "ver": 0, "caps": 0}

    def call_ended(self, call):
        pt = self.links.patch if self.links else None
        if pt and pt.active and (call.get("hello") or call.get("resumed")):
            self.links.hold_patch("local call ended")
            return
        if self.links and call.get("hello"):
            self.links.end_patch("local call ended")
            self.links.clear_ready("local call ended")
            self.links.set_local(where=W_AWAY, partner=NO_HID)

    def _error(self, seq, code, arg=0):
        return encode(T_ERROR, seq, bytes([code, arg]))

    def _ok(self, seq):
        return encode(T_OK, seq, b"\x00\x00")

    def _set_game(self, body, off):
        if len(body) < off + 4:
            return False
        game = struct.unpack(">I", body[off:off + 4])[0]
        title, end = _lenstr(body, off + 4, TITLE_MAX)
        if title is None:
            return False
        self.game, self.title = game, _ascii(title)
        if self.links:
            self.links.set_local(game=self.game, title=self.title)
        return True

    def handle(self, call, ftype, seq, body):
        """Reply bytes for one request, or None."""
        if ftype == T_HELLO:
            if len(body) < 5:
                return self._error(seq, E_BAD_BODY)
            ver, caps = body[0], struct.unpack(">I", body[1:5])[0]
            if ver < MIN_SATURN_VERSION:
                log.info("HELLO from version %d refused (helper needs %d)", ver, MIN_SATURN_VERSION)
                return self._error(seq, E_VERSION, VERSION)
            if not self._set_game(body, 5):
                return self._error(seq, E_BAD_BODY)
            call.update(hello=True, ver=ver, caps=caps)
            was = call.pop("relay_game", 0)
            name = self.player.load()
            if self.links:
                self.links.end_patch("re-attach")
                self.links.clear_ready("HELLO")
                self.links.set_local(name=name, where=W_SWITCHBOARD, partner=NO_HID)
            log.info("HELLO ver %d caps %08X game %08X %r; name %r%s", ver, caps, self.game, self.title, name,
                     "; back from %08X" % was if was else "")
            nb = name.encode("ascii")
            caps_out = CAPS if self.links else CAPS & ~(CAP_PEERS | CAP_PLAY)
            return encode(T_WELCOME, seq, bytes([VERSION]) + struct.pack(">I", caps_out) + bytes([len(nb)]) + nb +
                          struct.pack(">I", was))
        if ftype not in self.KNOWN:
            log.debug("type %02X ignored", ftype)
            return None
        if not call["hello"]:
            return self._error(seq, E_NEED_HELLO)
        if ftype == T_SET_NAME:
            raw, _ = _lenstr(body, 0, 12)
            name = _ascii(raw).strip() if raw is not None else ""
            if not NAME_RE.fullmatch(name):
                log.info("SET_NAME %r refused", raw)
                return self._error(seq, E_BAD_NAME)
            try:
                self.player.save(name)
            except OSError as e:
                log.warning("SET_NAME %r: cannot write %s (%s)", name, self.player.path, e)
                return self._error(seq, E_STORE)
            log.info("SET_NAME %r stored in %s", name, self.player.path)
            if self.links:
                self.links.set_local(name=name)
            return self._ok(seq)
        if ftype == T_MY_GAME:
            if self.links:
                self.links.clear_ready("MY_GAME")
            if not self._set_game(body, 0):
                return self._error(seq, E_BAD_BODY)
            log.info("MY_GAME %08X %r", self.game, self.title)
            return self._ok(seq)
        if ftype == T_POLL:
            start = self.links.start_body() if self.links else None
            if start:
                return encode(T_START, seq, start)
            return encode(T_STATE, seq, self.links.state_body() if self.links else b"\x00\x00")
        if ftype == T_TITLE_Q:
            if len(body) < 4:
                return self._error(seq, E_BAD_BODY)
            game = struct.unpack(">I", body[:4])[0]
            title = self.links.title_for(game) if self.links else (self.title if game == self.game else "")
            return encode(T_TITLE, seq, body[:4] + _pack_str(title, TITLE_MAX))
        if ftype == T_BYE:
            log.info("BYE reason %d", body[0] if body else 0)
            return self._ok(seq)
        if not self.links:
            return self._error(seq, E_NO_LINKS)
        if ftype == T_FIND:
            return self._find(seq, body)
        if ftype == T_CANCEL_FIND:
            self.links.cancel_find()
            return self._ok(seq)
        if ftype == T_UNREADY:
            err = self.links.unready()
            return self._error(seq, err) if err else self._ok(seq)
        if ftype in (T_READY, T_GO):
            if len(body) < 5:
                return self._error(seq, E_BAD_BODY)
            idx, game = body[0], struct.unpack(">I", body[1:5])[0]
            if ftype == T_READY:
                err = self.links.ready(idx, game)
                return self._error(seq, err) if err else self._ok(seq)
            if not self.links.go(idx, game):
                log.info("GO %d %08X refused: no such start pending", idx, game)
                return self._error(seq, E_NO_MATCH)
            call["go"] = True
            call["relay_game"] = game
            return encode(T_GO_ACK, seq)
        if not body:
            return self._error(seq, E_BAD_BODY)
        return self._ok(seq) if self.links.drop(body[0]) else self._error(seq, E_NO_PEER)

    def _find(self, seq, body):
        if len(body) < 3 or body[2] > ROLE_DIRECT:
            return self._error(seq, E_BAD_BODY)
        room = body[:2]
        if room != b"\x00\x00" and not all(0x30 <= b <= 0x39 for b in room):
            return self._error(seq, E_BAD_BODY)
        role, addr = body[2], None
        if role == ROLE_DIRECT:
            raw, _ = _lenstr(body, 3, 32)
            addr = parse_address(_ascii(raw)) if raw is not None else None
            if addr is None:
                return self._error(seq, E_BAD_BODY)
        if not self.links.start_find(room.decode() if room != b"\x00\x00" else None, role, addr):
            return self._error(seq, E_FULL, MAX_PEERS)
        return self._ok(seq)


class Server:
    """One local call at a time; a new connection is the same Saturn and replaces the old one."""

    def __init__(self, helper, host, port, clock=None):
        self.helper = helper
        self.sel = selectors.DefaultSelector()
        self.lsock = socket.socket()
        self.lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.lsock.bind((host, port))
        self.lsock.listen(4)
        self.lsock.setblocking(False)
        self.sel.register(self.lsock, selectors.EVENT_READ)
        self.links = helper.links
        self.clock = clock or (self.links.clock if self.links else time.monotonic)
        if self.links:
            self.sel.register(self.links.udp, selectors.EVENT_READ)
            self.sel.register(self.links.wake_r, selectors.EVENT_READ)
            self.links.deliver = self._to_saturn
            self.links.hangup = self._hangup
        self.addr = self.lsock.getsockname()
        self.conn = None
        self.ncall = 0

    def _close(self, why):
        c, self.conn = self.conn, None
        if c is None:
            return
        sock, dec = c["sock"], c["dec"]
        self.sel.unregister(sock)
        sock.close()
        self.helper.call_ended(c["call"])
        log.info("call %d closed (%s): %s", c["n"], why,
                 " ".join("%s %d" % kv for kv in sorted(dec.stats.items())))

    def _accept(self):
        sock, peer = self.lsock.accept()
        if self.conn:
            self._close("replaced by a new call")
        sock.setblocking(True)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.ncall += 1
        call, mode, now = self.helper.new_call(), "control", self.clock()
        if self.links and self.links.patch and self.links.patch.active:
            call.update(resumed=True, relay_game=self.links.resume_patch())
            mode = "relay"              # a game's redial; a switchboard's HELLO still re-attaches (held bytes)
        self.conn = {"sock": sock, "dec": Decoder(), "call": call, "n": self.ncall, "mode": mode,
                     "last_rx": now - REATTACH_QUIET_S if mode == "relay" else now, "hold": None,
                     "go": (None, None), "go_until": 0.0}
        self.sel.register(sock, selectors.EVENT_READ)
        log.info("call %d open from %s:%d%s", self.ncall, peer[0], peer[1], "; relay mode" if mode == "relay" else "")

    def _hangup(self):
        if self.conn and self.conn["mode"] == "relay":
            self._close("hung up: the game's partner is gone")

    def _send(self, c, data):
        try:
            c["sock"].sendall(data)
            return True
        except OSError as e:
            self._close(str(e))
            return False

    def _to_saturn(self, data):
        c = self.conn
        return bool(c and c["mode"] == "relay" and self._send(c, data))

    def _read(self):
        c = self.conn
        try:
            data = c["sock"].recv(4096)
        except OSError as e:
            self._close(str(e))
            return
        if not data:
            self._close("hung up")
            return
        if c["mode"] == "relay":
            self._relay_in(c, data)
        else:
            c["last_rx"] = self.clock()
            self._control_in(c, data)

    def _control_in(self, c, data):
        for i in range(len(data)):
            for ftype, seq, body in c["dec"].feed(data[i:i + 1]):
                reply = self.helper.handle(c["call"], ftype, seq, body)
                if reply and not self._send(c, reply):
                    return
                if c["call"].pop("go", False):
                    c.update(mode="relay", go=(seq, reply), go_until=self.clock() + GO_RETRY_S)
                    log.info("call %d: relay mode", c["n"])
                    self.links.flush_early()
                    if self.conn is c and i + 1 < len(data):
                        self._relay_in(c, data[i + 1:])
                    return

    def _relay_in(self, c, data):
        now = self.clock()
        if now < c["go_until"] and any(t == T_GO and q == c["go"][0] for t, q, _ in Decoder().feed(data)):
            self._send(c, c["go"][1])                   # our GO_ACK was lost; this is not game data
            return
        if c["hold"] is None and now - c["last_rx"] >= REATTACH_QUIET_S:
            c.update(hold=bytearray(), hold_until=now + HOLD_S, hold_dec=Decoder(), quiet=now - c["last_rx"])
        c["last_rx"] = now
        if c["hold"] is None:
            self.links.relay_out(data)
            return
        c["hold"] += data
        if any(t == T_HELLO for t, _, _ in c["hold_dec"].feed(data)):
            held, c["hold"] = bytes(c["hold"]), None
            log.info("call %d: re-attach (HELLO after %.1fs of silence); control mode", c["n"], c["quiet"])
            c.update(mode="control", dec=Decoder())
            self._control_in(c, held)
        elif len(c["hold"]) > HOLD_MAX:
            self._release(c)

    def _release(self, c):
        held, c["hold"] = bytes(c["hold"]), None
        self.links.relay_out(held)

    def step(self, timeout=None):
        if self.links:
            due = self.links.next_due()
            if due is not None and (timeout is None or due < timeout):
                timeout = due
        c = self.conn
        if c and c["hold"] is not None:
            due = max(0.0, c["hold_until"] - self.clock())
            timeout = due if timeout is None else min(timeout, due)
        for key, _ in self.sel.select(timeout):
            if key.fileobj is self.lsock:
                self._accept()
            elif self.conn and key.fileobj is self.conn["sock"]:
                self._read()
            elif self.links and key.fileobj in (self.links.udp, self.links.wake_r):
                self.links.on_readable(key.fileobj)
        c = self.conn
        if c and c["hold"] is not None and self.clock() >= c["hold_until"]:
            self._release(c)
        if self.links:
            self.links.tick()

    def serve_forever(self):
        while True:
            self.step()

    def close(self):
        self._close("helper stopping")
        self.sel.unregister(self.lsock)
        self.lsock.close()
        if self.links:
            self.links.shutdown()
            self.links.close()


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="switchboard helper")
    ap.add_argument("--host", default=os.environ.get("SBHELPER_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("SBHELPER_PORT", "20011")))
    ap.add_argument("--player-file", default=os.environ.get("SBHELPER_PLAYER_FILE") or
                    os.path.join(here, "netlink_player.txt"))
    ap.add_argument("--state-file", default=os.environ.get("SBHELPER_STATE_FILE"),
                    help="identity and recent peers (default: sbhelper_state.json beside the player file)")
    ap.add_argument("--udp-port", type=int, default=int(os.environ.get("SBHELPER_UDP_PORT", DEFAULT_UDP_PORT)),
                    help="peer link port (0 = any)")
    ap.add_argument("--room", default=DEFAULT_ROOM, help="matchmaker room (two digits)")
    ap.add_argument("--matchmaker", help="match_service.php URL (default: the installed netlink.py's)")
    ap.add_argument("--stun", default="%s:%d" % DEFAULT_STUN, help="STUN server host:port")
    ap.add_argument("--log-level", default="info")
    a = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stdout, level=a.log_level.upper(),
                        format="%(asctime)s sbhelper %(levelname)s %(message)s")
    if not re.fullmatch(r"\d\d", a.room):
        log.error("--room must be two digits")
        return 2
    sh, _, sp = a.stun.rpartition(":")
    nl_dir = os.environ.get("SBHELPER_NETLINK")
    mm = (lambda: HttpMatchmaker(a.matchmaker)) if a.matchmaker else (lambda: NetlinkMatchmaker(nl_dir))
    state = a.state_file or os.path.join(os.path.dirname(os.path.abspath(a.player_file)), "sbhelper_state.json")
    try:
        links = Links(port=a.udp_port, room=a.room, matchmaker=mm, stun=(sh, int(sp)), state_file=state)
        srv = Server(Helper(a.player_file, links), a.host, a.port)
    except OSError as e:
        log.error("cannot listen on %s:%d / UDP %d: %s", a.host, a.port, a.udp_port, e)
        return 1
    log.info("version %d listening on %s:%d pid %d; player file %s; links on UDP %d id %s room %s", VERSION, a.host,
             srv.addr[1], os.getpid(), a.player_file, links.port, links.hid.hex(), a.room)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        srv.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        srv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
