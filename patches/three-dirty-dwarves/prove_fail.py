#!/usr/bin/env python3
"""Break tdd3_logic.h, tdd_logic.h, hook.c, mk3dd.py or mkonline.py one way at a time and check test_tdd3.py's named
case, source rule or test class fails each time (a class against a copy of this folder that passes unchanged).

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="leave,uppad,Retail" reruns the mutations of those)"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_tdd3 as t  # noqa: E402

# (the case or source rule it must fail, file, old text, new text)
MUTATIONS = [
    ("leave", "tdd3_logic.h", "return (local & T3_GLEAVE) == T3_GLEAVE;", "return (local & T3_GLEAVE) != 0;"),
    ("leave", "tdd3_logic.h", "#define T3_GLEAVE  0x00F0u", "#define T3_GLEAVE  0x0070u"),
    ("leave", "tdd3_logic.h", "    else if ((g & T3_GLEAVE) == T3_GLEAVE)\n        g = (g & ~T3_GLEAVE) | (local & T3_GLEAVE);\n",
     ""),
    ("leave", "tdd3_logic.h", "    if (together)\n        g |= T3_GLEAVE;\n    else if", "    if"),
    ("leave", "tdd3_logic.h", "0x0100u, 0x0400u, 0x0200u, 0x0800u", "0x0100u, 0x0400u, 0x0200u, 0x0080u"),
    ("leave", "host_test.c", "#define LS_KEEPALIVE\n", "#define LS_KEEPALIVE\n#define LS_KEEPALIVE_INFO LS_STALL\n"),
    ("uppad", "tdd3_logic.h", "    else if ((g & T3_GLEAVE) == T3_GLEAVE)\n        g = (g & ~T3_GLEAVE) | (local & T3_GLEAVE);\n",
     ""),
    ("uppad", "tdd3_logic.h", "(local & T3_GLEAVE);", "0;"),
    ("uppad", "tdd3_logic.h", "fields_since_step <= T3_ACC_FIELDS", "fields_since_step < 100000u"),
    ("uppad", "tdd3_logic.h", "#define T3_ACC_FIELDS 8u", "#define T3_ACC_FIELDS 0u"),
    ("padmap", "tdd3_logic.h", "return t3_from_wire(t3_wire_buttons(row, present, i));",
     "return t3_from_wire(t3_wire_buttons(row, present, (i + 1) % T3_SEATS));"),
    ("padmap", "tdd3_logic.h", "if (row[i] == T3_ABSENT)", "if (0)"),
    ("padmap", "tdd3_logic.h", "row[i] == T3_BARRIER || ", ""),
    ("seats", "tdd3_logic.h", "n > T3_SEATS", "n > 4"),
    ("seats", "tdd3_logic.h", "(seed & 0xFF) != T3_WIDTH ||", ""),
    ("wire", "tdd3_logic.h", "0x0100u, 0x0400u, 0x0200u, 0x0800u", "0x0100u, 0x0400u, 0x0400u, 0x0800u"),
    ("wire", "tdd3_logic.h", "0x0040u, 0x0080u, 0x0008u", "0x0040u, 0x0080u, 0x0004u"),
    ("wire", "tdd3_logic.h", "#define T3_ABSENT  0xFFFEu", "#define T3_ABSENT  0xFFFDu"),
    ("local", "tdd3_logic.h", "pres[0] ? btn[0]", "pres[1] ? btn[0]"),
    ("local", "tdd3_logic.h", ") & TL_BUTTONS);", "));"),
    ("apply", "tdd3_logic.h", "(present >> p) & 1u", "1u"),
    ("apply", "tdd_logic.h", "s->x.src[slot] = tl_src_const[p];", "s->x.src[slot] = tl_src_const[slot];"),
    ("clock", "tdd3_logic.h", "if (!masked || !ticks) {", "if (!ticks) {"),
    ("clock", "tdd3_logic.h", "(frc - c->last) & 0xFFFFu", "(frc - c->last)"),
    ("clock", "tdd3_logic.h", "c->on = 0;      /* a load begins */", "(void)c;"),
    ("clock", "tdd3_logic.h", "c->acc -= ticks;", "c->acc = 0;"),
    ("boot", "tdd3_logic.h", "        *hi = T3_SAVE_LO;\n", "        *hi = T3_SAVE_HI;\n"),
    ("boot", "tdd3_logic.h", "        *hi = T3_MAILBOX_LO;\n", "        *hi = 0x060FC100u;\n"),
    ("boot", "tdd3_logic.h", "#define T3_LOW         0x06004000u", "#define T3_LOW         0x06000000u"),
    ("boot", "tdd3_logic.h", "#define T3_BOOT_END    0x0604B708u", "#define T3_BOOT_END    0x06040000u"),
    ("boot", "tdd3_logic.h", "#define T3_LWRAM_END   0x00300000u", "#define T3_LWRAM_END   0x00280000u"),
    ("boot", "tdd3_logic.h", "        *hi = cut > *lo ? cut : *lo;\n", ""),
    ("boot", "tdd3_logic.h", "    } else if (i == 3) {", "    } else if (i == 99) {"),
    ("recfix", "tdd3_logic.h", "    if (len > 2)\n", "    if (len > 0)\n"),
    ("recfix", "tdd3_logic.h", "(t3_u8)((rec[2] & 0x3Fu) | 0x40u)", "(t3_u8)((rec[2] & 0x3Fu) | 0xC0u)"),
    ("recfix", "tdd3_logic.h", "(t3_u8)((rec[2] & 0x3Fu) | 0x40u)", "(t3_u8)(rec[2] | 0x40u)"),
    ("alloc", "tdd3_logic.h", "    if (kind == 2u) {", "    if (kind == 1u) {"),
    ("alloc", "tdd3_logic.h", "        *detail = size << 8 | kind;", "        *detail = size;"),
    ("alloc", "tdd3_logic.h", "    if (r)\n        return 0;\n", ""),
]

# (source rule, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("step_pad", "t3_up_pad(t_acc, t_local, t_fields - t_step_field, t_together)",
     "t3_up_pad(t_acc, t_local, t_fields - t_step_field, 0)"),
    ("parse_judges_each", "if (t_active && t3_leave_parse(p))", "if (t_active && t3_leave_parse(t_acc))"),
    ("parse_no_lsnet", "        t_together = 1;", "        t_together = 1, S.local |= 0x0F00;"),
    ("wait_flag", "        t_in_wait = 1;\n", ""),
    ("vbl_skips_wait", "if (!t_active || t_in_wait)", "if (!t_active)"),
    ("load_stall", "ls_send(0, LS_STALL);", "ls_send(0, 0);"),
    ("load_stall", "        u32 sr = ls_mask_irq();\n        S.run -= 2;", "        u32 sr = 0;\n        S.run -= 2;"),
    ("lsnet_knobs", "#define LS_DROP_RESETS\n", ""),
    ("lsnet_knobs", "#define LS_KEEPALIVE\n", "#define LS_KEEPALIVE\n#define LS_KEEPALIVE_INFO LS_STALL\n"),
    ("hash_staged", "    t_hash = check_word();\n", ""),
    ("hash_fold", "    v ^= v >> 16;\n", ""),
    ("step_never_ends", "    if (t_cnt_owned)\n        REG32(TDD_VBLCNT) += TDD_VBL_PER_FRAME;\n    t_step_field",
     "    if (S.seats == 9)\n        ls_sysres();\n    if (t_cnt_owned)\n        REG32(TDD_VBLCNT) += TDD_VBL_PER_FRAME;\n"
     "    t_step_field"),
]


# (test class, what, file from this folder, old text, new text)
CLASS_MUTATIONS = [
    ("Retail", "val12 taken too", "mk3dd.py", "    if md5 != RETAIL_MD5:",
     '    if md5 not in (RETAIL_MD5, "d90aadb743651196713b5780a5bb7639"):'),
    ("Retail", "the region-patched copy taken too", "mk3dd.py", "    if md5 != RETAIL_MD5:",
     '    if md5 not in (RETAIL_MD5, "80cea1ac7123e43360855da644276bf4"):'),
    ("Retail", "a retail word not checked", "mk3dd.py", "        if u32(out[f], site_off(f, site)) != old:",
     "        if 0:"),
    ("Retail", "the retail save name online", "mk3dd.py",
     '    onlinesave.rename(out["LOGO/LOGO.OVL"], SAVE_NAME_AT - OVL, RETAIL_SAVE, SAVE_NAME)\n', ""),
    ("Retail", "0BOOT's size not checked", "mk3dd.py",
     '    if len(files["0BOOT.DAT"]) != BOOT_SIZE:\n        raise', '    if 0:\n        raise'),
    ("Retail", "the image not appended", "mk3dd.py", "    return bytes(b0) + tail + bytes(n - len(tail))",
     "    return bytes(b0)"),
    ("Retail", "the link base not checked", "mk3dd.py", 'if sym["_hook_start"] != HOOK_BASE or', "if"),
    ("Retail", "the AIP jmp left on 0BOOT", "mk3dd.py", '    put32(k, IP_JUMP_LIT, sym["_hook_boot"])\n', ""),
    ("Retail", "the IP tail not checked", "mk3dd.py", "    if any(k[IP_TAIL:]):", "    if 0:"),
    ("Retail", "another 0x06010000 in the IP", "mk3dd.py", "    if lits != [IP_JUMP_LIT]:", "    if 0:"),
    ("Retail", "the boot IP left area UT", "mk3dd.py", '    s[0x40:0x50] = b"JTUBKAEL".ljust(16)\n', ""),
    ("Retail", "the boot IP on 0BOOT", "mk3dd.py", "    put32(s, IP_FIRST_READ, LOADER_ADDR)\n", ""),
    ("Retail", "the boot IP's area blocks not checked", "mk3dd.py",
     "    if ip[0xE00:0xE20] != AREAS[0x40:0x60] or", "    if 0 and"),
    ("Boot", "the image read through the cache", "hook.c", "XB_CT(TDD_IMAGE_SRC)", "(TDD_IMAGE_SRC)"),
    ("Boot", "the copy after the zero pass", "hook.c",
     "    while (d < (volatile u32 *)image_end)\n        *d++ = *s++;\n    __asm__", "    __asm__"),
    ("Boot", "hook_boot in the image", "Makefile", "TEXT2 = 1\n", ""),
    ("Save", "each console its own save", "hook.c", "#define LS_SAVE_ON() (t_seats &&", "#define LS_SAVE_ON() (0 &&"),
    ("Save", "the switchboard's save elsewhere", "../../mkonline.py", "3DWARVES_ON:060FC000:10",
     "3DWARVES_ON:060FC100:10"),
    ("Save", "the read's PLAYERS from the host", "hook.c",
     "        t3_rec_online((t3_u8 *)c, LS_SAVE->len);\n", "        (void)c;\n"),
    ("Save", "val12's no device online", "hook.c",
     "    return (u32)ls_bup((long)a, (long)b, (long)c, (long)d, LS_B_STAT);",
     "    return t_seats ? 1u : (u32)ls_bup((long)a, (long)b, (long)c, (long)d, LS_B_STAT);"),
    ("Save", "the carve moved", "mk3dd.py", '("DUKSEGA.BIN", 0x060600C8, 0x06100000, 0x060FC000),',
     '("DUKSEGA.BIN", 0x060600C8, 0x06100000, 0x060FC100),'),
    ("Customisations", "the allocation guard dropped", "mk3dd.py",
     '("DUKSEGA.BIN", 0x06061858, 0x06041F84, "_tdd_duk_malloc"),', '("DUKSEGA.BIN", 0x06061858, 0x06041F84, None),'),
    ("Customisations", "calloc's kind from r5", "hook.c", "u32 tdd_duk_calloc_c(u32 size, u32 a1, u32 kind)",
     "u32 tdd_duk_calloc_c(u32 size, u32 kind, u32 a1)"),
    ("Customisations", "the guard's NULL passes", "hook.c",
     "    (void)a1;\n    code = t3_alloc_fault(r, size, kind, &detail);\n    if (code)\n        fatal(code, detail);\n",
     "    (void)a1;\n    code = t3_alloc_fault(r, size, kind, &detail);\n    (void)code;\n"),
    ("Customisations", "CONTINUE's rule dropped", "mk3dd.py",
     '("0BOOT.DAT", 0x06028E9C, 0x0602AD80, "_tdd_continue"),', '("0BOOT.DAT", 0x06028E9C, 0x0602AD80, None),'),
    ("Customisations", "a retail word wrong", "mk3dd.py",
     '("0BOOT.DAT", 0x0602953C, 0x0602A4FC, "_tdd_exitreq"),', '("0BOOT.DAT", 0x0602953C, 0x0602A4F8, "_tdd_exitreq"),'),
    ("Guard", "plain SYSRES", "hook.c", "#define LS_READ2\n", "#define LS_READ2\n#define LS_NO_GUARD\n"),
    ("Guard", "test_igr_ranges without this hook", "../common/tests/test_igr_ranges.py",
     '"keriotosse",\n         "three-dirty-dwarves")', '"keriotosse")'),
    ("Online", "the feed from val12", "../../mkonline.py",
     '"14aad12cee42a5d1119cf3c8560e7d3a", ("three-dirty-dwarves',
     '"d90aadb743651196713b5780a5bb7639", ("three-dirty-dwarves'),
    ("Online", "in the release before R11 adds it", "../../mkonline.py",
     '"3DWARVES_ON:060FC000:10"], None, False),', '"3DWARVES_ON:060FC000:10"], None),'),
]

REPO_FILES = ("mkdisc.py", "mkcue.py", "mkdesc.py", "mkonline.py", "mkaether.py", "helper", "patches/common",
              "patches/guardian-heroes/mkgh.py", "patches/bomberman/mkbomb.py")


def class_passes(cls, f=None, old=None, new=None):
    """test_tdd3.<cls> passes on a copy of this folder and the repository files it reads (f, a path from this folder,
    with the one change). The copy has no build/ and no TDD3_DISC: those tests skip."""
    tmp = Path(tempfile.mkdtemp(prefix="tdd3-src-"))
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
        env = dict(os.environ, TDD3_REPO=str(repo))
        env.pop("TDD3_DISC", None)
        r = subprocess.run([sys.executable, "-m", "unittest", "test_tdd3." + cls], cwd=str(d), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env)
        return r.returncode == 0
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


BASELINE = {}


def class_caught(cls, f, old, new):
    """test_tdd3.<cls> fails with the one change (and passed without it)."""
    if cls not in BASELINE:
        BASELINE[cls] = class_passes(cls)
    if not BASELINE[cls]:
        raise SystemExit("test_tdd3.%s fails on the unchanged copy" % cls)
    return not class_passes(cls, f, old, new)


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    cases = t.plan()
    script = "".join(cmd + "\n" for _, cmd, _ in cases)
    if t.failures(t.run_host(script), cases):
        raise SystemExit("test_tdd3's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    if t.source_failures(src):
        raise SystemExit("test_tdd3's source rules fail on the unchanged hook.c")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        text = (HERE / f).read_text().replace("\r\n", "\n")
        assert text.count(old) == 1, (f, old)
        caught = case in t.failures(t.run_host(script, {f: (old, new)}), cases)
        n += 1
        print("%-17s %-58s %s" % (case, (f + ": " + " ".join(old.split()))[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    for rule, old, new in SOURCE_MUTATIONS:
        if only and rule not in only.split(","):
            continue
        assert src.count(old) == 1, old
        caught = rule in t.source_failures(src.replace(old, new))
        n += 1
        print("%-17s %-58s %s" % (rule, ("hook.c: " + " ".join(old.split()))[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((rule, old))
    for cls, what, f, old, new in CLASS_MUTATIONS:
        if only and cls not in only.split(","):
            continue
        caught = class_caught(cls, f, old, new)
        n += 1
        print("%-17s %-58s %s" % (cls, (f + ": " + what)[:58], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((cls, what))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
