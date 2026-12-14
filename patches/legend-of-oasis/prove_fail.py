#!/usr/bin/env python3
"""Break oasis_logic.h or hook.c one way at a time and check test_oasis.py's named case or source rule fails each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="spawn,patches" reruns the mutations of those cases)"""

import os
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_oasis as t  # noqa: E402

L = "oasis_logic.h"
SPAWN = "return mode == 2 && p1 && hp && !slot;"
SYSW = "return own && os_name_is(name, os_sys_name) ? OS_BUP_HOSTWRITE : OS_BUP_DROP;"
# (the case it must fail, file, old text, new text)
MUTATIONS = [
    ("seats", L, "n < 1 || n > OS_SEATS", "n < 1 || n > 3"),
    ("seats", L, "(seed & 0xFF) != OS_WIDTH ||", ""),
    ("local", L, "if (tab[0] != OS_NONE)", "if (1)"),
    ("local", L, "return tab[0] ? 0 :", "return"),
    ("entry", L, "        pad &= (os_u16)~OS_LEAVE;\n", ""),
    ("entry", L, "    if (pad == OS_SYNC || pad == OS_ABSENT)\n        pad = 0;\n", ""),
    ("entry", L, "e[2] = (os_u8)~(pad >> 8);", "e[2] = (os_u8)~pad;"),
    ("seatmap", L, "os_entry(row[i], tab);", "os_entry(row[(i + 1) % OS_SEATS], tab);"),
    ("seatmap", L, "tab[0] = OS_NONE;", "tab[0] = 0;"),
    ("steppad", L, "if (!*leave && (p & OS_LEAVE) == OS_LEAVE)", "if (0)"),
    ("leave", L, "if ((pad & OS_LEAVE) == OS_LEAVE)\n        *leave = 1;", "if (pad & OS_LEAVE)\n        *leave = 1;"),
    ("spawn", L, SPAWN, "return mode == 2 && p1 && hp;"),
    ("spawn", L, SPAWN, "return p1 && hp && !slot;"),
    ("spawn", L, SPAWN, "return mode == 2 && p1 && !slot;"),
    ("spawn", L, SPAWN, "return mode == 2 && hp && !slot;"),
    ("spawn", "host_test.c", "os_spawn_due(a[0], a[2], a[3], a[4])", "os_spawn_due(a[0], a[2] && a[1], a[3], a[4])"),
    ("spawn", "host_test.c", "os_spawn_due(a[0], a[2], a[3], a[4])", "os_spawn_due(a[0], a[2], a[3], a[4] || a[5])"),
    ("srand", L, "return session ? sseed : stock;", "return stock;"),
    ("srand", L, "return session ? sseed : stock;", "return sseed;"),
    ("movie", L, "#define OS_MOVIE_CB  0x002EA0E8u", "#define OS_MOVIE_CB  0x002E8914u"),
    ("movie", L, "return pad < OS_ABSENT && (pad & 0x0800u);", "return pad & 0x0800u;"),
    ("movie", L, "return pad < OS_ABSENT && (pad & 0x0800u);", "return pad < OS_ABSENT && (pad & 0x0F00u);"),
    ("patches", L, "    OS_T(0x002E3532u, 0x6312, OS_K_VBL),            /* Z menu: its frame wait */\n", ""),
    ("patches", L, "    OS_T(0x002E33C6u, 0x6021, OS_K_SPIN),           /* Z menu: entry spin on P1's presses */\n",
     ""),
    ("patches", L, "    { 0x002E347Cu, 0x8B15, OS_K_BRA },", "    { 0x002E347Cu, 0x8B15, OS_K_SPIN },"),
    ("patches", L, "#define OS_TRAP_VEC  0x30u", "#define OS_TRAP_VEC  0x3Cu"),
    ("patches", L, "        if (rd(t[i].at) != t[i].stock)\n            return i + 1;\n", ""),
    ("patches", L, "    OS_T(0x06006CFAu, 0x6122, OS_K_VBL),\n", ""),
    ("patches", L, "    OS_T(0x06006EAEu, 0x6321, OS_K_SPIN),", "    OS_T(0x06006E56u, 0x6321, OS_K_SPIN),"),
    ("patches", L, "    OS_T(0x002E44C2u, 0x6321, OS_K_SPIN),\n", ""),
    ("patches", L, "    OS_T(0x002E2760u, 0x6031, OS_K_SPIN),", "    OS_T(0x002E2760u, 0x6031, OS_K_VBL),"),
    ("patches", L, "    OS_T(0x002E2760u, 0x6031, OS_K_SPIN),", "    OS_T(0x002E2762u, 0x6031, OS_K_SPIN),"),
    ("trap", L, "if (t[i].at == pc && t[i].kind != OS_K_BRA)", "if (t[i].at == pc)"),
    ("trap", L, "v = (v & 0x8000) ? (v | 0xFFFF0000u) : (v & 0xFFFF);", "v &= 0xFFFF;"),
    ("trap", L, "os_u32 n = (op >> 8) & 15, m = (op >> 4) & 15, v;",
     "os_u32 n = (op >> 4) & 15, m = (op >> 8) & 15, v;"),
    ("bup", L, "    if (!on)\n        return OS_BUP_REAL;\n", ""),
    ("bup", L, SYSW, "return os_name_is(name, os_sys_name) ? OS_BUP_HOSTWRITE : OS_BUP_DROP;"),
    ("bup", L, SYSW, "return OS_BUP_SHARED;"),
    ("bup", L, "    if (op != OS_B_WRITE)\n        return OS_BUP_NONE;\n", ""),
    ("boot", L, "#define OS_KRNL_END   0x06086C00u", "#define OS_KRNL_END   0x06080000u"),
    ("boot", L, "        *hi = cut > *lo ? cut : *lo;", "        (void)cut;"),
    ("boot", L, "        *hi = OS_LWRAM_END;", "        *hi = 0x002FF000u;"),
    ("hash", L, "    os_u32 v = idx ^ w0 ^ hp;", "    os_u32 v = idx ^ w0;"),
]

