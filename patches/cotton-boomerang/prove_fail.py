#!/usr/bin/env python3
"""Break cb_logic.h or hook.c one way at a time and check test_cb.py's named case or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="wire,game" reruns the mutations of those cases)"""

import os
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_cb as t  # noqa: E402

L = "cb_logic.h"
# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("wire", L, "if (id == 0xFF || (id & 0xF0) == 0xE0)", "if (id == 0xFF)"),
    ("wire", L, "if (id == 0xFF || (id & 0xF0) == 0xE0)", "if ((id & 0xF0) == 0xE0)"),
    ("wire", L, "v = (cb_u16)(~data & 0xFFF8u);", "v = (cb_u16)(~data);"),
    ("wire", L, "v = (cb_u16)(~data & 0xFFF8u);", "v = (cb_u16)(data & 0xFFF8u);"),
    ("wire", L, "        v &= (cb_u16)~0x2000u;\n", ""),
    ("game", L, "    if (b == 0xFFFF || b == 0xFFFE)\n        b = 0;\n", ""),
    ("game", L, "if (b == 0xFFFF || b == 0xFFFE)", "if (b == 0xFFFF)"),
    ("game", L, "    if ((b & CB_ABCS) == CB_ABCS)\n        b &= (cb_u16)~CB_START;\n", ""),
    ("game", L, "if ((b & CB_ABCS) == CB_ABCS)", "if (b & CB_ABCS)"),
    ("game", L, "#define CB_START 0x0800u", "#define CB_START 0x0400u"),
    ("game", L, "return (cb_u16)(~b | CB_LOW);", "return (cb_u16)~b;"),
    ("game", L, "return (cb_u16)(~b | CB_LOW);", "return (cb_u16)(b | CB_LOW);"),
    ("seats", L, "n >= 1 && n <= CB_SEATS", "n >= 1 && n <= 3"),
    ("seats", L, "(d & 0xFF) == CB_PADW && ", ""),
    ("seats", L, "(d >> 16) == 0x4C53 && ", ""),
    ("check", L, "(cb_u32)scene << 24 ^ ", ""),
    ("check", L, " ^ (steps << 11 | steps >> 21)", ""),
    ("check", L, " ^ players", ""),
    ("check", L, " ^ (pads << 7 | pads >> 25)", ""),
]

# (Source test method, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("test_offline_patches_nothing", "    if (S.seats && patch_game())\n        S.seats = 0;",
     "    if (patch_game())\n        S.seats = 0;"),
    ("test_offline_patches_nothing", "    hook_per = SGL_PER;\n    LS_SAVE", "    LS_SAVE"),
    ("test_patch_checks_every_word_before_writing",
     "        if (L(per_lits[i]) != SGL_PER)\n            return per_lits[i];\n", ""),
    ("test_patch_checks_every_word_before_writing", "    if (L(SYNC_LIT) != PAD_AND)\n        return SYNC_LIT;\n", ""),
    ("test_patch_table", "{ 0x060080A0, 0x060080E4, 0x06008110 }", "{ 0x060080A0, 0x060080E4 }"),
    ("test_patch_table", "0x06023384, 0x060233B8 }", "0x06023384 }"),
    ("test_patch_table", "{ 0xD026, 0x400B, 0x0009 }", "{ 0xD026, 0x400B, 0x000B }"),
    ("test_patch_table", "#define SYNC_LIT   0x06004B0C", "#define SYNC_LIT   0x06004B10"),
    ("test_step", "    S.local = local_pad();\n", ""),
    ("test_step", "        W(PAD_OR + 2 * i) = p;\n", ""),
    ("test_step", "        G.rec[i].data = p;\n", ""),
    ("test_step", "    S.run++;\n}", "}"),
    ("test_step", "    G.frames++;\n", ""),
    ("test_step", "cb_game_pad(S.seats ? ls_pad_of(i) : (i ? 0 : S.local))", "cb_game_pad(ls_pad_of(i))"),
    ("test_session_records", "G.rec[i].id = i < CB_SEATS ? 0x02 : 0xFF;", "G.rec[i].id = i < 1 ? 0x02 : 0xFF;"),
    ("test_session_records", "    G.rec[0].data = G.rec[1].data = 0xFFFF;\n", ""),
    ("test_fresh_save_is_the_games_unlock", "    L(GAME + 0x768) = 0xFFFFFFFFUL;\n", ""),
    ("test_fresh_save_is_the_games_unlock", "B(GAME + 0x764) = 2;", "B(GAME + 0x764) = 1;"),
    ("test_addresses", "#define PAD_OR     0x0604B134", "#define PAD_OR     0x0604B136"),
    ("test_addresses", '    "4:  .long   0x0604B134\\n");', '    "4:  .long   0x060472A8\\n");'),
    ("test_save", "#define LS_SAVE_MAX  0x658", "#define LS_SAVE_MAX  0x600"),
    ("test_lsnet_knobs", "#define LS_DROP_RESETS", "#define LS_KEEPALIVE"),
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
        raise SystemExit("test_cb's cases fail on the unchanged source")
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
