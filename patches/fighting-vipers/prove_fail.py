#!/usr/bin/env python3
"""Break hook.c, fvsave.h and mkfv.py one way at a time, in a copy, and check test_mkfv.py fails each time.

  /usr/bin/python3 prove_fail.py      (after ./build.sh; FV_CUE and SB_XBAND_LIB as for test_mkfv add the disc ones)"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DISC = bool(os.environ.get("FV_CUE"))

MUTATIONS = [   # (name, file, old, new, needs the disc)
    ("save: any file written in a session", "fvsave.h", "    if (op == LS_B_WRITE && LS_SAVE_ON())",
     "    if (0)", False),
    ("save: the name compared one byte short", "fvsave.h", "i < (int)sizeof(want); i++",
     "i < (int)sizeof(want) - 1; i++", False),
    ("save: GetDate answered from the session", "fvsave.h", "    if (op == FV_B_GETDATE)\n        return LS_SAVE_REAL",
     "    if (0)\n        return LS_SAVE_REAL", False),
    ("save: another name than mkfv.py's", "fvsave.h", '"FVIPER_ON"', '"FVIPER_OM"', False),
    ("hook: a vblank literal left out", "hook.c", "0x06042A58,\n", "\n", False),
    ("hook: a pad record literal left out", "hook.c", "0x06042EF4, ", "", False),
    ("hook: the soft reset's bra one short", "hook.c", "0xA03E,", "0xA03D,", False),
    ("hook: the title's bra elsewhere", "hook.c", "{ 0xA017,", "{ 0xA018,", False),
    ("hook: slSynch's call restored wrong", "hook.c", "0xB064,", "0xB062,", False),
    ("hook: the session copy over the staff roll", "hook.c", "#define LS_SAVE_AT   0x0609E000",
     "#define LS_SAVE_AT   0x060A3800", False),
    ("hook: staged elsewhere", "hook.c", "((struct ls_save *)0x002FC000)", "((struct ls_save *)0x002FD000)", False),
    ("mkfv: the stock check checks nothing", "mkfv.py", "            bad.append(at)", "            pass", False),
    ("mkfv: B.M. left locked", "mkfv.py", 'bytes.fromhex("87FF")', 'bytes.fromhex("07FF")', True),
    ("mkfv: the 300 count left out", "mkfv.py", '(0xAF0, bytes(2), (300).to_bytes(2, "big"))',
     '(0xAF0, bytes(2), bytes(2))', True),
    ("mkfv: the retail save name kept", "mkfv.py",
     "    onlinesave.rename(game, SAVE_NAME_AT - GAME_BASE, RETAIL_SAVE, SAVE_NAME)\n", "", True),
    ("mkfv: the game's files before the library's entries", "mkfv.py",
     'order = ["0"] + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key) + stock',
     'order = ["0"] + stock + sorted([n for n in raw if n not in stock and n != "0"], key=iso_key)', True),
    ("mkfv: FV/ one sector long", "mkfv.py", "        t1.write_user(root_lba + k, fm_dir[k * USER:(k + 1) * USER])",
     "        t1.write_user(root_lba + k, fm_dir[:USER] if k == 0 else bytes(USER))", True),
]


def copy_tree(tmp):
    for f in ("mkonline.py", "mkdisc.py", "mkdesc.py", "mkcue.py"):
        shutil.copy(REPO / f, tmp / f)
    for d in ("common", "bomberman", "guardian-heroes", "fighting-vipers"):
        shutil.copytree(REPO / "patches" / d, tmp / "patches" / d, ignore=shutil.ignore_patterns("__pycache__"))


def main():
    survived = []
    for name, f, old, new, disc in MUTATIONS:
        if disc and not DISC:
            print("%-48s skipped (needs FV_CUE)" % name)
            continue
        tmp = Path(tempfile.mkdtemp(prefix="fv-prove-"))
        try:
            copy_tree(tmp)
            path = tmp / "patches" / "fighting-vipers" / f
            src = path.read_text()
            assert src.count(old) == 1, name
            path.write_text(src.replace(old, new))
            r = subprocess.run([sys.executable, "-m", "unittest", "test_mkfv"], cwd=str(path.parent),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
            print("%-48s %s" % (name, "caught" if r.returncode else "SURVIVED"))
            if not r.returncode:
                survived.append(name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
