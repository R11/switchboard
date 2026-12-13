#!/usr/bin/env python3
"""Break bats_logic.h or hook.c one way at a time and check test_bats.py's named case or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="padmap,bundle" reruns the mutations of those cases)"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_bats as t  # noqa: E402

# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("padmap", "bats_logic.h", "(w >> 12 & 0x000F)", "(w >> 12 & 0x0007)"),
    ("padmap", "bats_logic.h", "(w >> 4 & 0x00F0)", "(w >> 3 & 0x00F0)"),
    ("padmap", "bats_logic.h", "(w << 4 & 0x0F00)", "(w << 4 & 0x0700)"),
    ("padmap", "bats_logic.h", "(w << 9 & 0x1000)", "(w << 8 & 0x1000)"),
    ("padmap", "bats_logic.h", "& 0xFFF8) : 0;", "& 0xFFFF) : 0;"),
    ("padmap", "bats_logic.h", "id == 0x02 ?", "id != 0xFF ?"),
    ("padmap", "bats_logic.h", "~(hi << 8 | lo)", "(hi << 8 | lo)"),
    ("wire", "bats_logic.h", "~(hi << 8 | lo)", "~(hi << 8 | (lo & 0xF0))"),
    ("bundle", "bats_logic.h", "b == 0xFFFF || b == 0xFFFE ? 0 : b", "b == 0xFFFF ? 0 : b"),
    ("bundle", "bats_logic.h", "(w << 4 & 0x0F00)", "(w << 4 & 0x0700)"),
    ("check", "bats_logic.h", "(unsigned long)scene << 16", "(unsigned long)scene"),
]

# (source rule, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("entry_keeps", '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n    "    mov.l   r7,@-r15\\n"\n',
     '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n'),
    ("entry_keeps", '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n    "    mov.l   r7,@-r15\\n"\n'
     '    "    sts.l   mach,@-r15\\n"\n', '    "_hook_pad_entry:\\n"\n    "    sts.l   pr,@-r15\\n"\n'
     '    "    mov.l   r7,@-r15\\n"\n'),
    ("entry_returns", '    "    rts\\n"\n    "    lds.l   @r15+,pr\\n"\n    "    .align 2\\n"\n    "1:  .long   _hook_pad\\n"',
     '    "    rts\\n"\n    "    nop\\n"\n    "    .align 2\\n"\n    "1:  .long   _hook_pad\\n"'),
    ("arcade_tail", '"3:  .long   0x06073820\\n"', '"3:  .long   0x06073822\\n"'),
    ("rec_order", '"    add     #1,r0\\n"', '"    add     #0,r0\\n"'),
    ("rec_order", '"6:  .long   0x0602355C\\n"', '"6:  .long   0x060234C8\\n"'),
    ("step_order", "    hook_rec_flags[0] = 1;\n    priv_call(PAD_READ);", "    priv_call(PAD_READ);\n    hook_rec_flags[0] = 1;"),
    ("step_order", "    S.local = local_pad();\n    ls_next();\n", "    S.local = local_pad();\n"),
    ("drop_disarms", "    if (!S.seats) {\n        disarm();\n        priv_call(PAD_READ);",
     "    if (!S.seats) {\n        priv_call(PAD_READ);"),
    ("step_pad", "S.local = local_pad();", "S.local = 0;"),
    ("arming", "        patch(0);\n", ""),
    ("arming", "        L(WAITS) = 0;\n", ""),
    ("session_patch", "stock ? 0x2342 : 0x0009", "stock ? 0x2342 : 0x2342"),
    ("session_patch", "#define RESET_LIT  0x06023270", "#define RESET_LIT  0x06023274"),
    ("save_layout", "#define LS_SAVE_AT   0x06002500", "#define LS_SAVE_AT   0x06002480"),
    ("save_layout", "#define SAVE_STAGE ((struct ls_save *)0x002FC000)", "#define SAVE_STAGE ((struct ls_save *)0x002FD000)"),
]


# (rule, old text in mkbats.py, new text)
MK_MUTATIONS = [
    ("loader_jump", "    for off in (IP_FIRST_READ, IP_JUMP_LIT):\n", "    for off in (IP_FIRST_READ,):\n"),
    ("loader_jump", "    else:\n        loader_ip(sysip)\n", "    else:\n        pass\n"),
]

def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    if t.failures():
        raise SystemExit("test_bats's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    if t.source_failures(src):
        raise SystemExit("test_bats's source rules fail on the unchanged hook.c")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        tmp = Path(tempfile.mkdtemp(prefix="bats-prove-"))
        for g in ("host_test.c", "bats_logic.h"):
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
    mk = (HERE / "mkbats.py").read_text().replace("\r\n", "\n")
    for rule, old, new in MK_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert mk.count(old) == 1, old
        caught = rule in [r for r, _ in t.loader_jump_failures(mk.replace(old, new))]
        n += 1
        print("%-14s %-60s %s" % (rule, ("mkbats.py: " + " ".join(old.split()))[:60], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
