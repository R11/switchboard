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
    ("save", "ker4_logic.h", "if (i != K4_SAVE_SUM)", "if (1)"),
    ("save", "ker4_logic.h", "k4_u32 i, s = 26;", "k4_u32 i, s = 0;"),
    ("save", "ker4_logic.h", "magic == K4_SAVE_MAGIC && ", ""),
    ("save", "ker4_logic.h", "len == K4_SAVE_LEN && ", "len && "),
    ("save", "ker4_logic.h", "&& data[K4_SAVE_SUM] == k4_save_sum(data)", ""),
    ("boot", "ker4_logic.h", "*hi = K4_MAILBOX_LO;", "*hi = K4_MAILBOX_HI;"),       # zeroes the mailbox
    ("boot", "ker4_logic.h", "*lo = K4_MAILBOX_HI;", "*lo = 0x060F3D00u;"),        # leaves old XBLIBNET bytes
    ("boot", "ker4_logic.h", "*lo = image_end;", "*lo = K4_HOOK_BASE;"),           # zeroes the hook
    ("boot", "ker4_logic.h", "*hi = K4_HWRAM_END;", "*hi = 0x060FB790u;"),         # leaves K10a's zero pass short
    ("boot", "ker4_logic.h", "*lo = K4_KERNEL_END;", "*lo = 0x06017000u;"),       # zeroes the kernel's end
    ("boot", "ker4_logic.h", "*hi = K4_LWRAM_END;", "*hi = 0x00280000u;"),         # leaves LWRAM
    ("boot", "ker4_logic.h", "if (*lo < sp && cut < *hi)", "if (0)"),              # zeroes the stack it runs on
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
    ("Retail", "K10a taken too", "mkker4.py", "    if md5 != RETAIL_MD5:",
     '    if md5 not in (RETAIL_MD5, "d0fc4bbcf3741c69739ef2a160dfa4fd"):'),
    ("Retail", "a kernel word not checked", "mkker4.py", "        if u32(b, site - KERNEL_BASE) != old:", "        if 0:"),
    ("Retail", "the image not appended", "mkker4.py", "    return bytes(b) + tail + bytes(n - len(tail))",
     "    return bytes(b)"),
    ("Retail", "the link base not checked", "mkker4.py", 'if sym["_hook_start"] != HOOK_BASE or', "if"),
    ("Retail", "the AIP jsr left on the kernel", "mkker4.py", '    put32(k, IP_JUMP_LIT, sym["_hook_boot"])\n', ""),
    ("Retail", "the IP tail not checked", "mkker4.py", "    if any(k[SAVE_ADDR - IP_BASE:]):", "    if 0:"),
    ("Retail", "the boot IP left area J", "mkker4.py", '    s[0x40:0x50] = b"JTUBKAEL".ljust(16)\n', ""),
    ("Retail", "the boot IP on the kernel", "mkker4.py", "    put32(s, IP_FIRST_READ, LOADER_ADDR)\n", ""),
    ("Boot", "the image read through the cache", "hook.c", "XB_CT(KER_IMAGE_SRC)", "(KER_IMAGE_SRC)"),
    ("Boot", "the save taken before the zero pass", "hook.c", "            *p = 0;\n    ker_take_save();\n",
     "            *p = 0;\n"),
    ("Save", "every console writes", "hook.c", "    else if (ker_save_own) {", "    else {"),
    ("Save", "every console runs BUP init", "hook.c", "    if (ker_save_own)\n        g_bupinit();\n",
     "    g_bupinit();\n"),
    ("Save", "the checksum byte not kept", "hook.c", "        *(volatile u8 *)(KER_SAVE_REC + K4_SAVE_SUM) = sum;\n",
     ""),
    ("Save", "the retail save name online", "ker_patches.h", "    KP(0x06021850, 2, 0x5345, 0x534F),", ""),
    ("Save", "the switchboard's save elsewhere", "../../mkonline.py", "KERIOTOSSO0:06003300:5C",
     "KERIOTOSSO0:06003400:5C"),
    ("Customisations", "GAME9 not in VS", "ker_patches.h", "    KP(0x06020B12, 2, 0x7D03, 0x7D04),", ""),
    ("Customisations", "the select timer at 20 s", "ker_patches.h", "KP(0x06020404, 2, 0x0258, 0x0708)",
     "KP(0x06020404, 2, 0x0258, 0x0258)"),
    ("Guard", "plain SYSRES", "hook.c", "#define LS_READ2\n", "#define LS_READ2\n#define LS_NO_GUARD\n"),
    ("Online", "the feed from K10a", "../../mkonline.py", '"dbad4a2f0025e096b9b1033c0fe44d8e", ("keriotosse',
     '"d0fc4bbcf3741c69739ef2a160dfa4fd", ("keriotosse'),
]


REPO_FILES = ("mkdisc.py", "mkcue.py", "mkdesc.py", "mkonline.py", "helper", "patches/common",
              "patches/guardian-heroes/mkgh.py", "patches/bomberman/mkbomb.py")


def class_passes(cls, f=None, old=None, new=None):
    """test_k4p.<cls> passes on a copy of this folder and the repository files it reads (f, a path from this folder,
    with the one change). The copy has no build/: those tests skip."""
    tmp = Path(tempfile.mkdtemp(prefix="ker4-src-"))
    try:
        repo = tmp / "repo"
        for p in REPO_FILES:
            src, dst = t.REPO / p, repo / p
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(str(src), str(dst), ignore=shutil.ignore_patterns("__pycache__", "build*"))
            else:
                shutil.copy(str(src), str(dst))
        d = repo / "patches" / HERE.name
        shutil.copytree(str(HERE), str(d), ignore=shutil.ignore_patterns("__pycache__", "build*"))
        if f:
            text = (d / f).read_text().replace("\r\n", "\n")
            assert text.count(old) == 1, (f, old)
            (d / f).write_text(text.replace(old, new))
        env = dict(os.environ, KER4_REPO=str(repo))
        env.pop("KER4_DISC", None)
        r = subprocess.run([sys.executable, "-m", "unittest", "test_k4p." + cls], cwd=str(d), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env)
        return r.returncode == 0
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def class_caught(cls, f, old, new):
    """test_k4p.<cls> fails with the one change (and passed without it)."""
    if cls not in BASELINE:
        BASELINE[cls] = class_passes(cls)
    if not BASELINE[cls]:
        raise SystemExit("test_k4p.%s fails on the unchanged copy" % cls)
    return not class_passes(cls, f, old, new)


BASELINE = {}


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
