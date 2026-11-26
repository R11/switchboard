#!/usr/bin/env python3
"""inputdelay.py: input delay of a two-console session on the realsat rig (rig/realsat.py, dlink's "watch" log), measured
the same way for every game: frames from a press on console 1 to the first frame the game's own state shows it, on
console 1 and on console 2 (console 2's frame clock at the press, from the wall time both watch logs carry).

  /usr/bin/python3 rig/inputdelay.py padfind OUT TAG BTN          RAM that follows BTN held on console 1, on both / 1 only
  /usr/bin/python3 rig/inputdelay.py watch '[["p1","060964BC",16]]' [--off]   both consoles log those bytes every frame
  /usr/bin/python3 rig/inputdelay.py taps N BTN [--gap 60] [--hold 6]          N presses on console 1
  /usr/bin/python3 rig/inputdelay.py spell LINE BASE SECS BTN      every line LINE for SECS while console 1 taps, then BASE
  /usr/bin/python3 rig/inputdelay.py analyze DIR VAR OFF MASK [--btn M] [--lp VAR OFF MASK]
  /usr/bin/python3 rig/inputdelay.py rates OUT N FROM TO           console N's sends and line bytes between HH:MM:SS times

analyze reads DIR/SAT1.log and DIR/SAT2.log (copies of each console's mac/watch.log); --btn is the input log's button mask
(libretro IDs as bits: B 0x100, Z 0x400); --lp counts from the frame console 1's own pad (active low) shows the press."""

import bisect
import json
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import realsat as rs  # noqa: E402


def both(req):
    return [rs.ctl(n, req) for n in (1, 2)]


def step_both(frames, btn=None):
    ts = [threading.Thread(target=rs.ctl, args=(n, dict(frames=frames, buttons=[rs.BTN[btn]] if btn and n == 1 else [])))
          for n in (1, 2)]
    [t.start() for t in ts]
    [t.join() for t in ts]


def ram(out, n, tag):
    b = (Path(out) / ("SAT%d" % n) / "mac" / "sat" / ("%s2.bin" % tag)).read_bytes()
    sw = bytearray(len(b))
    sw[0::2], sw[1::2] = b[1::2], b[0::2]       # the core keeps work RAM in 16-bit words, byte-swapped
    return bytes(sw)


def addr(i):
    return 0x00200000 + i if i < 0x100000 else 0x06000000 + i - 0x100000


def padfind(out, tag, btn):
    names = "abcdef"
    for k, (frames, held) in enumerate([(20, 0), (20, 0), (60, 1), (20, 1), (60, 0), (20, 0)]):
        step_both(frames, btn if held else None)
        both(dict(raw=dict(dump=tag + names[k])))
    r = {n: [ram(out, n, tag + x) for x in names] for n in (1, 2)}
    rows = {"both": [], "1 only": []}
    for i in range(len(r[1][0])):
        v = [m[i] for m in r[1]]
        if v[0] == v[1] == v[4] == v[5] and v[2] == v[3] != v[0]:
            w = [m[i] for m in r[2]]
            rows["both" if w == v else "1 only"].append((i, v, w))
    for k, lst in rows.items():
        print("%s: %d" % (k, len(lst)))
        for i, v, w in lst[:80]:
            print("  %08X %02x->%02x   console 2: %s" % (addr(i), v[0], v[2], " ".join("%02x" % x for x in w)))


def taps(n, btn, gap=60, hold=6):
    for i in range(n):
        rs.ctl(1, dict(frames=hold, buttons=[rs.BTN[x] for x in btn.split("+")]))
        rs.ctl(1, dict(frames=gap + (i * 7) % 13))     # vary the phase against a 30 Hz game


def spell(line, base, secs, btn):
    print(time.strftime("%H:%M:%S"), "spell", line, flush=True)
    both(dict(line=line))
    end = time.time() + secs
    while time.time() < end:
        taps(1, btn)
    both(dict(line=base))
    print(time.strftime("%H:%M:%S"), "back", base, flush=True)


def load(path, var, off, mask, lp):
    rows, cur, pad = [], None, None
    for ln in open(path):
        f = ln.split()
        if len(f) < 3:
            continue
        for c in f[3:]:
            k, _, v = c.partition("=")
            if k == var:
                cur = bytes.fromhex(v)
            if lp and k == lp[0]:
                pad = bytes.fromhex(v)
        pressed = bool(lp and pad and not pad[int(lp[1])] & int(lp[2], 16))
        rows.append((float(f[0]), int(f[1]), int(f[2], 16), bool(cur and cur[off] & mask), pressed))
    return rows


