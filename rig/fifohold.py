#!/usr/bin/env python3
"""fifohold.py: HOLD or DROP from a lab session's S4 FIFO results (backlog item: does the real NetLink modem hold
line->Saturn bytes when the Saturn's 16-byte UART FIFO is full, or drop them with an overrun).

  /usr/bin/python3 rig/fifohold.py LAB_SESSION_DIR      (the folder holding results.jsonl)

A step decides only when the helper offered more than one FIFO's worth between two reads (FIFO x1: over 16 B a field).
DROP: an overrun or a pattern gap in such a step. HOLD: neither, and a read took more than 16 bytes at once (only a
modem that refills the FIFO from its own buffer can give that). Anything else is UNDECIDED, with the reason."""

import json
import os
import sys

FIFO = 16


def steps(path):
    out = []
    with open(os.path.join(path, "results.jsonl")) as f:
        for line in f:
            r = json.loads(line)
            res = r.get("result") or {}
            if not r.get("step", "").startswith("S4 FIFO") or "steps" not in res:
                continue
            p, sent = r.get("params") or {}, (r.get("helper") or {}).get("fifo_sent") or []
            out.append((r["step"], r.get("attempt", 0), p, res["steps"], sent))
    return out


def main(argv):
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1].strip())
        return 2
    found = steps(argv[1])
    if not found:
        print("no S4 FIFO result in %s/results.jsonl" % argv[1])
        return 2
    verdicts = []
    for name, attempt, p, rows, sent in found:
        reads = p.get("reads", 1)
        fps = p.get("fields_per_step", 120)
        print("%s (attempt %d), %d read(s) a field, %d fields a step" % (name, attempt, reads, fps))
        print("  step  sent  taken  offered/read  lost  overruns  ovr-fields  most/read")
        for k, s in enumerate(rows):
            n = sent[k] if k < len(sent) else None
            per = n / float(fps * reads) if n is not None else None
            print("  %4d %5s %6d  %12s %5d %9d %11d %10d" % (
                k, n if n is not None else "?", s["taken"], "%.1f" % per if per is not None else "?",
                s["lost"], s["overruns"], s["overrun_fields"], s["most"]))
            if per is None or per <= FIFO:
                continue
            if s["overruns"] or s["lost"]:
                verdicts.append(("DROP", "%s step %d: %d overruns, %d pattern bytes lost at %.1f B a read" % (
                    name, k, s["overruns"], s["lost"], per)))
            elif s["most"] > FIFO:
                verdicts.append(("HOLD", "%s step %d: no overrun or gap at %.1f B a read; one read took %d B" % (
                    name, k, per, s["most"])))
            else:
                verdicts.append(("UNDECIDED", "%s step %d: no overrun or gap, but no read took over %d B (taken %d "
                                 "of %d sent)" % (name, k, FIFO, s["taken"], n)))
    kinds = {v for v, _ in verdicts}
    if not verdicts:
        print("\nUNDECIDED: no step offered more than %d B between two reads (a slow line?)" % FIFO)
        return 1
    final = kinds.pop() if len(kinds) == 1 else "MIXED"
    print("\n%s" % final)
    for v, why in verdicts:
        print("  %-9s %s" % (v, why))
    return 0 if final in ("HOLD", "DROP") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
