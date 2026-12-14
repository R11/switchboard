#!/usr/bin/env python3
"""The hook's rules (host_test.c vs the helper's encoders), its source rules, mkoasis.py and the built disc.

  /usr/bin/python3 -m unittest -v test_oasis        (from patches/legend-of-oasis; needs a host cc)
  OASIS_CUE="Legend of Oasis, The (USA).cue" OASIS_DISC="OUT/AetherOnlineGames/SBOASIS/SBOASIS.cue" \
      /usr/bin/python3 -m unittest -v test_oasis    (+ the retail files and the built disc)
  /usr/bin/python3 prove_fail.py                    (every mutation must fail its case)
"""

import hashlib
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("OASIS_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

W = 2
SRC = {"host_test.c": HERE, "oasis_logic.h": HERE, "lsnet.h": REPO / "patches" / "common"}
TRAPA = 0xC330                      # trapa #0x30: VBR 0x06000000 + 0xC0, a vector the BIOS leaves on its default

# The game's poll loops the hook turns into steps (NOTES.md, Steps): (address of the load, its stock opcode, kind).
# Kinds: 1 a spin on a pad record, 2 a wait for the vblank counter in a loop with no frame flag, 3 an error screen.
KRNL_TRAPS = [(0x06005D60, 0x6231, 1), (0x060060BA, 0x6131, 1), (0x06006140, 0x6031, 1), (0x06006362, 0x6031, 1),
              (0x06006410, 0x6011, 1), (0x060067A8, 0x6031, 1), (0x06006824, 0x6031, 1), (0x06006946, 0x6031, 1),
              (0x06006CFA, 0x6122, 2), (0x06006F14, 0x6132, 2), (0x06006F3A, 0x6122, 2), (0x06006FB6, 0x6232, 2),
              (0x06006E12, 0x6031, 1), (0x06006EAE, 0x6321, 1)]
LOW_TRAPS = [(0x002E33C6, 0x6021, 1), (0x002E3562, 0x6031, 1), (0x002E3B60, 0x6211, 1), (0x002E3DB0, 0x6031, 1),
             (0x002E3F42, 0x6101, 1), (0x002E3FE2, 0x6031, 1), (0x002E4192, 0x6301, 1), (0x002E42AE, 0x6031, 1),
             (0x002E4C60, 0x6031, 1), (0x002E500C, 0x6031, 1),
             (0x002E3532, 0x6312, 2), (0x002E3DA2, 0x6312, 2), (0x002E3FD6, 0x6232, 2), (0x002E429A, 0x6322, 2),
             (0x002E21E2, 0x6321, 3), (0x002E231C, 0x6321, 3),
             (0x002E448E, 0x6031, 1), (0x002E44C2, 0x6321, 1), (0x002E44D2, 0x6031, 1),
             (0x002E2760, 0x6031, 1)]
TOGGLE = (0x002E347C, 0x8B15, 0xA015, 0)    # the Z menu's L+X check: bf -> bra past the spawn/removal
ZMENU = (0x002E33C6, 0x002E3532, 0x002E3562)    # the Z menu's entry spin, its frame wait, its exit spin
# Waits that poll a record with a call in the loop (the text/sprite routine 0x06014D28, which never finishes a frame):
# the script's page wait 0x06006DDA (its entry spin, its exit test) and TH2.LOW's box 0x002E4312 (three spins).
CALL_WAITS = (0x06006E12, 0x06006EAE, 0x002E448E, 0x002E44C2, 0x002E44D2)
# The Start status menu 0x002E23BE: its loop 0x002E243A-0x002E2766 never sets the frame flag (its only pacing is the
# 0x06096534 countdown, mostly 0) and leaves only on P1's new presses (0x06096A4C & 0x80, the load at 0x002E2760).
STATUS_MENU = 0x002E2760
# Loops with a call that read a record but wait for something else (the retail census, test_every_call_poll_steps):
# their exit is a frame (the flag in a callee), a timer, the drive or a bounded count.
CALL_POLLS_NOT_WAITS = {
    0x060042EC: "the boot's top loop: the field and the title wait for the frame flag in its callees",
    0x0600AC7A: "the field's frame loop: the frame flag at 0x0600AE86",
    0x002E8074: "a 0x06096534 countdown (vblank-in)",
    0x002E84DC: "until 0x06096540 clears (vblank-in)",
    0x002E9FA6: "the attract movie: until the drive's end or its skip flag",
}
# Loops whose exit tests a pad record but which are not waits (the retail census, test_every_pad_exit_steps), by
# their top: the pad only cuts them short, or the range is not one loop.
PAD_EXITS_NOT_WAITS = {
    0x060042EC: "the boot's top loop: the field and the title wait for the frame flag in its callees",
    0x06005D90: "a typewriter (0x06005CB6): ends at its string's end; the pad only skips it",
    0x06006422: "a typewriter (0x06006392): ends at its string's end; the pad only skips it",
    0x0600AC7A: "the field's frame loop: the frame flag at 0x0600AE86",
    0x0600AE50: "a held-combo check bounded by a count (0x000AAE60)",
    0x06022DA0: "an object handler's re-dispatch inside one call (the state is reset first)",
    0x002E78E6: "not one loop: it spans the functions 0x002E7954 and 0x002E7EF2",
    0x002E9FA6: "the attract movie: until the drive's end or its skip flag",
}
AETHER_KEEP = ((0x06000034, 0x06000038), (0x0600026C, 0x06000270), (0x060003C0, 0x06000400),
               (0x06002800, 0x06002D48))    # guard home, SYS_EXECDMP, guard, IGR stub
SAVE_STAGE = (0x002FF000, 0x002FF000 + 8 + 36 + 0x2B8)
HOOK_HOME = (0x06002100, 0x06004000)        # the shared save, the bss, the code and the mailbox


def h(b):
    return bytes(b).hex()


def game_held(b2, b3):
    """The game's own pad decode (0x06004086, then the record writer's ~x & 0x1FFF), from active-low SMPC bytes."""
    raw = ((b3 & 8) << 9) | ((b3 & 0xF0) << 4) | ((b2 & 0x0F) << 4) | ((b2 & 0xF0) >> 4)
    return ~raw & 0x1FFF


def entry_of(pad):
    """What a seat's wire pad must become in the peripheral table: a connected pad, A+B+C+Start never all four."""
    if pad in (0xFFFF, 0xFFFE):
        pad = 0
    if pad & 0x0F00 == 0x0F00:
        pad &= ~0x0F00
    return bytes([0, 2, ~(pad >> 8) & 0xFF, ~pad & 0xFF])


def up(pad, leave, lead=True):
    def ok(got):
        if not got or got == "-":
            return False
        p = sb.LsUpParser(W).feed(bytes.fromhex(got))
        if len(p) != 1 or p[0][1] != pad:
            return False
        if not lead:
            return p[0][3] is None
        return p[0][3] is not None and bool(p[0][3] & sb.LS_LEAD_LEAVE) == leave
    ok.what = "pad %04x leave %d" % (pad, leave)
    return ok


def case_seats():
    out = [("seats %x" % sb.ls_start_seed(n, 2), str(n)) for n in (1, 2)]
    return out + [("seats %x" % sb.ls_start_seed(3, 2), "0"), ("seats %x" % sb.ls_start_seed(2, 1), "0"),
                  ("seats 12340202", "0"), ("seats 0", "0")]


def case_local():
    """This console's pad from the game's peripheral table: the first connected entry, a pad's active-low bytes."""
    return [("local 1 f0ffffff", "0000"), ("local 1 00027fff", "8000"), ("local 2 f0ffffff 0002fbf7", "0408"),
            ("local 2 00020000 00027fff", "fff8"), ("local 1 02020000", "0000"), ("local 0", "0000")]


def case_entry():
    pads = (0x8000, 0x0400, 0x0800, 0x0040, 0x0008, 0x0F00, 0x8F08, 0xFFFF, 0xFFFE, 0x0700, 0xF0F0)
    out = [("entry %x" % p, h(entry_of(p))) for p in pads]
    # each wire button reaches the game as the button it names (game bits: U D L R B C A St Z Y X R L)
    names = {0x1000: 0x001, 0x2000: 0x002, 0x4000: 0x004, 0x8000: 0x008, 0x0100: 0x010, 0x0200: 0x020,
             0x0400: 0x040, 0x0800: 0x080, 0x0010: 0x100, 0x0020: 0x200, 0x0040: 0x400, 0x0080: 0x800,
             0x0008: 0x1000}
    for wire, game in names.items():
        e = entry_of(wire)
        assert game_held(e[2], e[3]) == game, (hex(wire), hex(game_held(e[2], e[3])))
    assert game_held(*entry_of(0x0F00)[2:]) == 0           # the game's soft reset (held 0xF0) never comes from a bundle
    return out


def case_steppad():
    """A step's pad: every press since the last step, never A+B+C+Start unless one field held all four."""
    return [("init 2", "2"), ("steppad 0800 0700", "0000 0"), ("steppad 0c00 8300", "8000 0"),
            ("steppad 0f08 0", "0008 0"), ("steppad 0400 0300", "0700 0"), ("steppad 0 0f00", "0f00 1"),
            ("steppad 0 0", "0000 1")]


def table_ok(want):
    def ok(got):
        return bool(got) and got != "-" and got.split("|")[1] == h(want)
    ok.what = "table " + h(want)
    return ok


def case_seatmap():
    """Seat 1's pad is P1's table entry and seat 2's P2's, at the run whose bundle carried them, on every console."""
    rows = [sb.ls_row([0, 0], W)]
    out = [("init 2", "2"), ("rx " + h(sb.ls_rate(0, 1)), "ok")]
    pads = [(0x8000, 0x0400), (0x0040, 0x0008), (0x0F00, 0x0800), (0xFFFF, 0x0100), (0x0100, 0xFFFE)]
    for f, (a, b) in enumerate(pads):
        rows.append(sb.ls_row([a, b], W))
        out.append(("rx " + h(sb.ls_down(f, rows[-2], rows[-1], W)), "ok"))
        out.append(("step 0 0", table_ok(entry_of(a) + entry_of(b))))
    out += [("init 1", "1"), ("rx " + h(sb.ls_rate(0, 1)), "ok")]
    rows = [sb.ls_row([0], W)]
    rows.append(sb.ls_row([0x2000], W))
    out += [("rx " + h(sb.ls_down(0, rows[-2], rows[-1], W)), "ok"),
            ("step 0 0", table_ok(entry_of(0x2000) + bytes([0xF0, 0xFF, 0xFF, 0xFF])))]     # no seat 2: P2 absent
    return out


def case_leave():
    """lsnet's leave (LEAD 0x80) from a field that held all four, never from presses in different fields."""
    rows, out = [sb.ls_row([0, 0], W)], [("init 2", "2"), ("rx " + h(sb.ls_rate(0, 1)), "ok")]

    def step(acc, pad, sent, leave):
        f = len(rows) - 1
        rows.append(sb.ls_row([sent, 0], W))
        out.append(("rx " + h(sb.ls_down(f, rows[-2], rows[-1], W)), "ok"))
        out.append(("step %x %x" % (acc, pad), lambda got, e=up(sent, leave): bool(got) and e(got.split("|")[0])))

    step(0, 0x0800, 0x0800, False)
    step(0x0C00, 0x0300, 0, False)
    step(0, 0x8F08, 0x8F08, True)
    return out


def case_spawn():
    """The clone is brought back at a frame flag whenever its slot is empty in play, as the Z menu's L+X (TH2.LOW
    0x002E3484) tests only the slot: field mode 2, P1 in play, HP above 0 (not the Game Over banner). A row is a
    measured state: spawn <mode> <0x06088B11> <P1 0x06088D30 > 0> <HP> <slot> <0x060917D5>. The byte 0x06088B11 is 0
    in all 292 offline Mednafen states (title, house, village, fights, menus, clone present) and 0x060917D5 stays 2
    after a removal until the next spawn clears it: neither may stop a spawn."""
    return [("spawn 2 0 1 1600 0 0", "1"),          # the opening house at control (loopback r2 s_004, run2 cn_a)
            ("spawn 2 0 1 1600 0 2", "1"),          # after a removal (run t_wait): the next spawn clears 2
            ("spawn 2 1 1 1600 0 0", "1"), ("spawn 2 0 1 1 0 0", "1"),
            ("spawn 2 0 1 1600 1 0", "0"),          # the clone is there
            ("spawn 2 0 1 1600 1 2", "0"),          # a removal under way (run c_after2: slot still 1)
            ("spawn 3 0 1 1600 0 0", "0"),          # a menu
            ("spawn 4 0 1 1600 0 0", "0"),          # a dialogue (loopback r2 s_002)
            ("spawn 1 0 0 0 0 0", "0"),             # the title (run3 t8_09)
            ("spawn 2 0 0 1600 0 0", "0"),          # P1 not in play
            ("spawn 2 0 1 0 0 2", "0")]             # HP 0: the Game Over banner (run3 t8_02, slot 0, 2)


def case_srand():
    return [("srand 1 9a3c55e1 12345678", "9a3c55e1"), ("srand 1 00000001 12345678", "00000001"),
            ("srand 0 9a3c55e1 12345678", "12345678")]


def case_movie():
    return [("movie 002ea0e8", "1"), ("movie 002e8914", "0"), ("movie 0", "0")] + \
        [("movieskip %x" % p, str(int(p < 0xFFFE and bool(p & 0x0800)))) for p in
         (0x0800, 0x0F00, 0x8800, 0x0400, 0x0100, 0, 0xFFFF, 0xFFFE, 0xF7FF)]


def site(at, stock, new, kind):
    return "%08X:%04X:%04X:%d" % (at, stock, new, kind)


def case_patches():
    """Online only: the toggle check jumps past the spawn/removal; each poll loop's load becomes the step trap."""
    low = [site(*TOGGLE)] + [site(a, s, TRAPA, k) for a, s, k in LOW_TRAPS]
    krnl = [site(a, s, TRAPA, k) for a, s, k in KRNL_TRAPS]
    return [("patches low", " ".join(low)), ("patches krnl", " ".join(krnl)),
            ("apply low -1", "0 changed"), ("apply krnl -1", "0 changed"),
            ("apply low 3", "4 same"), ("apply krnl 0", "1 same"),
            ("apply low %d" % len(LOW_TRAPS), "%d same" % (len(LOW_TRAPS) + 1))]


def case_trap():
    out = [("trapfind low %x" % a, str(i + 1)) for i, (a, _, _) in enumerate(LOW_TRAPS)]
    out += [("trapfind krnl %x" % a, str(i)) for i, (a, _, _) in enumerate(KRNL_TRAPS)]
    out += [("trapfind low %x" % TOGGLE[0], "-1"), ("trapfind low 2e3530", "-1"), ("trapfind krnl 6006cf8", "-1")]
    # the load the trap stands in for: mov.b/w sign-extend, mov.l whole; Rn from bits 11-8, Rm from 7-4
    out += [("load 6021 06096a4c 80001234", "r0=ffff8000"), ("load 6312 06096530 0000abcd", "r3=0000abcd"),
            ("load 6230 0609653c ff000000", "r2=ffffffff"), ("load 6101 06096a4a 00f00000", "r1=000000f0"),
            ("load 6232 06096530 12345678", "r2=12345678")]
    return out


def case_bup():
    """The shared save is slot 0 (OASIS2ONSV0); slots 1-2 are never found and never kept; OASIS2ONSYS is never found
    and only the host's own backup RAM takes its writes; offline every call is the BIOS's."""
    S, Sys, S1 = "OASIS2ONSV0", "OASIS2ONSYS", "OASIS2ONSV1"
    out = []
    for op in (3, 4, 5, 6, 7, 10):
        out.append(("bup 0 %d %s 1" % (op, S), "real"))
    out += [("bup 1 3 - 0", "shared"), ("bup 1 10 - 0", "shared"),
            ("bup 1 5 %s 0" % S, "shared"), ("bup 1 4 %s 0" % S, "shared"), ("bup 1 7 %s 1" % S, "shared"),
            ("bup 1 6 %s 0" % S, "shared"),
            ("bup 1 5 %s 1" % S1, "none"), ("bup 1 7 %s 1" % S1, "none"), ("bup 1 4 %s 1" % S1, "drop"),
            ("bup 1 4 %s 0" % S1, "drop"), ("bup 1 6 %s 1" % S1, "none"),
            ("bup 1 5 %s 1" % Sys, "none"), ("bup 1 7 %s 1" % Sys, "none"),
            ("bup 1 4 %s 1" % Sys, "hostwrite"), ("bup 1 4 %s 0" % Sys, "drop"),
            ("bup 1 5 OASIS2_SVD0 1" , "none"), ("bup 1 4 OASIS2__SYS 1", "drop")]
    return out


def boot_ok(sp):
    """hook_boot's zero pass: all of LWRAM and HWRAM above 0TH2.BIN, never the hook's home, the guard, the IP or the
    1 KB under the stack pointer."""
    def ok(got):
        if not got or got == "-":
            return False
        try:
            rs = [tuple(int(x, 16) for x in p.split("-")) for p in got.split()]
        except ValueError:
            return False
        keep = [HOOK_HOME, (0x06000000, 0x06086C00)] + list(AETHER_KEEP)
        if any(lo < b and a < hi for lo, hi in rs for a, b in keep):
            return False
        cut = (sp - 0x400) & ~3
        if any(lo < sp and cut < hi for lo, hi in rs):
            return False
        for a, b in ((0x06086C00, 0x06100000), (0x00200000, 0x00300000)):
            for x in range(a, b, 0x10):
                if a <= sp <= b and x >= cut:
                    continue
                if not any(lo <= x < hi for lo, hi in rs):
                    return False
        return True
    ok.what = "zero ranges for sp %08X" % sp
    return ok


def case_boot():
    return [("bootzero 06001ff0", boot_ok(0x06001FF0)), ("bootzero 002ff800", boot_ok(0x002FF800)),
            ("bootzero 060f7f00", boot_ok(0x060F7F00))]


def case_hash():
    """The check word the helper compares: RNG index, RNG word and P1's HP, folded to 6 bits."""
    def fold(v):
        v ^= v >> 16
        v ^= v >> 8
        return (v ^ v >> 6) & 0x3F
    return [("hash 208 12345678 640", "%02x" % fold(0x208 ^ 0x12345678 ^ 0x640)),
            ("hash 209 12345678 640", "%02x" % fold(0x209 ^ 0x12345678 ^ 0x640)),
            ("hash 208 12345678 63f", "%02x" % fold(0x208 ^ 0x12345678 ^ 0x63F))]


CASES = {"seats": case_seats, "local": case_local, "entry": case_entry, "steppad": case_steppad,
         "seatmap": case_seatmap, "leave": case_leave, "spawn": case_spawn, "srand": case_srand, "movie": case_movie,
         "patches": case_patches, "trap": case_trap, "bup": case_bup, "boot": case_boot, "hash": case_hash}


def plan():
    return [(name, cmd, exp) for name, fn in CASES.items() for cmd, exp in fn()]


def run_host(script, edits=None):
    """Builds host_test.c (with edits: {file: (old, new)}, each old text found once) and feeds it the script; returns
    its output lines, or None when a mutated build failed. The unedited build is -Werror and raises if it fails."""
    tmp = Path(tempfile.mkdtemp(prefix="oasis-host-"))
    try:
        for f, d in SRC.items():
            text = (d / f).read_text().replace("\r\n", "\n")
            if edits and f in edits:
                old, new = edits[f]
                assert text.count(old) == 1, (f, old)
                text = text.replace(old, new)
            (tmp / f).write_text(text)
        flags = ["-w"] if edits else ["-Wall", "-Wextra", "-Werror"]
        cc = subprocess.run([shutil.which("cc"), "-std=c99", "-O1"] + flags +
                            ["-o", str(tmp / "t"), str(tmp / "host_test.c")], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, universal_newlines=True)
        if cc.returncode:
            if not edits:
                raise AssertionError("host_test.c does not build with -Werror:\n" + cc.stdout)
            return None
        return subprocess.run([str(tmp / "t")], input=script, stdout=subprocess.PIPE, universal_newlines=True,
                              check=True).stdout.splitlines()
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def failures(lines, cases):
    bad = {}
    lines = lines or []
    for (case, cmd, exp), got in zip(cases, lines + [None] * (len(cases) - len(lines))):
        if not (exp(got) if callable(exp) else got == exp):
            bad.setdefault(case, (cmd[:60], getattr(exp, "what", exp), got))
    return bad


@unittest.skipUnless(shutil.which("cc"), "no host cc")
class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = plan()
        cls.bad = failures(run_host("".join(cmd + "\n" for _, cmd, _ in cls.plan)), cls.plan)

    def check(self, name):
        self.assertNotIn(name, self.bad, self.bad.get(name))


for _name in CASES:
    setattr(Logic, "test_" + _name, lambda self, n=_name: self.check(n))


class Tables(unittest.TestCase):
    """The patch tables themselves: what they may touch."""

    def test_zmenu_is_stepped(self):
        self.assertEqual([a for a in ZMENU if a not in [x[0] for x in LOW_TRAPS]], [])

    def test_status_menu_is_stepped(self):
        self.assertIn(STATUS_MENU, [x[0] for x in LOW_TRAPS if x[2] == 1])

    def test_call_waits_are_stepped(self):
        self.assertEqual([a for a in CALL_WAITS if a not in [x[0] for x in KRNL_TRAPS + LOW_TRAPS]], [])

    def test_every_trap_is_a_register_load(self):
        for a, op, _ in KRNL_TRAPS + LOW_TRAPS:
            self.assertEqual(op >> 12, 6, hex(a))
            self.assertIn(op & 0xF, (0, 1, 2), hex(a))
            self.assertNotEqual((op >> 8) & 15, 15, hex(a))
            self.assertNotEqual((op >> 4) & 15, 15, hex(a))
            self.assertEqual(a & 1, 0)

    def test_no_patch_in_aether_or_the_hook(self):
        for a, _, _ in KRNL_TRAPS + LOW_TRAPS + [(TOGGLE[0], 0, 0)]:
            for lo, hi in AETHER_KEEP + (HOOK_HOME, SAVE_STAGE):
                self.assertFalse(lo <= a < hi, hex(a))
        self.assertTrue(all(0x06004000 <= a < 0x06086C00 for a, _, _ in KRNL_TRAPS))
        self.assertTrue(all(0x002DA000 <= a < 0x002FE800 for a, _, _ in LOW_TRAPS))
        vec = 0x06000000 + 4 * (TRAPA & 0xFF)
        for lo, hi in AETHER_KEEP:
            self.assertFalse(lo <= vec < hi)
        self.assertTrue(0x06000080 <= vec < 0x06000100)     # TRAPA's user vectors 32-63


def body(src, head):
    return src.split(head, 1)[1].split("\n}\n", 1)[0]


HOOK_SRC = None                     # prove_fail.py: a mutated hook.c


def hook_src():
    return HOOK_SRC if HOOK_SRC is not None else (HERE / "hook.c").read_text().replace("\r\n", "\n")


class Source(unittest.TestCase):
    """hook.c's rules that the host build cannot run."""

    def test_config_is_the_host_builds(self):
        def knobs(text):
            return sorted(set(re.findall(r"^#define (LS_\w+)(?:[ \t]+([^/\n]*?))?\s*(?:/\*.*)?$", text, re.M)) -
                          {("LS_HOST", ""), ("LS_TX_MASKED", ""), ("LS_MB", "0x26002800"), ("LS_PADLOG", "")} -
                          set(re.findall(r"^#define (LS_SAVE\w*)(?:[ \t]+([^/\n]*?))?\s*(?:/\*.*)?$", text, re.M)))
        host = (HERE / "host_test.c").read_text().replace("\r\n", "\n")
        self.assertEqual(knobs(hook_src()), knobs(host))
        self.assertIn(("LS_DROP_RESETS", ""), knobs(hook_src()))

    def test_offline_is_untouched(self):
        """No session (no START seed): the stock pad step, the stock vblank-in, the stock seed; no RAM patch and no
        trap vector."""
        src = hook_src()
        pad = body(src, "void hook_pad(void)")
        self.assertRegex(pad, r"if \(!S\.seats\) \{\s*PAD_STEP\(\);\s*return;\s*\}")
        vbi = body(src, "void hook_vbi(void)")
        self.assertIn("else if (S.seats && FRAME_FLAG > 0)\n        step_commit();", vbi)
        self.assertIn("if (S.seats && os_movie(VBL_CB))\n        movie_step();", vbi)
        self.assertTrue(vbi.rstrip().endswith("VBI_STOCK();"))
        for f in ("static void go_online_krnl(void)", "static void go_online_low(void)"):
            self.assertIn(f, src)
        self.assertEqual(len(re.findall(r"if \(S\.seats\)\s*go_online_krnl\(\);", src)), 1)
        self.assertEqual(len(re.findall(r"if \(S\.seats\)\s*go_online_low\(\);", src)), 1)
        self.assertEqual(src.count("os_apply("), 2)
        self.assertEqual(src.count("TRAP_VECTOR ="), 1)
        self.assertIn("TRAP_VECTOR =", body(src, "static void go_online_krnl(void)"))

    def test_seed_from_the_session(self):
        srand = body(hook_src(), "void hook_srand(unsigned long seed)")
        self.assertIn("os_srand_seed(S.seats != 0, G.sseed, seed)", srand)
        self.assertIn("SRAND(", srand)
        self.assertIn("go_online_low();", srand)         # TH2.LOW was just loaded (the boot and every soft reset)

    def test_commit_step_only_at_a_frame_flag(self):
        vbi = body(hook_src(), "void hook_vbi(void)")
        self.assertRegex(vbi, r"FRAME_FLAG > 0")

    def test_spawn_only_in_the_commit_step(self):
        src = hook_src()
        self.assertEqual(src.count("SPAWN();"), 1)
        self.assertIn("SPAWN();", body(src, "static void step_commit(void)"))
        self.assertIn("os_spawn_due(MODE, P1_STATE > 0, P1_HP, CLONE_SLOT)", body(src, "static void step_commit(void)"))
        self.assertNotIn("0x06088B11", src)         # 0 in every state measured: not an in-play flag
        self.assertNotIn("0x060917D5", src)         # stays 2 after a removal: the slot alone says he is gone

    def test_the_movie_steps_without_a_wait_and_ends_together(self):
        """The attract movie: a run a field only once its bundle is in, either seat's Start ends it, and the next step
        first waits in LS_PAD_SYNC until every seat's movie is over."""
        src = hook_src()
        mv = body(src, "T2 static void movie_step(void)")
        self.assertIn("if (!ls_have())\n        return;", mv)
        self.assertNotIn("ls_next", mv)
        self.assertIn("if (os_movie_skip(ls_pad_of(i)))\n            MOVIE_SKIP = 1;", mv)
        self.assertLess(body(src, "void hook_vbi(void)").index("movie_step();"),
                        body(src, "void hook_vbi(void)").index("step_commit();"))
        self.assertIn("{\n    unsigned char *t, *st;\n\n    if (G.movie)\n        movie_end();", body(src, "static void step(void)"))
        end = body(src, "T2 static void movie_end(void)")
        self.assertIn("S.local = LS_PAD_SYNC;", end)
        self.assertIn("more |= ls_pad_of(i) < LS_PAD_ABSENT;", end)
        self.assertEqual(src.count("MOVIE_SKIP = 1;"), 1)

    def test_trap_steps_after_a_vblank(self):
        trap = body(hook_src(), "void os_trap_c(unsigned long *f)")
        self.assertLess(trap.index("VBLANKS"), trap.index("step_main();"))
        self.assertIn("ls_sysres();", trap)              # an error screen leaves: back to Aether
        self.assertIn("os_load(", trap)

    def test_step_writes_the_records_through_the_game(self):
        step = body(hook_src(), "static void step(void)")
        at = [step.find(x) for x in ("ls_next();", "os_fill(", "PER_TABLE =", "PAD_STEP();", "S.run++;")]
        self.assertTrue(all(a >= 0 for a in at) and at == sorted(at), at)
        self.assertNotIn("sysres", step)

    def test_vbo_samples_this_console_only(self):
        pad = body(hook_src(), "void hook_pad(void)")
        self.assertIn("os_field(&G.leave, G.acc, G.now = os_local(", pad)
        self.assertEqual(pad.count("PAD_STEP();"), 1)    # only the offline branch

    def test_igr_ranges_covers_this_hook(self):
        t = (REPO / "patches" / "common" / "tests" / "test_igr_ranges.py").read_text()
        self.assertIn('"legend-of-oasis"', t)


def oasis_files(cue):
    sys.path.insert(0, str(REPO))
    from mkdisc import Track, parse_cue, records
    cue = Path(cue).resolve()
    t1 = Track(cue.parent / parse_cue(cue)[0])
    pvd = t1.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    return {r[1]: t1.extent(r[2], r[3]) for r in records(t1, *root) if not r[4] and r[1] != "CDDA1"}


@unittest.skipUnless(os.environ.get("OASIS_CUE"), "needs OASIS_CUE (the Redump image)")
class Retail(unittest.TestCase):
    """The tables against the retail files: every patched word holds its stock value."""

    @classmethod
    def setUpClass(cls):
        cls.f = oasis_files(os.environ["OASIS_CUE"])

    def word(self, name, base, a):
        return struct.unpack(">H", self.f[name][a - base:a - base + 2])[0]

    def test_stock_values(self):
        for a, op, _ in KRNL_TRAPS:
            self.assertEqual(self.word("0TH2.BIN", 0x06004000, a), op, hex(a))
        for a, op, _ in LOW_TRAPS + [(TOGGLE[0], TOGGLE[1], 0)]:
            self.assertEqual(self.word("TH2.LOW", 0x002DA000, a), op, hex(a))

    def test_each_trap_is_a_poll_loop(self):
        """The load follows a mov.l @(disp,pc) of the polled address, and a backward branch closes the loop."""
        for name, base, table in (("0TH2.BIN", 0x06004000, KRNL_TRAPS), ("TH2.LOW", 0x002DA000, LOW_TRAPS)):
            for a, op, kind in table:
                prev = self.word(name, base, a - 2)
                self.assertEqual(prev >> 12, 0xD, hex(a))
                self.assertEqual((prev >> 8) & 15, (op >> 4) & 15, hex(a))
                lit = ((a - 2 + 4) & ~3) + (prev & 0xFF) * 4
                v = struct.unpack(">I", self.f[name][lit - base:lit - base + 4])[0]
                self.assertTrue(v == 0x06096530 if kind == 2 else 0x06096A48 <= v < 0x06096A5C, hex(a))
                back = [b for b in range(a, a + 20, 2) if self.word(name, base, b) >> 8 in (0x89, 0x8B)
                        and b + 4 + 2 * ((self.word(name, base, b) & 0xFF) - 256) <= a - 2 or
                        self.word(name, base, b) >> 11 == 0x15       # bra, backward
                        and b + 4 + 2 * ((self.word(name, base, b) & 0xFFF) - 4096) <= a - 2]
                self.assertTrue(back, hex(a))


    def test_every_call_poll_steps(self):
        """Census: every loop (a backward branch, at most 256 bytes) that reads a pad record and calls out, with no
        frame flag in it, has a trap in it, or is a known non-wait (CALL_POLLS_NOT_WAITS)."""
        traps = [a for a, _, _ in KRNL_TRAPS + LOW_TRAPS]
        bad = []
        for name, base in (("0TH2.BIN", 0x06004000), ("TH2.LOW", 0x002DA000)):
            f = self.f[name]
            w = lambda a: struct.unpack(">H", f[a - base:a - base + 2])[0]

            def lit(a):
                t = ((a + 4) & ~3) + (w(a) & 0xFF) * 4
                return struct.unpack(">I", f[t - base:t - base + 4])[0] if t - base + 4 <= len(f) else None
            for b in range(base, base + len(f) - 2, 2):
                op = w(b)
                if op >> 8 in (0x89, 0x8B, 0x8D, 0x8F):
                    top = b + 4 + 2 * ((op & 0xFF) - 256 if op & 0x80 else op & 0xFF)
                elif op >> 12 == 0xA:
                    top = b + 4 + 2 * ((op & 0xFFF) - 4096 if op & 0x800 else op & 0xFFF)
                else:
                    continue
                if not 0 < b - top <= 0x100:
                    continue
                body = range(top, b, 2)
                lits = [lit(a) for a in body if w(a) >> 12 == 0xD]
                calls = [a for a in range(top, b + 2, 2) if w(a) >> 12 == 0xB or w(a) & 0xF0FF == 0x400B]
                if not calls or 0x0609653C in lits or not any(v and 0x06096A48 <= v < 0x06096A5C for v in lits):
                    continue
                if not any(a in traps for a in body) and top not in CALL_POLLS_NOT_WAITS:
                    bad.append("%s %08X..%08X" % (name, top, b))
        self.assertEqual(bad, [])


    def test_every_pad_exit_steps(self):
        """Census: every loop (a backward branch, at most 4 KB) with an exit that tests a value loaded from a pad
        record, and no trap or frame flag in its own code, is a known non-wait (PAD_EXITS_NOT_WAITS). In a session
        the records change only at a step, so such a loop never ends (the status menu stopped both consoles)."""
        traps = set(a for a, _, _ in KRNL_TRAPS + LOW_TRAPS)
        bad = []
        for name, base in (("0TH2.BIN", 0x06004000), ("TH2.LOW", 0x002DA000)):
            for top, b in pad_exit_loops(self.f[name], base):
                body = range(top, b + 2, 2)
                if traps.intersection(body) or 0x0609653C in pc_literals(self.f[name], base, body):
                    continue
                if top not in PAD_EXITS_NOT_WAITS:
                    bad.append("%s %08X..%08X" % (name, top, b))
        self.assertEqual(sorted(set(bad)), [])

    def test_no_pad_exit_in_the_overlays(self):
        """SET00-06 (at 0x060F8000) and SET07 (at 0x06004000): no loop there exits on a pad record."""
        for i in range(8):
            name = "SET%02d.BIN" % i
            self.assertEqual(list(pad_exit_loops(self.f[name], 0x06004000 if i == 7 else 0x060F8000)), [], name)


def _w(f, base, a):
    return struct.unpack(">H", f[a - base:a - base + 2])[0] if 0 <= a - base <= len(f) - 2 else None


def _lit(f, base, a, op):
    t = ((a + 4) & ~3) + (op & 0xFF) * 4
    return struct.unpack(">I", f[t - base:t - base + 4])[0] if 0 <= t - base <= len(f) - 4 else None


def pc_literals(f, base, rng):
    out = set()
    for a in rng:
        op = _w(f, base, a)
        if op is not None and op >> 12 == 0xD:
            out.add(_lit(f, base, a, op))
    return out


def _disp8(b, op):
    return b + 4 + 2 * ((op & 0xFF) - 256 if op & 0x80 else op & 0xFF)


def _disp12(b, op):
    return b + 4 + 2 * ((op & 0xFFF) - 4096 if op & 0x800 else op & 0xFFF)


def _leaves(f, base, x, top, b):
    """Straight-line code from x reaches outside [top, b]: x is outside, or a bra, rts or jmp out comes first."""
    for _ in range(6):
        if not top <= x <= b:
            return True
        op = _w(f, base, x)
        if op is None or op == 0x000B or op & 0xF0FF == 0x402B:
            return True
        if op >> 12 == 0xA:
            return not top <= _disp12(x, op) <= b + 2
        if op >> 8 in (0x89, 0x8B, 0x8D, 0x8F):
            return False
        x += 2
    return False


def _tests_record(f, base, top, br):
    """The test that feeds the branch at br compares a value loaded from a pad record (P1 0x06096A48, P2
    0x06096A52), within the 10 instructions before it."""
    regs, tests = {}, []
    for a in range(max(top, br - 20), br, 2):
        op = _w(f, base, a)
        if op is None:
            return False
        n, m, hi, lo = (op >> 8) & 15, (op >> 4) & 15, op >> 12, op & 15
        if hi == 0xD:
            v = _lit(f, base, a, op)
            regs[n] = "addr" if v is not None and 0x06096A48 <= v < 0x06096A5C else None
        elif (hi == 6 and lo in (0, 1, 2) or hi == 5) and regs.get(m) == "addr":
            regs[n] = "val"                                 # mov.b/w/l @Rm,Rn; mov.l @(disp,Rm),Rn
        elif op >> 8 in (0x84, 0x85) and regs.get(m) == "addr":
            regs[0] = "val"                                 # mov.b/w @(disp,Rm),R0
        elif hi == 6 and lo == 3:
            regs[n] = regs.get(m)
        elif hi == 6 and lo in (7, 8, 9, 0xB, 0xC, 0xD, 0xE, 0xF):
            regs[n] = "val" if regs.get(m) == "val" else None
        elif hi == 2 and lo == 8 or hi == 3 and lo in (0, 2, 3, 6, 7):
            tests.append("val" in (regs.get(n), regs.get(m)))   # tst Rm,Rn; cmp/xx Rm,Rn
        elif hi == 2 and lo in (9, 0xA, 0xB):
            regs[n] = "val" if "val" in (regs.get(n), regs.get(m)) else None
        elif op >> 8 in (0xC8, 0x88):
            tests.append(regs.get(0) == "val")              # tst #imm,R0; cmp/eq #imm,R0
        elif hi == 4 and op & 0xFF in (0x11, 0x15):
            tests.append(regs.get(n) == "val")              # cmp/pz, cmp/pl
        elif hi == 0xE:
            regs[n] = None
    return bool(tests) and tests[-1]


def pad_exit_loops(f, base):
    """(top, branch) of every loop (a backward bt/bf/bra, at most 4 KB) with a conditional exit on a pad record."""
    for b in range(base, base + len(f) - 2, 2):
        op = _w(f, base, b)
        if op >> 8 in (0x89, 0x8B, 0x8D, 0x8F):
            top = _disp8(b, op)
        elif op >> 12 == 0xA:
            top = _disp12(b, op)
        else:
            continue
        if not 0 < b - top <= 0x1000:
            continue
        for x in range(top, b + 2, 2):
            o = _w(f, base, x)
            if o is None or o >> 8 not in (0x89, 0x8B, 0x8D, 0x8F):
                continue
            fall = x + (4 if o >> 8 in (0x8D, 0x8F) else 2)
            if (x == b or _leaves(f, base, _disp8(x, o), top, b) or _leaves(f, base, fall, top, b)) and \
                    _tests_record(f, base, top, x):
                yield top, b
                break


class Builder(unittest.TestCase):
    """mkoasis.py and mkonline.py's entry, against hook.c."""

    def test_only_the_redump_track01(self):
        sys.path.insert(0, str(HERE))
        import mkoasis
        mkoasis.check_source("eb0ba70a984d74fceec62f35b26e999d")
        for md5 in ("4d23bbc6" + "0" * 24, "0" * 32):
            with self.assertRaises(SystemExit):
                mkoasis.check_source(md5)

    def test_mkonline_entry(self):
        sys.path.insert(0, str(REPO))
        import mkonline
        g = mkonline.GAMES["SBOASIS"]
        self.assertEqual(g.md5, "eb0ba70a984d74fceec62f35b26e999d")
        self.assertEqual(g.patch[0], "legend-of-oasis/mkoasis.py")
        self.assertTrue(g.retail)
        self.assertEqual(g.name, "The Legend of Oasis (Aether)")
        args = dict(zip(g.args[::2], g.args[1::2]))
        src = hook_src()
        self.assertEqual(int(args["--mailbox"], 16) - 4, int(re.search(r"MAILBOX\s+\(\(volatile unsigned long \*\)"
                                                                        r"(0x[0-9A-F]+)\)", src).group(1), 16))
        name, at, size = args["--save"].split(":")
        self.assertEqual(name, "OASIS2ONSV0")
        self.assertEqual(int(at, 16), int(re.search(r"#define SAVE_STAGE \(\(struct ls_save \*\)(0x[0-9A-F]+)\)",
                                                    src).group(1), 16))
        self.assertEqual(int(size, 16), int(re.search(r"#define LS_SAVE_MAX\s+(0x[0-9A-F]+)", src).group(1), 16))
        self.assertTrue(SAVE_STAGE[0] >= 0x002FE800)    # above TH2.LOW (0x002DA000 + 149,504)
        self.assertEqual(mkonline.TITLES["SBOASIS"], "THE LEGEND OF OASIS")
        self.assertIn(("THE LEGEND OF OASIS", 2, sb.K_LOCKSTEP, 2, 6), sb.ROOM_GAMES)


@unittest.skipUnless(os.environ.get("OASIS_CUE") and os.environ.get("OASIS_DISC"),
                     "needs OASIS_CUE (the Redump image) and OASIS_DISC (mkonline.py's SBOASIS)")
class Disc(unittest.TestCase):
    """The built disc against the retail one and this hook build."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO))
        from mkdisc import Track, find, parse_cue, records
        cls.records, cls.find = staticmethod(records), staticmethod(find)
        cue = Path(os.environ["OASIS_DISC"]).resolve()
        cls.cue = cue
        cls.files = parse_cue(cue)
        cls.t = Track(cue.parent / cls.files[0])
        p = cls.t.user(16)
        cls.root = struct.unpack("<I", p[158:162])[0], struct.unpack("<I", p[166:170])[0]
        cls.sym = dict((w[2], int(w[0], 16)) for w in (l.split() for l in (HERE / "build" / "hook.sym").read_text()
                                                        .splitlines()) if len(w) == 3)
        cls.retail = oasis_files(os.environ["OASIS_CUE"])

    def file(self, name, d=None):
        return self.t.extent(*self.find(self.t, *(d or self.root), name)[2:4])

    def test_oasip_is_the_retail_ip_with_the_hook(self):
        ip = self.file("OASIP.BIN")
        hook = (HERE / "build" / "hook.bin").read_bytes()
        self.assertEqual(len(ip), 0x2000)
        self.assertEqual(ip[0x1000:0x1000 + len(hook)], hook)
        self.assertFalse(any(ip[0x1000 + len(hook):]))          # the mailbox's 8 bytes stay zero
        self.assertEqual(struct.unpack(">I", ip[0xEE8:0xEEC])[0], self.sym["_hook_boot"])
        from mkdisc import Track, parse_cue
        src = Path(os.environ["OASIS_CUE"]).resolve()
        rt = Track(src.parent / parse_cue(src)[0])
        retail = b"".join(rt.user(n) for n in range(16))
        self.assertEqual([o for o in range(0x1000) if ip[o] != retail[o]], [o for o in range(0xEE8, 0xEEC)
                                                                            if ip[o] != retail[o]])
        sysip = b"".join(self.t.user(n) for n in range(16))
        self.assertEqual(sysip[0x40:0x48], b"JTUBKAEL")
        self.assertEqual(struct.unpack(">I", sysip[0xF0:0xF4])[0], 0x00280000)

    def test_game_files(self):
        for d in (self.root, self.find(self.t, *self.root, "OASIS")[2:4]):
            k, low = self.file("0TH2.BIN", d), self.file("TH2.LOW", d)
            for lit, name in ((0x06004554, "_hook_vbi"), (0x06004CF4, "_hook_pad"), (0x06004374, "_hook_srand")):
                self.assertEqual(struct.unpack(">I", k[lit - 0x06004000:lit - 0x06003FFC])[0], self.sym[name])
            diff = [o for o in range(len(k)) if k[o] != self.retail["0TH2.BIN"][o]]
            lits = {lit - 0x06004000 + i for lit in (0x06004554, 0x06004CF4, 0x06004374) for i in range(4)}
            self.assertTrue(diff and set(diff) <= lits, diff)       # three literals, nothing else
            self.assertIn(b"OASIS2ONSYS\0", low)
            self.assertIn(b"OASIS2ONSV0\0", low)
            self.assertNotIn(b"OASIS2_", low)
            n = sum(1 for o in range(0, len(low), 4)
                    if struct.unpack(">I", low[o:o + 4])[0] == self.sym["_hook_bup_tbl"])
            self.assertEqual(n, 7)
            for name in self.retail:
                if name not in ("0TH2.BIN", "TH2.LOW"):
                    self.assertEqual(self.file(name, d), self.retail[name], name)
            first = next(r for r in self.records(self.t, *d) if r[1] not in (".", ".."))
            self.assertIn(first[1], ("0", "0TH2.BIN"))
            seen = [r[1] for r in self.records(self.t, *d)][:40]     # the game's GFS table (GFS_Init, 0x0600A102)
            self.assertEqual([n for n in self.retail if n not in seen], [])

    def test_cdda1_names_the_audio_track(self):
        lba = next(r[2] for r in self.records(self.t, *self.root) if r[1] == "CDDA1")
        self.assertEqual(lba, len(self.t.data) // 2352 + 150)

    def test_audio_track_untouched(self):
        src = Path(os.environ["OASIS_CUE"]).resolve()
        sys.path.insert(0, str(REPO))
        from mkdisc import parse_cue
        a = (src.parent / parse_cue(src)[1]).read_bytes()
        b = (self.cue.parent / self.files[1]).read_bytes()
        self.assertEqual(hashlib.md5(a).hexdigest(), hashlib.md5(b).hexdigest())

    def test_the_helper_takes_it(self):
        r = sb.read_disc(str(self.cue))
        self.assertEqual(r[1], "THE LEGEND OF OASIS")
        self.assertEqual(sb.game_seats(r[1], r[0])[:3], (2, sb.K_LOCKSTEP, 2))


if __name__ == "__main__":
    unittest.main()
