#!/usr/bin/env python3
"""Break fps_logic.h, host_test.c or hook.c one way at a time and check test_fps.py's named case or source rule fails
each time.

  python3 prove_fail.py          (PROVE_ONLY="fill,local" reruns the mutations of those cases)"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_fps as t  # noqa: E402

# (the case or source rule it must fail, file, old text, new text)
MUTATIONS = [
    ("fill", "fps_logic.h", "    ports[1] = FPS_SEATS;", "    ports[1] = 1;"),                       # tap count 1
    ("fill", "fps_logic.h", "    ports[0] = FPS_TAP;", "    ports[0] = FPS_DIRECT;"),
    ("fill", "fps_logic.h", "    ports[3] = 0;", "    ports[3] = 1;"),                               # port 2 not empty
    ("fill", "fps_logic.h", "b = row[i] == FPS_SYNC", "b = row[(i + 1) % FPS_SEATS] == FPS_SYNC"),     # seats swapped
    ("bundle", "fps_logic.h", "(fps_u16)(row[i] & FPS_BUTTONS);", "(fps_u16)(row[FPS_SEATS - 1 - i] & FPS_BUTTONS);"),
    ("fill", "fps_logic.h", "if (i >= FPS_SEATS || (absent >> i & 1u)) {", "if (i >= FPS_SEATS) {"),  # idle seat missing
    ("fill", "fps_logic.h", "if (i >= seats || row[i] == FPS_ABSENT)", "if (row[i] == FPS_ABSENT)"),
    ("fill", "fps_logic.h", "    if (run)\n        return absent;\n", ""),
    ("fill", "fps_logic.h", "row[i] == FPS_SYNC || row[i] == FPS_ABSENT ? 0", "row[i] == FPS_ABSENT ? 0"),
    ("fill", "fps_logic.h", "r[2] = (fps_u8)~(b >> 8);", "r[2] = (fps_u8)(b >> 8);"),
    ("local", "fps_logic.h", "    for (p = 0; p < 2; p++) {", "    for (p = 1; p < 2; p++) {"),
    ("local", "fps_logic.h", "r += (n ? n : 1) * FPS_REC;", "r += n * FPS_REC;"),
    ("local", "fps_logic.h", "return k == 0x02u || k == 0x16u;", "return k != 0xFFu;"),
    ("local", "fps_logic.h", "& FPS_BUTTONS);\n        r +=", ");\n        r +="),
    ("seats", "host_test.c", "#define LS_SEATS 6", "#define LS_SEATS 5"),
    ("leave", "host_test.c", "#define LS_PADW  2", "#define LS_PADW  1"),
    ("seed", "fps_logic.h", "*frames = seed >> 16;", "*frames = 0;"),
    ("seed", "fps_logic.h", "*reseed = seed;", "*reseed = 0;"),
]

# (source rule, old text in hook.c, new text)
SOURCE_MUTATIONS = [
    ("stock_path", "    if (!S.armed)\n        return ret;\n    in_step", "    in_step"),            # stock path touched
    ("arms_first", "    if (S.seats && !S.armed)                /* a pad", "    if (0)                /* a pad"),
    ("fake_out", "    *ports = G.ports;\n", ""),
    ("step_waits_masked", "    sr = ls_mask_irq();\n    ls_next();", "    sr = 0;\n    ls_next();"),
    ("restart_off", "        W16(ABCS_TST) = 0x0018;\n", ""),                                      # restart left on
    ("bup_online", "        L(BUP_DEVICE) = BUP_NONE;\n", ""),
    ("seeded", "    L(RESEED) = r;\n", ""),
    ("lsnet_knobs", "#define LS_DROP_RESETS\n", ""),
    ("lsnet_knobs", "#define LS_SEATS 6\n", "#define LS_SEATS 4\n"),
    ("vbl_skips_step", "if (!S.armed || in_step)", "if (!S.armed)"),
]


def main():
    if not t.cc():
        raise SystemExit("no host cc")
    cases = t.plan()
    script = "".join(cmd + "\n" for _, cmd, _ in cases)
    if t.failures(t.run_host(script), cases):
        raise SystemExit("test_fps's cases fail on the unchanged source")
    src = (HERE / "hook.c").read_text().replace("\r\n", "\n")
    if t.source_failures(src):
        raise SystemExit("test_fps's source rules fail on the unchanged hook.c")
    only = os.environ.get("PROVE_ONLY")
    survived, n = [], 0
    for case, f, old, new in MUTATIONS:
        if only and case not in only.split(","):
            continue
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
