#!/usr/bin/env python3
"""No offline-retail hook build keeps anything in Aether's in-game-reset stub (0x06002800-0x06002D47) or guard
(0x060003C0-0x060003FF): its code, bss, text2 and tail from each build's hook.sym, and its shared save (SAVE or
LS_SAVE_AT) from hook.c. The rig's HARNESS mailboxes (LS_MB 0x26002800) are not in hook.sym; they are rig only.
Builds not present are skipped.
  /usr/bin/python3 -m unittest -v test_igr_ranges      (after patches/<game>/build.sh, HARNESS=1, PROBE=1)"""

import os
import re
import unittest

PATCHES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GAMES = ("winter-heat", "bomberman", "die-hard", "guardian-heroes", "megamix", "death-tank", "keriotosse",
         "radiant-silvergun", "guardian-force",
         "fighting-vipers", "virtua-fighter-2", "three-dirty-dwarves",
         "legend-of-oasis", "cho-aniki", "cotton-boomerang", "street-fighter-alpha")
AETHER = ((0x06002800, 0x06002D48), (0x060003C0, 0x06000400))
REGIONS = (("_hook_start", "_hook_end"), ("_bss_start", "_bss_end"), ("_text2", "_text2_end"), ("_tail", "_tail_end"))


def ranges(game, build):
    path = os.path.join(PATCHES, game, build, "hook.sym")
    if not os.path.exists(path):
        return None
    with open(path) as f:
        sym = dict((w[2], int(w[0], 16)) for w in (l.split() for l in f) if len(w) == 3)
    out = [(s, e, sym[s], sym[e]) for s, e in REGIONS if s in sym and e in sym]
    with open(os.path.join(PATCHES, game, "hook.c")) as f:
        src = f.read()
    for at, size in ((r"#define SAVE \(\(struct shared_save \*\)(0x[0-9A-Fa-f]+)\)", r"#define SAVE_MAX\s+(\w+)"),
                     (r"#define LS_SAVE_AT\s+(0x[0-9A-Fa-f]+)", r"#define LS_SAVE_MAX\s+(\w+)")):     # lssave.h
        save = re.search(at, src)
        if save:
            n = int(re.search(size, src).group(1), 0)
            out.append(("SAVE", "", int(save.group(1), 16), int(save.group(1), 16) + 8 + 36 + n))
    return out


class Ranges(unittest.TestCase):
    def test_no_hook_build_overlaps_the_stub_or_the_guard(self):
        seen = 0
        for game in GAMES:
            for build in ("build", "build-harness", "build-probe"):
                rs = ranges(game, build)
                if rs is None:
                    continue
                seen += 1
                for name, _, lo, hi in rs:
                    for a, b in AETHER:
                        self.assertFalse(lo < b and a < hi, "%s %s %s %08X-%08X overlaps %08X-%08X" %
                                         (game, build, name, lo, hi, a, b))
        if not seen:
            self.skipTest("no hook builds")


if __name__ == "__main__":
    unittest.main()
