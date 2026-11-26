#!/usr/bin/env python3
"""One console's lockstep session in Beetle, in process, for the 2-byte-pad hooks (Guardian Heroes, Fighters Megamix):
a --plain disc built with the HARNESS=1 hook (a RAM mailbox at 0x06002800 in place of the UART), the helper's own host
relay and feed (helper/sbhelper.py) in place of the call. Seat 1 is this console (Beetle pad 1, scripted); seat 2 a bot.

  RIG=<kit> $RIG/.venv/bin/python lsharness.py gh|mega PLAIN.cue OUT [--delay 6] [--runs 3000] [--jitter 0.2]
                                                                  [--window 2] [--rare] [--save FILE]

--jitter: the fraction of fields the Saturn is sent nothing; --window: the helper's queue for it (a small one makes it
wait). --rare: the helper never asks for a pad every run (a slow line). --save: a SAV1 shared save (Megamix) put in
place before the hook boots. Prints a JSON summary line last; "pad_bad" counts runs whose pad as the helper rebuilt it
differs from the pad the hook took (the hook logs it, HARNESS only).
"""

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(SWB / "helper"))
sys.path.insert(0, str(SWB / "patches" / "bomberman"))
import sbhelper as sb  # noqa: E402

MB = 0x06002800             # hook.c HARNESS: rx head, rx tail, tx head; rx ring +0x10, tx ring +0x90, pad log +0xD0
GAMES = {
    "gh": dict(dir="guardian-heroes", hook_base=0x06003400, mailbox=0x060033F8, boot=("a", "start")),
    "mega": dict(dir="megamix", hook_base=0x06002E40, mailbox=0x06003FF8, boot=()),
}
SAVE_ADDR = 0x06003A58
DIRS = ("right", "right", None, "left", "down", None, None, "up")


