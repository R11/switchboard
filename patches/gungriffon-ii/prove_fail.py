#!/usr/bin/env python3
"""Break g5_logic.h one way at a time and check test_g5.py's named case fails each time (about 20 s).

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="leave,cfg" reruns the mutations of those cases)"""

import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_g5 as t  # noqa: E402

# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("seats", "g5_logic.h", "#define G5_SEED_2P      0x4C530202u", "#define G5_SEED_2P      0x4C530204u"),
    ("words", "g5_logic.h", "return (g5_u32)(held & 0xFFF8u) | G5_K_BATTLE << 1;", "return (g5_u32)held | G5_K_BATTLE << 1;"),
    ("words", "g5_logic.h", "g5_u16 on = (g5_u16)~raw;", "g5_u16 on = raw;"),
    ("words", "g5_logic.h", "G5_K_MENU << 1 | (ready & 1u);", "G5_K_MENU << 1;"),
    ("edges", "g5_logic.h", "*presses = (g5_u16)(h & ~e->prev[s]);", "*presses = h;"),
    ("edges", "g5_logic.h", "    e->prev[s] = h;", "    (void)0;"),
    ("edges", "g5_logic.h", "*w1 = (g5_u16)(~(e->prev[s] & ~on) & 0xFFF8u) | G5_MENU_LOW;", "*w1 = 0xFFFFu;"),
    ("edges", "g5_logic.h", "    e->prev[s] = on;", "    e->prev[0] = on;"),
    ("kinds", "g5_logic.h", "g5_u16 h = g5_kind(w) == G5_K_BATTLE ? (g5_u16)(w & 0xFFF8u) : 0;", "g5_u16 h = (g5_u16)(w & 0xFFF8u);"),
    ("kinds", "g5_logic.h", "g5_u16 on = g5_kind(w) == G5_K_MENU ? (g5_u16)(w & 0xFFF8u) : 0;", "g5_u16 on = (g5_u16)(w & 0xFFF8u);"),
    ("leave", "g5_logic.h", "        held |= G5_QUIT;", "        held |= 0;"),
    ("leave", "g5_logic.h", "        on |= G5_QUIT;", "        on |= 0;"),
    ("leave", "g5_logic.h", "#define G5_QUIT         0x0F00u", "#define G5_QUIT         0x0E00u"),
    ("lead", "g5_logic.h", "        held |= G5_QUIT;", "        held |= 0;"),
    ("lead", "g5_logic.h", "        on |= G5_QUIT;", "        on |= 0;"),
    ("lead", "g5_logic.h", "(nonce & 0x7Fu) << 4 |", "(nonce & 0xFFu) << 4 |"),
    ("lead", "g5_logic.h", "(idx & 63u) << 5 |", "(idx & 63u) << 6 |"),
    ("hash", "g5_logic.h", "(chk ^ chk >> 6 ^ chk >> 12) & 0x3Fu", "(chk ^ chk >> 8) & 0x3Fu"),
    ("hello", "g5_logic.h", "if (na == nb) {", "if (0) {"),
    ("hello", "g5_logic.h", "|| (row[1] >> 3 & 1u) != (h->round & 1u))", ")"),
    ("hello", "g5_logic.h", "    return G5_HELLO_LOST;", "    h->seat = 1;\n    return G5_HELLO_SEAT;"),
    ("hello", "g5_logic.h", "return (nonce & 0x780u) << 5 |", "return (nonce & 0x780u) << 6 |"),
    ("simhello", "g5_logic.h", "        h->seat = 0;\n        return G5_HELLO_SEAT;", "        h->seat = 1;\n        return G5_HELLO_SEAT;"),
    ("simhello", "g5_logic.h", "h->round++;", "(void)0;"),
    ("cfg", "g5_logic.h", "if (s != me)", "if (s == me)"),
    ("cfg", "g5_logic.h", "(row[s] >> 3 & 3u) != c->gen || ", ""),
    ("cfg", "g5_logic.h", "return (g5_u8)(c->peer[2 * i] << 4 | c->peer[2 * i + 1]);", "return (g5_u8)(c->peer[2 * i + 1] << 4 | c->peer[2 * i]);"),
    ("simcfg", "g5_logic.h", "(row[s] >> 3 & 3u) != c->gen || ", ""),
    ("simcfg", "g5_logic.h", "return c->left == 0;", "return c->left <= 2;"),
]


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    cases = t.plan()
    script = "".join(cmd + "\n" for _, cmd, _ in cases)
    if t.failures(t.run_host(script), cases):
        raise SystemExit("test_g5's cases fail on the unchanged source")
    only = os.environ.get("PROVE_ONLY")
    survived = []
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        caught = case in t.failures(t.run_host(script, {f: (old, new)}), cases)
        print("%-10s %-58s %s" % (case, (f + ": " + " ".join(old.split()))[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
