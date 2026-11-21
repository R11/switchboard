#!/usr/bin/env python3
"""Drive the patched disc in Beetle (no modem): bots, story co-op, and the lockstep determinism test.

  RIG=<kit> $RIG/.venv/bin/python rig.py versus DISC.cue OUT          # 6-player versus, 5 scripted bots
  ... rig.py story  DISC.cue OUT                                       # story co-op, a bot as 2P
  ... rig.py record DISC.cue OUT                                       # versus from a step-indexed schedule
  ... rig.py replay DISC.cue OUT --sched OUT0/sched.json [--shift N] [--cache data] [--interleave 8] [--seed HEX]
  ... rig.py compare OUT0 OUT1

record/replay feed every pad (slot 1 included) from the hook's schedule, applied by step as lockstep would; the
real pad still reaches readers outside the pad step (the intro movie's skip), and --shift moves those presses.
"""

import argparse
import ctypes as C
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "bomberman"))
from beetle import Saturn  # noqa: E402

BITS = {"right": 0x8000, "left": 0x4000, "down": 0x2000, "up": 0x1000, "start": 0x0800, "a": 0x0400, "c": 0x0200,
        "b": 0x0100, "r": 0x0080, "x": 0x0040, "y": 0x0020, "z": 0x0010, "l": 0x0008}
VBLANKS = 0x0601D6B8              # the game's vblank-in count
RNG = 0x0601D6A0                  # x = 5x + 0x3573
BOTS = [1, 2, 3, 4, 5]
CHECKPOINTS = ("players", "fight0", "fight300", "fight600")


def symbols():
    out = {}
    for line in (HERE / "build" / "hook.sym").read_text().splitlines():
        w = line.split()
        out[w[2]] = int(w[0], 16)
    return out


class Rig:
    def __init__(self, cue, out, cache="full", interleave="exact"):
        il = interleave.encode()

        class S(Saturn):
            @property
            def forced(self):
                return self._f

            @forced.setter
            def forced(self, v):
                self._f = dict(v)
                self._f[b"beetle_saturn_sh2_interleave"] = il

        self.s = S(cue, out, cache=cache)
        self.sym = symbols()
        self.events = []
        self.real = []
        self.cps = {}
        head = (HERE / "build" / "hook.bin").read_bytes()[:8]
        while self.s.peek(0x06003400, 8) != head:       # the BIOS has loaded the IP, hook and all
            self.s.run(1)
        print("hook loaded at frame", self.s.count, "host", time.strftime("%H:%M:%S"))

    def u32(self, a):
        return int.from_bytes(self.s.peek(a, 4), "big")

    def steps(self):
        return self.u32(self.sym["_steps"])

    def mode(self, m):
        self.s.poke(self.sym["_bot_mode"], bytes([m]))

    def bot_pads(self, words):
        self.s.poke(self.sym["_bot_pad"] + 2, b"".join(w.to_bytes(2, "big") for w in words))

    def tap_bots(self, btn, after):
        self.bot_pads([BITS[btn]] * 5)
        self.s.run(8)
        self.bot_pads([0] * 5)
        self.s.run(after)

    def put(self, step, slot, pad):
        i = len(self.events)
        self.events.append([step, slot, pad])
        self.s.poke(self.sym["_sched"] + 8 * i, step.to_bytes(4, "big") + pad.to_bytes(2, "big") + bytes([slot, 0]))
        self.s.poke(self.sym["_sched_n"], (i + 1).to_bytes(2, "big"))

    def press(self, slots, btns, after, hold=4):
        """Schedule a press at the next step; slot 0 is also pressed on the real pad, for non-step readers."""
        st = self.steps() + 1
        w = 0
        for b in btns.split("+"):
            w |= BITS[b]
        for k in slots:
            self.put(st, k, w)
        for k in slots:
            self.put(st + hold, k, 0)
        if 0 in slots:
            self.real.append([self.s.count, btns])
            self.s.press(0, *btns.split("+"), hold=hold, after=after)
        else:
            self.s.run(after)

    def lowram(self):
        raw = C.string_at(self.s.ram, 0x100000)
        b = bytearray(raw)
        b[0::2], b[1::2] = raw[1::2], raw[0::2]
        return bytes(b)

    def snap(self, name):
        st = self.steps()
        self.s.shot(name + ".png")
        (self.s.out / (name + ".high")).write_bytes(self.s.high())
        (self.s.out / (name + ".low")).write_bytes(self.lowram())
        self.cps[name] = st
        print("%-8s step %6d frame %6d vblanks %08X rng %08X rtc_seed %08X" % (
            name, st, self.s.count, self.u32(VBLANKS), self.u32(RNG), self.u32(self.sym["_rtc_seed"])))


def to_title(s):
    s.run(960 - s.count)
    s.press(0, "a", after=60)                     # save device: System Memory
    s.run(1800)                                   # the intro movie
    s.press(0, "start", after=120)
    s.press(0, "start", after=120)


