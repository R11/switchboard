#!/usr/bin/env python3
"""One console's lockstep session in Beetle, in process: the stock disc, the hook (HARNESS=1 ./build.sh) put in RAM once
0KRNL.BIN is loaded, the helper's own host relay and feed (helper/sbhelper.py) in place of the call, a RAM mailbox in
place of the UART. Seat 1 is this console (Beetle pad 1, scripted); the other seats are scripted bots.

  RIG=<kit> $RIG/.venv/bin/python harness.py STOCK.cue OUT [--seats 10] [--delay 4] [--prog "..."] [--absent 3,4]

--prog: words run in order: p:BTN (seat 1 presses, + for chords), w:N (fields), s:NAME (screenshot), m:MODE (every bot:
idle, select, play, start: Start now and then, abcs: holds A+B+C+START), m:MODE@SEAT, run:N (fields until the hook's run reaches N), skip (Start through the movie), until:ADDR:HEX (fields until those bytes read HEX), peek:ADDR:N, add:ADDR:N (to a 16-bit word). The default program
plays from the title to a Wide-stage battle and prints a JSON summary line last. --record/--replay: write the bundles
sent, or play recorded ones as a watcher; --stall-wait/--stall-every: freeze the console in the round's stream wait
while its drive reads on (a faster drive); --snap: dump work RAM high while waiting for those runs' bundles.
"""

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "helper"))
import sbhelper as sb  # noqa: E402
from beetle import Saturn  # noqa: E402

HOOK_BASE = 0x06005194
GETPER, GETPER_LIT = 0x06098EA4, 0x06007514
STEP, STEP_LIT = 0x06029364, 0x060070D0
TEXT2_STOCK = bytes.fromhex("4d0b0009")   # 0KRNL.BIN's first word at hook.ld's .text2
SEED = 0x06005FFC
SAVE = 0x06002EB0                   # the switchboard's shared save block (mkdisc --save BOMBERSO_01:06002EB0:C)
SAVE_PREFIX = 0x060B6B58            # mkbomb.py's rename of every save file: BOMBERSS_ -> BOMBERSO_
TICKS = 0x06006038
COUNT, TYPES = 0x0600606E, 0x06006062
DIRS = (0x80, 0x20, 0x40, 0x10)     # R D L U in the game's high byte
PAD_B, PAD_C, PAD_A, START_BIT = 0x01, 0x02, 0x04, 0x08

# The intro movie skipped, then from the title (the hook's title waits for START) through GAME MODE and BATTLE GAME to a Wide-stage battle.
PROG = ("skip w:300 s:title p:start w:200 p:a w:200 p:down w:30 p:a w:700 s:stadium p:a w:150 p:a w:120 p:right w:30 s:players peek:060C1235:1 p:a w:60 p:a w:60 "
        "p:a w:90 p:a w:90 p:a w:90 p:a w:90 p:a w:90 p:a w:180 p:a w:90 s:select m:select p:a w:600 s:picked m:idle "
        "p:a w:120 p:a w:640 s:stage p:a w:600 s:battle m:play w:600 s:battle10 w:600 s:battle20")


def bot(mode, seat, run):
    if mode == "select":                # C now and then: picks a character, confirms
        return PAD_C if run % 40 < 3 else 0
    if mode == "sync":                  # a console whose movie is over
        return sb.LS_SYNC[1]
    if mode == "start":                 # Start now and then: skips a movie
        return START_BIT if run % 60 < 4 else 0
    if mode == "abcs":
        return START_BIT | PAD_A | PAD_C | PAD_B
    if mode == "play":
        b = DIRS[((run >> 6) + seat) & 3]
        return b | PAD_C if ((run + seat * 16) & 127) < 4 else b
    return 0


