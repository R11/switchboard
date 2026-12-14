#!/usr/bin/env python3
"""The library's pure logic against the helper's own code (helper/sbhelper.py), and the built disc's layout.

  /usr/bin/python3 -m unittest -v test_wc2        (from patches/warcraft-ii; needs a host cc)
  WC2_CUE="Redump.cue" WC2_RC2="RC2.cue" WC2_DISC="OUT/AetherOnlineGames/WarCraft II (Aether)/WarCraft II (Aether).cue" /usr/bin/python3 -m unittest -v test_wc2
  /usr/bin/python3 prove_fail.py                   (every mutation of the logic must fail a case)

host_test.c is built from run.h, chan.h and ../common/lsnet.h with the host cc and driven line by line. Codec cases
feed it the helper's encoders; the session cases run two consoles (the C logic, as hook.c runs it) through the
helper's real LsRelay and LsFeed on one virtual clock and check every pair XBExchangeGameData returns on both consoles:
master's and slave's packet k - LIB_Q (before that, both sides' packet 0: XBLIBNET's prefill), whole, in order, the
same on both. Faults: up packets lost on the line (the helper plays the run as the run before), a delay raised and
lowered (bundles repeated, pad frames left out), down bytes lost (the helper goes back). The layout cases read the
built disc (skipped without WC2_CUE, the Redump cue, WC2_RC2, the RC2 cue, and WC2_DISC, the disc mkonline.py made)."""

import importlib.util
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("WC2_REPO") or HERE.parent.parent)
sys.path.insert(0, str(REPO))
import mkdisc  # noqa: E402
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

SRC = ("host_test.c", "run.h", "chan.h")
W = sb.LS_TRANSPORT
Q = 8                   # hook.c LIB_Q
GONE = 30               # hook.c GONE_RUNS
FIELD = 1 / 60.0