class Harness:
    def __init__(self, game, cue, out, delay, jitter=0.0, window=None, rare=False, seed=1):
        from beetle import Saturn       # the kit's venv (PIL); the tests only call run()
        self.g = GAMES[game]
        self.s = Saturn(cue, out, pads=1)
        bdir = SWB / "patches" / self.g["dir"] / "build-harness"
        sym = dict((l.split()[2], int(l.split()[0], 16)) for l in (bdir / "hook.sym").read_text().splitlines()
                   if len(l.split()) == 3)
        self.hook = (bdir / "hook.bin").read_bytes()
        self.S = sym["_S"]
        self.fields = 0
        self.relay = sb.LsRelay(2, delay, clock=lambda: 0.0, width=2)
        self.relay.consoles = {0}
        self.feed = sb.LsFeed(0, 2, delay, clock=lambda: self.fields * sb.LS_FIELD_S, width=2)
        if window:
            self.feed.queue = self.feed.queue_v2 = window
        if rare:
            self.feed.want_every = lambda: False
        self.jitter, self.rng = jitter, random.Random(seed)
        self.tx = 0
        self.bot_next = 0
        self.seeded = False
        self.armed = False
        self.taken = {}             # run -> the pad the hook took (its log)
        self.rebuilt = {}           # run -> the pad the helper rebuilt from the packets
        self.last_run = 0
        self.up = sb.LsUpParser(2)
        self.stall_run, self.wait_ends = None, 0     # wait_ends: a packet for the run just waited on, without STALL

    def u32(self, a):
        return int.from_bytes(self.s.peek(a, 4), "big")

    def state(self):
        b = self.s.peek(self.S, 6)
        return dict(run=int.from_bytes(b[0:4], "big"), seats=b[4], armed=b[5])

    def seed(self, save=None):
        """Once the IP (with the hook) is in RAM and before the hook reads it: START's seed for two seats."""
        if self.seeded or self.s.peek(self.g["hook_base"], 16) != self.hook[:16]:
            return
        mb = self.g["mailbox"]
        self.s.poke(mb, (0x1234567).to_bytes(4, "big") + sb.ls_start_seed(2, 2).to_bytes(4, "big"))
        if save:
            self.s.poke(SAVE_ADDR, save)
        self.s.poke(MB, bytes(0x150))
        self.seeded = True

    def pump(self):
        st = self.state()
        if not self.armed:              # Megamix's S is IP code until hook_boot zeroes it
            if not (self.seeded and st["armed"] == 1 and st["seats"] == 2 and not self.u32(self.g["mailbox"] + 4)):
                return st
        self.armed = True
        log = self.s.peek(MB + 0xD0, 128)
        for r in range(self.last_run, st["run"] + 1):
            k = (r & 63) * 2
            self.taken[r] = int.from_bytes(log[k:k + 2], "big")
        self.last_run = max(self.last_run, st["run"] - 1)
        head = self.s.peek(MB + 2, 1)[0]
        data = b""
        while self.tx != head:
            data += self.s.peek(MB + 0x90 + self.tx, 1)
            self.tx = (self.tx + 1) & 0x3F
        for fr8, _, info, _ in self.up.feed(data):
            if info & sb.LS_STALL:
                self.stall_run = fr8
            elif fr8 == self.stall_run:
                self.wait_ends += 1
                self.stall_run = None
        for frame, pad in self.feed.feed(data):
            self.rebuilt[frame - self.feed.delay] = pad
            self.relay.put(0, frame, pad)
            while self.bot_next <= frame:
                self.relay.put(1, self.bot_next, 0x8000 if (self.bot_next >> 7) & 1 else 0)
                self.bot_next += 1
        for f in self.relay.emit():
            self.feed.add(f, self.relay.bundles[f])
        if self.jitter and self.rng.random() < self.jitter:
            return st
        rh, rt = self.s.peek(MB, 2)
        room = (rt - rh - 1) & 0x7F
        out = self.feed.out()
        assert len(out) <= room, "rx ring full"
        for b in out:
            self.s.poke(MB + 0x10 + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        self.s.poke(MB, bytes([rh]))
        return st

    def field(self, pads=None, save=None):
        if not self.seeded:
            self.seed(save)
        st = self.pump()
        self.s.run(1, pads)
        self.fields += 1
        return st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", choices=sorted(GAMES))
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--delay", type=int, default=6)
    ap.add_argument("--runs", type=int, default=3000)
    ap.add_argument("--jitter", type=float, default=0.0)
    ap.add_argument("--window", type=int)
    ap.add_argument("--rare", action="store_true")
    ap.add_argument("--save", help="a shared save image (SAV1 header + BupDir + data) for the hook's save address")
    ap.add_argument("--peek", action="append", default=[], help="ADDR:N, printed at the end")
    ap.add_argument("--reset-at", type=int, help="at this run the helper sends LS_RESET: the console must boot again")
    a = ap.parse_args()
    h = Harness(a.game, a.cue, a.out, a.delay, a.jitter, a.window, a.rare)
    save = Path(a.save).read_bytes() if a.save else None
    k = 0
    while not h.armed:                          # each console's own boot: GH's save prompt (A) and movie (Start)
        boot = h.g["boot"]
        btn = boot[(k // 120) % len(boot)] if boot and k % 120 < 4 else None
        h.field({0: [btn]} if btn else None, save)
        k += 1
        if k > 20000:
            raise SystemExit("never armed")
    armed_at = h.fields
    print("armed at field %d" % armed_at, flush=True)
    while h.state()["run"] < (a.reset_at or a.runs):
        st = h.state()
        d = DIRS[(st["run"] // 16) % len(DIRS)] if st["run"] % 400 < 300 else None     # then 100 runs idle
        h.field({0: [d]} if d else None)
        if h.fields - armed_at > a.runs * 8:
            break
    reset = None
    if a.reset_at:
        at = h.state()["run"]
        rh = h.s.peek(MB, 1)[0]
        for b in sb.ls_reset():
            h.s.poke(MB + 0x10 + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        h.s.poke(MB, bytes([rh]))
        h.s.shot("before_reset.png")
        for k in range(1200):           # the hook's run count starts again only if the console booted again
            h.s.run(1, None)
            if h.state()["run"] < at // 2:
                reset = dict(at_run=at, fields=k + 1)
                break
        h.s.run(240, None)
        h.s.shot("after_reset.png")
        print(json.dumps(dict(reset=reset)), flush=True)
        return
    st = h.state()
    runs = [r for r in sorted(h.rebuilt) if r in h.taken and r < st["run"] - 2]
    bad = [r for r in runs if h.rebuilt[r] != h.taken[r]]
    f = h.feed
    out = dict(st, fields=h.fields - armed_at, packets=f.packets, up_bad=f.parser.bad, v2=f.v2, v3=f.v3,
               every=f.every, spare=f.spare(), rtt=f.rtt, waits=f.waits, queue=f.queue, aux=f.aux, naks=f.naks,
               bundles=f.have, wait_ends=h.wait_ends, pads_checked=len(runs), pad_bad=len(bad), first_bad=bad[:3],
               changed=sum(1 for r in runs if r and h.taken.get(r - 1) is not None and h.taken[r] != h.taken[r - 1]))
    for p in a.peek:
        ad, n = p.split(":")
        out["peek_" + ad.lower()] = h.s.peek(int(ad, 16), int(n)).hex()
    print(json.dumps(out), flush=True)


def plain_disc(game, cue, out):
    """A --plain disc of the stock image with the HARNESS=1 hook (build-harness/), for this harness."""
    import subprocess
    g = GAMES[game]
    mk = SWB / "patches" / g["dir"] / ("mkgh.py" if game == "gh" else "mkfm.py")
    subprocess.run(["/usr/bin/python3", "-I", str(mk), cue, out, "--name", "LSH", "--plain",
                    "--hook", str(SWB / "patches" / g["dir"] / "build-harness" / "hook.bin")],
                   check=True, stdout=subprocess.DEVNULL)
    return str(Path(out) / "LSH.cue")


def run(game, cue, *extra):
    """One harness process (its own Beetle): the summary dict."""
    import subprocess
    import tempfile
    sys.path.insert(0, str(HERE))
    from kit import kit
    out = tempfile.mkdtemp(prefix="lsh-%s-" % game)
    r = subprocess.run([str(kit() / ".venv" / "bin" / "python"), str(HERE / "lsharness.py"), game, cue, out] +
                       [str(x) for x in extra], capture_output=True, text=True, timeout=3600)
    last = [l for l in r.stdout.splitlines() if l.startswith("{")]
    if not last:
        raise AssertionError("harness failed: %s" % (r.stdout[-2000:] + r.stderr[-2000:]))
    return json.loads(last[-1])


if __name__ == "__main__":
    main()