class Harness:
    def __init__(self, cue, out, seats, delay, absent=(), hook=None, jitter=0.0, slow=0, replay=None, stall_wait=0,
                 snaps=(), stall_every=0, save=None, own=False):
        self.s = Saturn(cue, out, multitap=(True, True), pads=1)
        self.save, self.own = save, own     # BupDir + data (b"": the host has none), as the switchboard leaves it
        self.out = Path(out)
        self.rec = {}                   # every bundle sent, by frame
        self.replay = replay            # bundles to play as a watcher: our own pads go nowhere
        self.stall_wait, self.withhold = stall_wait, 0      # at each stream wait's start, nothing sent for N fields
        self.stall_every = stall_every  # then N fields more after each field sent until this console is ready
        self.snaps = sorted(snaps)      # runs to stop at (waiting for that run's bundle) and dump work RAM high
        self.wait_seen = self.ready_seen = 0
        self.syncs = []                 # per stream wait: [run at its start, run when ready, fields held]
        self.movie_syncs = []           # per movie's end: [run at its start, run at its release]
        self.movie_seen = self.movie_wait = False
        self.movie_slow = 0             # seat 2 a console whose movies end this many runs after ours
        self.seats, self.delay = seats, delay
        self.relay = sb.LsRelay(seats, delay, clock=lambda: 0.0)
        self.relay.consoles = {0, 1} if slow else {0}     # --movie-slow sets it too
        self.slow, self.synced = slow, 0     # seat 2 a console that reaches each sync point `slow` runs after us
        self.relay.absent = set(absent)
        self.fields = 0
        self.feed = sb.LsFeed(0, seats, delay, clock=lambda: self.fields * sb.LS_FIELD_S)
        self.feed.queue_v2 = min(8, sb.LS_QUEUE2)       # a HARNESS=1 hook holds 8
        self.modes = ["idle"] * seats
        self.tx = 0
        self.bot_next = 0               # the next frame the bots have put a pad for
        hook = Path(hook or HERE / "build-harness" / "hook.bin")
        sym = dict((l.split()[2], int(l.split()[0], 16)) for l in (hook.with_suffix(".sym")).read_text().splitlines()
                   if len(l.split()) == 3)
        assert sym["_hook_getper"] == HOOK_BASE
        self.hook, self.step, self.S, self.G = hook.read_bytes(), sym["_hook_step"], sym["_S"], sym["_G"]
        n = sym["_hook_end"] - HOOK_BASE
        self.hook, self.text2, self.T2 = self.hook[:n], self.hook[n:], sym["_text2"]
        self.MB, self.started = sym["_mb"], sym["_started"]
        self.RX, self.TX = self.MB + 0x10, self.MB + 0x90
        self.armed = False
        self.fields = 0
        self.jitter, self.rng = jitter, random.Random(1)
        self.up = sb.LsUpParser()
        self.ready = 0
        self.ready_stalls = self.ready_bad = 0  # stall packets sent while the hook said ready; of them, not the sync pad
        self.first, self.hashes, self.hash_split = {}, 0, 0  # a run's first packet; state hashes the helper took; of them,
                                                            # not the one the run's step sends
        self.desync_hashes = 0
        self.checks = {}                # run: the 6-bit check the helper took
        self.pending, self.next_rp, self.stuck, self.sent_one = [], 0, 0, False
        self.locals, self.local_play, self.bot_at = {}, None, []

    def u32(self, a):
        return int.from_bytes(self.s.peek(a, 4), "big")

    def arm(self):
        """Once 0KRNL.BIN is in: the hook, the switchboard's START seed and save, then the two literals. The mailbox is
        in the IP's security code, which may still be running: the hook clears it as it starts."""
        if self.u32(GETPER_LIT) != GETPER or self.u32(STEP_LIT) != STEP:
            return
        self.s.poke(HOOK_BASE, self.hook)
        self.s.poke(SEED, sb.ls_start_seed(self.seats).to_bytes(4, "big"))
        if self.save is not None:
            n = max(0, len(self.save) - 36)
            self.s.poke(SAVE, b"SAV1" + n.to_bytes(2, "big") + int(self.own).to_bytes(2, "big") + (self.save if n else b""))
        self.s.poke(GETPER_LIT, HOOK_BASE.to_bytes(4, "big"))
        self.s.poke(STEP_LIT, self.step.to_bytes(4, "big"))
        self.armed = True

    def pump(self):
        if not self.armed:
            self.arm()
            return
        if self.s.peek(SAVE_PREFIX, 9) == b"BOMBERSS_":     # once that sector of 0KRNL.BIN is in
            self.s.poke(SAVE_PREFIX, b"BOMBERSO_")
        if self.s.peek(self.T2, 4) == TEXT2_STOCK:          # mkbomb.py writes .text2 into 0KRNL.BIN
            self.s.poke(self.T2, self.text2)
        if not self.s.peek(self.started, 1)[0]:    # nothing to read or send yet; the jitter draws as for a field
            if self.jitter:
                self.rng.random()
            return
        head = self.s.peek(self.MB + 2, 1)[0]
        ready = self.s.peek(self.G + 1, 1)[0]     # hook.c's G.ready
        data = b""
        while self.tx != head:
            data += self.s.peek(self.TX + self.tx, 1)
            self.tx = (self.tx + 1) & 0x3F
        for fr8, pad, info, _ in self.up.feed(data):
            r = self.feed._unwrap(fr8) if self.feed.run >= 0 else fr8     # a v2 hook skips runs: whole run numbers
            if r % 4 == 0:                  # the helper takes a run's first packet, its hash if it has one
                if r not in self.first:
                    self.first[r] = info
                    if info & sb.LS_VALID:
                        self.checks.setdefault(r, info & 0x3F)
                    self.hashes += bool(info & sb.LS_VALID)
                elif info & sb.LS_VALID and not info & sb.LS_STALL and self.first[r] & sb.LS_VALID:
                    self.hash_split += (self.first.pop(r) & 0x3F) != (info & 0x3F)
            for k in [k for k in self.first if k < r - 64]:
                del self.first[k]
            if info & sb.LS_STALL and ready and self.ready:
                self.ready_stalls += 1
                self.ready_bad += pad != sb.LS_SYNC[1]
        self.ready = ready
        self.watch_sync(ready)
        got = self.feed.feed(data)
        if self.replay is not None:
            self.feed_replay()
            return self.send()
        for frame, pad in got:
            self.locals[frame] = pad
            if self.local_play is not None and pad != sb.LS_SYNC[1]:
                pad = self.local_play.get(frame, 0)     # seat 1 by run: an A/B needs equal input
            self.relay.put(0, frame, pad)
            self.synced = self.synced + 1 if pad == sb.LS_SYNC[1] else 0
            while self.bot_next <= frame:
                for r, m, k in self.bot_at:
                    if r == self.bot_next:
                        self.modes[k] = m
                for k in range(1, self.seats):
                    b = bot(self.modes[k], k, self.bot_next)
                    if k == 1 and (self.slow or self.movie_slow) and \
                            self.synced > (self.movie_slow if self.movie_wait else self.slow):
                        b = sb.LS_SYNC[1]
                    self.relay.put(k, self.bot_next, b)
                self.bot_next += 1
        for f in self.relay.emit():
            self.pending.append(f)
        while self.pending and (not self.snaps or self.pending[0] < self.snaps[0]):
            f = self.pending.pop(0)
            self.rec[f] = bytes(self.relay.bundles[f])
            self.feed.add(f, self.rec[f])
        self.send()

    def feed_replay(self):
        while self.next_rp < len(self.replay) and (not self.snaps or self.next_rp < self.snaps[0]) and \
                self.next_rp < self.feed.sent + 64:
            self.rec[self.next_rp] = self.replay[self.next_rp]
            self.feed.add(self.next_rp, self.replay[self.next_rp])
            self.next_rp += 1

    def watch_sync(self, ready):
        """A stream wait's start, its readiness and the fields its step held (S.waited 2 with the run's bundle in)."""
        g = self.s.peek(self.G, 3)
        st = self.state()
        if self.s.peek(self.G + 12, 1)[0]:
            self.movie_seen = True
        if g[0] and not self.wait_seen and self.movie_seen:     # a movie's end, not a stream wait
            self.movie_seen, self.movie_wait = False, True
            self.movie_syncs.append([st["run"], None])
        elif self.movie_wait and not g[0]:
            self.movie_wait = False
            self.movie_syncs[-1][1] = st["run"]
        if self.movie_wait:
            self.wait_seen = g[0]
            return
        if g[0] and not self.wait_seen:
            self.syncs.append([st["run"], None, 0])
            self.withhold = self.stall_wait
        if g[0] and not ready and self.stall_every and self.sent_one:
            self.withhold = self.stall_every    # a console frozen often while its drive reads on: a faster drive
        self.sent_one = False
        if g[0] and ready and not self.ready_seen and self.syncs:
            self.syncs[-1][1] = st["run"]
        if g[0] and self.s.peek(self.S + 14, 1)[0] == 2 and st["rx_next"] > st["run"] and self.syncs:
            self.syncs[-1][2] += 1
        self.wait_seen, self.ready_seen = g[0], g[0] and ready
        self.stuck = self.stuck + 1 if self.snaps and st["run"] == self.snaps[0] and st["rx_next"] <= st["run"] else 0
        if self.stuck == 3:             # in its wait for that run's bundle
            (self.out / ("snap-%d.bin" % self.snaps[0])).write_bytes(self.s.high())
            print("snap", self.snaps.pop(0), flush=True)

    def send(self):
        if self.withhold:
            self.withhold -= 1
            return
        if self.jitter and self.rng.random() < self.jitter:
            return                      # nothing for the Saturn this field: it waits in the next pad read
        self.sent_one = True
        rh, rt = self.s.peek(self.MB, 2)
        room = (rt - rh - 1) & 0x7F
        out = self.feed.out()
        assert len(out) <= room, "rx ring full"
        for b in out:
            self.s.poke(self.RX + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        self.s.poke(self.MB, bytes([rh]))

    def field(self, pads=None):
        self.pump()
        self.s.run(1, pads)
        self.fields += 1

    def wait(self, n, pads=None):
        for _ in range(n):
            self.field(pads)

    def press(self, *buttons):
        self.wait(4, {0: buttons})

    def state(self):
        # lsnet.h's S: run, seats, bytes to 15, rem, extra, aux[4], pads, rx_next; IP bytes until the hook starts
        b = self.s.peek(self.S, 36) if self.s.peek(self.started, 1)[0] else bytes(36)
        return dict(seats=b[4], run=int.from_bytes(b[0:4], "big"), rx_next=int.from_bytes(b[32:36], "big"),
                    stalls=int.from_bytes(b[22:24], "big"), drops=int.from_bytes(b[24:26], "big"),
                    rx_bad=int.from_bytes(b[26:28], "big"), absent=int.from_bytes(self.s.peek(self.G + 8, 2), "big"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--seats", type=int, default=10)
    ap.add_argument("--delay", type=int, default=4)
    ap.add_argument("--absent", default="", help="seats (1-based) with nobody at the start")
    ap.add_argument("--prog", default=PROG)
    ap.add_argument("--hook", help="a HARNESS=1 hook.bin (default build-harness/hook.bin)")
    ap.add_argument("--jitter", type=float, default=0.0,
                    help="fraction of fields the Saturn is sent nothing, with bundles at most one past its run")
    ap.add_argument("--slow", type=int, default=0, help="seat 2 is a console that reaches each sync point N runs later")
    ap.add_argument("--movie-slow", type=int, default=0, help="seat 2 is a console whose movies end N runs after ours")
    ap.add_argument("--record", help="write every bundle sent to this JSON file")
    ap.add_argument("--replay", help="play these recorded bundles as a watcher (our pads go nowhere)")
    ap.add_argument("--stall-wait", type=int, default=0,
                    help="send nothing for N fields from each stream wait's start (the drive reads ahead meanwhile)")
    ap.add_argument("--stall-every", type=int, default=0,
                    help="in a stream wait, until this console is ready, N fields with nothing after each field sent")
    ap.add_argument("--snap", default="", help="runs to stop at, waiting for their bundle, and dump work RAM high")
    ap.add_argument("--bup", help="this console's internal backup RAM (32 KB) at power on; bup-after.bin at the end")
    ap.add_argument("--save", help="the session's shared save: a file of BupDir then data, or 'none' (the host has none)")
    ap.add_argument("--own", action="store_true", help="the shared save is this console's own: it is the host")
    ap.add_argument("--consoles", type=int, default=1, help="seats counted as consoles (a SYNC wait needs their SYNC)")
    ap.add_argument("--bot-at", default="", help="RUN:MODE@SEAT,...: bot modes by run, not by field (an A/B)")
    ap.add_argument("--local-rec", help="write seat 1's pad by run (JSON)")
    ap.add_argument("--local-play", help="seat 1's pad by run from --local-rec's file (SYNC passes through)")
    a = ap.parse_args()
    absent = [int(x) - 1 for x in a.absent.split(",") if x]
    if a.jitter:
        sb.LS_QUEUE = sb.LS_QUEUE2 = 2
    replay = [bytes.fromhex(x) for x in json.loads(Path(a.replay).read_text())] if a.replay else None
    h = Harness(a.cue, a.out, a.seats, a.delay, absent, a.hook, a.jitter, a.slow, replay, a.stall_wait,
                [int(x) for x in a.snap.split(",") if x], a.stall_every,
                None if a.save is None else b"" if a.save == "none" else Path(a.save).read_bytes(), a.own)
    if a.bup:
        h.s.set_bup(Path(a.bup).read_bytes())
    if a.movie_slow:
        h.movie_slow, h.relay.consoles = a.movie_slow, {0, 1}
    if a.consoles > 1:
        h.relay.consoles = set(range(a.consoles))
    for w in filter(None, a.bot_at.split(",")):
        r, _, m = w.partition(":")
        m, _, seat = m.partition("@")
        h.bot_at.append((int(r), m, int(seat) - 1))
    if a.local_play:
        h.local_play = {int(k): v for k, v in json.loads(Path(a.local_play).read_text()).items()}
    while not h.armed:
        h.field()
    for w in a.prog.split():
        k, _, v = w.partition(":")
        if k == "p":
            h.press(*v.split("+"))
        elif k == "w":
            h.wait(int(v))
        elif k == "run":
            while h.state()["run"] < int(v):
                h.field()
        elif k == "skip":               # seat 1's Start in the intro movie, then every console out of it
            while not h.s.peek(h.G + 12, 1)[0]:
                h.field()
            while h.s.peek(h.G + 12, 1)[0]:
                h.press("start")
            while h.s.peek(h.G, 1)[0]:
                h.field()
        elif k == "until":              # until:ADDR:HEX, fields until the bytes there read HEX
            ad, v = v.split(":")
            while h.s.peek(int(ad, 16), len(v) // 2).hex() != v.lower():
                h.field()
            print("until", ad, v, h.fields, json.dumps(h.state()), flush=True)
        elif k == "s":
            print("shot", h.s.shot(v + ".png"), json.dumps(h.state()), flush=True)
        elif k == "m":
            mode, _, seat = v.partition("@")
            for i in ([int(seat) - 1] if seat else range(1, a.seats)):
                h.modes[i] = mode
        elif k == "reset":              # the helper's LS_RESET: the disc must boot again (0KRNL's literal back to stock)
            assert h.u32(GETPER_LIT) == HOOK_BASE
            rh = h.s.peek(h.MB, 1)[0]
            for b in sb.ls_reset():
                h.s.poke(h.RX + rh, bytes([b]))
                rh = (rh + 1) & 0x7F
            h.s.poke(h.MB, bytes([rh]))
            n = next((k for k in range(3000) if h.s.run(1) or h.u32(GETPER_LIT) == GETPER), None)
            h.s.run(240)
            print("reset", json.dumps(dict(fields=n, run=h.state()["run"])), h.s.shot("after_reset.png"), flush=True)
        elif k == "add":                # add:ADDR:N, to a 16-bit word: knocks a console out of step
            ad, n = v.split(":")
            w = int.from_bytes(h.s.peek(int(ad, 16), 2), "big") + int(n)
            h.s.poke(int(ad, 16), (w & 0xFFFF).to_bytes(2, "big"))
        elif k == "peek":
            ad, n = v.split(":")
            print(ad, h.s.peek(int(ad, 16), int(n)).hex(), flush=True)
    if a.local_rec:
        Path(a.local_rec).write_text(json.dumps(h.locals))
    if a.record:
        Path(a.record).write_text(json.dumps([h.rec[f].hex() for f in range(len(h.rec))]))
    (Path(a.out) / "checks.json").write_text(json.dumps(sorted(h.checks.items())))
    (Path(a.out) / "bup-after.bin").write_bytes(h.s.bup())
    st = h.state()
    st.update(syncs=h.syncs, movie_syncs=h.movie_syncs, fields=h.fields, count=h.s.peek(COUNT, 1)[0], types=h.s.peek(TYPES, 12).hex(),
              bundles=h.feed.have, digest=h.feed.digest.hexdigest()[:16], up_bad=h.feed.parser.bad,
              ready_stalls=h.ready_stalls, ready_bad=h.ready_bad, hashes=h.hashes, hash_split=h.hash_split,
              v3=h.feed.v3, every=h.feed.every, spare=h.feed.spare(), rtt=h.feed.rtt, packets=h.feed.packets,
              leaving=h.feed.leaving, hooked=h.u32(GETPER_LIT) == HOOK_BASE)
    print(json.dumps(st), flush=True)


if __name__ == "__main__":
    main()
