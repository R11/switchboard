#!/usr/bin/env python3
"""Break patches/common/lsnet.h (lssave.h) one way at a time and check test_lsnet.py (test_lssave.py) fails each time
(about 20 s)."""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = os.path.join(os.path.dirname(HERE), "lsnet.h")
SAVE_HEADER = os.path.join(os.path.dirname(HERE), "lssave.h")

MUTATIONS = [
    ("no second mask byte past 8 seats", "            if (S.seats > 8) {", "            if (0) {"),
    ("pad bytes low first", "            S.cur[k] = (ls_pad)(b << 8);", "            S.cur[k] = b;"),
    ("mask bits past the room taken", "            st = LS_IDLE;\n            S.aux[LS_RX_BAD]++;\n            goto out;\n        }\n#if LS_SEATS > 8\n        if (st",
     "            ;\n        }\n#if LS_SEATS > 8\n        if (st"),
    ("span one short", "            for (n = S.rx_next; k && n - S.run < LS_QN; k--, n++)",
     "            for (n = S.rx_next, k -= !!k; k && n - S.run < LS_QN; k--, n++)"),
    ("span of 0 not v2", "            if (!k)\n                S.v2 = 1;", "            if (!k)\n                ;"),
    ("rate not v3", "            S.v2 = S.v3 = 1;", "            S.v2 = 1;"),
    ("RESET not taken", "        if (st == LS_RESET1 + 3)\n            ls_sysres();", "        ;"),
    ("RESET's check not checked", "st == LS_RESET1 + 1 ? 0x53 : 0x9E", "st == LS_RESET1 + 1 ? 0x53 : b"),
    ("bad check taken", "        if (b != c) {", "        if (0) {"),
    ("frame not checked", "        if (st && b == (unsigned char)S.rx_next && S.rx_next - S.run < LS_QN) {",
     "        if (st && S.rx_next - S.run < LS_QN) {"),
    ("no LEAD", "    if (S.v3) {\n        c = ls_out", "    if (0) {\n        c = ls_out"),
    ("unchanged pad never repeated", "S.every || !S.upk || S.local", "S.every || S.local"),
    ("changed pad not sent", "S.local != S.up_pad || S.waited", "S.waited"),
    ("leave never said", "? LS_LEAVING : 0));", "? 0 : 0));"),
    ("the sync pad taken for a leave", "                                                                    && pad != LS_PAD_SYNC\n", ""),
    ("a lost call never resets", "            ls_sysres();\n            S.seats = 0;", "            S.seats = 0;"),
    ("one low read resets", "} else if (++low == 2) {", "} else if (++low) {"),
    ("the low count never cleared", "            low = 0;\n", "            ;\n"),
    ("transport: a slot's byte count kept across bundles", "        S.k = 0;\n#if LS_PADW == LS_TRANSPORT\n        S.pb = 0;\n",
     "        S.k = 0;\n#if LS_PADW == LS_TRANSPORT\n"),
    ("transport: a slot one byte short", "        if (++S.pb == LS_PADW) {", "        if (++S.pb == LS_PADW - 1) {"),
    ("transport: a hash at run 0", "        info = S.run & 3 ? LS_VALID | (v & 0x3F) : 0;", "        info = LS_VALID | (v & 0x3F);"),
    ("transport: the leave never said", "(LS_LEAVE_OF(pad) ? LS_LEAVING : 0);", "(0 ? LS_LEAVING : 0);"),
    ("transport: 17 bytes in one FIFO window", "    int n = 16;\n\n    if (S.txh == S.txt", "    int n = 17;\n\n    if (S.txh == S.txt"),
    ("transport: a slot's last word not compared", " || a->w[2] != b->w[2]", ""),
    ("parts: the check never in parts", "    return p ? ls_fold(ls_part(p)) : ls_hash();", "    return ls_hash();"),
    ("parts: the part by the wrong runs", "    int p = (int)(S.run >> 2) & 3;", "    int p = (int)S.run & 3;"),
    ("parts: a part not folded", "    return p ? ls_fold(ls_part(p)) : ls_hash();", "    return p ? ls_part(p) : ls_hash();"),
    ("parts: a wait's packets do not say so", "#define LS_CAPS (LS_CAP_PARTS | LS_CAP_R2 | LS_PROBE_CAP)", "#define LS_CAPS (LS_CAP_R2 | LS_PROBE_CAP)"),
    ("parts: the wait's end does not say so", "                ls_send(S.up_pad, LS_CAPS);", "                ls_send(S.up_pad, 0);"),
    ("freeze: waiting never said", "#define LS_WAIT_IN() (LS_WAITED = 2)", "#define LS_WAIT_IN() (LS_WAITED = 1)"),
    ("freeze: waiting never ends", "#define LS_WAIT_OUT() (LS_WAITED = 1)", "#define LS_WAIT_OUT() (LS_WAITED = 2)"),
    ("hold: done() never asked", "    while (!done())\n        ;\n", "    (void)done;\n"),
    ("hold: waiting not said", "    LS_WAITED = 2;\n    while (!done())", "    LS_WAITED = 1;\n    while (!done())"),
    ("hold: waiting kept after", "        ;\n    LS_WAITED = 1;\n}", "        ;\n    LS_WAITED = 2;\n}"),
    ("hold: reads the UART", "    while (!done())\n        ;", "    while (!done())\n        ls_rx();"),
    ("hold: plays the run", "        ;\n    LS_WAITED = 1;\n}", "        ;\n    LS_WAITED = 1;\n    S.run++;\n}"),
    ("an overrun's FIFO kept", "        while (ls_rd(LS_LSR) & 1)\n            (void)ls_rd(LS_RBR);\n        s &= ~1;", "        ;"),
    ("the probe never reported after a wait in the pad read", " && !LS_PROBE_SLOT(S.run)", ""),
    ("guard: never taken", "    if (LS_R32(g - (LS_IGR_GUARD - LS_IGR_EXECDMP)) == g) {", "    if (0) {"),
    ("guard: DCHG left set", "        LS_W16(0x25890008, (unsigned short)~0x0020);\n", ""),
    ("guard: jumps before DCHG is cleared", "        LS_W16(0x25890008, (unsigned short)~0x0020);\n        LS_JMP(g);",
     "        LS_JMP(g);\n        LS_W16(0x25890008, (unsigned short)~0x0020);"),
    ("guard: the wrong cell read", "LS_R32(g - (LS_IGR_GUARD - LS_IGR_EXECDMP))", "LS_R32(g)"),
    ("leave: one field", "    else if (++ls_lv >= 2)", "    else if (++ls_lv >= 1)"),
    ("leave: outside a session", "    if (!held || !S.seats)", "    if (!held)"),
    ("leave: a release not counted", "    if (!held || !S.seats)\n        ls_lv = 0;", "    if (!held || !S.seats)\n        ;"),
    ("stop: no colour", "    LS_W16(0x25E7FFFE, LS_STOP_COLOUR);\n", ""),
    ("stop: sprites left on", "    LS_W32(0x25F800F0, 0);", ""),
    ("guard: LS_NO_GUARD ignored", "#ifndef LS_NO_GUARD\n    if (LS_R32", "#if 1\n    if (LS_R32"),
    ("igr diag: never sent", "#ifdef LS_IGR_DIAG\n    ls_igr_diag();\n#endif\n", ""),
    ("igr diag: the stub one long short", "    for (i = 0; i < 0x152; i++)", "    for (i = 1; i < 0x152; i++)"),
    ("igr diag: the wrong word", "    v[0] = (unsigned int)LS_R32(LS_IGR_EXECDMP);", "    v[0] = (unsigned int)LS_R32(LS_IGR_GUARD);"),
    ("lite: the mark never acted on", "        ls_reboot();\n#endif", "        ;\n#endif"),
    ("lite: one word is enough", " && LS_R32(g + 4) == (~LS_LITE_MARK & 0xFFFFFFFFUL)", ""),
    ("lite: before the guard", "    if (LS_R32(g - (LS_IGR_GUARD - LS_IGR_EXECDMP)) == g) {",
     "    if (LS_R32(g) == LS_LITE_MARK)\n        ls_reboot();\n    if (LS_R32(g - (LS_IGR_GUARD - LS_IGR_EXECDMP)) == g) {"),
    ("lite: INTBACK not broken", "            LS_W8(0x20100001, 0x40);\n", ""),
    ("lite: no SYSRES command", "        LS_W8(0x2010001F, 0x0D);\n", ""),
    ("lite: the command before SF", "        LS_W8(0x20100063, 1);\n        LS_W8(0x2010001F, 0x0D);",
     "        LS_W8(0x2010001F, 0x0D);\n        LS_W8(0x20100063, 1);"),
    ("lite: sent once only", "    for (tries = 0; tries < 3; tries++) {", "    for (tries = 0; tries < 1; tries++) {"),
    ("lite: the colour stop dropped after it", "        ls_reboot();\n#endif", "        for (;;) ls_reboot();\n#endif"),
]