# (Source test method, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("test_offline_is_untouched", "    if (!S.seats) {\n        PAD_STEP();\n        return;\n    }\n", ""),
    ("test_offline_is_untouched", "    else if (S.seats && FRAME_FLAG > 0)\n        step_commit();",
     "    else if (FRAME_FLAG > 0)\n        step_commit();"),
    ("test_offline_is_untouched", "    if (S.seats)\n        go_online_low();", "    go_online_low();"),
    ("test_offline_is_untouched", "    if (S.seats)\n        go_online_krnl();", "    go_online_krnl();"),
    ("test_seed_from_the_session", "SRAND(os_srand_seed(S.seats != 0, G.sseed, seed));", "SRAND(seed);"),
    ("test_seed_from_the_session", "    if (S.seats)\n        go_online_low();\n", ""),
    ("test_commit_step_only_at_a_frame_flag", "if (S.seats && FRAME_FLAG > 0)", "if (S.seats)"),
    ("test_spawn_only_in_the_commit_step",
     "    if (os_spawn_due(MODE, P1_STATE > 0, P1_HP, CLONE_SLOT))\n        SPAWN();\n", ""),
    ("test_spawn_only_in_the_commit_step", "#define P1_HP      W(0x06088DA2)",
     "#define INGAME     B(0x06088B11)\n#define P1_HP      W(0x06088DA2)"),
    ("test_the_movie_steps_without_a_wait_and_ends_together", "    if (G.movie)\n        movie_end();\n", ""),
    ("test_the_movie_steps_without_a_wait_and_ends_together", "        S.local = LS_PAD_SYNC;\n        ls_next();", "        ls_next();"),
    ("test_the_movie_steps_without_a_wait_and_ends_together", "    if (!ls_have())\n        return;\n    for", "    if (!ls_have())\n        ls_next();\n    for"),
    ("test_the_movie_steps_without_a_wait_and_ends_together", "        if (os_movie_skip(ls_pad_of(i)))", "        if (os_movie_skip(ls_pad_of(0)))"),
    ("test_trap_steps_after_a_vblank", "    v = VBLANKS;\n    while (VBLANKS == v)\n        ;\n", ""),
    ("test_trap_steps_after_a_vblank", "    if (p->kind == OS_K_ERR)\n        ls_sysres();",
     "    if (0)\n        (void)0;"),
    ("test_step_writes_the_records_through_the_game", "    PER_TABLE = G.tab;\n", ""),
    ("test_step_writes_the_records_through_the_game", "    PER_STAT = st;\n    LS_SNAP();\n    S.run++;\n}",
     "    PER_STAT = st;\n    LS_SNAP();\n}"),
    ("test_vbo_samples_this_console_only",
     "G.acc = (unsigned short)os_field(&G.leave, G.acc, G.now = os_local(PER_TABLE, n));", "PAD_STEP();"),
    ("test_config_is_the_host_builds", "#define LS_DROP_RESETS", "#define LS_KEEPALIVE"),
]


def source_fails(method, src):
    t.HOOK_SRC = src
    try:
        with open(os.devnull, "w") as null:
            r = unittest.TextTestRunner(stream=null).run(t.Source(method))
        return not r.wasSuccessful()
    finally:
        t.HOOK_SRC = None


def main():
    if not shutil.which("cc"):
        raise SystemExit("no host cc")
    cases = t.plan()
    script = "".join(cmd + "\n" for _, cmd, _ in cases)
    if t.failures(t.run_host(script), cases):
        raise SystemExit("test_oasis's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    for method in sorted(set(m for m, _, _ in SOURCE_MUTATIONS)):
        if source_fails(method, src):
            raise SystemExit("%s fails on the unchanged hook.c" % method)
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
        text = (HERE / f).read_text().replace("\r\n", "\n")
        assert text.count(old) == 1, (f, old)
        caught = case in t.failures(t.run_host(script, {f: (old, new)}), cases)
        n += 1
        print("%-10s %-66s %s" % (case, (f + ": " + " ".join(old.split()))[:66], "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((case, old))
    for method, old, new in SOURCE_MUTATIONS:
        if only and method not in only.split(","):
            continue
        assert src.count(old) == 1, old
        caught = source_fails(method, src.replace(old, new))
        n += 1
        print("%-10s %-66s %s" % (method[5:15], ("hook.c: " + " ".join(old.split()))[:66],
                                  "caught" if caught else "SURVIVED"))
        if not caught:
            survived.append((method, old))
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
