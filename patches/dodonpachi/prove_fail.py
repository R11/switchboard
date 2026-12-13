#!/usr/bin/env python3
"""Break ddp_logic.h or hook.c one way at a time and check test_ddp.py's named case or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="padmap,edges" reruns the mutations of those cases)"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_ddp as t  # noqa: E402

# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("padmap", "ddp_logic.h", "if (id == 0xFF || (id & 0xF0) == 0xE0)", "if (id == 0xFF)"),
    ("padmap", "ddp_logic.h", "v = (ddp_u16)~data & 0xFFF8;", "v = (ddp_u16)~data & 0xFFFF;"),
    ("padmap", "ddp_logic.h", "v = (ddp_u16)~data & 0xFFF8;", "v = (ddp_u16)data & 0xFFF8;"),
    ("padmap", "ddp_logic.h", "v &= (ddp_u16)~0x2000;", "v &= (ddp_u16)~0x1000;"),
    ("edges", "ddp_logic.h", "p->push = (ddp_u16)~(b & ~held);", "p->push = (ddp_u16)~b;"),
    ("edges", "ddp_logic.h", "p->pull = (ddp_u16)~(held & ~b);", "p->pull = (ddp_u16)~(b & ~held);"),
    ("edges", "ddp_logic.h", "p->data = (ddp_u16)(~b | 0x0007);", "p->data = (ddp_u16)(~b | 0x0008);"),
    ("edges", "ddp_logic.h", "p->id = 0x02;", "p->id = 0x00;"),
    ("edges", "ddp_logic.h", "    return b;\n}\n\n/* The desync", "    return held;\n}\n\n/* The desync"),
    ("edges", "ddp_logic.h", "b == 0xFFFF || b == 0xFFFE ? 0", "b == 0xFFFF ? 0"),
    ("bundle", "ddp_logic.h", "(ddp_u16)(b & 0xFFF8)", "(ddp_u16)(b & 0xFFFF)"),
    ("wire", "ddp_logic.h", "v = (ddp_u16)~data & 0xFFF8;", "v = (ddp_u16)~data & 0xFFF0;"),
    ("check", "ddp_logic.h", "(unsigned long)frame << 8", "(unsigned long)frame"),
]

# (source rule, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("step_order", "    FRAME_FN();\n}", "}"),
    ("step_order", "            LS_SNAP();\n            S.run++;\n", "            LS_SNAP();\n"),
    ("step_order", "        S.local = local_pad();\n        ls_next();\n", "        ls_next();\n        S.local = local_pad();\n"),
    ("drop_disarms", "        if (!S.seats) {\n            disarm();\n", "        if (!S.seats) {\n"),
    ("step_pad", "S.local = local_pad();", "S.local = 0;"),
    ("per_redirect", "    hook_per = (unsigned long)G.rec;\n", ""),
    ("per_redirect", "    hook_per = SGL_PER;\n    S.armed = 0;", "    S.armed = 0;"),
    ("per_redirect", "    hook_per = SGL_PER;\n    if (S.seats) {", "    if (S.seats) {"),
    ("p2_index", "    B(P2_INDEX) = 1;", ""),
    ("arming", "    patch(1);\n    ls_arm();", "    ls_arm();"),
    ("arming", "    L(SGL_IDLE) = G.idle;\n    patch(0);", "    patch(0);"),
    ("arming", "    B(RNG) = (unsigned char)G.seed;\n", ""),
    ("session_patch", "W(RESET_BR) = on ? 0x0009 : 0x8B01;", "W(RESET_BR) = on ? 0x0009 : 0x8B02;"),
    ("session_patch", "#define EXE_SW     0x06022B1C", "#define EXE_SW     0x06022B1E"),
    ("poll_blocks", "    while (S.armed && W(READ_BUSY)) {\n        ls_rx();\n        POLL_FN();\n    }\n", ""),
    ("main_zero", "    if (S.seats) {\n        zero((unsigned long *)GAME_BSS_END", "    {\n        zero((unsigned long *)GAME_BSS_END"),
    ("addresses", "#define FRAME_FN   ((void (*)(void))0x0601F9B0)", "#define FRAME_FN   ((void (*)(void))0x0601F9B4)"),
    ("addresses", "#define POLL_FN    ((void (*)(void))0x06023F74)", "#define POLL_FN    ((void (*)(void))0x06023F44)"),
    ("bup_table", "_bup_e7,_bup_e8,_bup_e0,_bup_e10", "_bup_e7,_bup_e0,_bup_e0,_bup_e10"),
    ("save_layout", "#define LS_SAVE_AT   0x06002300", "#define LS_SAVE_AT   0x06002400"),
    ("save_layout", "#define SAVE_STAGE ((struct ls_save *)0x002FC000)", "#define SAVE_STAGE ((struct ls_save *)0x002FD000)"),
]


# (rule, old text in mkddp.py, new text)
MK_MUTATIONS = [
    ("loader_jump", "    for off in (IP_FIRST_READ, IP_JUMP_LIT):\n", "    for off in (IP_FIRST_READ,):\n"),
    ("loader_jump", "    else:\n        loader_ip(sysip)\n", "    else:\n        pass\n"),
]

def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    if t.failures():
        raise SystemExit("test_ddp's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    if t.source_failures(src):
        raise SystemExit("test_ddp's source rules fail on the unchanged hook.c")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        tmp = Path(tempfile.mkdtemp(prefix="ddp-prove-"))
        for g in ("host_test.c", "ddp_logic.h"):
            shutil.copy(HERE / g, tmp / g)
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
    for rule, old, new in SOURCE_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert src.count(old) == 1, old
        caught = rule in [r for r, _ in t.source_failures(src.replace(old, new))]
        n += 1
        print("%-14s %-60s %s" % (rule, ("hook.c: " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    mk = (HERE / "mkddp.py").read_text().replace("\r\n", "\n")
    for rule, old, new in MK_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert mk.count(old) == 1, old
        caught = rule in [r for r, _ in t.loader_jump_failures(mk.replace(old, new))]
        n += 1
        print("%-14s %-60s %s" % (rule, ("mkddp.py: " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