def versus(a):
    r = Rig(a.cue, a.out)
    s = r.s
    to_title(s)
    s.press(0, "start", after=150)
    s.press(0, "down", after=40)
    s.press(0, "a", after=200)                    # VERSUS MODE
    s.press(0, "a", after=250)                    # Unlimited Time Battle: the player setup
    r.mode(2)
    r.tap_bots("start", 60)                       # each pad joins with its own Start
    print("shot", s.shot("players.png"))
    s.press(0, "start", after=60)
    r.tap_bots("start", 40)                       # everyone ready: "Are you sure?"
    s.press(0, "a", after=1200)
    s.press(0, "a", after=700)                    # stage: Arena, then the load
    r.mode(1)
    for i in range(10):
        s.run(60)
        print("shot", s.shot("battle%02d.png" % i))


def story(a):
    r = Rig(a.cue, a.out)
    s = r.s
    to_title(s)
    s.press(0, "start", after=150)
    s.press(0, "a", after=600)                    # STORY MODE: player select
    r.mode(2)
    r.bot_pads([BITS["start"], 0, 0, 0, 0]); s.run(8); r.bot_pads([0] * 5); s.run(60)
    r.bot_pads([BITS["right"], 0, 0, 0, 0]); s.run(8); r.bot_pads([0] * 5); s.run(40)
    print("shot", s.shot("select.png"))
    r.bot_pads([BITS["a"], 0, 0, 0, 0]); s.run(8); r.bot_pads([0] * 5); s.run(40)
    s.press(0, "a", after=1200)
    for _ in range(50):
        s.press(0, "c", after=30)                 # C advances the dialogue
    r.mode(1)
    for i in range(10):
        s.run(120)
        print("shot", s.shot("coop%02d.png" % i))


def record(a):
    r = Rig(a.cue, a.out, a.cache, a.interleave)
    s = r.s
    r.mode(3)
    s.run(960 - s.count)
    r.press([0], "a", 60)
    s.run(1800)
    r.press([0], "start", 120)
    r.press([0], "start", 120)
    r.press([0], "start", 150)
    r.press([0], "down", 40)
    r.press([0], "a", 200)
    r.press([0], "a", 250)
    r.press(BOTS, "start", 70)
    r.snap("players")
    r.press([0], "start", 60)
    r.press(BOTS, "start", 40)
    r.press([0], "a", 1200)
    r.press([0], "a", 700)
    r.put(r.steps() + 1, 0xFF, 1)                 # scripted bots on
    s.run(2)
    r.snap("fight0")
    s.run(300)
    r.snap("fight300")
    s.run(300)
    r.snap("fight600")
    json.dump({"events": r.events, "checkpoints": r.cps, "real": r.real}, open(s.out / "sched.json", "w"))


def replay(a):
    r = Rig(a.cue, a.out, a.cache, a.interleave)
    s = r.s
    r.mode(3)
    if a.seed:
        s.poke(r.sym["_game_seed"], int(a.seed, 16).to_bytes(4, "big"))
    d = json.load(open(a.sched))
    for e in d["events"]:
        r.put(*e)
    presses = {f + a.shift: b for f, b in d["real"]}
    for name, st in sorted(d["checkpoints"].items(), key=lambda kv: kv[1]):
        while r.steps() < st:
            if s.count in presses:
                s.press(0, *presses[s.count].split("+"), hold=4, after=0)
            else:
                s.run(1)
        r.snap(name)


def compare(a):
    from PIL import Image, ImageChops
    for cp in CHECKPOINTS:
        print(cp)
        for reg, base in (("high", 0x06000000), ("low", 0x00200000)):
            x = (Path(a.cue) / ("%s.%s" % (cp, reg))).read_bytes()
            y = (Path(a.out) / ("%s.%s" % (cp, reg))).read_bytes()
            runs = []
            for i in (i for i in range(len(x)) if x[i] != y[i]):
                if runs and i - runs[-1][1] <= 16:
                    runs[-1][1] = i
                else:
                    runs.append([i, i])
            print("  %s: %d runs %s" % (reg, len(runs), " ".join("%08X-%08X" % (base + p, base + q) for p, q in runs[:16])))
        d = ImageChops.difference(Image.open(Path(a.cue) / (cp + ".png")).convert("RGB"),
                                  Image.open(Path(a.out) / (cp + ".png")).convert("RGB"))
        print("  screen: %d px differ" % sum(1 for p in d.getdata() if p != (0, 0, 0)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("versus", "story", "record", "replay", "compare"))
    ap.add_argument("cue", help="disc cue (compare: first run dir)")
    ap.add_argument("out", help="output dir (compare: second run dir)")
    ap.add_argument("--sched")
    ap.add_argument("--shift", type=int, default=0)
    ap.add_argument("--cache", default="full")
    ap.add_argument("--interleave", default="exact")
    ap.add_argument("--seed")
    a = ap.parse_args()
    globals()[a.cmd](a)


if __name__ == "__main__":
    main()
