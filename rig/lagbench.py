#!/usr/bin/env python3
"""Press-to-reaction in frames, one Beetle (no cart) in process, deterministic pads by frame from power-on. For each
press: P the first frame it is held, F the first frame SGL's port-1 record shows it, G the first frame the record the
game reads shows it, R the first frame the watched game state reacts. Frames are retro_run calls; every value is read
between them.

  RIG=<kit> $RIG/.venv/bin/python rig/lagbench.py wh stock|idle CUE OUT [--scene menu|event] [--presses 60]
  RIG=<kit> $RIG/.venv/bin/python rig/lagbench.py wh session LSH.cue OUT [--delay 1] [--inject pad|relay] [--bdir B]
  RIG=<kit> $RIG/.venv/bin/python rig/lagbench.py bomb stock|idle|session STOCK.cue OUT [--delay 1]

stock: the retail disc. idle: mkwh.py --plain with build/hook.bin (no START seed: the hook plays as the stock game).
session: mkwh.py --plain with build-harness/hook.bin, one seat through rig/lsharness.py's relay; --inject relay puts
the press in seat 1's pad as the helper relays it, not through the console's pad. bomb: the stock disc in every mode,
patches/bomberman/harness.py putting the hook in RAM (idle: without its START seed), a bot in seat 2.
menu: presses alternate down/up on the main menu, one run; R is the cursor's first change.
event: speed skiing's run (1P FLYING), a saved state; each press is a trial from it after k % 40 idle frames, paired
with a no-press trial of the same frames; R is the first frame the game's objects (logic) differ from that control,
Rh the first frame the per-field pad history does. --unhook (idle): the stock literals and slSynch back at the saved
state, so the same state runs without the hook.
Prints one JSON line per press, then a summary (with the end state's hash for --quiet's A/B).
session, menu, with a PROBE=1 hook (--bdir build-harness-probe): L is the run the hook's lag probe latched (from the
helper's feed), Rrun the run the hook was at after frame R; L - Rrun is the probe against the peeks.
"""

import argparse
import copy
import ctypes
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(SWB / "patches" / "bomberman"))
sys.path.insert(0, str(HERE))

WH_BITS = {"down": 0x2000, "up": 0x1000, "start": 0x0800, "a": 0x0400}
GAMES = {
    # logic: the game's objects; the render staging above 0x060C0000 differs by where the frame was cut, not by a press
    "wh": dict(bits=WH_BITS, sgl=0x0600FCA8, per_ptr=0x0600FA6C, hook_per=0x06002B40, fpf=0x060FFC12,
               cursor=(0x06061E37, 1), hist=(0x0606D4B4, 2),
               logic=((0x00200000, 0x00300000), (0x060A0000, 0x060C0000)),
               fields=(0x06061DC4, 4), clock=(0x06061DC8, 4), save_vars=("fields", "clock"),
               start=(1800,), first=2400, press=("down", "up"), event_a=39,
               rtc=((0x0600FA94, 0x0600FAB4), (0x06060200, 0x06061500))),     # SGL's RTC copy; dated records
    # Bomberman (patches/bomberman/harness.py: the hook put in RAM on the stock disc). F: SBL's port-1 record (active
    # low); G: the input task's logical set; cursor: BOMBER STADIUM's Which Mode? (Match 1, Series 2, Quit 3). Stock:
    # START skips the movie, START at the title, GAME MODE, BATTLE GAME; a session skips the movie.
    "bomb": dict(bits={"down": 0x20, "up": 0x10, "start": 0x08, "a": 0x04}, F=(0x060BBF2E, 0xFF), G=(0x06006070, 0),
                 cursor=(0x060C122C, 1), press=("down", "up"), rtc=(),
                 script=dict(stock=((3400, "start"), (4400, "start"), (5760, "a"), (5884, "down"), (5948, "a")),
                             session=((3400, "start"), (3600, "a"), (3800, "down"), (3830, "a"))),
                 first=dict(stock=6600, session=4600)),
}


