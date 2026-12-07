#!/usr/bin/env python3
"""Winter Heat's phase test, one Beetle at a time (lsharness.py, the HARNESS=1 hook; steps not held).

  RIG=<kit> $RIG/.venv/bin/python whphase.py PLAIN.cue OUT [--runs 3000] [--spin 0] [--build DIR]
  rig/whphase-8257e3d.sh SRC.cue OUT        (the failing half: 8257e3d's hook with the same HARNESS blocks)
  /usr/bin/python3 whphase.py --compare OUT_A OUT_B

Four seats, scripted (the same bundles every run). Each step's entry logs a fold of the pad tables 0x06062D58-97 and
the fade ramps 0x06061DE0-FF (hook.c phase_ring); --spin N makes each step start late by a pseudo-random 0..N
busy-wait iterations (about 120000 a field), as a long main-loop frame would. --compare lists the steps that differ
and fails on any step either run did not log, or on unequal bundles."""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def spin(run, top):
    return 0 if not top else ((run * 2654435761 + 40503) >> 7) % (top + 1)


def play(cue, out, runs, top, build):
    sys.path.insert(0, str(HERE))
    import lsharness as L
    build = Path(build) if build else L.SWB / "patches/winter-heat/build-harness"
    h = L.Harness("wh", cue, out, 6, seats=4, bdir=build)
    sym = dict((l.split()[2], int(l.split()[0], 16)) for l in
               (build / "hook.sym").read_text().splitlines() if len(l.split()) == 3)
    ring_at = sym["_phase_ring"]
    h.local = lambda r: L.dh_pad(L.wh_local(r))
    while not h.armed:
        h.field(None)
    got, done, put = {}, 0, -1
    while h.state()["run"] < runs:
        r = h.state()["run"]
        ring = h.s.peek(ring_at, 256)
        for k in range(max(done, r - 60), r):
            got[k] = ring[(k & 63) * 4:(k & 63) * 4 + 4].hex()
        done = max(done, r)
        if r != put:
            h.s.poke(L.MB + 0x1F0, spin(r, top).to_bytes(4, "big"))
            put = r
        b = L.wh_local(r)
        h.field({0: b} if b else None)
    steps = [got.get(k) for k in range(max(got) + 1)]
    Path(out, "phase.json").write_text(json.dumps(dict(steps=steps, fields=h.fields, bundles=h.feed.have, spin=top)))
    print(json.dumps(dict(steps=len(steps), missing=steps.count(None), fields=h.fields, spin=top)))


def compare(a, b):
    a, b = (json.loads(Path(p, "phase.json").read_text()) for p in (a, b))
    n = max(len(a["steps"]), len(b["steps"]))
    sa, sb = (x["steps"] + [None] * (n - len(x["steps"])) for x in (a, b))
    missing = [k for k in range(n) if sa[k] is None or sb[k] is None]
    bad = [k for k in range(n) if sa[k] is not None and sb[k] is not None and sa[k] != sb[k]]
    print(json.dumps(dict(steps=n, fields=[a["fields"], b["fields"]], bundles_equal=a["bundles"] == b["bundles"],
                          differ=len(bad), first=bad[:8], missing=len(missing), first_missing=missing[:8])))
    return not bad and not missing and a["bundles"] == b["bundles"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--runs", type=int, default=3000)
    ap.add_argument("--spin", type=int, default=0)
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--build", help="the HARNESS=1 build the disc holds (default: build-harness/; whphase-8257e3d.sh)")
    o = ap.parse_args()
    if o.compare:
        sys.exit(0 if compare(o.a, o.b) else 1)
    play(o.a, o.b, o.runs, o.spin, o.build)


if __name__ == "__main__":
    main()