class Host:
    """host_test.c built with the host cc in a scratch copy of SRC (a mutant: one replacement in one file) and run."""

    def __init__(self, mutant=None):
        self.top = tempfile.mkdtemp(prefix="wc2ht_")
        self.dir = os.path.join(self.top, "wc2")
        os.mkdir(self.dir)
        for f in SRC:
            shutil.copy(HERE / f, self.dir)
        shutil.copytree(HERE.parent / "common", os.path.join(self.top, "common"))
        if mutant:
            f, a, b = mutant
            p = Path(self.dir) / f
            s = p.read_text()
            assert s.count(a) == 1, (f, a)
            p.write_text(s.replace(a, b))
        exe = os.path.join(self.dir, "ht")
        cc = subprocess.run([shutil.which("cc"), "-O1", "-Wall", "-Wextra", "-Wno-unused-parameter", "-o", exe,
                             os.path.join(self.dir, "host_test.c")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True)
        if cc.returncode:
            raise RuntimeError("host_test.c does not build:\n" + cc.stdout)
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, universal_newlines=True,
                                  bufsize=1)

    def __call__(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        out = self.p.stdout.readline()
        if not out:
            raise RuntimeError("host_test ended at: " + line)
        return out.rstrip("\n")

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(30)
        except Exception:
            self.p.kill()
        shutil.rmtree(self.top, ignore_errors=True)


def h(b):
    return bytes(b).hex()


def kv(line):
    p = line.split()
    return dict((p[i], int(p[i + 1])) for i in range(0, len(p) - 1, 2))


def glue_pkt(c, k, rnd):
    """A packet as RC2's glue builds it: tag (its exchange count), pad_a, pad_b, kind 0x40-0x6F, info, check. Most are
    the game's idle stream slices (kind NET, 8 bytes of 0x00 padding), in stretches of 40, as in a quiet
    stretch of play; the rest random."""
    if (k // 40) % 2:
        return struct.pack(">HHHBBI", k & 0xFFFF, 0, 0, 0x60, rnd.getrandbits(8), 0)
    return struct.pack(">HHHBBI", k & 0xFFFF, rnd.getrandbits(16), rnd.getrandbits(16), rnd.choice((0x60, 0x61, 0x42,
                       0x43, 0x48, 0x4F, 0x53, 0x41, 0x6A)), rnd.getrandbits(8), rnd.getrandbits(32))


# ---------------------------------------------------------------------------------------------------- codec ---

def case_bundles(H):
    """The helper's bundles for console 0 (own slot left out, as LsFeed.out sends them), spans, a rate and a reset."""
    rnd = random.Random(3)
    H("init 0")
    prev = bytes(2 * W)
    for f in range(40):
        cur = bytes(W) + bytes(rnd.getrandbits(8) for _ in range(W)) if f % 3 else prev
        H("setrun 0 %d" % f)
        H("rx 0 " + h(sb.ls_down(f, prev, cur, W)))
        assert H("row 0 %d" % f) == "%s %s" % (h(cur[:W]), h(cur[W:])), f
        prev = cur
    st = kv(H("state 0"))
    assert (st["rx_next"], st["rx_bad"]) == (40, 0), st
    H("rx 0 " + h(sb.ls_span(40, 0)))
    H("rx 0 " + h(sb.ls_rate(40, 1)))
    st = kv(H("state 0"))
    assert (st["v2"], st["v3"], st["every"]) == (1, 1, 1), st
    bad = bytearray(sb.ls_down(40, prev, bytes(W) + bytes([7] * W), W))
    bad[-1] ^= 0x55
    H("rx 0 " + h(bad))
    assert kv(H("state 0"))["rx_bad"] == 1
    H("rx 0 " + h(sb.ls_pad_reset(sb.ls_reset())))
    assert kv(H("state 0"))["reset"] == 1


def case_packets(H):
    """Our up packets parse with the helper's own parser at LS_TRANSPORT: A5, then A6 after a span of 0, then A4 with
    LEAD (it takes RESET) after a rate; the slot is the channel's."""
    H("init 1")
    up, out = sb.LsUpParser(W), []
    for r in range(3):
        H("rx 1 " + h(sb.ls_down(r, bytes(2 * W), bytes(2 * W), W)))
    pkt = H("begin 1 0").split()[0]
    out += up.feed(bytes.fromhex(pkt))
    assert out and out[-1][0] == 0 and out[-1][3] is None and pkt[:2] == "a5", (pkt, out)
    assert out[-1][2] == 0, out         # run % 4 == 0: no hash (the helper's compare would see false desyncs)
    H("end 1 0")
    H("rx 1 " + h(sb.ls_span(3, 0)))
    pkt = H("begin 1 0").split()[0]
    assert pkt[:2] == "a6", pkt
    H("end 1 0")
    H("rx 1 " + h(sb.ls_rate(3, 1)))
    pkt = H("begin 1 0").split()[0]
    got = up.feed(bytes.fromhex(pkt))
    assert pkt[:2] == "a4" and len(bytes.fromhex(pkt)) == 17 and got[0][3] & sb.LS_LEAD_RESET, (pkt, got)
    slot = got[0][1].to_bytes(W, "big")
    assert slot[5] == 0x7E and slot[0] == 2 and got[0][2] & sb.LS_VALID and got[0][0] == 2, (slot.hex(), got)
    assert up.bad == 0


def case_seat(H):
    """The seat comes from the runs played: only the other console's slot changes in ours; a watcher sees both."""
    for c, other in ((0, 1), (1, 0)):
        H("init %d" % c)
        prev = bytes(2 * W)
        for f in range(9):
            cur = bytearray(2 * W)
            cur[other * W:other * W + W] = bytes([f + 1] + [0] * 4 + [0x7E] + [0] * 6)
            H("rx %d %s" % (c, h(sb.ls_down(f, prev, bytes(cur), W))))
            H("end %d %d" % (c, other))
            prev = bytes(cur)
            assert kv(H("state %d" % c))["seat"] == (2 if f < 7 else c), (c, f)
    H("init 0")
    prev = bytes(2 * W)
    for f in range(3):
        cur = bytes([f + 1] * (2 * W))
        H("rx 0 " + h(sb.ls_down(f, prev, cur, W)))
        H("end 0 1")
        prev = cur
    assert kv(H("state 0"))["seat"] == 3


# ------------------------------------------------------------------------------------------------- channel ---

def slot_of(pkt, ack, nak=0):
    return pkt[1:2] + pkt[2:6] + bytes([pkt[6] | (0x80 if nak else 0), pkt[7]]) + pkt[8:12] + bytes([ack & 0xFF])


def case_channel(H):
    """In order only: a repeat is dropped, one ahead sets NAK until the missing one comes; an ack moves on; a NAK
    sends again from the ack; a silent loss is sent again after twice the longest ack; the pair is master's first."""
    rnd = random.Random(5)
    H("init 0")
    P = [glue_pkt(1, k, rnd) for k in range(6)]
    run = 100
    H("peer 0 %d %s" % (run, h(slot_of(P[0], 0))))
    H("peer 0 %d %s" % (run, h(slot_of(P[0], 0))))           # a repeat
    H("peer 0 %d %s" % (run, h(slot_of(P[2], 0))))           # 1 missing
    st = kv(H("chan 0"))
    assert (st["exp"], st["dups"], st["gaps"], st["nak"]) == (1, 1, 1, 1), st
    assert H("slot 0 %d" % run)[10:12] == "fe"                # hello with NAK: kind 7E | 80
    H("peer 0 %d %s" % (run, h(slot_of(P[1], 0))))
    H("peer 0 %d %s" % (run, h(slot_of(P[2], 0))))
    st = kv(H("chan 0"))
    assert (st["exp"], st["nak"]) == (3, 0), st
    mine = [glue_pkt(0, k, rnd) for k in range(6)]
    for p in mine:
        H("put 0 " + h(p))
    sent = [bytes.fromhex(H("slot 0 %d" % (run + 1 + k))) for k in range(6)]
    assert [s[0] for s in sent] == list(range(6)) and sent[0][11] == 3 and sent[0][1:5] == mine[0][2:6], sent[0]
    assert H("pair 0 1 1") == "%s %s" % (h(mine[1]), h(P[1])) and H("pair 0 2 0") == "%s %s" % (h(P[2]), h(mine[2]))
    H("peer 0 %d %s" % (run + 9, h(slot_of(P[3], 4, nak=1))))     # acks 0-3, then a NAK: back to 4
    st = kv(H("chan 0"))
    assert (st["acked"], st["next_tx"], st["rewinds"]) == (4, 4, 1), st
    assert bytes.fromhex(H("slot 0 %d" % (run + 10)))[0] == 4
    lat = kv(H("chan 0"))["lat"]
    for r in range(run + 11, run + 11 + 2 * lat + 12):            # nothing more: a silent go-back to 5
        H("slot 0 %d" % r)
    st = kv(H("chan 0"))
    assert st["rewinds"] == 2 and st["acked"] == 4, st


# ------------------------------------------------------------------------------------------------- session ---

class Session:
    """Two consoles (the C logic as hook.c runs it) and the helper's relay and feeds, on one virtual clock."""

    def __init__(self, H, n, seed=1, delay=6, drop_up=(), delays=(), drop_down=(), line=0.03, every=2, leave=None,
                 combo=None):
        self.H, self.n, self.rnd = H, n, random.Random(seed)
        self.t = 1000.0
        clock = lambda: self.t
        self.relay = sb.LsRelay(2, delay, clock, width=W)
        self.feeds = [sb.LsFeed(c, 2, delay, clock, width=W) for c in range(2)]
        self.up = [[] for _ in range(2)]        # (arrival time, bytes) towards the helper
        self.down = [[] for _ in range(2)]      # (arrival time, bytes) towards the Saturn
        self.drop_up, self.delays, self.drop_down = set(drop_up), dict(delays), set(drop_down)
        self.line, self.every = line, every
        self.pkts = [[glue_pkt(c, k, self.rnd) for k in range(n)] for c in range(2)]
        self.pairs = [{}, {}]
        self.ups = [0, 0]
        self.downs = [0, 0]
        self.done = [False, False]
        self.seat = [None, None]
        self.leave = leave                      # (console, exchange): it stops there and the host gives up on its seat
        self.combo = combo                      # (console, exchange): its player holds A+B+C+Start there
        self.idle = [0, 0]
        self.k = [0, 0]
        self.gone = [None, None]                # the exchange at which a console saw the other leave (GONE_RUNS)
        self.flagged = [None, None]             # the exchange at which a console's player left
        for c in range(2):
            H("init %d" % c)
        self.gens = [self.console(c) for c in range(2)]

    def send(self, c, line):
        p = line.split()
        hexs = p[0] if len(p) == 2 else ""
        if not hexs:
            return
        self.ups[c] += 1
        if self.ups[c] in self.drop_up:
            return                              # lost on the way up
        self.up[c].append((self.t + self.line, bytes.fromhex(hexs)))

    def rx(self, c):
        """The bytes that arrived; whether this run's bundle is here (None: nothing arrived)."""
        if not self.down[c] or self.down[c][0][0] > self.t:
            return None
        due = [d for d in self.down[c] if d[0] <= self.t]
        self.down[c] = self.down[c][len(due):]
        return self.H("rx %d %s" % (c, h(b"".join(d[1] for d in due)))) == "ok 1"

    def run_once(self, c, peer):
        H = self.H
        have = self.rx(c)
        self.send(c, H("begin %d 0" % c))
        if not (have or (have is None and H("have %d" % c) == "1")):
            self.send(c, H("stall %d 1" % c))
            t0 = self.t
            while True:
                yield
                if self.rx(c):
                    self.send(c, H("came %d" % c))
                    break
                if self.t - t0 >= 30 * FIELD:
                    t0 = self.t
                    self.send(c, H("stall %d 0" % c))
        H("end %d %d" % (c, peer))
        if self.seat[c] is not None:            # hook.c run_once: GONE_RUNS idle slots in a row: this console leaves
            self.idle[c] = self.idle[c] + 1 if H("idle %d %d" % (c, peer)) == "1" else 0
            if self.idle[c] >= GONE and self.gone[c] is None:
                self.gone[c] = self.k[c]
                H("flag %d" % c)

    def console(self, c):
        H = self.H
        while True:                             # XBInitXBAND: the seat
            st = kv(H("state %d" % c))
            if st["seat"] != 2:
                break
            yield from self.run_once(c, 0)
        assert st["seat"] in (0, 1), st
        self.seat[c] = st["seat"]
        peer = st["seat"] ^ 1
        for k in range(self.n):                 # XBExchangeGameData, one every `every` fields at most
            self.k[c] = k
            t_next = self.t + self.every * FIELD
            if self.leave and self.leave[0] == c and k == self.leave[1]:
                self.relay.dead.add(c)          # "it plays on as an idle pad" (sbhelper seat_left)
                self.done[c] = True
                while True:
                    yield
            if self.combo and self.combo[0] == c and k == self.combo[1]:
                self.flagged[c] = k
                H("flag %d" % c)
            while H("room %d" % c) != "1":
                yield from self.run_once(c, peer)
            H("put %d %s" % (c, h(self.pkts[c][k])))
            yield from self.run_once(c, peer)
            want = max(0, k - Q)                # hook.c x_exchange: before Q, the pair of exchange 0
            while H("ready %d %d" % (c, want)) != "1":
                yield from self.run_once(c, peer)
            self.pairs[c][k] = H("pair %d %d %d" % (c, want, int(self.seat[c] == 0)))
            while self.t < t_next:
                yield
        self.done[c] = True
        while True:                             # the glue goes on calling; nothing more is checked
            yield

    def helper(self):
        for c in range(2):
            due = [d for d in self.up[c] if d[0] <= self.t]
            self.up[c] = [d for d in self.up[c] if d[0] > self.t]
            for _, data in due:
                for fr, pad in self.feeds[c].feed(data):
                    self.relay.put(c, fr, pad)
            if self.feeds[c].leaving and (self.gone[c] is not None or self.flagged[c] is not None):
                self.done[c] = True             # the helper ends its game and resets it (sbhelper our_player_left)
        for fr in [fr for fr in self.delays if fr <= self.relay.next]:
            self.relay.add_delay(self.delays.pop(fr))
        for fr in self.relay.emit():
            for f in self.feeds:
                f.add(fr, self.relay.bundles[fr])
        for c in range(2):
            data = self.feeds[c].out()
            if data:
                self.downs[c] += 1
                if self.downs[c] in self.drop_down:
                    data = data[:1] + data[2:]  # a byte lost (an overrun)
                self.down[c].append((self.t + self.line, data))

    def play(self, limit_s):
        end = self.t + limit_s
        while self.t < end and not all(self.done):
            self.t += 0.002
            self.helper()
            for g in self.gens:
                next(g)
        return self.t - (end - limit_s)

    def check(self):
        master = self.seat.index(0)
        slave = master ^ 1
        assert all(self.done) and self.gone == [None, None], ("not done", self.gone, [len(p) for p in self.pairs],
                                                              self.H("chan 0"), self.H("chan 1"))
        for c in range(2):
            for k in range(self.n):
                j = max(0, k - Q)               # XBLIBNET's prefill: copies of each side's first packet
                want = "%s %s" % (h(self.pkts[master][j]), h(self.pkts[slave][j]))
                assert self.pairs[c][k] == want, (c, k, self.pairs[c][k], want)


def case_clean(H):
    """A clean line: 600 exchanges (past a tag's low byte twice), every pair right on both, near the glue's pace."""
    s = Session(H, 320)
    took = s.play(120)
    s.check()
    assert sorted(s.seat) == [0, 1]
    assert took < 320 * 2 * FIELD * 1.3, took
    st = [kv(H("chan %d" % c)) for c in range(2)]
    assert all(x["rewinds"] == 0 and x["gaps"] == 0 for x in st), st
    return took


def case_up_lost(H):
    """Up packets lost: the helper plays each such run as the run before; the gap is asked for again and filled."""
    s = Session(H, 300, seed=2, drop_up=(40, 41, 97, 150, 151, 152, 300, 455))
    s.play(200)
    s.check()
    st = [kv(H("chan %d" % c)) for c in range(2)]
    assert sum(x["rewinds"] for x in st) >= 2 and sum(x["gaps"] for x in st) >= 2, st


def case_delay(H):
    """The host raises the delay (bundles repeated: every slot twice) and lowers it (pad frames left out)."""
    s = Session(H, 300, seed=3, delays={120: 4, 200: 3, 280: -5})
    s.play(200)
    s.check()
    assert sum(kv(H("chan %d" % c))["dups"] for c in range(2)) > 0


def case_peer_gone(H):
    """The other console stops and the host plays its seat as an idle pad: within GONE runs this one sees it left and
    leaves too (LEAD 0x80: its helper ends the game and resets it); until then every pair was right."""
    s = Session(H, 200, seed=6, leave=(1, 100))
    s.play(120)
    assert s.gone[0] is not None and 100 <= s.gone[0] <= 100 + Q + 2, s.gone
    assert s.feeds[0].leaving, "the survivor never said it leaves"
    master = s.seat.index(0)
    for k in range(s.gone[0]):
        j = max(0, k - Q)
        assert s.pairs[0][k] == "%s %s" % (h(s.pkts[master][j]), h(s.pkts[master ^ 1][j])), k


def case_combo(H):
    """A+B+C+Start on one console (either seat): from the next packet that goes up it says LEAD 0x80 and its helper
    idles its slot; the other console sees the idle slot and leaves too within GONE runs. Before it, no leave and every
    pair right on both."""
    for who in (0, 1):
        s = Session(H, 160, seed=9 + who, combo=(who, 90))
        s.play(120)
        other = who ^ 1
        assert s.flagged[who] == 90 and s.feeds[who].leaving, (who, s.flagged)
        assert s.gone[other] is not None and 90 <= s.gone[other] <= 90 + Q + 4 and s.feeds[other].leaving, s.gone
        master = s.seat.index(0)
        for c in range(2):
            for k in range(80):
                j = max(0, k - Q)
                assert s.pairs[c][k] == "%s %s" % (h(s.pkts[master][j]), h(s.pkts[master ^ 1][j])), (who, c, k)


def case_leave(H):
    """After the glue's own quit (XBCloseSession, both consoles past its END barrier; hook.c leave()) every packet says
    LEAD 0x80 and the runs the helper still bundles are stepped through, so the host's stop frame is reached at once.
    A session without a press or a close has no leave."""
    s = Session(H, 40, seed=8)
    s.play(60)
    s.check()
    assert not any(f.leaving for f in s.feeds), "a leave before the close"
    for c in range(2):
        st = kv(H("state %d" % c))
        assert st["leave"] == 0, st
        pkt = H("leave %d 1" % c).split()[0]                # the close: says it at once
        st2 = kv(H("state %d" % c))
        assert st2["leave"] == 1 and st2["run"] == st["rx_next"], (st, st2)    # every held bundle stepped through
        (got,) = sb.LsUpParser(W).feed(bytes.fromhex(pkt))
        assert got[0] == st2["run"] & 0xFF and got[3] & sb.LS_LEAD_LEAVE and got[3] & sb.LS_LEAD_RESET, got
        s.feeds[c].feed(bytes.fromhex(pkt))
        assert s.feeds[c].leaving, c                        # the helper's own feed takes it as our player leaving
        assert H("leave %d 0" % c) == " .", "nothing new: no packet"
        (got,) = sb.LsUpParser(W).feed(bytes.fromhex(H("leave %d 1" % c).split()[0]))     # said again (30 fields)
        assert got[0] == st2["run"] & 0xFF and got[3] & sb.LS_LEAD_LEAVE, got
        H("rx %d %s" % (c, h(sb.ls_down(st2["run"], bytes(2 * W), bytes(2 * W), W))))
        pkt = H("leave %d 0" % c).split()[0]                # a bundle came: the next run, still leaving
        (got,) = sb.LsUpParser(W).feed(bytes.fromhex(pkt))
        assert got[0] == (st2["run"] + 1) & 0xFF and got[3] & sb.LS_LEAD_LEAVE, got
        assert kv(H("state %d" % c))["run"] == st2["run"] + 1
    assert sb.LS_LEAD_LEAVE == 0x80


def lib_leave_paths(src):
    """hook.c: A+B+C+Start on the game's port-1 pad (active high, 0x0F00) and the other console gone both start a
    leave; after the close XBHangupModem goes to leave(), which bounds its wait for the helper's RESET (the call gone,
    or LEAVE_FIELDS), as the VBL task bounds any leave. Returns what is missing."""
    def body(head):
        return src.split(head, 1)[-1].split("\n}\n", 1)[0]
    run, hang, lv, vbl = (body(x) for x in ("static void __attribute__((noinline)) run_once(void)",
                                            "static u32 x_hangup(void)",
                                            "static void __attribute__((noreturn)) leave(void)",
                                            "static u32 x_vbl(void)"))
    need = {"run_once: the combo": "if ((REG16(WC2_PAD) & 0x0F00) == 0x0F00)\n        leave_start();" in run,
            "run_once: the other gone": "if (t_gone >= GONE_RUNS)\n        leave_start();" in run,
            "the pad": "#define WC2_PAD      0x060FCFBCUL" in src,
            "LEAD": "#define LS_LEAVE_OF(pad) t_leave" in src,
            "x_hangup: if (t_closed) leave();": "if (t_closed)\n        leave();" in hang,
            "leave: run_leave": "run_leave(again)" in lv, "leave: the call gone": "ls_rd(LS_MSR) & 0x80" in lv,
            "leave: bounded": "LEAVE_FIELDS" in lv, "leave: rx (RESET)": "ls_rx();" in lv,
            "vbl: bounded": "if (t_leave && t_fields - t_leave_at >= LEAVE_FIELDS)\n        ls_sysres();" in vbl}
    return [k for k, v in need.items() if not v]


class Leave(unittest.TestCase):
    def test_the_combo_the_other_gone_and_the_close_all_leave(self):
        src = (HERE / "hook.c").read_text()
        self.assertEqual(lib_leave_paths(src), [])
        for old, new, miss in (("if (t_closed)\n        leave();", "if (t_closed)\n        ls_sysres();",
                                "x_hangup: if (t_closed) leave();"),
                               ("if (t_gone >= GONE_RUNS)\n        leave_start();",
                                "if (t_gone >= GONE_RUNS)\n        ls_sysres();", "run_once: the other gone"),
                               ("& 0x0F00) == 0x0F00)", "& 0x0700) == 0x0700)", "run_once: the combo")):
            bad = src.replace(old, new, 1)
            self.assertNotEqual(bad, src)
            self.assertEqual(lib_leave_paths(bad), [miss])     # the check can fail


def case_down_lost(H):
    """Down bytes lost: the hook's STALL makes the helper go back; bundles come again, some twice."""
    s = Session(H, 280, seed=4, drop_down=(30, 31, 160, 400))
    s.play(200)
    s.check()
    assert sum(f.naks for f in s.feeds) > 0, [f.naks for f in s.feeds]     # the helper went back


CASES = (case_bundles, case_packets, case_seat, case_channel, case_leave, case_combo, case_peer_gone, case_clean,
         case_up_lost, case_delay, case_down_lost)


def run_cases(H, first=False):
    failed = []
    for case in CASES:
        try:
            case(H)
        except Exception as e:          # noqa: BLE001
            failed.append((case.__name__, repr(e)[:300]))
            if first:
                break
    return failed


@unittest.skipUnless(shutil.which("cc"), "no host cc")
class Logic(unittest.TestCase):
    def test_cases(self):
        H = Host()
        try:
            failed = run_cases(H)
        finally:
            H.close()
        self.assertEqual(failed, [])


# -------------------------------------------------------------------------------------------------- layout ---

class Layout(unittest.TestCase):
    """The built disc against RC2 and the Redump image (mkwc2.py): in RC2's files only the library bytes, the stub's one
    zero entry and GAMEINFO's title changed; the system IP is the retail one with the first read and the AIP's jump at
    LOADER; no library data the retail disc lacks; the audio tracks are the retail ones."""

    @classmethod
    def setUpClass(cls):
        cls.disc, cls.retail, cls.rc2 = (os.environ.get(k) for k in ("WC2_DISC", "WC2_CUE", "WC2_RC2"))
        if not (cls.disc and cls.retail and cls.rc2 and (HERE / "build" / "hook.sym").exists()):
            raise unittest.SkipTest("needs WC2_CUE (Redump), WC2_RC2 (RC2), WC2_DISC (the SBWC2 cue) and build/")
        sys.path.insert(0, str(HERE))
        import mkwc2
        cls.mk = mkwc2

    def files(self, cue):
        return self.mk.read_files(Path(cue))

    def tracks(self, cue):
        cue = Path(cue)
        return [Path(cue).parent / f for f in mkdisc.parse_cue(cue)]

    def test_only_the_library_the_mailbox_hole_and_the_title_changed(self):
        new, old = self.files(self.disc), self.files(self.rc2)
        mk = self.mk
        lib = (HERE / "build" / "hook.bin").read_bytes()
        a, b = old["RALLY/0"], new["RALLY/0"]
        self.assertEqual(len(a), len(b))
        o = mk.LIB_SRC - mk.LOAD
        self.assertEqual(b[o:o + len(lib)], lib)
        self.assertEqual(b[o + len(lib):o + mk.LIB_SIZE], bytes(mk.LIB_SIZE - len(lib)))
        diff = [i for i in range(len(a)) if a[i] != b[i] and not o <= i < o + mk.LIB_SIZE]
        z = mk.ZERO + 8 * mk.ZERO_TAIL
        self.assertTrue(all(z <= i < z + 8 for i in diff), [hex(i) for i in diff])
        self.assertEqual(struct.unpack_from(">II", b, z), (mk.MAILBOX + 4, 0x00300000 - mk.MAILBOX - 4))
        self.assertEqual(new["GAMEINFO/GAMEINFO.BIN"][8:8 + len(mk.TITLE)], mk.TITLE)
        for k in old:
            if k not in ("RALLY/0", "GAMEINFO/GAMEINFO.BIN"):
                self.assertEqual(old[k], new[k], k)

    def test_the_system_ip_is_the_retail_one_with_the_first_read_and_the_jump_at_the_loader(self):
        ret, got = (mkdisc.Track(self.tracks(c)[0]) for c in (self.retail, self.disc))
        r, g = (b"".join(t.user(n) for n in range(16)) for t in (ret, got))
        self.assertEqual(r[0xE20:0xE28], bytes.fromhex("d1010009412b0009"))  # mov.l (0xE28),r1; nop; jmp @r1; nop
        self.assertEqual(struct.unpack_from(">II", r, 0xF0)[0], 0x06004000)
        self.assertEqual(struct.unpack_from(">I", r, 0xE28)[0], 0x06004000)
        self.assertEqual(struct.unpack_from(">I", g, 0xF0)[0], 0x00280000)
        self.assertEqual(struct.unpack_from(">I", g, 0xE28)[0], 0x00280000)
        back = bytearray(g)
        back[0xF0:0xF4] = back[0xE28:0xE2C] = struct.pack(">I", 0x06004000)
        self.assertEqual([hex(i) for i in range(len(r)) if r[i] != back[i]][:40], [])
        for n in range(16):
            self.assertEqual(bytes(got.data[n * mkdisc.SECTOR:(n + 1) * mkdisc.SECTOR]),
                             mkdisc.mode1_sector(n, got.user(n)), n)

    def test_no_library_data_the_retail_disc_lacks(self):
        import mkaether
        ret, got = (self.tracks(c)[0].read_bytes() for c in (self.retail, self.disc))
        self.assertEqual(mkaether.unread_added(ret, got), {})

    def test_the_other_tracks_are_the_retail_ones(self):
        ret, got = self.tracks(self.retail), self.tracks(self.disc)
        self.assertEqual(len(ret), len(got))
        for a, b in zip(ret[1:], got[1:]):
            self.assertEqual(a.read_bytes(), b.read_bytes(), b)

    def test_the_builder_refuses_anything_but_rc2(self):
        old = self.files(self.rc2)
        bad = dict(old)
        r0 = bytearray(old["RALLY/0"])
        r0[self.mk.ZERO + 8 * self.mk.ZERO_TAIL + 3] ^= 1
        bad["RALLY/0"] = bytes(r0)
        lib = (HERE / "build" / "hook.bin").read_bytes()
        with self.assertRaises(SystemExit):
            self.mk.patch_files(bad, lib, self.mk.symbols(HERE / "build" / "hook.sym"))


class Inputs(unittest.TestCase):
    """mkwc2.py's inputs: the Redump image, RC2 built from it, and the boot IP made from the Redump one."""

    @classmethod
    def setUpClass(cls):
        cls.retail, cls.rc2 = os.environ.get("WC2_CUE"), os.environ.get("WC2_RC2")
        if not (cls.retail and cls.rc2 and (HERE / "build" / "hook.sym").exists()):
            raise unittest.SkipTest("needs WC2_CUE (Redump), WC2_RC2 (RC2) and build/")
        sys.path.insert(0, str(HERE))
        import mkwc2
        cls.mk = mkwc2
        cue = Path(cls.retail)
        t1 = mkdisc.Track(cue.parent / mkdisc.parse_cue(cue)[0])
        cls.ip = b"".join(t1.user(n) for n in range(16))

    def test_the_boot_ip_is_the_retail_one_with_the_first_read_and_the_jump_at_the_loader(self):
        got = self.mk.boot_ip(self.ip)
        self.assertEqual(struct.unpack_from(">I", got, 0xF0)[0], 0x00280000)
        self.assertEqual(struct.unpack_from(">I", got, 0xE28)[0], 0x00280000)
        back = bytearray(got)
        back[0xF0:0xF4] = back[0xE28:0xE2C] = struct.pack(">I", 0x06004000)
        self.assertEqual(bytes(back), self.ip)

    def test_the_boot_ip_refuses_an_ip_that_is_not_the_retail_one(self):
        ip = bytearray(self.ip)
        ip[0x41] ^= 1
        with self.assertRaises(SystemExit):
            self.mk.boot_ip(bytes(ip))

    def test_the_builder_takes_the_redump_image_and_rc2_only(self):
        hook = str(HERE / "build" / "hook.bin")
        for src, rc2, why in ((self.rc2, self.rc2, "is not the Redump image's"), (self.retail, self.retail,
                                                                                   "is not RC2's")):
            with tempfile.TemporaryDirectory() as d:
                r = subprocess.run([sys.executable, str(HERE / "mkwc2.py"), src, d, "--rc2", rc2, "--hook", hook],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn(why, r.stdout)
                self.assertFalse(list(Path(d).iterdir()), r.stdout)


class Online(unittest.TestCase):
    """mkonline.py's SBWC2: made from the Redump image (the feed's source), RC2 a build-side input like lib/, and the
    library data nothing reads zeroed (mkdisc.py --zero-unread)."""

    def test_the_entry(self):
        sys.path.insert(0, str(HERE))
        import mkonline
        import mkwc2
        g = mkonline.GAMES["SBWC2"]
        self.assertEqual(g.md5, mkwc2.RETAIL_MD5)
        self.assertEqual(g.md5, "634edb3622c00b75f55bbcf8d377420e")
        self.assertTrue(g.retail)
        self.assertNotIn("XBAND build", g.source)
        self.assertIn("--rc2", g.patch[2])
        self.assertEqual(mkwc2.RC2_MD5, "5c03a0c3748e338d2cadc5173dd3dbe6")

    def test_zero_unread(self):
        import mkonline
        self.assertTrue(mkonline.zero_unread(mkonline.GAMES["SBWC2"].patch))
        self.assertTrue(mkonline.zero_unread(mkonline.GAMES["SBWH4"].patch))
        self.assertTrue(mkonline.zero_unread(mkonline.GAMES["SBKER4"].patch))     # retail, laid out with lib/'s files
        self.assertTrue(mkonline.zero_unread(mkonline.GAMES["SBTDD3"].patch))     # the same since 5b778ac
        for n in ("SBBOMB", "SBGG2", "SBVON"):
            self.assertFalse(mkonline.zero_unread(mkonline.GAMES[n].patch), n)


def touches_mac(asm):
    """Lines of the compiler's own assembly that multiply or touch MACH/MACL (a disassembly would also decode literal
    pools as instructions). RC2's glue may keep MACL across a call into the library."""
    ops = ("mul.", "muls.", "mulu.", "dmuls.", "dmulu.", "mac.")
    return [ln.strip() for ln in asm.splitlines()
            if ln[:1] in (" ", "\t") and (ln.strip().startswith(ops) or "mach" in ln or "macl" in ln)]


@unittest.skipUnless((HERE / "build" / "hook.s").exists(), "needs build/ (build.sh)")
class NoMultiply(unittest.TestCase):
    def test_the_library_never_touches_mach_or_macl(self):
        self.assertEqual(touches_mac((HERE / "build" / "hook.s").read_text()), [])
        self.assertEqual(touches_mac("\tmul.l\tr1,r2\n\tsts\tmacl,r0\n"), ["mul.l\tr1,r2", "sts\tmacl,r0"])  # can fail

    def test_no_undefined_symbols(self):
        self.assertEqual([ln for ln in (HERE / "build" / "hook.sym").read_text().splitlines() if " U " in ln], [])


if __name__ == "__main__":
    unittest.main()