SAVE_MUTATIONS = [
    ("save: a session's calls passed on", "    if (!LS_SAVE_ON())\n        return LS_SAVE_REAL", "    if (0)\n        return LS_SAVE_REAL"),
    ("save: the host never writes back", "        if (LS_SAVE->own)               /* its answer is the host's alone: every console says 0 */\n            LS_SAVE_REAL(op, a, b, c, d);\n", ""),
    ("save: guests write back too", "        if (LS_SAVE->own)  ", "        if (1)  "),
    ("save: the host's answer passed on", "            LS_SAVE_REAL(op, a, b, c, d);\n    } else if", "            return LS_SAVE_REAL(op, a, b, c, d);\n    } else if"),
    ("save: a write past the block kept", "        if (size > LS_SAVE_MAX)\n            return LS_BUP_FULL;\n", ""),
    ("save: this console's date", "        return LS_BE32(LS_SAVE->dir + 24);", "        return LS_SAVE_REAL(op, a, b, c, d);"),
    ("save: another device answered", "    if (a)\n        return LS_BUP_NON;\n", ""),
    ("save: an empty block named", "    if (!LS_SAVE->len)\n        return 0;\n", ""),
    ("save: free space unsigned underflow", "                size = size > 60 ? size - 60 : 0;", "                size -= 60;"),
    ("save: the header block not counted", "            for (n--, size", "            for (size"),
    ("save: Dir with no room says found", "        else if (c < 1)\n            return -1;", "        else if (0)\n            return -1;"),
]


