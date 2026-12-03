#!/usr/bin/env python3
"""Break run.h or chan.h one way at a time and check test_wc2.py's cases fail each time (a few minutes); the wire
itself is patches/common/tests/prove_fail.py's.

  /usr/bin/python3 prove_fail.py"""

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_wc2 as t  # noqa: E402

# (file, old text, new text)
MUTATIONS = (
    ("chan.h", "    if (d == 0) {", "    if (d < 0x80u) {"),                          # takes one ahead
    ("chan.h", "        c->nak = 1;", "        c->nak = 0;"),                             # never asks again
    ("chan.h", "    if ((s[5] & CH_NAK) && c->acked < c->next_tx", "    if (0 && c->acked < c->next_tx"),
    ("chan.h", "    if (c->acked < c->next_tx && run - c->tx_run[c->acked & (CH_TX - 1)] > (c->lat << 1) + CH_SLACK &&",
     "    if (0 && run - c->tx_run[c->acked & (CH_TX - 1)] > (c->lat << 1) + CH_SLACK &&"),
    ("chan.h", "        c->acked += d;", "        c->acked += 0;"),
    ("chan.h", "    ch_copy(m, master ? own : peer, CH_W);", "    ch_copy(m, master ? peer : own, CH_W);"),
    ("chan.h", "        p[0] = (ch_u8)(c->exp >> 8);", "        p[0] = 0;"),
    ("chan.h", "    if (!ch_kind_ok(k) && k != CH_HELLO)", "    if (0)"),
    ("chan.h", "        out[0] = (ch_u8)run;", "        out[0] = 0;"),
    ("chan.h", "    out[11] = (ch_u8)c->exp;\n}", "    out[11] = 0;\n}"),
    ("chan.h", "        out[i] = p[i + 1];              /* pad_a, pad_b */", "        out[i] = p[i];"),
    ("run.h", "    return st->seen == 1 ? 1 : 0;", "    return st->seen == 1 ? 0 : 1;"),              # seats swapped
    ("run.h", "    if (st->seen == 3)\n        return SEAT_WATCHER;", "    if (0)\n        return SEAT_WATCHER;"),
    ("run.h", "    ch_slot(c, S.run, S.local.b);", "    ch_slot(c, S.run + 1, S.local.b);"),
    ("run.h", "    while (ls_have()) {", "    while (0) {"),                       # the stop frame waited for
    ("run.h", "    if (stepped || again)\n        ls_send(S.up_pad, 0);",
     "    if (stepped)\n        ls_send(S.up_pad, 0);"),
    ("run.h", "    ch_peer(c, S.run, row[peer].b);", "    ch_peer(c, S.run, row[peer ^ 1].b);"),
    ("run.h", "    return st->masks && !S.q[(S.run - 1) % LS_QN][peer].b[5];", "    return 0;"),
    ("run.h", "    return st->masks && !S.q[(S.run - 1) % LS_QN][peer].b[5];",
     "    return !S.q[(S.run - 1) % LS_QN][peer].b[1];"),
)


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    H = t.Host()
    try:
        if t.run_cases(H):
            raise SystemExit("test_wc2's cases fail on the unchanged source")
    finally:
        H.close()
    survived = []
    for m in MUTATIONS:
        H = t.Host(m)
        try:
            failed = t.run_cases(H, first=True)
        finally:
            H.close()
        print("%-60s %s" % ((m[0] + ": " + " ".join(m[1].split()))[:60],
                            "caught by " + ",".join(f[0] for f in failed) if failed else "SURVIVED"), flush=True)
        if not failed:
            survived.append(m[1])
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
