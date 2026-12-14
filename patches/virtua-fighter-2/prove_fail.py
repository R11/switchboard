#!/usr/bin/env python3
"""Break hook.c, vf2save.h and mkvf2.py one way at a time, in a copy, and check test_mkvf2.py fails each time.

  /usr/bin/python3 prove_fail.py      (after ./build.sh; VF2_CUE and SB_XBAND_LIB as for test_mkvf2 add the disc ones)"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DISC = bool(os.environ.get("VF2_CUE"))

MUTATIONS = [   # (name, file, old, new, needs the disc)
    ("save: any file written in a session", "vf2save.h", "    if (op == LS_B_WRITE && LS_SAVE_ON())",
     "    if (0)", False),
    ("save: GetDate answered from the session", "vf2save.h",
     "    if (op == VF2_B_GETDATE)\n        return LS_SAVE_REAL", "    if (0)\n        return LS_SAVE_REAL", False),
    ("save: another name than mkvf2.py's", "vf2save.h", '"VFIGHTER_ON"', '"VFIGHTER_OM"', False),
    ("save: the data kept after the boot read", "vf2save.h", "    if (op == LS_B_READ && !r && (unsigned long)c",
     "    if (0 && (unsigned long)c", False),
    ("save: the data dropped on a failed read", "vf2save.h", "    if (op == LS_B_READ && !r && (unsigned long)c",
     "    if (op == LS_B_READ && (unsigned long)c", False),
    ("save: the stage's marker left", "vf2save.h", "    stage->magic = 0;", "", False),
    ("save: a session without a stage check", "vf2save.h", "    if (!session || stage->magic", "    if (stage->magic",
     False),
    ("save: the data not copied out of low RAM", "vf2save.h",
     "    ls_save_copy((volatile unsigned char *)VF2_DATA_AT, stage->data, stage->len);\n", "", False),
    ("hook: the title init keeps the data", "hook.c", "        vf2_save_data = 0;\n        ls_arm();",
     "        ls_arm();", False),
    ("hook: the table RNG left as the boot drew it", "hook.c", "        TBL_RNG[1] = (unsigned char)(G.seed >> 16);\n",
     "", False),
    ("hook: a vblank literal left out", "hook.c", "0x0603FD20,\n", "\n", False),
    ("hook: the count's low byte missed", "hook.c", "    0x0603DF48,", "    0x0603DF4C,", False),
    ("hook: a pad record literal left out", "hook.c", "0x06038654, ", "", False),
    ("hook: a device count literal left out", "hook.c", "{ 0x0603F7E0, 0x0603F7E4 }", "{ 0x0603F7E0 }", False),
    ("hook: the soft reset's bra one short", "hook.c", "0xA041,", "0xA040,", False),
    ("hook: the title's bra elsewhere", "hook.c", "{ 0xA01B,", "{ 0xA01C,", False),
    ("hook: the title's branch left conditional", "hook.c", "{ 0xA01B,", "{ 0x8B1B,", False),
    ("hook: slSynch's call restored wrong", "hook.c", "0xB06A,", "0xB06B,", False),
    ("hook: the draw's task times left measured", "hook.c", "0x000B, 0xE000 },", "0x000B, 0x000A },", False),
    ("hook: the task times kept from before the session", "hook.c", "            TASKS[i][4] = TASKS[i][5] = 0;\n",
     "            ;\n", False),
    ("hook: no RNG draw a run", "hook.c", "    RNG_NEXT();\n    G.vblanks++;", "    G.vblanks++;", False),
    ("hook: the data put in BUP's work area", "hook.c", "#define VF2_DATA_AT  0x060C8000",
     "#define VF2_DATA_AT  0x060C7000", False),
    ("hook: staged elsewhere", "hook.c", "((volatile struct ls_save *)0x002FC000)",
     "((volatile struct ls_save *)0x002FD000)", False),
    ("mkvf2: the stock check checks nothing", "mkvf2.py", "            bad.append(at)", "            pass", False),
    ("mkvf2: the retail save name kept", "mkvf2.py",
     "    onlinesave.rename(game, SAVE_NAME_AT - GAME_BASE, RETAIL_SAVE, SAVE_NAME)\n", "", True),
    ("mkvf2: the game's files before the library's entries", "mkvf2.py",
     'order = ["0"] + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key) + stock',
     'order = ["0"] + stock + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key)', True),
    ("mkvf2: VF/ one sector long", "mkvf2.py", "        t1.write_user(root_lba + k, fm_dir[k * USER:(k + 1) * USER])",
     "        t1.write_user(root_lba + k, fm_dir[:USER] if k == 0 else bytes(USER))", True),
]


def copy_tree(tmp):
    for f in ("mkonline.py", "mkdisc.py", "mkdesc.py", "mkcue.py"):
        shutil.copy(REPO / f, tmp / f)
    for d in ("common", "bomberman", "guardian-heroes", "virtua-fighter-2"):
        shutil.copytree(REPO / "patches" / d, tmp / "patches" / d, ignore=shutil.ignore_patterns("__pycache__"))


def main():
    survived = []
    for name, f, old, new, disc in MUTATIONS:
        if disc and not DISC:
            print("%-56s skipped (needs VF2_CUE)" % name)
            continue
        tmp = Path(tempfile.mkdtemp(prefix="vf2-prove-"))
        try:
            copy_tree(tmp)
            path = tmp / "patches" / "virtua-fighter-2" / f
            src = path.read_text()
            assert src.count(old) == 1, name
            path.write_text(src.replace(old, new))
            r = subprocess.run([sys.executable, "-m", "unittest", "test_mkvf2"], cwd=str(path.parent),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
            print("%-56s %s" % (name, "caught" if r.returncode else "SURVIVED"))
            if not r.returncode:
                survived.append(name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