def menu_schedule(g, n, hold):
    """START once at the title, then n presses alternating down/up, gaps walking the press through every phase."""
    presses, t = [], g["first"]
    for i in range(n):
        presses.append((t, g["press"][i % 2]))
        t += hold + 30 + (i * 7) % 17
    return presses, t + 60


def prelude(g, f):
    """START at the title, then A every 60 frames from the menu on (event: into speed skiing's run)."""
    if "script" in g:
        return next(([b] for s, b in g["script"] if s <= f < s + 4), [])
    if any(s <= f < s + 4 for s in g["start"]):
        return ["start"]
    if g["first"] <= f < g["first"] + 60 * g.get("event_a", 0) and (f - g["first"]) % 60 < 4:
        return ["a"]
    return []


def end_hash(s, skip=()):
    """Work RAM at the end, less the byte ranges in skip (each run's own RTC): the A/B of the per-frame peeks."""
    raw = ctypes.string_at(s.ram, 0x200000)
    b = bytearray(raw)
    b[0::2], b[1::2] = raw[1::2], raw[0::2]
    for lo, hi in skip:
        k = lo - 0x06000000 + 0x100000 if lo >= 0x06000000 else lo - 0x00200000
        b[k:k + hi - lo] = bytes(hi - lo)
    return hashlib.sha1(b).hexdigest()[:16]


def LB_off(a):
    """The core's offset of work RAM address a (16-bit words byte-swapped: even a is a word's start either way)."""
    return a - 0x06000000 + 0x100000 if a >= 0x06000000 else a - 0x00200000


for _h in (hashlib.sha1(), hashlib.blake2b()):         # the helper's digests: a saved session copies them
    copy._deepcopy_dispatch[type(_h)] = lambda x, memo: x.copy()


class Rig:
    def __init__(self, a, g):
        self.a, self.g, self.h, self.inj = a, g, None, []
        if "hook_per" in g and a.mode != "stock":     # it moves with the hook's bss: read it from the build in use
            bdir = Path(a.bdir) if a.bdir else SWB / "patches" / "winter-heat" / (
                "build-harness" if a.mode == "session" else "build")
            sym = dict(l.split()[::-2] for l in (bdir / "hook.sym").read_text().splitlines() if len(l.split()) == 3)
            self.g = g = dict(g, hook_per=int(sym["_hook_per"], 16))
        self.probe = []                 # runs the hook's lag probe latched, as the helper's feed took them
        if a.game == "bomb" and a.mode != "stock":
            import harness as BH
            self.h = BH.Harness(a.cue, a.out, 2, a.delay, hook=a.bdir and Path(a.bdir) / "hook.bin")
            self.s = self.h.s
            if a.mode == "idle":        # the hook in RAM with no START seed: it passes SBL's per-get through
                arm = self.h.arm
                self.h.arm = lambda: (arm(), self.s.poke(BH.SEED, bytes(4)) if self.h.armed else None)
        elif a.game == "bomb":
            from beetle import Saturn
            self.s = Saturn(a.cue, a.out, multitap=(True, True), pads=1)
        elif a.mode == "session":
            import lsharness as L
            self.h = L.Harness(a.game, a.cue, a.out, a.delay, seats=1, bdir=a.bdir)
            self.s = self.h.s
            if a.inject == "relay":     # read by the helper's relay as it takes seat 1's pad, before the frame runs
                self.h.local = lambda run: sum(g["bits"][b] for b in self.inj)
        else:
            from beetle import Saturn
            self.s = Saturn(a.cue, a.out, pads=1)

    def frame(self, pad):
        if self.h:
            self.inj = pad
            self.h.field({0: [] if self.a.inject == "relay" else pad})
            while self.h.feed.probe_runs:
                self.probe.append(self.h.feed.probe_runs.popleft())
        else:
            self.s.run(1, {0: pad})

    def u16(self, ad):
        b = self.s.peek(ad, 2)
        return b[0] << 8 | b[1]

    def sample(self, f, pad, watch):
        g = self.g
        if "F" in g:
            return dict(f=f, pad=pad, sgl=self.s.peek(g["F"][0], 1)[0] ^ g["F"][1],
                        game=self.s.peek(g["G"][0], 1)[0] ^ g["G"][1], fpf=None,
                        w=[self.s.peek(*g[k]).hex() for k in watch], run=self.h.state()["run"] if self.h else None)
        per = self.s.peek(g["hook_per"], 4) if self.a.mode != "stock" else b"\0\0\0\0"
        per = int.from_bytes(per, "big") or int.from_bytes(self.s.peek(g["per_ptr"], 4), "big")
        if not 0x06000000 <= per < 0x060FFFF0:
            per = g["sgl"]
        return dict(f=f, pad=pad, sgl=self.u16(g["sgl"] + 2) ^ 0xFFFF, game=self.u16(per + 2) ^ 0xFFFF,
                    fpf=self.s.peek(g["fpf"], 1)[0], w=[self.s.peek(*g[k]).hex() for k in watch],
                    run=self.h.state()["run"] if self.h else None)

    def save(self):
        n = self.s.core.retro_serialize_size()
        buf = ctypes.create_string_buffer(n)
        assert self.s.core.retro_serialize(buf, n)
        hs = copy.deepcopy({k: v for k, v in self.h.__dict__.items() if k != "s"}) if self.h else None
        return buf.raw, hs

    def load(self, st):
        raw, hs = st
        assert self.s.core.retro_unserialize(ctypes.c_char_p(raw), len(raw))
        if hs:
            self.h.__dict__.update(copy.deepcopy(hs))


