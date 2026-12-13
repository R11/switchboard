#!/usr/bin/env python3
"""Break bgg_logic.h, lssave.h's apart-data path, hook.c or hook.ld one way at a time and check test_bgg.py's named case
or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="padmap,pool" reruns the mutations of those cases)"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMON = HERE.parent / "common"
sys.path.insert(0, str(HERE))
import test_bgg as t  # noqa: E402

# (the case it must fail, file, old text, new text); lssave.h is copied beside host_test.c, which then includes it
MUTATIONS = [
    ("padmap", "bgg_logic.h", "(w >> 12 & 0x000F)", "(w >> 12 & 0x0007)"),
    ("padmap", "bgg_logic.h", "(w >> 4 & 0x00F0)", "(w >> 3 & 0x00F0)"),
    ("padmap", "bgg_logic.h", "(w << 4 & 0x0F00)", "(w << 4 & 0x0700)"),
    ("padmap", "bgg_logic.h", "(w << 9 & 0x1000)", "(w << 8 & 0x1000)"),
    ("padmap", "bgg_logic.h", "& 0xFFF8) : 0;", "& 0xFFFF) : 0;"),
    ("padmap", "bgg_logic.h", "id == 0x02 || id == 0x16 ?", "id == 0x02 ?"),
    ("padmap", "bgg_logic.h", "~(hi << 8 | lo)", "(hi << 8 | lo)"),
    ("wire", "bgg_logic.h", "~(hi << 8 | lo)", "~(hi << 8 | (lo & 0xF0))"),
    ("bundle", "bgg_logic.h", "b == 0xFFFF || b == 0xFFFE ? 0 : b", "b == 0xFFFF ? 0 : b"),
    ("bundle", "bgg_logic.h", "(w << 4 & 0x0F00)", "(w << 4 & 0x0700)"),
    ("check", "bgg_logic.h", "pool_sum << 16", "pool_sum"),
    ("pool", "bgg_logic.h", "x ^= x << 13 & 0xFFFFFFFFUL;", "x ^= x << 12 & 0xFFFFFFFFUL;"),
    ("pool", "bgg_logic.h", "(seed & 0xFFFFFFFFUL) | 1;", "(seed & 0xFFFFFFFFUL);"),
    ("pool", "bgg_logic.h", "pool[x & 0xFF] = (unsigned char)(pool[x & 0xFF] + (x >> 24));",
     "pool[x & 0x7F] = (unsigned char)(pool[x & 0x7F] + (x >> 24));"),
    ("pool", "bgg_logic.h", "pool[i] = (unsigned char)(x >> 24);", "pool[i] = (unsigned char)(x >> 16);"),
    ("save", "lssave.h", "        if (LS_SAVE_HAS_DATA())\n            ls_save_copy(LS_SAVE_DATA",
     "        ls_save_copy(LS_SAVE_DATA"),
    ("save", "lssave.h", "            if (!LS_SAVE_HAS_DATA())\n                return LS_BUP_NOT_FOUND;\n", ""),
    ("save", "lssave.h", "        if (LS_SAVE->own)               /* its answer", "        if (!LS_SAVE->own)              /* its answer"),
]

# (source rule, file, old text, new text)
SOURCE_MUTATIONS = [
    ("entry_keeps", "hook.c", '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n    "    mov.l   r7,@-r15\\n"\n',
     '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n'),
    ("entry_keeps", "hook.c", '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n    "    mov.l   r7,@-r15\\n"\n'
     '    "    sts.l   mach,@-r15\\n"\n', '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n'
     '    "    mov.l   r7,@-r15\\n"\n'),
    ("entry_returns", "hook.c", '    "    rts\\n"\n    "    lds.l   @r15+,pr\\n"\n    "    .align 2\\n"\n'
     '    "1:  .long   _hook_pad\\n"',
     '    "    rts\\n"\n    "    nop\\n"\n    "    .align 2\\n"\n    "1:  .long   _hook_pad\\n"'),
    ("arcade_tail", "hook.c", '"3:  .long   0x060292AC\\n"', '"3:  .long   0x060292AE\\n"'),
    ("rec_order", "hook.c", '"    add     #1,r0\\n"', '"    add     #0,r0\\n"'),
    ("rec_order", "hook.c", '"6:  .long   0x0601CB00\\n"', '"6:  .long   0x0601CA54\\n"'),
    ("rec_analog", "hook.c", '    "    mov     #0,r0\\n"\n    "    mov.l   r0,@r3\\n"\n', ''),
    ("step_order", "hook.c", "    hook_rec_flags[0] = 1;\n    priv_call(PAD_READ);",
     "    priv_call(PAD_READ);\n    hook_rec_flags[0] = 1;"),
    ("step_order", "hook.c", "    S.local = local_pad();\n    ls_next();\n", "    S.local = local_pad();\n"),
    ("step_order", "hook.c", "    G.rng = bgg_pool_stir((volatile unsigned char *)POOL, G.rng);\n", ""),
    ("drop_disarms", "hook.c", "    if (!S.seats) {\n        disarm();\n        priv_call(PAD_READ);",
     "    if (!S.seats) {\n        priv_call(PAD_READ);"),
    ("step_pad", "hook.c", "S.local = local_pad();", "S.local = 0;"),
    ("arming", "hook.c", "        patch(0);\n", ""),
    ("arming", "hook.c", "        L(WAITS) = 0;", "       "),
    ("arming", "hook.c", "            B(AUTOFIRE + i) = 1;", "            B(AUTOFIRE + i) = 0;"),
    ("arming", "hook.c", "        L(MASK_P2 + 4) = 0;\n", ""),
    ("arming", "hook.c", "        G.rng = bgg_pool_fill((volatile unsigned char *)POOL, G.seed);\n", ""),
    ("session_patch", "hook.c", "stock ? 0x0514 : 0x0009", "stock ? 0x0514 : 0x0514"),
    ("session_patch", "hook.c", "#define RESET_LIT  0x0601C6E4", "#define RESET_LIT  0x0601C6E8"),
    ("session_patch", "hook.c", "#define MISS_LIT   0x0602A100", "#define MISS_LIT   0x0602A104"),
    ("session_patch", "hook.c", "const unsigned char hook_one = 1;", "const unsigned char hook_one = 0;"),
    ("save_gone", "hook.c", "    if (op == LS_B_READ)\n        G.save_data = 0;\n", ""),
    ("save_gone", "hook.c", "#define LS_SAVE_HAS_DATA() (G.save_data != 0)\n", ""),
    ("save_taken", "hook.c", "        SAVE_STAGE->magic = 0;              /* a warm reset or a launch with no save must not find it again */\n", ""),
    ("boot_keeps", "hook.c", "        keep = (SAVE_HEAD + LS_SAVE_MAX + 3) & ~3UL;", "        keep = 0;"),
    ("boot_keeps", "hook.c", "    zero(body_end, (unsigned long *)0x00300000, sp);",
     "    zero(body_start, (unsigned long *)0x00300000, sp);"),
    ("entry_copy", "hook.c", '"    or      #0x10,r0\\n"', '"    or      #0x00,r0\\n"'),
    ("entry_copy", "hook.c", '"5:  .long   _hook_boot\\n"', '"5:  .long   _hook_pad\\n"'),
    ("save_layout", "hook.c", "#define LS_SAVE_AT   0x06002700", "#define LS_SAVE_AT   0x06002680"),
    ("save_layout", "hook.c", "#define SAVE_STAGE ((struct ls_save *)0x002FC000)",
     "#define SAVE_STAGE ((struct ls_save *)0x002FD000)"),
    ("body_home", "hook.ld", ".text 0x002FE000 : AT(_body_lma)", ".text 0x002FC800 : AT(_body_lma)"),
]


# (rule, old text in mkbgg.py, new text)
MK_MUTATIONS = [
    ("loader_jump", "    for off in (IP_FIRST_READ, IP_JUMP_LIT):\n", "    for off in (IP_FIRST_READ,):\n"),
    ("loader_jump", "    else:\n        loader_ip(sysip)\n", "    else:\n        pass\n"),
]

def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    if t.failures():
        raise SystemExit("test_bgg's cases fail on the unchanged source")
    texts = {f: (HERE / f).read_text().replace("\r\n", "\n") for f in ("hook.c", "hook.ld")}
    if t.source_failures(texts["hook.c"], ld=texts["hook.ld"]):
        raise SystemExit("test_bgg's source rules fail on the unchanged hook.c and hook.ld")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        tmp = Path(tempfile.mkdtemp(prefix="bgg-prove-"))
        for g in ("host_test.c", "bgg_logic.h"):
            shutil.copy(HERE / g, tmp / g)
        shutil.copy(COMMON / "lssave.h", tmp / "lssave.h")
        text = (tmp / f).read_text()
        assert text.count(old) == 1, (f, old)
        (tmp / f).write_text(text.replace(old, new))
        t.SRC_DIR = tmp
        try:
            caught = case in [c for c, _ in t.failures([case])]
        finally:
            t.SRC_DIR = HERE
        n += 1
        print("%-14s %-60s %s" % (case, (f + ": " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    for rule, f, old, new in SOURCE_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert texts[f].count(old) == 1, old
        mut = dict(texts)
        mut[f] = texts[f].replace(old, new)
        caught = rule in [r for r, _ in t.source_failures(mut["hook.c"], ld=mut["hook.ld"])]
        n += 1
        print("%-14s %-60s %s" % (rule, (f + ": " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    mk = (HERE / "mkbgg.py").read_text().replace("\r\n", "\n")
    for rule, old, new in MK_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert mk.count(old) == 1, old
        caught = rule in [r for r, _ in t.loader_jump_failures(mk.replace(old, new))]
        n += 1
        print("%-14s %-60s %s" % (rule, ("mkbgg.py: " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
