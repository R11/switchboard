#!/usr/bin/env python3
"""Compare two consoles' screenshots of the same paused frame: the best alignment within a few pixels (Beetle draws a
border MiSTer Main's screenshots do not have), then the pixels whose channels differ by more than --level.

  RIG=<kit> $RIG/.venv/bin/python rig/pxdiff.py A.png B.png [--level 48] [--shift 8] [--out diff.png]"""

import argparse

from PIL import Image, ImageChops


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--level", type=int, default=48)
    ap.add_argument("--shift", type=int, default=8)
    ap.add_argument("--out")
    a = ap.parse_args()
    x, y = Image.open(a.a).convert("RGB"), Image.open(a.b).convert("RGB")
    best = None
    for dx in range(-a.shift, a.shift + 1):
        for dy in range(-a.shift, a.shift + 1):
            l, t = max(0, dx), max(0, dy)
            w = min(x.width, y.width + dx) - l
            h = min(x.height, y.height + dy) - t
            ca = x.crop((l, t, l + w, t + h))
            cb = y.crop((l - dx, t - dy, l - dx + w, t - dy + h))
            n = sum(1 for p in ImageChops.difference(ca, cb).getdata() if max(p) > a.level)
            if best is None or n < best[0]:
                best = (n, dx, dy, w * h, ca, cb)
    n, dx, dy, total, ca, cb = best
    print("%s vs %s: sizes %dx%d / %dx%d, offset (%d,%d), %d of %d pixels differ by more than %d levels" % (
        a.a, a.b, x.width, x.height, y.width, y.height, dx, dy, n, total, a.level))
    if a.out:
        ImageChops.difference(ca, cb).point(lambda v: 255 if v > a.level else 0).save(a.out)


if __name__ == "__main__":
    main()