def analyze(d, var, off, mask, btn=0xffffffff, lp=None):
    A = load(Path(d) / "SAT1.log", var, off, mask, lp)
    B = load(Path(d) / "SAT2.log", var, off, mask, lp)
    bt = [r[0] for r in B]
    res = []
    for i in range(1, len(A)):
        if not (A[i][2] & btn and not A[i - 1][2] & btn) or A[i - 1][3]:
            continue
        k = i
        if lp:
            k = next((j for j in range(i, min(i + 8, len(A))) if A[j][4]), None)
            if k is None:
                continue
        t0, f0 = A[k][0], A[k][1]
        da = next((r[1] - f0 for r in A[k:k + 900] if r[3]), None)
        j = bisect.bisect_right(bt, t0) - 1
        if j < 1 or j + 1 >= len(B) or B[j][3]:
            continue
        fb0 = B[j][1] + (t0 - B[j][0]) / max(1e-6, B[j + 1][0] - B[j][0]) * (B[j + 1][1] - B[j][1])
        db = next((r[1] - fb0 for r in B[j + 1:j + 900] if r[3]), None)
        res.append((A[i][1], k - i, da, db))
        print("press %d (pad read +%d): console 1 %s, console 2 %s" % (
            A[i][1], k - i, "-" if da is None else da, "-" if db is None else "%.1f" % db))

    def summ(v):
        v = sorted(x for x in v if x is not None)
        return "-" if not v else "median %.1f (min %.1f, max %.1f, n=%d)" % (v[len(v) // 2], v[0], v[-1], len(v))
    print("console 1 %s | console 2 %s" % (summ([r[2] for r in res]), summ([r[3] for r in res])))


def rates(out, n, a, b):
    secs, sizes, nb, lines = Counter(), Counter(), 0, []
    for ln in open(Path(out) / ("SAT%s" % n) / "mac" / "rig.log", errors="replace"):
        t = ln[:8]
        if not a <= t < b:
            continue
        m = re.match(r"\S+ from game (\d+) B", ln)
        if m:
            secs[t] += 1
            nb += int(m.group(1))
            sizes[int(m.group(1))] += 1
        m = re.match(r"\S+ line: up (\d+) B in (\d+) frames, down (\d+) B in (\d+) frames", ln)
        if m:
            lines.append((t, [int(x) for x in m.groups()]))
    dur = len(secs) or 1
    print("console %s %s-%s: %.1f sends/s, %.0f B/s, sizes %s" % (n, a, b, sum(secs.values()) / dur, nb / dur,
          ", ".join("%d B x%d" % kv for kv in sizes.most_common(4))))
    print("  per second: " + " ".join(str(secs[t]) for t in sorted(secs)))
    if len(lines) >= 2:
        def s(t):
            h, m_, s_ = map(int, t.split(":"))
            return h * 3600 + m_ * 60 + s_
        d = s(lines[-1][0]) - s(lines[0][0]) or 1
        up, upf, dn, dnf = [lines[-1][1][i] - lines[0][1][i] for i in range(4)]
        print("  line, %d s: up %.0f B/s in %.1f LAPM frames/s (%.0f B/s with %d B framing), down %.0f B/s (%.0f)" % (
            d, up / d, upf / d, (up + 7 * upf) / d, 7, dn / d, (dn + 7 * dnf) / d))


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 2

    def opt(name, default=None, n=1):
        if name not in a:
            return default
        i = a.index(name)
        v = a[i + 1:i + 1 + n]
        del a[i:i + 1 + n]
        return v[0] if n == 1 else v
    cmd = a[0]
    if cmd == "padfind":
        padfind(a[1], a[2], a[3].upper())
    elif cmd == "watch":
        off = "--off" in a
        print(both(dict(watch=[] if off else json.loads(a[1]))))
    elif cmd == "taps":
        gap, hold = int(opt("--gap", "60")), int(opt("--hold", "6"))
        taps(int(a[1]), a[2].upper(), gap, hold)
    elif cmd == "spell":
        spell(a[1], a[2], float(a[3]), a[4].upper())
    elif cmd == "analyze":
        btn, lp = int(opt("--btn", "ffffffff"), 16), opt("--lp", None, 3)
        analyze(a[1], a[2], int(a[3]), int(a[4], 16), btn, lp)
    elif cmd == "rates":
        rates(a[1], a[2], a[3], a[4])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
