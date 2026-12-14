#!/usr/bin/env python3
"""Break cho_logic.h or hook.c one way at a time and check test_cho.py's named case or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="local,game" reruns the mutations of those cases)"""

import os
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_cho as t  # noqa: E402

L = "cho_logic.h"
# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("local", L, "if (st != 0 || (id == 0 && hi == 0 && lo == 0))", "if (id == 0 && hi == 0 && lo == 0)"),
    ("local", L, "if (st != 0 || (id == 0 && hi == 0 && lo == 0))", "if (st != 0)"),
    ("local", L, "~((unsigned)hi << 8 | lo) & ~CHO_LOW", "~((unsigned)hi << 8 | lo)"),
    ("local", L, "~((unsigned)hi << 8 | lo)", "((unsigned)hi << 8 | lo)"),
    ("local", L, "(unsigned)hi << 8 | lo", "(unsigned)lo << 8 | hi"),
    ("game", L, "    if (b == 0xFFFF || b == 0xFFFE)\n        return 0;\n", ""),
    ("game", L, "if (b == 0xFFFF || b == 0xFFFE)", "if (b == 0xFFFF)"),
    ("game", L, "    b &= (cho_u16)~CHO_LOW;\n", ""),
    ("game", L, "    if ((b & CHO_ABCS) == CHO_ABCS)\n        b &= (cho_u16)~CHO_START;\n", ""),
    ("game", L, "if ((b & CHO_ABCS) == CHO_ABCS)", "if (b & CHO_ABCS)"),
    ("game", L, "#define CHO_START  0x0800u", "#define CHO_START  0x0400u"),
    ("seats", L, "n >= 1 && n <= CHO_SEATS", "n >= 1 && n <= 3"),
    ("seats", L, "(d & 0xFF) == CHO_PADW && ", ""),
    ("seats", L, "(d >> 16) == 0x4C53 && ", ""),
    ("check", L, " ^ (cho_u32)sub << 16", ""),
    ("check", L, " ^ ((cho_u32)p2 << 5 | (cho_u32)p2 >> 11)", ""),
    ("check", L, "(cho_u32)mode << 24 ^ ", ""),
    ("movie", L, "        *a4 = 99;\n", ""),
    ("movie", L, "    if ((cho_u32)mine == (cho_u32)cnt + 1 && *a8 == (seat ? 1 : 0x8001))\n        return stop;\n", ""),
    ("movie", L, "*a8 == (seat ? 1 : 0x8001))\n        return stop;", "*a8 == 0x8001)\n        return stop;"),
    ("movie", L, "    if (pressed & 0x0100 && b2 == 5) {", "    if (pressed & 0x0100) {"),
    ("movie", L, "    if (!(pressed & CHO_START) || b2 == 18)", "    if (!(pressed & CHO_START))"),
    ("movie", L, "    *b4 = 1;\n    if (b2 == 5", "    if (b2 == 5"),
    ("movie", L, "*a8 == (seat ? 1 : 0x8001) || *a8 == 2))", "*a8 == (seat ? 1 : 0x8001)))"),
    ("movie", L, "        *a8 = seat ? 0x8001 : 1;", "        *a8 = seat ? 1 : 0x8001;"),
    ("movie", L, "    if ((held & CHO_ABCS) == CHO_ABCS) {", "    if (held & CHO_ABCS) {"),
]

# (Source test method, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("test_offline_is_untouched", "    if (S.seats && patch_game())\n        S.seats = 0;",
     "    if (patch_game())\n        S.seats = 0;"),
    ("test_patch_checks_every_word_before_writing",
     "    for (i = 0; i < HEAD_N; i++)\n        if (W(head[i].at) != head[i].stock)\n            return head[i].at;\n",
     ""),
    ("test_patch_table", "{ MOVIE_PAD2, 0x4F22, 0x000B }", "{ MOVIE_PAD2, 0x4F22, 0x4F22 }"),
    ("test_patch_table", "{ DECODE + 2, 0xD235, 0x402B }", "{ DECODE + 2, 0xD235, 0x0009 }"),
    ("test_patch_table", "#define DECODE_LIT (DECODE + 8)", "#define DECODE_LIT (DECODE + 12)"),
    ("test_step", "    S.local = cho_local(B(PORT1), B(PORT1 + 1), B(PORT1 + 2), B(PORT1 + 3));\n", ""),
    ("test_step", "p2 = cho_game_pad(ls_pad_of(1));", "p2 = cho_game_pad(ls_pad_of(0));"),
    ("test_step", "    if (W(MODE) == 1)\n        W(TITLE_IDLE) = 0;", ""),
    ("test_step", "    if (W(MODE) == 9 && W(DEMO_SUB) == 14)\n        p1 = p2 = NO_PAD;\n", ""),
    ("test_step", "    S.run++;\n}\n\nextern", "}\n\nextern"),
    ("test_addresses", "#define PAD_P2     0x06013AA2", "#define PAD_P2     0x06013AB2"),
    ("test_addresses", "#define PORT1      0x0600BF40", "#define PORT1      0x0600BF44"),
    ("test_entry_keeps_the_callers_registers", "    \"    mov.l   r5,@-r15\\n\"\n", ""),
    ("test_entry_keeps_the_callers_registers", "    \"    lds.l   @r15+,macl\\n\"\n", ""),
    ("test_lsnet_knobs", "#define LS_DROP_RESETS", "#define LS_KEEPALIVE"),
    ("test_lsnet_knobs", "#define LS_SENDS_SYNC ", "#define LS_X "),
    ("test_lsnet_knobs", "    ls_leave_watch(", "    (void)("),
    ("test_patch_table", "{ MOVIE_PAD1 + 2, 0x7FF8, 0x402B }", "{ MOVIE_PAD1 + 2, 0x7FF8, 0x0009 }"),
    ("test_patch_table", "L(MOVIE_LIT) != MOVIE_PROG", "0"),
]


def source_fails(method, src):
    t.HOOK_SRC = src
    try:
        with open(os.devnull, "w") as null:
            r = unittest.TextTestRunner(stream=null).run(t.Source(method))
        return not r.wasSuccessful()
    finally:
        t.HOOK_SRC = None


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    if t.logic_failures():
        raise SystemExit("test_cho's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    for method in sorted(set(m for m, _, _ in SOURCE_MUTATIONS)):
        if source_fails(method, src):
            raise SystemExit("%s fails on the unchanged hook.c" % method)
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        text = (HERE / f).read_text().replace("\r\n", "\n")
        assert text.count(old) == 1, (f, old)
        caught = case in t.logic_failures({f: (old, new)})
        n += 1
        print("%-10s %-66s %s" % (case, (f + ": " + " ".join(old.split()))[:66], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    for method, old, new in SOURCE_MUTATIONS:
        if only and method not in only.split(","):
            continue
        assert src.count(old) == 1, old
        caught = source_fails(method, src.replace(old, new))
        n += 1
        print("%-10s %-66s %s" % (method[5:15], ("hook.c: " + " ".join(old.split()))[:66],
                                  "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((method, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
