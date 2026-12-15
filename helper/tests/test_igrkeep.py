#!/usr/bin/env python3
"""Aether's in-game-reset stub kept across a game launch (igrkeep.c): igr_keep copies it only when the guard is installed
and its seal holds; igr_read_vector hooks the IP's read only then; and igr_restore, the linked SH-2 bytes in
build/switchboard.bin run on a small SH-2 model as the security code calls it (*(*(0x06002270))), puts the copy back at
0x06002800 so the guard's seal holds again, puts FLD_KNL back in the cell and jumps to FLD_KNL's read (*(0x00200000))
with pr, r4-r15 untouched.  /usr/bin/python3 -m unittest -v test_igrkeep
"""

import importlib.util
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
IGRKEEP = os.environ.get("IGRKEEP_UNDER_TEST") or os.path.join(REPO, "igrkeep.c")     # prove_fail.py: a mutated copy
BUILD = os.environ.get("SB_BUILD") or os.path.join(REPO, "build")
_spec = importlib.util.spec_from_file_location("sbhelper", os.environ.get("SBHELPER_UNDER_TEST") or
                                               os.path.join(REPO, "helper", "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)
STUB, LONGS, SEAL, VECTOR, FLD = 0x06002800, 0x152, 0xFFFFFFA5, 0x06002270, 0x00200000
GUARD = 0x060003C0


class Built(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = os.path.join(cls.tmp.name, "cigrkeep")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-DIGR_HOST", "-I", os.path.join(HERE, "stub"),
                               "-I", REPO, "-o", cls.exe, os.path.join(HERE, "cigrkeep_main.c"), IGRKEEP])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_with(self, execdmp, home):
        out = subprocess.run([self.exe, "%08x" % execdmp, home], stdout=subprocess.PIPE, universal_newlines=True,
                             check=True).stdout.split("\n")
        return dict((l.split()[0], l.split()[1:]) for l in out if l)


class Keep(Built):
    def test_the_guard_and_a_sealed_stub_are_kept_and_the_read_hooked(self):
        r = self.run_with(GUARD, "sealed")
        self.assertEqual((r["kept"], r["copy"], r["sum"]), (["1"], ["1"], ["ffffffa5"]))
        self.assertEqual(r["vector"], ["0600ab00", "06004000"])        # only FLD_KNL's read is hooked

    def test_a_broken_seal_or_an_empty_home_is_not_kept(self):
        for home in ("broken", "zero"):
            r = self.run_with(GUARD, home)
            self.assertEqual((r["kept"], r["vector"]), (["0"], ["00200000", "06004000"]), home)

    def test_no_guard_is_not_kept(self):
        for word in (0x00001A40, 0, GUARD + 4):
            r = self.run_with(word, "sealed")
            self.assertEqual((r["kept"], r["vector"]), (["0"], ["00200000", "06004000"]), hex(word))


class Lite(Built):
    """Aether Online Lite (#20): with no guard, igr_lite_mark leaves "LITE", its complement and the SYSRES stub at the
    guard's home (64 bytes: 0x060003C0-0x060003FF), for lsnet.h's ls_sysres to call; with Aether's guard it writes
    nothing."""

    def test_no_guard_leaves_the_mark_and_the_stub(self):
        stub = ["%08x" % (0x5A000000 + i) for i in range(14)]
        for word in (0x00001A40, 0):
            self.assertEqual(self.run_with(word, "zero")["lite"], ["1", "4c495445", "b3b6abba"] + stub, hex(word))

    def test_the_guard_is_never_overwritten(self):
        for home in ("sealed", "broken"):
            self.assertEqual(self.run_with(GUARD, home)["lite"], ["0"] + ["eeeeeeee"] * 16, home)


class Diag(Built):
    """The IGR diagnostic lines (igrdiag.h) the switchboard sends: IGR1 after HELLO, IGR2 raw on the UART at a launch,
    read back by the helper's IgrDiag."""

    LAST = (SEAL - sum(0x2F00 * i + 0x4F22 for i in range(LONGS - 1))) & 0xFFFFFFFF

    def lines(self, execdmp, home):
        r = self.run_with(execdmp, home)
        return [bytes.fromhex(r[k][0]) for k in ("line1", "line2")]

    def test_the_start_line_says_what_igr_keep_saw(self):
        cases = ((GUARD, "sealed", "060003C0 (guard)", "FFFFFFA5 (sealed)", "00004F22", "%08X" % self.LAST, "kept"),
                 (GUARD, "broken", "060003C0 (guard)", "000000A5 (BROKEN)", "00004F22", "%08X" % self.LAST,
                  "not kept: the seal is broken"),
                 (0x00001A40, "sealed", "00001A40 (NOT the guard)", "FFFFFFA5 (sealed)", "00004F22", "%08X" % self.LAST,
                  "not kept: no guard"),
                 (GUARD, "zero", "060003C0 (guard)", "00000000 (BROKEN)", "00000000", "00000000",
                  "not kept: the seal is broken"))
        for word, home, g, seal, first, last, why in cases:
            line = self.lines(word, home)[0]
            self.assertEqual(sb.IgrDiag().feed(line), ["IGR diag: start front=aether execdmp=%s stub sum=%s first=%s "
                                                       "last=%s -> %s" % (g, seal, first, last, why)], (word, home))

    def test_the_launch_line_says_the_read_cell_and_the_copy(self):
        line = self.lines(GUARD, "sealed")[1]
        self.assertEqual(sb.IgrDiag().feed(line), ["IGR diag: launch cell=0600AB00 (igr_restore_ptr; igr_restore_ptr="
                                                   "0600AB00) execdmp=060003C0 (guard) copy sum=FFFFFFA5 (sealed)"])
        line = self.lines(0x00001A40, "sealed")[1]
        self.assertEqual(sb.IgrDiag().feed(line), ["IGR diag: launch cell=00200000 (FLD_KNL; igr_restore_ptr="
                                                   "0600AB00) execdmp=00001A40 (NOT the guard) copy sum=FFFFFFA5 "
                                                   "(sealed)"])

    def test_the_lines_survive_any_split_and_noise_and_a_changed_byte_is_dropped(self):
        a, b = self.lines(GUARD, "broken")
        stream = b"\xa5\x06\x13\x00garbage" + a + bytes(range(256)) + b + b"\xa6\x01\x00\x00\x40\x41"
        d, got = sb.IgrDiag(), []
        for i in range(len(stream)):
            got += d.feed(stream[i:i + 1])
        self.assertEqual(len(got), 2)
        self.assertTrue(got[0].startswith("IGR diag: start ") and got[1].startswith("IGR diag: launch "), got)
        for k in range(4, len(a) - 5):
            bad = bytearray(a)
            bad[k] = ord("0") if bad[k] != ord("0") else ord("1")
            self.assertEqual(sb.IgrDiag().feed(bytes(bad)), [], k)

    def test_the_lines_are_noise_to_the_frame_and_lockstep_parsers(self):
        for line in self.lines(GUARD, "sealed"):
            self.assertFalse(set(line) & {0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0x7D, 0x2B}, line)
            self.assertEqual(sb.Decoder().feed(line), [])
            self.assertEqual(sb.LsUpParser(2).feed(line), [])


class Wiring(unittest.TestCase):
    def src(self, name):
        with open(os.path.join(REPO, name)) as f:
            return f.read()

    def test_the_switchboard_keeps_the_stub_first_and_every_launch_asks_for_the_read_cell(self):
        main = self.src("main.c")
        body = main[main.index("int main(void)\n{"):]
        first = [x.strip().split(";")[0] for x in body.split("\n")[2:4]]
        self.assertEqual(first, ["disc_ids()", "(void)igr_keep()"])     # disc_ids only reads, before .data changes
        launch = self.src("xos_launch.c")
        self.assertIn("    U32(IP_HOOK) = igr_read_vector(FLD_ADDR);\n    if (p->local_game) igr_diag_launch();", launch)
        hello = main[main.index("static bool helper_hello(void)"):]
        hello = hello[:hello.index("\n}\n")]
        self.assertLess(hello.index("hello_here(name)"), hello.index("igr_diag_keep_line(line, IGR_FRONT)"))
        self.assertNotIn("U32(IP_HOOK) = FLD_ADDR", launch)

    def test_an_online_launch_marks_a_console_without_the_guard(self):
        main = self.src("main.c")
        body = main[main.index("static void launch("):]
        body = body[:body.index("\n}\n")]
        self.assertLess(body.index("if (online && lite()) (void)igr_lite_mark();"), body.index("xos_launch(&lp);"))


def symbols(path):
    sym = {}
    with open(path) as f:
        lines = f.read().splitlines()
    for line in lines:
        m = re.match(r"\s+0x([0-9a-f]+)\s+(_\w+)\s*$", line)
        if m:
            sym[m.group(2)] = int(m.group(1), 16)
    return sym


def run_sh2(image, base, entry, mem, regs, steps=100000, pr=0, rd8=None, wr8=None):
    """The few SH-2 instructions igr_restore and the Lite stub may use; anything else fails the test. Runs until a jump
    (or rts to pr) leaves the image. rd8 / wr8: byte reads and writes (the SMPC's registers)."""
    r, pc, t, writes, gbr = list(regs), entry, 0, [], 0

    def sx8(v):
        return struct.unpack(">b", bytes([v & 0xFF]))[0]

    def rd32(a):
        if base <= a < base + len(image):
            return struct.unpack(">I", image[a - base:a - base + 4])[0]
        return mem[a]

    def wr32(a, v):
        writes.append(a)
        mem[a] = v & 0xFFFFFFFF

    delay = None
    for _ in range(steps):
        if not base <= pc < base + len(image):
            return r, pc, t, writes
        op = struct.unpack(">H", image[pc - base:pc - base + 2])[0]
        n, m, nxt = (op >> 8) & 15, (op >> 4) & 15, pc + 2
        if op >> 12 == 0xD:                                             # mov.l @(disp,PC),Rn
            r[n] = rd32(((pc + 4) & ~3) + (op & 0xFF) * 4)
        elif op >> 12 == 0x9:                                           # mov.w @(disp,PC),Rn
            a = pc + 4 + (op & 0xFF) * 2
            r[n] = struct.unpack(">h", image[a - base:a - base + 2])[0] & 0xFFFFFFFF
        elif op & 0xF00F == 0x6006:                                     # mov.l @Rm+,Rn
            r[n] = rd32(r[m])
            if n != m:
                r[m] = (r[m] + 4) & 0xFFFFFFFF
        elif op & 0xF00F == 0x6002:                                     # mov.l @Rm,Rn
            r[n] = rd32(r[m])
        elif op & 0xF00F == 0x2002:                                     # mov.l Rm,@Rn
            wr32(r[n], r[m])
        elif op & 0xF0FF == 0x4010:                                     # dt Rn
            r[n] = (r[n] - 1) & 0xFFFFFFFF
            t = int(r[n] == 0)
        elif op >> 12 == 0x7:                                           # add #imm,Rn
            r[n] = (r[n] + struct.unpack(">b", bytes([op & 0xFF]))[0]) & 0xFFFFFFFF
        elif op >> 8 == 0x8F:                                           # bf.s
            if not t:
                nxt = ("slot", pc + 4 + struct.unpack(">b", bytes([op & 0xFF]))[0] * 2)
        elif op & 0xF0FF == 0x402B:                                     # jmp @Rm
            nxt = ("slot", r[n])
        elif op & 0xF0FF == 0x4028:                                     # shll16 Rn
            r[n] = (r[n] << 16) & 0xFFFFFFFF
        elif op == 0x0009:                                              # nop
            pass
        elif op >> 12 == 0xE:                                           # mov #imm,Rn
            r[n] = sx8(op) & 0xFFFFFFFF
        elif op & 0xF0FF == 0x401E:                                     # ldc Rm,GBR
            gbr = r[n]
        elif op >> 8 == 0xC4:                                           # mov.b @(disp,GBR),R0
            r[0] = sx8(rd8(gbr + (op & 0xFF))) & 0xFFFFFFFF
        elif op >> 8 == 0xC0:                                           # mov.b R0,@(disp,GBR)
            wr8(gbr + (op & 0xFF), r[0] & 0xFF)
        elif op >> 8 == 0xC8:                                           # tst #imm,R0
            t = int(not r[0] & op & 0xFF)
        elif op >> 8 in (0x89, 0x8B):                                   # bt, bf
            if t == (op >> 8 == 0x89):
                nxt = pc + 4 + sx8(op) * 2
        elif op >> 12 == 0xA:                                           # bra
            d = op & 0xFFF
            nxt = ("slot", pc + 4 + (d - 0x1000 if d & 0x800 else d) * 2)
        elif op == 0x000B:                                              # rts
            nxt = ("slot", pr)
        else:
            raise AssertionError("%04x at %08x: not modelled" % (op, pc))
        if delay is not None:
            pc, delay = delay, None
            continue
        if isinstance(nxt, tuple):
            delay, pc = nxt[1], pc + 2
            continue
        pc = nxt
    raise AssertionError("the code did not leave")


@unittest.skipUnless(os.path.exists(os.path.join(BUILD, "switchboard.map")), "needs build/ (./build.sh)")
class Restore(unittest.TestCase):
    def test_the_linked_restore_puts_the_sealed_stub_back_and_jumps_to_fld_knl(self):
        sym = symbols(os.path.join(BUILD, "switchboard.map"))
        with open(os.path.join(BUILD, "switchboard.bin"), "rb") as f:
            image = f.read()
        words = [(0x2F00 * i + 0x4F22) & 0xFFFFFFFF for i in range(LONGS - 1)]
        words.append((SEAL - sum(words)) & 0xFFFFFFFF)
        mem = {sym["_igr_stub_copy"] + 4 * i: w for i, w in enumerate(words)}
        mem.update({STUB + 4 * i: 0x11112222 for i in range(LONGS)})            # the game's IP over the stub
        mem[FLD] = 0x00200F00                                                   # FLD_KNL's read
        cell = struct.unpack(">I", image[sym["_igr_restore_ptr"] - 0x06006000:][:4])[0]
        self.assertEqual(cell, sym["_igr_restore"])
        mem[VECTOR] = sym["_igr_restore_ptr"]
        regs = [0xA0000000 + k for k in range(16)]
        r, pc, _, writes = run_sh2(image, 0x06006000, cell, mem, regs)
        self.assertEqual(pc, 0x00200F00)
        self.assertEqual([mem[STUB + 4 * i] for i in range(LONGS)], words)
        self.assertEqual(sum(mem[STUB + 4 * i] for i in range(LONGS)) & 0xFFFFFFFF, SEAL)    # the guard's check
        self.assertEqual(mem[VECTOR], FLD)
        self.assertEqual(sorted(set(writes)), sorted([STUB + 4 * i for i in range(LONGS)] + [VECTOR]))
        self.assertEqual(r[4:], regs[4:])                               # the read's arguments and the stack pass through


@unittest.skipUnless(os.path.exists(os.path.join(BUILD, "switchboard.map")), "needs build/ (./build.sh)")
class LiteStub(unittest.TestCase):
    """The linked SYSRES stub igr_lite_mark copies after the mark (0x060003C8: the 56 bytes up to 0x06000400): it waits for SF, breaks
    a pending INTBACK (IREG0 0x40) and waits for SF again, sends SYSRES (SF 1, COMREG 0x0D) and only while the console
    still runs tries again, three tries in all, then returns to ls_sysres's colour stop."""
    SF, SR, IREG0, COMREG, HOME = 0x20100063, 0x20100061, 0x20100001, 0x2010001F, 0x060003C8

    def run_stub(self, intback, busy=0, sticky=False):
        sym = symbols(os.path.join(BUILD, "switchboard.map"))
        with open(os.path.join(BUILD, "switchboard.bin"), "rb") as f:
            image = f.read()
        a, e = sym["_igr_lite_stub"] - 0x06006000, sym["_igr_lite_stub_end"] - 0x06006000
        stub = bytearray(image[a:e])
        self.assertEqual(len(stub), 56)                                 # 64 bytes of home, less the mark
        k = stub.find(bytes.fromhex("e3404328"))                         # the pause between tries: 0x40 << 16
        self.assertEqual((k % 2, stub.count(bytes.fromhex("e3404328"))), (0, 1))
        stub[k:k + 4] = bytes.fromhex("e3040009")                       # the model's pause: 4, no shift
        state = dict(sr=0x20 if intback else 0, sf=busy)
        writes = []

        def rd8(addr):
            if addr == self.SF:
                state["sf"] = max(0, state["sf"] - 1)
                return 1 if state["sf"] else 0
            self.assertEqual(addr, self.SR)
            return state["sr"]

        def wr8(addr, v):
            writes.append((addr, v))
            if addr in (self.SF, self.IREG0):
                self.assertEqual(state["sf"], 0, "a command while the SMPC is busy")
            if addr == self.IREG0 and not sticky:
                state["sr"] = 0
            if addr in (self.IREG0, self.COMREG):
                state["sf"] = busy                                      # the SMPC runs the command

        r, pc, _, _ = run_sh2(bytes(stub), self.HOME, self.HOME, {}, [0] * 16, pr=0x06001234, rd8=rd8, wr8=wr8)
        self.assertEqual(pc, 0x06001234)
        return writes

    def test_the_stub_resets_three_times_then_returns(self):
        self.assertEqual(self.run_stub(False), [(self.SF, 1), (self.COMREG, 0x0D)] * 3)

    def test_a_pending_intback_is_broken_first(self):
        self.assertEqual(self.run_stub(True), [(self.IREG0, 0x40)] + [(self.SF, 1), (self.COMREG, 0x0D)] * 3)

    def test_a_break_that_leaves_npe_set_still_resets(self):
        """Beetle's SMPC (mednafen/ss/smpc.c AbortJR) ends a broken INTBACK with SF 0 and SR's NPE still set; the
        SYSRES goes in the same try, as satret.c's sysres() sends it."""
        self.assertEqual(self.run_stub(True, sticky=True), [(self.IREG0, 0x40), (self.SF, 1), (self.COMREG, 0x0D)] * 3)

    def test_it_waits_for_sf_before_each_command(self):
        self.assertEqual(self.run_stub(False, busy=50), [(self.SF, 1), (self.COMREG, 0x0D)] * 3)


if __name__ == "__main__":
    unittest.main()
