#!/usr/bin/env python3
"""Break tdd3_logic.h, tdd_logic.h or hook.c one way at a time and check test_tdd3.py's named case or source rule fails
each time.

  /usr/bin/python3 prove_fail.py          (PROVE_ONLY="leave,uppad" reruns the mutations of those cases)"""

import os
import shutil
import sys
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
    print("%d mutations, %d survived" % (n, len(survived)))
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