def prove(header, mutations, test, only, survived):
    src = open(header).read()
    for name, old, new in mutations:
        if only and not any(o in name for o in only.split(",")):
            continue
        assert src.count(old) == 1, name
        tmp = tempfile.mkdtemp()
        try:
            shutil.copytree(HERE, os.path.join(tmp, "tests"))
            for h in ("igrdiag.h", "lsnet.h", "lssave.h"):
                shutil.copy(os.path.join(os.path.dirname(HERE), h), tmp)
            with open(os.path.join(tmp, os.path.basename(header)), "w") as f:
                f.write(src.replace(old, new))
            helper = os.path.join(tmp, "helper")
            os.symlink(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "helper"), helper)
            r = subprocess.run([sys.executable, "-m", "unittest", test], cwd=os.path.join(tmp, "tests"),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                               env=dict(os.environ, LSNET_REPO=tmp))
            print("%-36s %s" % (name, "caught" if r.returncode else "SURVIVED"))
            if not r.returncode:
                survived.append(name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def main():
    survived = []
    only = os.environ.get("PROVE_ONLY")          # e.g. PROVE_ONLY="leave,LEAD" to rerun a few
    prove(HEADER, MUTATIONS, "test_lsnet", only, survived)
    prove(SAVE_HEADER, SAVE_MUTATIONS, "test_lssave", only, survived)
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
