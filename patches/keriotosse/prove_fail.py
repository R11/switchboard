#!/usr/bin/env python3
"""Break ker4_logic.h or lsnet.h (a copy) one way at a time and check test_k4p.py's named case fails each time; break
hook.c's source rules, K11's GAME5 fix (ker_patches.h, the Makefile) and check the named test class fails.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="leave,padmap" reruns the mutations of those cases)"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_k4p as t  # noqa: E402

# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("leave", "ker4_logic.h", "if ((pad & K4_LEAVE) == K4_LEAVE)", "if (((acc | pad) & K4_LEAVE) == K4_LEAVE)"),
    ("leave", "ker4_logic.h", "if ((pad & K4_LEAVE) == K4_LEAVE)", "if (pad & K4_LEAVE)"),
    ("leave", "ker4_logic.h", "return acc | pad;", "return pad;"),
    ("leave", "lsnet.h", "? LS_LEAVING : 0));", "? 0 : 0));"),
    ("leave", "lsnet.h", "#define LS_LEAVE      0x0F00", "#define LS_LEAVE      0x0700"),
    ("keepalive", "host_test.c", "#define LS_DROP_RESETS", "#define LS_DROP_RESETS\n#define LS_KEEPALIVE_INFO LS_STALL"),
    ("keepalive", "lsnet.h", "++S.quiet >= (S.v2 ? 30 : 8)", "++S.quiet >= 8"),
    ("steppad", "ker4_logic.h", "        p &= ~K4_LEAVE;", ""),
    ("steppad", "ker4_logic.h", "if (!*leave && (p & K4_LEAVE) == K4_LEAVE)", "if (!*leave && (p & K4_LEAVE))"),
    ("padmap", "ker4_logic.h", "return row[i] & K4_BUTTONS;", "return row[(i + 1) % K4_NP] & K4_BUTTONS;"),
    ("padmap", "ker4_logic.h", "if (row[i] == K4_ABSENT)", "if (0)"),
    ("seats", "ker4_logic.h", "n > K4_NP", "n > 12"),
    ("local", "ker4_logic.h", "~data[i] & K4_BUTTONS", "~data[i]"),
]

# Source rules, checked by a test_k4p class on a copy of this folder: (class, what, file, old text, new text)
SOURCE_MUTATIONS = [
    ("Source", "the VBL drains during a wait", "hook.c", "    if (k4_in_wait)\n        return 0;\n", ""),
    ("Source", "the wait flag after the unmask", "hook.c", "        k4_in_wait = 1;\n        ls_unmask_irq(sr);\n",
     "        ls_unmask_irq(sr);\n        k4_in_wait = 1;\n"),
    ("Source", "the flag cleared before the mask", "hook.c", "        sr = ls_mask_irq();\n        k4_in_wait = 0;\n",
     "        k4_in_wait = 0;\n        sr = ls_mask_irq();\n"),
    ("Source", "keepalives with LS_STALL", "hook.c", "#define LS_DROP_RESETS\n",
     "#define LS_DROP_RESETS\n#define LS_KEEPALIVE_INFO LS_STALL\n"),
    ("Source", "no reset on a lost call", "hook.c", "#define LS_DROP_RESETS\n", ""),
    ("Source", "the step ends on a bundle", "hook.c", "    S.run++;\n    ls_unmask_irq(sr);\n",
     "    S.run++;\n    ls_unmask_irq(sr);\n    if (k4_buttons(row, k4_present_mask, 0) == K4_LEAVE)\n        ker_end();\n"),
    ("R1Fix", "an entry dropped", "ker_patches.h", "    KP(0x060226D0, 4, 0x06012270, KV_G5RAND),", ""),
    ("R1Fix", "a wrong orig", "ker_patches.h", "KP(0x0602260C, 4, 0x06012270, KV_G5RAND)",
     "KP(0x0602260C, 4, 0x06012274, KV_G5RAND)"),
    ("R1Fix", "the asm without the flag", "Makefile", "HOOK_ASFLAGS = -DKER_ATAN2_FIX -DKER_R1_FIX",
     "HOOK_ASFLAGS = -DKER_ATAN2_FIX"),
    ("Link", "the link check by the ISR, not the base", "mkker4.py", 'if sym["_hook_start"] != gdst',
     'if sym["_ker_vbl_isr"] != gdst'),
]


def class_caught(cls, f, old, new):
    """test_k4p.<cls> fails on a copy of this folder with the one change."""
    tmp = Path(tempfile.mkdtemp(prefix="ker4-src-"))
    try:
        d = tmp / HERE.name
        shutil.copytree(str(HERE), str(d), ignore=shutil.ignore_patterns("__pycache__", "build*"))
        text = (d / f).read_text().replace("\r\n", "\n")
        assert text.count(old) == 1, (f, old)
        (d / f).write_text(text.replace(old, new))
        r = subprocess.run([sys.executable, "-m", "unittest", "test_k4p." + cls], cwd=str(d), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=dict(os.environ, KER4_REPO=str(t.REPO)))
        return r.returncode != 0
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    survived, n = [], 0
    for cls, what, f, old, new in SOURCE_MUTATIONS:
        caught = class_caught(cls, f, old, new)
        n += 1
        print("%-10s %-58s %s" % (cls, (f + ": " + what)[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((cls, what))
    cases = t.plan()
    script = "".join(cmd + "\n" for _, cmd, _ in cases)
    if t.failures(t.run_host(script), cases):
        raise SystemExit("test_k4p's cases fail on the unchanged source")
    only = os.environ.get("PROVE_ONLY")
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        caught = case in t.failures(t.run_host(script, {f: (old, new)}), cases)
        n += 1
        print("%-10s %-58s %s" % (case, (f + ": " + " ".join(old.split()))[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
