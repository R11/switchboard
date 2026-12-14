#!/usr/bin/env python3
"""The G5 hook's logic (g5_logic.h) against the helper's own encoders (helper/sbhelper.py) at 2-byte pads, the leave
through patches/common/lsnet.h, and the built hook and disc.

  /usr/bin/python3 -m unittest -v test_g5         (from patches/gungriffon-ii; needs a host cc)
  G5_CUE="G5.cue" G5_DISC="OUT/AetherOnlineGames/SBGG2/SBGG2.cue" /usr/bin/python3 -m unittest -v test_g5     (+ the disc)
  /usr/bin/python3 prove_fail.py                   (every mutation of the logic must fail its case)

host_test.c is built from g5_logic.h with the host cc and fed one script; every case's lines must match (a line's
expectation is text, or a check on the text). The wire itself is patches/common/tests/test_lsnet.py's. The layout
cases read build/ and the discs (skipped without G5_CUE, the G5 cue, and G5_DISC, the disc mkonline.py made from it)."""

import importlib.util
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("G5_REPO") or HERE.parent.parent)
_spec = importlib.util.spec_from_file_location("sbhelper", str(REPO / "helper" / "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

W = 2
N = 2
SRC = ("host_test.c", "g5_logic.h")
QUIT = 0x0F             # START A C B in a pad's first byte


def h(b):
    return bytes(b).hex()


def strip_quit(w):
    """A+B+C+Start taken out of a pad's first byte (a helper that strips it rather than idling the pad)."""
    return w & ~(QUIT << 8 * (W - 1)) if (w >> 8 * (W - 1)) & QUIT == QUIT else w


def bword(held):
    return held & 0xFFF8 | 2 << 1


def mword(on, ready):
    """on: the raw pad, active high."""
    return on & 0xFFF8 | 1 << 1 | ready


def hword(rnd, nonce):
    return (nonce & 0x780) << 5 | (nonce & 0x7F) << 4 | (rnd & 1) << 3 | 6


def cword(gen, k, nib):
    return (nib & 15) << 12 | (k & 63) << 5 | (gen & 3) << 3 | 7


def case_seats():
    """START's seed for this disc: 4C53 02 02 (two seats, 2-byte pads); anything else is no lockstep session."""
    return [("seats %x" % sb.ls_start_seed(2, 2), "2"), ("seats %x" % sb.ls_start_seed(2, 1), "0"),
            ("seats %x" % sb.ls_start_seed(3, 2), "0"), ("seats %x" % sb.ls_start_seed(1, 2), "0"),
            ("seats 0", "0"), ("seats 4c530204", "0")]


def case_words():
    """Battle: the held word, kind 2 in bits 2..1. Menu: the raw pad turned active high, kind 1, the ready flag in bit 0.
    The first byte is R L D U St A C B for both, so a helper sees A+B+C+Start."""
    out = []
    for held in (0, 0x8000, 0x0400, 0xFFFB, 0x0403):
        out.append(("bword %x" % held, "%04x" % bword(held)))
    for raw, r in ((0xFFFF, 0), (0xF0FF, 1), (0x7FFF, 0), (0x0007, 1)):
        out.append(("mword %x %d" % (raw, r), "%04x" % mword(~raw & 0xFFFF, r)))
    return out


def case_edges():
    """Every console turns a seat's slots into the game's words the same way: battle presses = held now and not in the
    seat's last battle row; menu presses and releases (active low, the unused low bits 7) against its last menu row;
    another kind is nothing down; each seat's history is its own."""
    out = [("ereset", "ok"),
           ("bslot 0 %x" % bword(0x8400), "8400 8400"), ("bslot 0 %x" % bword(0x8400), "8400 0000"),
           ("bslot 0 %x" % bword(0x0480), "0480 0080"), ("bslot 1 %x" % bword(0x0400), "0400 0400"),
           ("bslot 0 %x" % mword(0, 1), "0000 0000"), ("bslot 0 %x" % bword(0x0480), "0480 0480"),
           ("bslot 1 ffff", "0000 0000"), ("bslot 1 %x" % bword(0x0400), "0400 0400"),
           ("ereset", "ok"),
           ("mslot 0 %x" % mword(0x0800, 1), "f7ff ffff 1"), ("mslot 0 %x" % mword(0x0800, 1), "ffff ffff 1"),
           ("mslot 0 %x" % mword(0x0400, 0), "fbff f7ff 0"), ("mslot 1 %x" % mword(0x8000, 0), "7fff ffff 0"),
           ("mslot 0 %x" % bword(0x8000), "ffff fbff 0"), ("mslot 0 fffe", "ffff ffff 0"),
           ("mslot 1 %x" % hword(0, 5), "ffff 7fff 0")]
    return out


def case_kinds():
    """A slot of any other kind is idle: start-up zeros, the helper's sync and no-console marks, a hello, a config
    nibble, and the other pad kind (a bundle still in flight from the phase before)."""
    others_b = [0, 0xFFFF, 0xFFFE, mword(0x0F00, 1), hword(0, 0x123), cword(1, 5, 0xF)]
    others_m = [0, 0xFFFF, 0xFFFE, bword(0x8F00), hword(1, 0x7FF), cword(3, 32, 0)]
    out = [("ereset", "ok")]
    out += [("bslot 0 %x" % w, "0000 0000") for w in others_b]
    out += [("mslot 1 %x" % w, "ffff ffff 0") for w in others_m]
    out += [("kind %x" % w, str(k)) for w, k in ((bword(1), 2), (mword(0, 0), 1), (hword(1, 1), 3),
                                                  (cword(0, 0, 0), 3), (0, 0))]
    return out


def case_leave():
    """A+B+C+Start: with this console's raw pad holding St A C B, a pad word carries the four in its first byte, whatever
    the game's own words held; a helper that strips them leaves the game none of the four."""
    out = [("ereset", "ok")]
    for held in (0, 0x8000, 0x0F00):
        w = bword(held | 0x0F00)
        out.append(("bword %x 1" % held, "%04x" % w))
        out.append(("bslot 0 %x" % strip_quit(w), "%04x %04x" % (held & ~0x0F00, held & ~0x0F00 & 0xFFF8)))
        out.append(("bslot 0 0", "0000 0000"))
    for raw in (0xFFFF, 0x7FFF):
        out.append(("mword %x 0 1" % raw, "%04x" % mword((~raw & 0xFFFF) | 0x0F00, 0)))
    out.append(("bword 400 0", "%04x" % bword(0x0400)))
    return out


_LSNET = {}


def lsnet_host():
    """patches/common/tests/lsnet_host.c built as this hook builds lsnet.h (2 seats, 2-byte pads, LS_DROP_RESETS,
    LS_READ2)."""
    if "exe" not in _LSNET:
        tmp = tempfile.mkdtemp(prefix="g5-lsnet-")
        exe = os.path.join(tmp, "lsnet")
        subprocess.check_call([shutil.which("cc"), "-std=c99", "-DLS_SEATS=2", "-DLS_PADW=2", "-DLS_DROP_RESETS",
                               "-DLS_READ2", "-o", exe, str(HERE.parent / "common" / "tests" / "lsnet_host.c")])
        _LSNET["exe"] = exe
    return _LSNET["exe"]


def lead_ok(got):
    """got: host_test's word map. Every word the hook can send goes up through lsnet.h's ls_send (v3) and back through
    the helper's LsUpParser: LEAD bit 80 exactly on the words sent while the player holds A+B+C+Start."""
    if not got or len(got) != 0x10000 or "X" in got or got[0xFFFF] != "-" or got[0xFFFE] != "-":
        return False
    sent = [w for w in range(0x10000) if got[w] != "-"]
    if not any(got[w] == "1" for w in sent) or not any(got[w] == "0" for w in sent):
        return False
    cmds = ["seats 2", "v 1 1 0"] + ["up %04x 0" % w for w in sent]
    out = subprocess.run([lsnet_host()], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE, universal_newlines=True,
                         check=True).stdout.splitlines()
    pk = sb.LsUpParser(W).feed(b"".join(bytes.fromhex(l.split()[1]) for l in out if l.startswith("T ")))
    if len(pk) != len(sent):
        return False
    return all(p == w and lead is not None and bool(lead & sb.LS_LEAD_LEAVE) == (got[w] == "1")
               for (_, p, _, lead), w in zip(pk, sent))


lead_ok.__name__ = "LEAD 80 exactly when the player holds A+B+C+Start"


def case_lead():
    """lsnet.h's leave test ((pad & 0F00) == 0F00, LEAD 80) on every word this hook can send: battle words (any held
    word, the raw pad's four or not), menu words (any raw pad, ready, the four or not), every hello and config word and
    the old-run STALL's pad 0; none is the helper's FFFF or FFFE."""
    return [("words", lead_ok)]


def case_hash():
    """The check word's aux hash: every one of its 16 bits reaches the 6 the helper compares."""
    def py(v):
        v &= 0xFFFF
        return (v ^ v >> 6 ^ v >> 12) & 0x3F
    out = [("hash %x" % (1 << b), str(py(1 << b))) for b in range(16)]
    out += [("hash %x" % v, str(py(v))) for v in (0, 0xFFFF, 0x1234, 0xBEEF, 0x12345678)]
    assert all(py(1 << b) for b in range(16))
    return out


def case_hello():
    """One bundle during seat discovery: wait until both seats show the current round's hello; equal nonces go to the
    next round; else our nonce's seat is ours."""
    return [("hreset", "ok"), ("hset 0 111", "ok"),
            ("hrow 0 0", "0 0 0"), ("hrow %x 0" % hword(0, 0x111), "0 0 0"),
            ("hrow %x %x" % (hword(0, 0x111), hword(1, 0x222)), "0 0 0"),        # the other seat's round differs
            ("hrow %x %x" % (hword(0, 0x111), mword(0, 0)), "0 0 0"),
            ("hrow %x %x" % (hword(1, 0x111), hword(1, 0x222)), "0 0 0"),        # not our round
            ("hrow %x %x" % (hword(0, 0x555), hword(0, 0x555)), "1 1 0"),        # equal: next round
            ("hrow %x %x" % (hword(0, 0x111), hword(0, 0x222)), "0 1 0"),        # round 0 again: stale
            ("hset 1 222", "ok"),
            ("hrow %x %x" % (hword(1, 0x777), hword(1, 0x222)), "2 1 1"),
            ("hreset", "ok"), ("hset 0 7cd", "ok"),
            ("hrow %x %x" % (hword(0, 0x7CD), hword(0, 0x001)), "2 0 0"),
            ("hreset", "ok"), ("hset 0 7cd", "ok"),
            ("hrow %x %x" % (hword(0, 0x002), hword(0, 0x001)), "3 0 0"),
            ("hword 1 7ff", "%04x" % hword(1, 0x7FF)), ("nonce 0 0", lambda g: g and 0 < int(g, 16) < 0x800)]


def sim_ok(collide):
    def chk(got):
        p = (got or "").split()
        if len(p) != 6 or p[0] == "fail":
            return False
        return {p[0], p[1]} == {"0", "1"} and p[2] == p[3] and p[4] == p[5] and (p[4] == "1") == bool(collide)
    chk.__name__ = "seats 0/1 at one run" + (", one reroll" if collide else "")
    return chk


def case_simhello():
    """Two consoles through the relay model: both learn complementary seats at the same run, at delays 0..12, with a
    repeated bundle and a dropped (equal) pad frame, and after a forced equal first round. Identical entropy on both
    (a deterministic pair) can never decide: both give up at the same run."""
    out = []
    for d in range(13):
        for rep, drop in ((-1, -1), (3, -1), (-1, 5), (2, 9)):
            if drop >= 0 and d == 0:
                continue
            out.append(("simhello %d 1234 98765 %d %d 0" % (d, rep, drop), sim_ok(False)))
            out.append(("simhello %d 77 78 %d %d 1" % (d, rep, drop), sim_ok(True)))
    out.append(("simhello 4 555 555 -1 -1 0", lambda g: (g or "").startswith("fail rounds 8")))
    return out


def cfg_ok(streams):
    def chk(got):
        parts = (got or "").split(" | ")
        if len(parts) != streams:
            return False
        for s in parts:
            p = s.split()
            if len(p) != 4 or p[0] != p[2] or p[0] == "-1" or p[1] != "1" or p[3] != "1":
                return False
        return True
    chk.__name__ = "%d stream(s): both consoles end at one run with the other's bytes" % streams
    return chk


def case_cfg():
    """The config stream: one indexed nibble a run (the last repeating), the peer's nibbles by index, done when both
    seats' 64 nibbles have been seen; a word of an earlier stream (generation) or another kind is not taken."""
    mine = bytes(range(0x40, 0x40 + 32))
    nib = [(b >> 4, b & 15)[k & 1] for k, b in ((k, mine[k >> 1]) for k in range(64))]
    peer = bytes((0x91 + 7 * i) & 0xFF for i in range(32))
    pnib = [(b >> 4, b & 15)[k & 1] for k, b in ((k, peer[k >> 1]) for k in range(64))]
    out = [("cstart " + mine.hex(), "1")]
    out += [("cup", "%04x" % cword(1, k, nib[k])) for k in range(64)]
    out += [("cup", "%04x" % cword(1, 63, nib[63]))]
    out.append(("cstart " + mine.hex(), "2"))
    left = 128
    for k in range(64):
        left -= 2
        out.append(("crow %x %x 0" % (cword(2, k, nib[k]), cword(2, k, pnib[k])), "%d %d" % (left == 0, left)))
        if k == 10:
            out.append(("crow %x %x 0" % (cword(1, 11, 0), cword(2, 10, 5)), "0 %d" % left))   # old stream, repeat
            out.append(("crow %x %x 0" % (bword(0x8000), mword(0, 1)), "0 %d" % left))
    out.append(("cpeer", peer.hex()))
    return out


def case_simcfg():
    """Two consoles stream their tables through the relay model at delays 0..12 (a repeated bundle, a dropped equal
    frame), and two streams back to back with no runs between (the second must not take the first's nibbles)."""
    out = []
    for d in range(13):
        for rep, drop in ((-1, -1), (4, -1), (-1, 3), (6, 20)):
            if drop >= 0 and d == 0:
                continue
            out.append(("simcfg %d %d %d 1 %d" % (d, rep, drop, d + 2), cfg_ok(1)))
            out.append(("simcfg %d %d %d 2 0" % (d, rep, drop), cfg_ok(2)))
    return out


CASES = {"seats": case_seats, "words": case_words, "edges": case_edges,
         "kinds": case_kinds, "leave": case_leave, "lead": case_lead, "hash": case_hash, "hello": case_hello, "simhello": case_simhello,
         "cfg": case_cfg, "simcfg": case_simcfg}

def plan():
    """Every case's (name, command, expectation), in order."""
    return [(name, cmd, exp) for name, fn in CASES.items() for cmd, exp in fn()]


def run_host(script, edits=None):
    """Builds host_test.c (with edits: {file: (old, new)}, each old text found once) and feeds it the script; returns
    its output lines, or None when a mutated build failed. The unedited build is -Werror and raises if it fails."""
    tmp = Path(tempfile.mkdtemp(prefix="g5-host-"))
    try:
        for f in SRC:
            text = (HERE / f).read_text()
            if edits and f in edits:
                old, new = edits[f]
                assert text.count(old) == 1, (f, old)
                text = text.replace(old, new)
            (tmp / f).write_text(text)
        flags = ["-w"] if edits else ["-Wall", "-Wextra", "-Werror"]
        cc = subprocess.run([shutil.which("cc"), "-std=c99", "-O1"] + flags +
                            ["-o", str(tmp / "t"), str(tmp / "host_test.c")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        if cc.returncode:
            if not edits:
                raise AssertionError("host_test.c does not build with -Werror:\n" + cc.stdout)
            return None
        return subprocess.run([str(tmp / "t")], input=script, stdout=subprocess.PIPE, universal_newlines=True,
                              check=True).stdout.splitlines()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def failures(lines, cases):
    """Case names whose lines differ from the expected ones (an expectation is text or a check on the text)."""
    bad = {}
    lines = lines or []
    for (case, cmd, exp), got in zip(cases, lines + [None] * (len(cases) - len(lines))):
        ok = exp(got) if callable(exp) else got == exp
        if not ok:
            bad.setdefault(case, (cmd[:60], getattr(exp, "__name__", exp), got))
    return bad


@unittest.skipUnless(shutil.which("cc"), "no host cc")
class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = plan()
        out = run_host("".join(cmd + "\n" for _, cmd, _ in cls.plan))
        cls.bad = failures(out, cls.plan)

    def check(self, name):
        self.assertNotIn(name, self.bad, self.bad.get(name))


for _name in CASES:
    setattr(Logic, "test_" + _name, lambda self, n=_name: self.check(n))


CUE, DISC = os.environ.get("G5_CUE"), os.environ.get("G5_DISC")
BUILD = HERE / "build"


def _mkg5():
    sys.path.insert(0, str(HERE))
    import mkg5
    return mkg5


@unittest.skipUnless((BUILD / "hook.sym").exists(), "needs build/")
class Shipped(unittest.TestCase):
    """build/hook.bin is the shipping build: a DIAG build (its fatal holds instead of resetting) has _g5_hold, and
    mkg5.py refuses it."""

    def test_no_diag(self):
        sym = _mkg5().symbols(BUILD / "hook.sym")
        self.assertNotIn("_g5_hold", sym, "build/ holds a DIAG build: make clean all before mkonline.py")


@unittest.skipUnless(CUE and DISC and (BUILD / "hook.sym").exists(),
                     "needs G5_CUE (the G5 cue), G5_DISC (the disc mkonline.py made) and build/")
class Layout(unittest.TestCase):
    """The built disc against G5: only /GAME2/0's sites and hook image, the soft resets and GAMEINFO's title changed;
    every site holds this hook's entry; the hook sits in G5's transport code and nothing kept points into it."""

    def test_sites_and_image(self):
        mk = _mkg5()
        self.assertEqual(mk.verify(mk.read_files(CUE), mk.read_files(DISC), (BUILD / "hook.bin").read_bytes(),
                                   mk.symbols(BUILD / "hook.sym")), [])


@unittest.skipUnless(CUE and (BUILD / "hook.sym").exists(), "needs G5_CUE and build/")
class Patcher(unittest.TestCase):
    def test_refuses_anything_but_g5(self):
        mkg5 = _mkg5()
        files = mkg5.read_files(CUE)
        hook = (BUILD / "hook.bin").read_bytes()
        sym = mkg5.symbols(BUILD / "hook.sym")
        new = mkg5.patch_files(files, hook, sym)
        self.assertEqual(mkg5.verify(files, new, hook, sym), [])
        with self.assertRaises(SystemExit):
            mkg5.patch_files(files, hook, dict(sym, _g5_hold=sym["_hook_start"]))
        self.assertNotEqual(mkg5.verify(files, dict(new, **{mkg5.ROBSYS: files[mkg5.ROBSYS]}), hook, sym), [])
        for site in mkg5.SITES[:3] + mkg5.SITES[-2:]:
            bad = dict(files)
            b = bytearray(bad["GAME2/0"])
            b[mkg5.file_off(site[0]) + 3] ^= 1
            bad["GAME2/0"] = bytes(b)
            with self.assertRaises(SystemExit):
                mkg5.patch_files(bad, hook, sym)
        for f, load, addr, _, _ in mkg5.HALFWORDS[2:]:
            bad = dict(files)
            b = bytearray(bad[f])
            b[addr - load + 1] ^= 1
            bad[f] = bytes(b)
            with self.assertRaises(SystemExit):
                mkg5.patch_files(bad, hook, sym)
        for f in mkg5.HW_FILES:
            self.assertNotEqual(mkg5.verify(files, dict(new, **{f: files[f]}), hook, sym), [], f)
        bad = dict(files)
        b = bytearray(bad["GAME2/0"])
        b[mkg5.IP_OFF + mkg5.CDWAIT - mkg5.IP_BASE + 5] ^= 1
        bad["GAME2/0"] = bytes(b)
        with self.assertRaises(SystemExit):
            mkg5.patch_files(bad, hook, sym)


if __name__ == "__main__":
    unittest.main()
