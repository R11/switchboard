#!/usr/bin/env python3
"""Break gf_logic.h, lssave.h, hook.c, hook.ld or mkgf.py one way at a time and check test_gf.py's named case or source
rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="padmap,latch" reruns the mutations of those cases)"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMON = HERE.parent / "common"
sys.path.insert(0, str(HERE))
import test_gf as t  # noqa: E402

# (the case it must fail, file, old text, new text); lssave.h is copied beside host_test.c, which then includes it
MUTATIONS = [
    ("padmap", "gf_logic.h", "& 0xFFF8) : 0;", "& 0xFFFF) : 0;"),
    ("padmap", "gf_logic.h", "return id == 0x02 || id == 0x16;", "return id == 0x02;"),
    ("padmap", "gf_logic.h", "return id == 0x02 || id == 0x16;", "return id != 0xFF;"),
    ("padmap", "gf_logic.h", "(gf_u16)(~data & 0xFFF8)", "(gf_u16)(data & 0xFFF8)"),
    ("padmap", "gf_logic.h", "    return (gf_u16)~w;", "    return (gf_u16)(~w & 0xFFF8);"),
    ("latch", "gf_logic.h", "(last ^ ((down ^ last) | (up ^ last)))", "(last ^ ((down ^ last) & (up ^ last)))"),
    ("latch", "gf_logic.h", "(last ^ ((down ^ last) | (up ^ last)))", "(up ^ ((down ^ last) & 0))"),
    ("wire", "gf_logic.h", "(gf_u16)(~data & 0xFFF8)", "(gf_u16)(~data & 0xFFF0)"),
    ("bundle", "gf_logic.h", "b == 0xFFFF || b == 0xFFFE ? 0", "b == 0xFFFF ? 0"),
    ("bundle", "gf_logic.h", ": (gf_u16)(b & 0xFFF8);", ": (gf_u16)(b & 0xFFFF);"),
    ("recs", "gf_logic.h", "r[i].id = i < 2 ? 0x02 : 0xFF;", "r[i].id = i < 1 ? 0x02 : 0xFF;"),
    ("recs", "gf_logic.h", "r[i].id = i < 2 ? 0x02 : 0xFF;", "r[i].id = 0x02;"),
    ("recs", "gf_logic.h", "        r[i].data = 0xFFFF;\n", ""),
    ("recs", "gf_logic.h", "    unsigned char rest[16];\n", "    unsigned char rest[18];\n"),
    ("cfg", "gf_logic.h", "        c[i] = i < 2;", "        c[i] = i < 1;"),
    ("cfg", "gf_logic.h", "        c[i] = i < 2;", "        c[i] = i < 4;"),
    ("check", "gf_logic.h", "(unsigned long)rng_idx << 24 ^ frames << 8 ^ sum", "(unsigned long)rng_idx ^ frames ^ sum"),
    ("check", "gf_logic.h", "(unsigned long)rng_idx << 24 ^ frames << 8 ^ sum",
     "(unsigned long)(rng_idx & 0) << 24 ^ frames << 8 ^ sum"),
    ("save", "lssave.h", "        if (LS_SAVE->own)               /* its answer", "        if (!LS_SAVE->own)              /* its answer"),
    ("save", "lssave.h", "        if (size > LS_SAVE_MAX)\n            return LS_BUP_FULL;\n", ""),
    ("save", "lssave.h", "    if (a)\n        return LS_BUP_NON;\n", ""),
    ("save", "lssave.h", "            ls_save_copy((unsigned char *)c, LS_SAVE_DATA, LS_SAVE->len);",
     "            ls_save_copy((unsigned char *)c, LS_SAVE_DATA, LS_SAVE->len - 1);"),
]

# (source rule, file, old text, new text)
SOURCE_MUTATIONS = [
    ("step_order", "hook.c", "    BOOKKEEP();\n    S.local = local_pad();", "    S.local = local_pad();"),
    ("step_order", "hook.c", "    S.local = local_pad();\n    ls_next();\n", "    S.local = local_pad();\n"),
    ("step_order", "hook.c", "    SYNCH();\n    if (S.seats && !S.armed)", "    if (S.seats && !S.armed)"),
    ("step_order", "hook.c", "    LS_SNAP();\n    S.run++;\n", "    LS_SNAP();\n"),
    ("step_words", "hook.c", "        W(PAD_DOWN + 2 * i) = g;\n", ""),
    ("step_words", "hook.c", "        W(PAD_UP + 2 * i) = g;\n", ""),
    ("step_words", "hook.c", "        G.rec[i].data = g;\n", ""),
    ("drop_disarms", "hook.c", "    if (!S.seats) {\n        disarm();\n        return;", "    if (!S.seats) {\n        return;"),
    ("arming", "hook.c", "    if (S.seats && !S.armed)\n        arm();\n", "    if (S.seats)\n        arm();\n"),
    ("arming", "hook.c", "    hook_per = (unsigned long)G.rec;\n", ""),
    ("arming", "hook.c", "    gf_recs_init(G.rec);\n", ""),
    ("arming", "hook.c", "    L(SGL_IDLE) = (unsigned long)hook_idle;\n", ""),
    ("disarm", "hook.c", "    hook_per = L(SBL_PER);\n", ""),
    ("disarm", "hook.c", "    L(SGL_IDLE) = G.idle;\n", ""),
    ("idle", "hook.c", "    ((void (*)(void))G.idle)();\n    ls_rx();", "    ls_rx();"),
    ("vbl_gated", "hook.c", "    if (!S.armed)\n        PAD_READ();", "    PAD_READ();"),
    ("vbl_gated", "hook.c", "    if (!S.armed)\n        BOOKKEEP();", "    BOOKKEEP();"),
    ("vbl_gated", "hook.c", "    return S.armed ? 0 : RESET_CHK();", "    return RESET_CHK();"),
    ("bup_config", "hook.c", "        gf_bup_config((volatile gf_u16 *)cfg);", "        ;"),
    ("boot_order", "hook.c", "    SAVE_STAGE->magic = 0;                  /* a warm reset or a launch with no save must not "
     "find it again */\n", ""),
    ("boot_order", "hook.c", "    hook_per = SBL_RECS;\n", ""),
    ("boot_order", "hook.c", "    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);\n", ""),
    ("lits_agree", "hook.c", "#define SYNCH      ((void (*)(void))0x060108E6)", "#define SYNCH      ((void (*)(void))0x060108E8)"),
    ("lits_agree", "hook.c", "#define PAD_READ   ((void (*)(void))0x0601E0A8)", "#define PAD_READ   ((void (*)(void))0x0601E198)"),
    ("lits_agree", "hook.c", "#define SBL_RECS   0x0600E92C", "#define SBL_RECS   0x0600E92E"),
    ("lits_agree", "mkgf.py", '(0x06016934, 0x0602F1C4, "_hook_vbl_book")', '(0x06016934, 0x0602F1C8, "_hook_vbl_book")'),
    ("save_layout", "hook.c", "#define LS_SAVE_AT   0x060025FC", "#define LS_SAVE_AT   0x06002600"),
    ("save_layout", "hook.c", "#define SAVE_STAGE ((struct ls_save *)0x002FC000)",
     "#define SAVE_STAGE ((struct ls_save *)0x002FD000)"),
    ("save_layout", "hook.ld", "_bss_max = 0x060025FC;", "_bss_max = 0x06002700;"),
    ("save_layout", "mkgf.py", "SAVE_ADDR, SAVE_MAX = 0x060025FC, 0x1D0", "SAVE_ADDR, SAVE_MAX = 0x060025FC, 0x1E0"),
    ("hook_home", "hook.ld", "    . = 0x06003310;", "    . = 0x060032A0;"),
    ("hook_home", "mkgf.py", "HOOK_BASE = 0x06003310", "HOOK_BASE = 0x060032C0"),
    ("hook_home", "hook.ld", "    . = 0x06003310;", "    . = 0x060032C0;"),
]


# (rule, old text in mkgf.py, new text)
MK_MUTATIONS = [
    ("loader_jump", "    for off in (IP_FIRST_READ, IP_JUMP_LIT):\n", "    for off in (IP_FIRST_READ,):\n"),
    ("loader_jump", "    else:\n        loader_ip(sysip)\n", "    else:\n        pass\n"),
]

def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    if t.failures():
        raise SystemExit("test_gf's cases fail on the unchanged source")
    texts = {f: (HERE / f).read_text().replace("\r\n", "\n") for f in ("hook.c", "hook.ld", "mkgf.py")}
    if t.source_failures(texts["hook.c"], mk=texts["mkgf.py"], ld=texts["hook.ld"]):
        raise SystemExit("test_gf's source rules fail on the unchanged hook.c, hook.ld and mkgf.py")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        tmp = Path(tempfile.mkdtemp(prefix="gf-prove-"))
        for g in ("host_test.c", "gf_logic.h"):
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
        caught = rule in [r for r, _ in t.source_failures(mut["hook.c"], mk=mut["mkgf.py"], ld=mut["hook.ld"])]
        n += 1
        print("%-14s %-60s %s" % (rule, (f + ": " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    mk = (HERE / "mkgf.py").read_text().replace("\r\n", "\n")
    for rule, old, new in MK_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert mk.count(old) == 1, old
        caught = rule in [r for r, _ in t.loader_jump_failures(mk.replace(old, new))]
        n += 1
        print("%-14s %-60s %s" % (rule, ("mkgf.py: " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
