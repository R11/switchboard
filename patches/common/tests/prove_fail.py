#!/usr/bin/env python3
"""Break patches/common/lsnet.h one way at a time and check test_lsnet.py fails each time (about 15 s)."""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = os.path.join(os.path.dirname(HERE), "lsnet.h")

MUTATIONS = [
    ("no second mask byte past 8 seats", "            if (S.seats > 8) {", "            if (0) {"),
    ("pad bytes low first", "            S.cur[S.k] = (ls_pad)(b << 8);", "            S.cur[S.k] = b;"),
    ("mask bits past the room taken", "            S.st = LS_IDLE;\n            S.aux[LS_RX_BAD]++;\n            return;\n        }\n        S.c",
     "            ;\n        }\n        S.c"),
    ("span one short", "        for (; S.k && S.rx_next - S.run < LS_QN; S.k--, S.rx_next++)",
     "        for (S.k -= !!S.k; S.k && S.rx_next - S.run < LS_QN; S.k--, S.rx_next++)"),
    ("span of 0 not v2", "        } else if (!S.k) {\n            S.v2 = 1;", "        } else if (!S.k) {\n            ;"),
    ("rate not v3", "            S.v2 = S.v3 = 1;", "            S.v2 = 1;"),
    ("RESET not taken", "        if (S.st == LS_RESET1 + 3)\n            ls_sysres();", "        ;"),
    ("RESET's check not checked", "S.st == LS_RESET1 + 1 ? 0x53 : 0x9E", "S.st == LS_RESET1 + 1 ? 0x53 : b"),
    ("bad check taken", "        if (b != S.c) {", "        if (0) {"),
    ("frame not checked", "        if (S.st && b == (unsigned char)S.rx_next && S.rx_next - S.run < LS_QN) {",
     "        if (S.st && S.rx_next - S.run < LS_QN) {"),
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
    ("transport: a slot one byte short", "        if (++S.pb < LS_PADW)", "        if (++S.pb < LS_PADW - 1)"),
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
    ("guard: LS_NO_GUARD ignored", "#ifndef LS_NO_GUARD\n    if (LS_R32", "#if 1\n    if (LS_R32"),
    ("sysres: a continuing INTBACK not broken", "            LS_W8(sf - 0x62, 0x40);         /* IREG0 */\n", ""),
    ("sysres: SR never read", "            if (k || !(LS_R8(sf - 2) & 0x20))", "            if (1)"),
    ("sysres: the wrong SR bit", "!(LS_R8(sf - 2) & 0x20)", "!(LS_R8(sf - 2) & 0x10)"),
    ("sysres: SF not waited", "            for (i = 0x100000; i && (LS_R8(sf) & 1); i--)",
     "            for (i = 0; i && (LS_R8(sf) & 1); i--)"),
    ("sysres: no V-BLANK-IN", "        for (k = 7, m = 8; k--; m = 4) {", "        for (k = 6, m = 4; k--; m = 4) {"),
    ("sysres: 5 HBLANK-IN edges", "        for (k = 7, m = 8; k--; m = 4) {", "        for (k = 6, m = 8; k--; m = 4) {"),
    ("sysres: a V-BLANK level, not its edge", "            for (i = 0x100000; i && (LS_R16(tv) & m); i--)\n                ;\n", ""),
    ("sysres: sent once", "        LS_W8(sf - 0x44, 0x0D);             /* COMREG */\n        __asm__",
     "        LS_W8(sf - 0x44, 0x0D);\n        for (;;)\n            ;\n        __asm__"),
    ("sysres: LS_SYSRES_SHORT ignored", "#ifdef LS_SYSRES_SHORT\n    for (i = 400000", "#if 0\n    for (i = 400000"),
    ("sysres: every hook short", "#ifdef LS_SYSRES_SHORT\n    for (i = 400000", "#if 1\n    for (i = 400000"),
    ("igr diag: never sent", "#ifdef LS_IGR_DIAG\n    ls_igr_diag();\n#endif\n", ""),
    ("igr diag: the stub one long short", "    for (i = 0; i < 0x152; i++)", "    for (i = 1; i < 0x152; i++)"),
    ("igr diag: the wrong word", "    v[0] = (unsigned int)LS_R32(LS_IGR_EXECDMP);", "    v[0] = (unsigned int)LS_R32(LS_IGR_GUARD);"),
]


def main():
    src = open(HEADER).read()
    survived = []
    only = os.environ.get("PROVE_ONLY")          # e.g. PROVE_ONLY="leave,LEAD" to rerun a few
    for name, old, new in MUTATIONS:
        if only and not any(o in name for o in only.split(",")):
            continue
        assert src.count(old) == 1, name
        tmp = tempfile.mkdtemp()
        try:
            shutil.copytree(HERE, os.path.join(tmp, "tests"))
            shutil.copy(os.path.join(os.path.dirname(HERE), "igrdiag.h"), tmp)
            with open(os.path.join(tmp, "lsnet.h"), "w") as f:
                f.write(src.replace(old, new))
            helper = os.path.join(tmp, "helper")
            os.symlink(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "helper"), helper)
            r = subprocess.run([sys.executable, "-m", "unittest", "test_lsnet"], cwd=os.path.join(tmp, "tests"),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                               env=dict(os.environ, LSNET_REPO=tmp))
            print("%-36s %s" % (name, "caught" if r.returncode else "SURVIVED"))
            if not r.returncode:
                survived.append(name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
