#!/usr/bin/env python3
"""Winter Heat: the step's frame work in FRT ticks, wipes included (rig/whwipe.sh builds the disc; one Beetle).

  rig/whwipe.sh "Winter Heat (USA).cue" OUT [--runs 6000] [--spin N]

The HARNESS hook with patches/winter-heat/wipe-cycles.patch logs each step's four frame-work calls in master FRT
ticks (TCR 2: 128 CPU cycles a tick), SGL's vblank-out count (gbr+34) at the step's entry and across the work, and the
ticks from the work's end to slSynch's last idle call. A frame that took more vblank-outs than SGL's fields per frame
slipped; "work_crossed" are the steps whose frame work spanned a vblank-out. Same script and seats as whphase.py; prints
a summary, writes OUT/wipe.json."""

import argparse
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def play(cue, out, runs, top, build):
    sys.path.insert(0, str(HERE))
    import lsharness as L
    import whphase
    build = Path(build)
    h = L.Harness("wh", cue, out, 6, seats=4, bdir=build)
    sym = dict((l.split()[2], int(l.split()[0], 16)) for l in
               (build / "hook.sym").read_text().splitlines() if len(l.split()) == 3)
    h.local = lambda r: L.dh_pad(L.wh_local(r))
    while not h.armed:
        h.field(None)
    log, slack, put = {}, {}, -1
    while h.state()["run"] < runs:
        r = h.state()["run"]
        ents = h.s.peek(sym["_fw_log"], 32 * 16)
        sl = h.s.peek(sym["_fw_slack"], 32 * 4)
        for k in range(max(0, r - 30), r):
            e = struct.unpack(">8H", ents[(k & 31) * 16:(k & 31) * 16 + 16])
            if e[0] == k & 0xFFFF:
                log[k] = e
        for k in range(max(0, r - 30), r - 1):
            slack[k] = struct.unpack(">I", sl[(k & 31) * 4:(k & 31) * 4 + 4])[0]
        if r != put:
            h.s.poke(L.MB + 0x1F0, whphase.spin(r, top).to_bytes(4, "big"))
            put = r
        b = L.wh_local(r)
        h.field({0: b} if b else None)
    hdr = struct.unpack(">2H", h.s.peek(sym["_fw_hdr"], 4))
    steps = []
    for k in sorted(log):
        e, n = log[k], log.get(k + 1)
        steps.append(dict(run=k, calls=list(e[2:6]), fw=sum(e[2:6]), late=e[6] >> 8, crossed=e[6] & 0xFF,
                          fields=(n[1] - e[1]) & 0xFFFF if n else None,
                          flag=e[7] & 1, wipe=e[7] >> 1 & 1, fpf=e[7] >> 4 & 0xF, vb=e[7] >> 8 & 1,
                          slack=None if slack.get(k, 0xFFFFFFFF) == 0xFFFFFFFF else slack[k]))
    Path(out, "wipe.json").write_text(json.dumps(dict(hdr=hdr, fields=h.fields, steps=steps, spin=top)))
    return summary(hdr, steps, runs, h.fields)


def summary(hdr, steps, runs, fields):
    ran = [s for s in steps if s["flag"]]
    wipe = [s for s in ran if s["wipe"]]
    slips = [s for s in steps if s["fields"] is not None and s["fields"] > max(1, s["fpf"])]
    kept = [s for s in steps if s["slack"] is not None and s["fields"] == max(1, s["fpf"])]
    out = dict(tcr=hdr[0], ftcsr=hdr[1], runs=runs, logged=len(steps), fields=fields, frame_work=len(ran),
               wipe=len(wipe), fw_max=max(ran, key=lambda s: s["fw"], default=None),
               wipe_max=max(wipe, key=lambda s: s["fw"], default=None),
               wipe_call_max=[max((s["calls"][i] for s in wipe), default=None) for i in range(4)],
               slips=len(slips), slips_wipe=[s["run"] for s in slips if s["wipe"]][:20],
               slip_fields=sorted(set(s["fields"] for s in slips)),
               work_crossed=[s["run"] for s in ran if s["crossed"]][:20],
               work_crossed_wipe=[s["run"] for s in wipe if s["crossed"]][:20],
               slack_min=min(kept, key=lambda s: s["slack"], default=None),
               slack_min_wipe=min((s for s in kept if s["wipe"]), key=lambda s: s["slack"], default=None))
    print(json.dumps(out))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--build", required=True, help="the HARNESS=1 build with wipe-cycles.patch (rig/whwipe.sh)")
    ap.add_argument("--runs", type=int, default=6000)
    ap.add_argument("--spin", type=int, default=0)
    o = ap.parse_args()
    play(o.cue, o.out, o.runs, o.spin, o.build)


if __name__ == "__main__":
    main()
