#!/usr/bin/env python3
"""Break rsg_save.h, lssave.h's apart-data path, hook.c, mkrsg.py, mkonline.py or the rig one way at a time and check
the named test in test_rsg.py fails each time (host cc only, about 15 s).

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="unlock,slot" reruns the mutations whose test names hold those)"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent.parent
GAME = "patches/radiant-silvergun/"

# (a word of the test that must fail, file under the switchboard, old text, new text)
MUTATIONS = [
    ("lets_it_go", GAME + "rsg_save.h", "    if (op == LS_B_READ)\n        rsg_save_data = 0;\n", ""),
    ("lets_it_go", GAME + "rsg_save.h", "    if (op == LS_B_READ)\n", "    if (op == LS_B_WRITE)\n"),
    ("data_in_place", GAME + "rsg_save.h", "(SAVE_HEAD + LS_SAVE_MAX + 3) & ~3UL", "(LS_SAVE_MAX + 3) & ~3UL"),
    ("data_in_place", GAME + "rsg_save.h", "(volatile unsigned char *)stage + SAVE_HEAD;",
     "(volatile unsigned char *)stage + 8;"),
    ("taken_once", GAME + "rsg_save.h", "    stage->magic = 0;  ", "    (void)stage;  "),
    ("not_the_sessions", GAME + "rsg_save.h", "if (!session || stage->magic", "if (stage->magic"),
    ("not_the_sessions", GAME + "rsg_save.h", " || stage->len > LS_SAVE_MAX", ""),
    ("not_the_sessions", GAME + "rsg_save.h", "stage->magic != LS_SAVE_MAGIC", "!stage->magic"),
    ("agree_everywhere", GAME + "rsg_save.h", "#define LS_SAVE_MAX  0x74C", "#define LS_SAVE_MAX  0x750"),
    ("keeps_only_the_header", "patches/common/lssave.h",
     "        if (LS_SAVE_HAS_DATA())\n            ls_save_copy(LS_SAVE_DATA", "        ls_save_copy(LS_SAVE_DATA"),
    ("lets_it_go", "patches/common/lssave.h", "            if (!LS_SAVE_HAS_DATA())\n                return LS_BUP_NOT_FOUND;\n",
     ""),
    ("only_the_hosts", "patches/common/lssave.h", "        if (LS_SAVE->own)               /* its answer",
     "        if (!LS_SAVE->own)              /* its answer"),
    ("in_and_out_of_a_session", GAME + "hook.c",
     "    L(BUP_INIT_LIT) = (unsigned long)&hook_bup_init_ptr;\n    L(BUP_DATE_LIT) = L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;\n"
     "    if (S.seats) {\n",
     "    if (S.seats) {\n    L(BUP_INIT_LIT) = (unsigned long)&hook_bup_init_ptr;\n"
     "    L(BUP_DATE_LIT) = L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;\n"),
    ("in_and_out_of_a_session", GAME + "hook.c", "#define BUP_SAVE_LIT 0x0600B4C4", "#define BUP_SAVE_LIT 0x0600B4C0"),
    ("in_and_out_of_a_session", GAME + "hook.c", "    L(BUP_DATE_LIT) = L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;\n",
     "    L(BUP_SAVE_LIT) = (unsigned long)&hook_bup_tbl;\n"),
    ("keeps_the_staged_data", GAME + "hook.c", "zero((unsigned long *)0x00200000, (unsigned long *)SAVE_STAGE, sp);",
     "zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);"),
    ("keeps_the_staged_data", GAME + "hook.c", "(unsigned long)SAVE_STAGE + keep)", "(unsigned long)SAVE_STAGE)"),
    ("its_own_op", GAME + "hook.c", "_bup_e4,_bup_e5,_bup_e6", "_bup_e4,_bup_e4,_bup_e6"),
    ("its_own_op", GAME + "hook.c", "_bup_e10: mov #10,r0", "_bup_e10: mov #0,r0"),
    ("its_own_op", GAME + "hook.c", '"  .align 2\\n2: .long _hook_bup\\n"', '"  .align 2\\n2: .long _ls_bup\\n"'),
    ("all_five_special_options", GAME + "mkrsg.py", '"E032E11F0214"', '"E032E10F0214"'),
    ("all_five_special_options", GAME + "mkrsg.py", '"E032E11F0214"', '"E033E11F0214"'),
    ("last_level", GAME + "mkrsg.py", "UNLOCK_MAX_POINTS = 14000000", "UNLOCK_MAX_POINTS = 13999999"),
    ("last_level", GAME + "mkrsg.py", '"1161" "1162" "E6FF" "1163"', '"1162" "1162" "E6FF" "1163"'),
    ("last_level", GAME + "mkrsg.py", '"D607" "61A3"', '"D606" "61A3"'),
    ("last_level", GAME + "mkrsg.py", '"1167" "1168"', '"1167" "1167"'),
    ("last_level", GAME + "mkrsg.py", '"A002" "0009"', '"A001" "0009"'),
    ("scratch_registers", GAME + "mkrsg.py", '"D607" "61A3" "7158"', '"D607" "68A3" "7858"'),
    ("games_own_checks", GAME + "mkrsg.py", "UNLOCK_MAX_POINTS = 14000000", "UNLOCK_MAX_POINTS = 34000000"),
    ("hooks_table", GAME + "mkrsg.py", "(0x06043D08, 0x06043E30, 0x06043F90)", "(0x06043D08, 0x06043E30, 0x06043F94)"),
    ("agree_everywhere", "mkonline.py", '"RADIANT_ON:002FC000:74C"', '"RADIANT_ON:002FD000:74C"'),
    ("agree_everywhere", "mkonline.py", '"RADIANT_ON:002FC000:74C"', '"RADIANT_S_G:002FC000:74C"'),
    ("agree_everywhere", "rig/lsharness.py", 'mk="mkrsg.py",\n                save=0x002FC000)', 'mk="mkrsg.py")'),
]

COPY = ["patches", "rig/lsharness.py", "helper/sbhelper.py", "main.c"] + [p.name for p in SWB.glob("*.py")]


def tree():
    tmp = Path(tempfile.mkdtemp(prefix="rsg-prove-"))
    for c in COPY:
        s, d = SWB / c, tmp / c
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            shutil.copytree(s, d, ignore=shutil.ignore_patterns("build*", "__pycache__"))
        else:
            shutil.copy(s, d)
    return tmp


def failed(tmp, word):
    """The test_rsg tests whose names hold word, run in tmp: True if one fails or the module no longer builds."""
    r = subprocess.run([sys.executable, "-m", "unittest", "-k", word, "test_rsg"], cwd=tmp / GAME, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True, env=dict(os.environ, RSG_CUE=""))
    if r.returncode == 0 and "\nRan 0 tests" in r.stdout:
        raise SystemExit("no test_rsg test name holds %r" % word)
    return r.returncode != 0


def main():
    tmp = tree()
    try:
        if failed(tmp, "test_"):
            raise SystemExit("test_rsg fails on the unchanged source")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for word, f, old, new in MUTATIONS:
        if only and not any(o in word for o in only.split(",")):
            continue
        tmp = tree()
        try:
            text = (tmp / f).read_text()
            assert text.count(old) == 1, (f, old)
            (tmp / f).write_text(text.replace(old, new))
            caught = failed(tmp, word)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        n += 1
        print("%-26s %-70s %s" % (word, (f.split("/")[-1] + ": " + " ".join(old.split()))[:70],
                                  "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((word, f, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