def first(rows, test):
    return next((r["f"] for r in rows if test(r)), None)


def summ(res, k):
    v = sorted(r[k] for r in res if r.get(k) is not None)
    if not v:
        return None
    return dict(n=len(v), median=v[len(v) // 2], min=v[0], max=v[-1],
                hist=dict((str(x), v.count(x)) for x in sorted(set(v))))


def menu(rig, a, g):
    presses, end = menu_schedule(g, a.presses, a.hold)

    def pad_at(f):
        for t, b in presses:
            if t <= f < t + a.hold:
                return [b]
        return prelude(g, f) if f < g["first"] else []
    log = []
    for f in range(end):
        pad = pad_at(f)
        rig.frame(pad)
        if not a.quiet:
            log.append(rig.sample(f, pad, ("cursor",)))
    if a.quiet:
        return [], {}
    res = []
    starts = [t for t, _ in presses] + [end]
    for i, (t, b) in enumerate(presses):
        bit, win, before = g["bits"][b], log[t:starts[i + 1]], log[t - 1]["w"]
        res.append(dict(i=i, btn=b, P=t, F=first(win, lambda r: r["sgl"] & bit),
                        G=first(win, lambda r: r["game"] & bit), R=first(win, lambda r: r["w"] != before),
                        fpf=log[t]["fpf"], changes=sum(1 for x, y in zip(win, win[1:]) if x["w"] != y["w"])))
        if rig.h and rig.probe:
            r = res[-1]
            lo, hi = log[t - 1]["run"], log[starts[i + 1] - 1]["run"]
            r["L"] = next((x for x in rig.probe if lo < x <= hi), None)
            r["Rrun"] = None if r["R"] is None else log[r["R"]]["run"]
    idle = sum(x["w"] != y["w"] for x, y in zip(log[g["first"] - 300:g["first"]], log[g["first"] - 299:g["first"]]))
    return res, dict(idle_changes_300=idle, multi=sum(r["changes"] > 1 for r in res))


def event(rig, a, g):
    at = g["first"] + 60 * g["event_a"]
    for f in range(at):
        rig.frame(prelude(g, f))
    for p in a.poke:
        ad, v = p.split(":")
        rig.s.poke(int(ad, 16), bytes.fromhex(v))
    if a.unhook:
        sys.path.insert(0, str(SWB / "patches" / "winter-heat"))
        import mkwh
        for ad, stock, _ in mkwh.LITS:
            rig.s.poke(ad, stock.to_bytes(4, "big"))
        rig.s.poke(mkwh.SYNCH, mkwh.SYNCH_STOCK)
    rig.s.shot("event-start.png")
    at_save = {k: rig.s.peek(*g[k]).hex() for k in g.get("save_vars", ())}
    base, res, spont, win = rig.save(), [], 0, 40

    spans = g["logic"]

    def logic():
        return [ctypes.string_at(rig.s.ram + LB_off(lo), hi - lo) for lo, hi in spans]

    def where(x, y):
        for (lo, _), u, v in zip(spans, x, y):
            if u != v:
                i = next(j for j in range(len(u)) if u[j] != v[j])
                return "%08X" % (lo + (i ^ 1))
        return None
    for i in range(a.presses):
        k = i % 40
        trials = []
        for press in (True, False):
            rig.load(base)
            rows = []
            for f in range(k + win):
                pad = ["a"] if press and k <= f < k + a.hold else []
                rig.frame(pad)
                rows.append(rig.sample(f, pad, ("hist",)))
                rows[-1]["logic"] = logic()
            trials.append(rows)
        p, c = trials
        spont += any(x["logic"] != y["logic"] for x, y in zip(c, c[1:]))
        R = first(p, lambda r: r["logic"] != c[r["f"]]["logic"])
        res.append(dict(i=i, btn="a", P=k, F=first(p[k:], lambda r: r["sgl"] & 0x0400),
                        at=None if R is None else where(p[R]["logic"], c[R]["logic"]),
                        G=first(p[k:], lambda r: r["game"] & 0x0400), fpf=p[k]["fpf"], run=p[k]["run"],
                        R=R,
                        Rh=first(p, lambda r: r["w"][0] != c[r["f"]]["w"][0])))
    return res, dict(at_save=at_save, control_moved=spont, logic_equal_before_press=all(r["R"] is None or r["R"] >= r["P"] for r in res))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", choices=sorted(GAMES))
    ap.add_argument("mode", choices=("stock", "idle", "session"))
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--scene", choices=("menu", "event"), default="menu")
    ap.add_argument("--presses", type=int, default=60)
    ap.add_argument("--hold", type=int, default=3)
    ap.add_argument("--delay", type=int, default=1)
    ap.add_argument("--inject", choices=("pad", "relay"), default="pad")
    ap.add_argument("--bdir", help="the HARNESS hook build the disc carries (default build-harness/)")
    ap.add_argument("--poke", action="append", default=[], metavar="ADDR:HEX",
                    help="event: bytes put in work RAM at the saved state (align a boot-time counter)")
    ap.add_argument("--unhook", action="store_true", help="event, idle: the stock literals at the saved state")
    ap.add_argument("--quiet", action="store_true", help="menu: no per-frame peeks, only the end state's hash")
    a = ap.parse_args()
    g = dict(GAMES[a.game])
    if "script" in g:                   # idle plays as the stock disc
        g["script"] = g["script"]["session" if a.mode == "session" else "stock"]
        g["first"] = g["first"]["session" if a.mode == "session" else "stock"]
    rig = Rig(a, g)
    res, extra = (menu if a.scene == "menu" else event)(rig, a, g)
    out = dict(ram=end_hash(rig.s, g.get("rtc", ())), scene=a.scene, mode=a.mode + ("-unhooked" if a.unhook else ""), delay=a.delay if rig.h else None,
               inject=a.inject if rig.h else None, presses=len(res), unmoved=sum(r["R"] is None for r in res))
    for r in res:
        for k, top, ref in (("RP", "R", "P"), ("RF", "R", "F"), ("RG", "R", "G"), ("FP", "F", "P"),
                            ("RhF", "Rh", "F"), ("LRrun", "L", "Rrun")):
            r[k] = None if r.get(top) is None or r.get(ref) is None else r[top] - r[ref]
        print(json.dumps(r))
    out.update(extra)
    out.update((k, summ(res, k)) for k in ("RP", "RF", "RG", "FP", "RhF", "LRrun"))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
