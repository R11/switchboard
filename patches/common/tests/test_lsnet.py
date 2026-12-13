#!/usr/bin/env python3
"""patches/common/lsnet.h, the hooks' shared transport, built for the host and fed what the helper's own encoders
(helper/sbhelper.py ls_down, ls_span, ls_rate, ls_reset, ls_pad_reset) send; its packets read back with LsUpParser.

  /usr/bin/python3 -m unittest -v test_lsnet      (from patches/common/tests; needs a host cc)"""

import importlib.util
import os
import random
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("LSNET_REPO") or os.path.dirname(os.path.dirname(os.path.dirname(HERE)))   # prove_fail.py
_spec = importlib.util.spec_from_file_location("sbhelper", os.path.join(REPO, "helper", "sbhelper.py"))
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

# (seats the build allows, bytes per pad): the six hooks' builds; the 1-byte one sends LS_PAD_SYNC itself (Bomberman)
BUILDS = ((10, 1), (2, 2), (4, 2), (6, 2), (7, 2))


class Hook:
    """One host build of lsnet.h; run() feeds it commands (see lsnet_host.c)."""
    _exe = {}

    def __init__(self, tmp, seats_max, width, drop=False, safe=False, read2=False, probe=False):
        key = (tmp, seats_max, width, int(drop), int(safe), int(read2), int(probe))
        if key not in Hook._exe:
            exe = os.path.join(tmp, "lsnet-%d-%d-%d-%d-%d-%d" % key[1:])
            subprocess.check_call([shutil.which("cc"), "-std=c99", "-Wall", "-Wextra", "-Werror",
                                   "-DLS_SEATS=%d" % seats_max, "-DLS_PADW=%d" % width, "-o", exe] +
                                  ["-DLS_SENDS_SYNC"] * (width == 1) + ["-DLS_DROP_RESETS"] * drop +
                                  ["-DLS_PARTS", "-DLS_FREEZE"] * safe + ["-DLS_READ2"] * read2 +
                                  ["-DLS_LAG_PROBE", "-DLS_EARLY_WAIT", "-DLS_PARTS"] * probe +
                                  [os.path.join(HERE, "lsnet_host.c")])
            Hook._exe[key] = exe
        self.exe, self.width = Hook._exe[key], width

    def run(self, seats, cmds):
        out = subprocess.run([self.exe], input="seats %d\n%s\n" % (seats, "\n".join(cmds)), stdout=subprocess.PIPE,
                             universal_newlines=True, check=True).stdout.split("\n")
        rows = [(int(l.split()[1]), bytes.fromhex(l.split()[2])) for l in out if l.startswith("B ")]
        self.marks = [(int(l.split()[1]), sum(1 for x in out[:i] if x.startswith("B "))) for i, l in enumerate(out)
                      if l.startswith("M ")]
        sent = [bytes.fromhex(l.split()[1]) for l in out if l.startswith("T ")]
        end = [int(x) for x in next(l for l in out if l.startswith("E ")).split()[1:]]
        return rows, sent, dict(zip(("rx_bad", "resets", "v2", "v3", "every", "seats", "in_wait", "after"), end))


def rx(data, chunk=16):
    """The bytes as the hook's reads take them, a 16-byte FIFO read at a time, each followed by the runs it let play."""
    return [c for i in range(0, len(data), chunk) for c in ("rx " + data[i:i + chunk].hex(), "take")]


def stream(rows, width, start=0):
    """Rows as the helper sends them: a bundle, or a span when a row repeats the one before."""
    seats = len(rows[0]) // width
    prev, out = bytes(seats * width), b""
    for f, row in enumerate(rows, start):
        out += sb.ls_pad_reset(sb.ls_span(f, 1) if row == prev and f else sb.ls_down(f, prev, row, width))
        prev = row
    return out


def random_rows(rng, seats, width, n):
    rows, row = [], bytearray(seats * width)
    for _ in range(n):
        for s in range(seats):
            if rng.random() < 0.3:
                row[s * width:(s + 1) * width] = rng.getrandbits(8 * width).to_bytes(width, "big")
        rows.append(bytes(row))
    return rows


class Transport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def hook(self, seats_max, width, drop=False):
        return Hook(self.tmp, seats_max, width, drop)

    def test_bundles_for_2_4_6_7_and_10_seats_come_out_as_sent(self):
        rng = random.Random(1)
        for seats_max, width in BUILDS:
            for seats in sorted({2, seats_max} | ({9, 10} if seats_max == 10 else set())):
                with self.subTest(seats=seats, build=(seats_max, width)):
                    rows = random_rows(rng, seats, width, 200)
                    data = stream(rows, width)
                    got, _, st = self.hook(seats_max, width).run(seats, rx(data))
                    self.assertEqual(got, list(enumerate(rows)))
                    self.assertEqual(st["rx_bad"], 0)
                    want = [r for _, r in sb.LsDownParser(seats, width).feed(data)]
                    self.assertEqual([r for _, r in got], want)     # the helper's model of the receiver agrees

    def test_past_8_seats_the_second_mask_byte_carries_seats_9_and_10(self):
        prev, row = bytes(10), bytes(8) + b"\x11\x22"
        data = sb.ls_down(0, prev, row, 1)
        self.assertEqual(data[2:4], b"\x00\x03")
        got, _, st = self.hook(10, 1).run(10, rx(data))
        self.assertEqual(got, [(0, row)])

    def test_a_mask_bit_past_the_room_is_refused(self):
        for seats_max, width, seats, bad_seat in ((7, 2, 4, 5), (10, 1, 9, 9), (2, 2, 1, 1)):
            with self.subTest(seats=seats, bad=bad_seat):
                prev = bytes((bad_seat + 1) * width)
                row = bytes(bad_seat * width) + b"\x01" * width
                bad = sb.ls_down(0, prev, row, width)      # a mask for bad_seat + 1 seats, sent to a smaller room
                good = sb.ls_down(0, bytes(seats * width), bytes(seats * width - 1) + b"\x05", width)
                got, _, st = self.hook(seats_max, width).run(seats, rx(bad + good))
                self.assertEqual(st["rx_bad"], 1)
                self.assertEqual(got, [(0, bytes(seats * width - 1) + b"\x05")])

    def test_spans_repeat_the_last_bundle_and_a_span_of_0_is_v2(self):
        row = b"\x12\x34\x56\x78"
        data = sb.ls_down(0, bytes(4), row, 2) + sb.ls_span(1, 5) + sb.ls_span(6, 0)
        got, _, st = self.hook(2, 2).run(2, rx(data))
        self.assertEqual(got, [(f, row) for f in range(6)])
        self.assertEqual((st["v2"], st["v3"]), (1, 0))

    def test_a_rate_is_v3_and_every_run_only_at_1(self):
        for runs, every in ((1, 1), (sb.LS_UPK, 0)):
            _, _, st = self.hook(7, 2).run(3, rx(sb.ls_rate(0, runs)))
            self.assertEqual((st["v2"], st["v3"], st["every"]), (1, 1, every))

    def test_reset_marker_resets_once(self):
        _, _, st = self.hook(4, 2).run(4, rx(sb.ls_reset()))
        self.assertEqual(st["resets"], 1)
        _, _, st = self.hook(4, 2).run(4, rx(sb.ls_reset()[:3] + b"\x00"))
        self.assertEqual(st["resets"], 0)

    def test_a_skipped_packet_ending_A9_and_its_padding_do_not_cost_the_next_bundle(self):
        """The hook skips a packet (not its frame) whose check byte is A9."""
        for seats_max, width, seats in ((7, 2, 7), (10, 1, 10), (2, 2, 2)):
            with self.subTest(seats=seats):
                pad = next(p for p in range(1 << (8 * width))
                           if sb.ls_down(5, bytes(seats * width), p.to_bytes(width, "big") + bytes((seats - 1) * width),
                                         width)[-1] == sb.LS_RESET)
                skipped = sb.ls_pad_reset(sb.ls_down(5, bytes(seats * width),
                                                     pad.to_bytes(width, "big") + bytes((seats - 1) * width), width))
                self.assertEqual(skipped[-2:], b"\xa9\x00")
                row = b"\x01" * (seats * width)
                data = skipped + sb.ls_down(0, bytes(seats * width), row, width)
                got, _, st = self.hook(seats_max, width).run(seats, rx(data))
                self.assertEqual((got, st["resets"]), ([(0, row)], 0))

    def fields(self, data, per_field, reads, fifo=16):
        """The commands for a 14400 line handing the hook per_field bytes a field, read `reads` times a field (the
        second, -DLS_READ2's ls_read2(), half a field before the step's): more than `fifo` bytes since the last read
        overrun the FIFO (the rest of them are lost), and the step plays every run whose bundle is in."""
        cmds, i, f = [], 0, 0
        while i < len(data):
            for k in range(reads):
                n = per_field // reads
                got, i = data[i:i + n], i + n
                kind = "r2" if k < reads - 1 else "rx"
                cmds.append(("ov " + got[:fifo].hex()) if len(got) > fifo else ("%s %s" % (kind, got.hex())))
            cmds += ["take", "mark %d" % f]
            f += 1
        return cmds

    def test_with_two_reads_every_runs_bundle_is_played_at_the_same_run_as_with_one(self):
        """#20 B1 point 5 (R11 15:13Z): the second read only fills the queue sooner; a run's bundle is played at the
        same step either way, so it adds no frame of lag."""
        rng = random.Random(7)
        for seats_max, width in BUILDS:
            with self.subTest(build=(seats_max, width)):
                rows = random_rows(rng, seats_max, width, 300)
                data = stream(rows, width)
                one = Hook(self.tmp, seats_max, width)
                two = Hook(self.tmp, seats_max, width, read2=True)
                got1, _, st1 = one.run(seats_max, self.fields(data, 16, 1))
                got2, _, st2 = two.run(seats_max, self.fields(data, 16, 2))
                self.assertEqual(got2, got1)
                self.assertEqual(got1, list(enumerate(rows)))
                self.assertEqual(two.marks, one.marks)      # each run in the same field
                self.assertEqual((st1["rx_bad"], st2["rx_bad"]), (0, 0))

    def test_24_bytes_a_field_overrun_one_read_and_not_two(self):
        """A 14400 line hands the hook 24 bytes a field: read once, the 16-byte FIFO overruns (the helper's window
        holds it to 16 in 1.5 fields); read twice, 12 at a time, never."""
        rng = random.Random(8)
        rows = random_rows(rng, 10, 1, 400)
        data = stream(rows, 1)
        got1, _, st1 = Hook(self.tmp, 10, 1).run(10, self.fields(data, 24, 1))
        got2, _, st2 = Hook(self.tmp, 10, 1, read2=True).run(10, self.fields(data, 24, 2))
        self.assertGreater(st1["rx_bad"] + len(rows) - len(got1), 0)
        self.assertEqual((got2, st2["rx_bad"]), (list(enumerate(rows)), 0))

    def test_the_second_read_never_runs_inside_the_main_contexts_read(self):
        """ls_read2() from an interrupt that lands inside ls_rx() reads nothing (the parser is the main context's
        then); the next read takes the bytes."""
        data = sb.ls_down(0, bytes(2), b"", 1)
        h = Hook(self.tmp, 2, 1, read2=True)
        got, _, st = h.run(2, ["busy " + data.hex(), "take", "mark 0", "read", "take", "mark 1"])
        self.assertEqual(got, [(0, b"")])
        self.assertEqual(h.marks, [(0, 0), (1, 1)])         # nothing read in the busy call; the next read takes it

    def test_a_bundle_over_16_bytes_across_two_reads_at_every_split(self):
        prev, row = bytes(14), bytes(range(1, 15))     # seven changed two-byte pads: 19 bytes
        data = sb.ls_down(0, prev, row, 2) + sb.ls_span(1, 1)
        self.assertGreater(len(data), 16)
        for cut in range(1, len(data)):
            with self.subTest(cut=cut):
                got, _, st = self.hook(7, 2).run(7, ["rx " + data[:cut].hex(), "rx " + data[cut:].hex(), "take"])
                self.assertEqual(got, [(0, row), (1, row)])

    def test_a_packet_across_an_overrun_is_dropped_even_when_its_check_collides(self):
        """The overrun cuts a bundle after a pad's first byte; the next span's A7 and frame byte would read as that pad's
        low byte and a matching check."""
        z = bytes(14)
        x = next(x for x in range(256) if sb.ls_chk(bytes([3, 0x40, x, 0xA7])) == 4)
        row = z[:12] + bytes([x, 0])
        cut = sb.ls_down(3, z, row, 2)
        fifo = sb.ls_down(0, z, z, 2) + sb.ls_span(1, 1) + sb.ls_span(2, 1) + cut[:4]
        self.assertEqual(len(fifo), 16)                 # an overrun means a full FIFO: the bytes lost came after these
        after = sb.ls_span(4, 1)
        got, _, st = self.hook(7, 2).run(7, ["ov " + fifo.hex(), "rx " + after.hex(), "take"])
        self.assertEqual((got, st["rx_bad"]), ([], 1))   # the FIFO's bytes went with the gap: the helper goes back
        got, _, st = self.hook(7, 2).run(7, ["ov " + fifo.hex(), "rx " + after.hex(), "take",
                                             "rx " + (fifo[:12] + cut + after).hex(), "take"])
        self.assertEqual(got, [(0, z), (1, z), (2, z), (3, row), (4, row)])

    def test_a_bad_check_is_counted_and_the_resent_bundle_taken(self):
        good = sb.ls_down(0, bytes(4), b"\x00\x10\x00\x20", 2)
        bad = good[:-1] + bytes([good[-1] ^ 1])
        got, _, st = self.hook(2, 2).run(2, rx(bad + good))
        self.assertEqual((got, st["rx_bad"]), ([(0, b"\x00\x10\x00\x20")], 1))

    def test_packets_up_read_back_as_sent(self):
        for width, (v2, v3) in ((1, (0, 0)), (1, (1, 1)), (2, (0, 0)), (2, (1, 0)), (2, (1, 1))):
            with self.subTest(width=width, v=(v2, v3)):
                pad = 0xC3 if width == 1 else 0xBEE8
                _, sent, _ = self.hook(10 if width == 1 else 7, width).run(2, ["v %d %d 0" % (v2, v3),
                                                                               "up %x c0" % pad])
                p = sb.LsUpParser(width)
                self.assertEqual(p.feed(sent[0]), [(0, pad, 0xC0, (sb.LS_LEAD_NONE | sb.LS_LEAD_RESET) if v3 else None)])
                self.assertEqual((p.bad, sent[0][0]), (0, (sb.LS_UPSYNC3, sb.LS_UPSYNC2, sb.SYNC)[(not v3) + (not v2)]))

    def test_v2_sends_a_changed_pad_and_an_unchanged_one_every_upk_runs(self):
        cmds = ["rx " + (sb.ls_down(0, bytes(4), bytes(4), 2) + sb.ls_span(1, 30)).hex(), "v 1 1 0"]
        pads = [0x1000] * 7 + [0x2000] * 7
        _, sent, _ = self.hook(2, 2).run(2, cmds + ["pad %x" % p for p in pads])
        runs = [p[0][0] for p in (sb.LsUpParser(2).feed(s) for s in sent)]
        self.assertEqual(runs, [0, 5, 7, 10])                 # run 0, every LS_UPK, the change at run 7
        _, sent, _ = self.hook(2, 2).run(2, cmds[:1] + ["v 1 1 1"] + ["pad %x" % p for p in pads])
        self.assertEqual(len(sent), len(pads))                # a rate of 1: every run

    def test_a_start_a_b_c_press_says_leaving_in_lead_and_nothing_else_does(self):
        cases = {1: ((0x0F, 1), (0xCF, 1), (0x07, 0), (0x0E, 0), (0x00, 0), (0xFF, 0)),     # FF: Bomberman's sync pad
                 2: ((0x0F00, 1), (0xCFF8, 1), (0x0700, 0), (0x0E00, 0), (0xF0F8, 0))}
        for width, pads in cases.items():
            for pad, leaving in pads:
                with self.subTest(width=width, pad=hex(pad)):
                    _, sent, _ = self.hook(10 if width == 1 else 2, width).run(2, ["v 1 1 0", "up %x 0" % pad])
                    (got,) = sb.LsUpParser(width).feed(sent[0])
                    self.assertEqual(got[1], pad)                       # the pad itself goes up: the helper idles it
                    self.assertEqual(bool(got[3] & sb.LS_LEAD_LEAVE), bool(leaving))

    def test_a_call_lost_in_a_wait_ends_the_session_and_with_ls_drop_resets_resets_the_console(self):
        """The carrier lost while the hook waits for a bundle: S.seats 0 (the hook plays on as the stock disc); with
        LS_DROP_RESETS (Bomberman's build) SMPC SYSRES first, as on the helper's RESET. A bundle already in is taken
        before the carrier is looked at."""
        first = "rx " + sb.ls_down(0, bytes(10), bytes(10), 1).hex()
        for drop, resets in ((False, 0), (True, 1)):
            with self.subTest(drop=drop):
                _, _, st = self.hook(10, 1, drop).run(10, [first, "take", "dcd 0", "wait"])
                self.assertEqual((st["resets"], st["seats"]), (resets, 0))
                _, _, st = self.hook(10, 1, drop).run(10, [first, "dcd 0", "wait"])
                self.assertEqual((st["resets"], st["seats"]), (0, 10))

    def test_with_ls_drop_resets_the_carrier_must_read_low_twice_in_a_row_before_the_reset(self):
        """A carrier low on one read, then the bundle: Bomberman's build plays on (no reset, every seat kept), also
        with two lows that are not in a row; low on two reads in a row: the reset. Without LS_DROP_RESETS the one low
        read ends the session as before."""
        first = "rx " + sb.ls_down(0, bytes(10), bytes(10), 1).hex()
        second = sb.ls_down(1, bytes(10), bytes(10), 1).hex()
        for drop, dcd, want in ((True, "0", (0, 10, 1)), (True, "010", (0, 10, 1)), (True, "00", (1, 0, 0)),
                                (True, "1100", (1, 0, 0)), (False, "0", (0, 0, 0))):
            with self.subTest(drop=drop, dcd=dcd):
                rows, _, st = self.hook(10, 1, drop).run(10, [first, "take", "dcdseq %s %s" % (dcd, second),
                                                              "wait", "take"])
                self.assertEqual((st["resets"], st["seats"], len(rows) - 1), want)



def fold(v):
    v ^= v >> 16
    v ^= v >> 8
    return (v ^ v >> 6) & 0x3F


class Safeguards(unittest.TestCase):
    """LS_PARTS: the check at run & 3 == 0 is part (run >> 2) & 3 and a wait's packets say so; LS_FREEZE: ls_waiting()
    holds inside ls_wait only."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    PARTS = (None, 0x02, 0x12345678, 0x13)

    def checks(self, safe):
        h = Hook(self.tmp, 2, 2, safe=safe)
        rows = [bytes(4)] * 17
        cmds = ["part %d %x" % (p, v) for p, v in enumerate(self.PARTS) if v is not None] * safe
        data = stream(rows, 2)
        cmds += ["v 1 1 1"] + ["rx " + data[i:i + 16].hex() for i in range(0, len(data), 16)] + ["pad 0000"] * 17
        _, sent, _ = h.run(2, cmds)
        p = sb.LsUpParser(2)
        return dict((run, info & 0x3F) for run, _, info, _ in p.feed(b"".join(sent))
                    if info & sb.LS_VALID and run % 4 == 0)

    def test_the_check_comes_in_parts_by_run(self):
        self.assertEqual(self.checks(True), {0: 0x2A, 4: 0x02, 8: fold(0x12345678), 12: 0x13, 16: 0x2A})
        self.assertEqual(self.checks(False), dict((r, 0x2A) for r in range(0, 17, 4)))

    def waits(self, safe):
        h = Hook(self.tmp, 2, 2, safe=safe)
        bundle = sb.ls_down(0, bytes(4), bytes(4), 2)
        _, sent, _ = h.run(2, ["v 1 1 0", "dcd 0", "wait", "dcd 1", "rx " + bundle.hex(), "wait"])
        return [info for _, _, info, _ in sb.LsUpParser(2).feed(b"".join(sent))]

    def test_a_waits_packets_say_parts_only_with_ls_parts(self):
        """The first wait sees the carrier lost; the second has its bundle in (a v2 hook then says the wait ended)."""
        self.assertEqual(self.waits(True), [sb.LS_STALL | sb.LS_CAP_PARTS] * 2 + [sb.LS_CAP_PARTS])
        self.assertEqual(self.waits(False), [sb.LS_STALL] * 2 + [0])

    def test_a_waits_packets_say_read2_only_once_a_second_read_has_run(self):
        """LS_READ2 with its interrupt never run (a vector the game left masked) keeps the helper's full window."""
        h = Hook(self.tmp, 2, 2, read2=True)
        b0, b1 = sb.ls_down(0, bytes(4), bytes(4), 2), sb.ls_down(1, bytes(4), bytes(4), 2)
        _, sent, _ = h.run(2, ["v 1 1 0", "rx " + b0.hex(), "wait", "take", "r2 " + b1.hex(), "wait"])
        infos = [info for _, _, info, _ in sb.LsUpParser(2).feed(b"".join(sent))]
        self.assertEqual(infos, [sb.LS_STALL, 0, sb.LS_STALL | sb.LS_CAP_READ2, sb.LS_CAP_READ2])

    def test_ls_waiting_holds_inside_the_wait_only(self):
        h = Hook(self.tmp, 2, 2, safe=True)
        _, _, end = h.run(2, ["v 1 1 0", "dcd 0", "wait"])
        self.assertEqual((end["in_wait"], end["after"]), (1, 0))
        _, _, end = h.run(2, ["v 1 1 0", "dcdseq 1110 00", "wait"])
        self.assertEqual((end["in_wait"], end["after"]), (4, 0))

    def test_a_hold_keeps_its_run_says_waiting_and_leaves_the_uart_alone(self):
        """ls_hold (a watcher's step released before its own load is done): done() asked until it says yes, waiting
        said at every ask and not after, no UART access, and the run's bundle is still the next one played."""
        h = Hook(self.tmp, 2, 2, safe=True)
        rows = [bytes([0xFF] * 4), bytes([0x12, 0x34, 0, 0])]
        for n in (1, 5):
            with self.subTest(asks=n):
                out = subprocess.run([h.exe], input="seats 2\nv 1 1 0\n%s\nhold %d\ntake\n" % (
                    "\n".join(rx(stream(rows, 2))[::2]), n), stdout=subprocess.PIPE, universal_newlines=True,
                    check=True).stdout.split("\n")
                hold = [int(x) for x in next(l for l in out if l.startswith("H ")).split()[1:]]
                self.assertEqual(hold, [n, n, 0, 0, 2])
                self.assertEqual([l for l in out if l.startswith("B ")], ["B 0 ffffffff", "B 1 12340000"])
                self.assertEqual(next(l for l in out if l.startswith("E ")).split()[-1], "0")


class LagProbe(unittest.TestCase):
    """PROBE=1 with LS_EARLY_WAIT (Bomberman): the probe's age must go up even when every run waits in its pad read."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_run_waited_in_the_pad_read_still_reports_the_probe(self):
        cmds, prev = ["v 1 1 0"], bytes(2)
        for r in range(24):
            row = bytes(2)
            cmds += ["probe 1" if r == 3 else "probe 0" if r == 0 else "",
                     "rx " + sb.ls_down(r, prev, row, 1).hex(), "wait", "pad 00"]
            prev = row
        _, sent, _ = Hook(self.tmp, 10, 1, probe=True).run(2, cmds)
        got = [(fr8, info) for fr8, _, info, _ in sb.LsUpParser(1).feed(b"".join(sent))]
        ages = [(fr8, info & 0x3F) for fr8, info in got if info & sb.LS_VALID and fr8 % 8 == 6]
        self.assertTrue(any(info & sb.LS_CAP_PROBE for _, info in got))
        self.assertEqual(ages, [(6, 3), (14, 11), (22, 19)])

class TransportSlot(unittest.TestCase):
    """LS_PADW LS_TRANSPORT (WarCraft II's library): a 12-byte slot of the game's own bytes per seat, never a pad. The
    helper never sends a seat its own slot (it stays as it was), so a 2-seat bundle is one FIFO window; a watcher gets
    both. The leave is the hook's LS_LEAVE_OF, no hash goes up, and up packets (17 bytes) queue for the FIFO."""
    W = 12
    setUpClass, tearDownClass, hook = (Transport.__dict__[k] for k in ("setUpClass", "tearDownClass", "hook"))

    def slot(self, k, seat=0):
        return bytes([0x0F | (k << 4 & 0xF0), 0xFF, 0xF0 | seat, k & 0xFF, 0x0F, 0xE0 | k & 0x1F, 0x41, 1, 2, 3,
                      k & 0xFF, 0xFF ^ seat])

    def test_bundles_come_out_as_sent_for_a_seat_and_a_watcher(self):
        rng = random.Random(7)
        for own in (0, 1, None):
            with self.subTest(own=own):
                rows = random_rows(rng, 2, self.W, 200)
                if own is not None:
                    rows = [r[:own * self.W] + bytes(self.W) + r[(own + 1) * self.W:] for r in rows]
                data = stream(rows, self.W)
                got, _, st = self.hook(2, self.W).run(2, rx(data))
                self.assertEqual((got, st["rx_bad"]), (list(enumerate(rows)), 0))
                self.assertEqual([r for _, r in got], [r for _, r in sb.LsDownParser(2, self.W).feed(data)])
                if own is not None:
                    self.assertLessEqual(max(len(sb.ls_down(f, a, b, self.W)) for f, (a, b) in
                                             enumerate(zip([bytes(24)] + rows, rows))), 16)

    def test_a_slot_cut_by_an_overrun_does_not_shift_the_next_bundle(self):
        """Half a slot read, then an overrun: the next bundle's slots start at their first byte."""
        row = self.slot(3) + self.slot(4, 1)
        data = sb.ls_down(0, bytes(24), row, self.W)
        got, _, st = self.hook(2, self.W).run(2, ["rx " + data[:9].hex(), "ov 00", "rx 00", "rx " + data.hex(), "take"])
        self.assertEqual((got, st["rx_bad"]), ([(0, row)], 1))

    def test_up_packets_read_back_and_the_17th_byte_waits_for_the_next_window(self):
        for v2, v3 in ((0, 0), (1, 0), (1, 1)):
            with self.subTest(v=(v2, v3)):
                slot = self.slot(9)
                _, sent, _ = self.hook(2, self.W).run(2, ["v %d %d 0" % (v2, v3), "up %s c0" % slot.hex(), "tx"])
                pkt = b"".join(sent)
                self.assertEqual(len(pkt), 17 if v3 else 16)
                self.assertEqual(len(sent[0]), 16)              # one FIFO window, then the rest
                (got,) = sb.LsUpParser(self.W).feed(pkt)
                self.assertEqual(got, (0, int.from_bytes(slot, "big"), 0xC0,
                                       (sb.LS_LEAD_NONE | sb.LS_LEAD_RESET) if v3 else None))

    def test_the_leave_is_the_hooks_own_and_never_the_slots_bytes(self):
        for leave in (0, 1):
            with self.subTest(leave=leave):
                _, sent, _ = self.hook(2, self.W).run(2, ["v 1 1 0", "leave %d" % leave,
                                                          "up %s 0" % (bytes([0x0F, 0x0F]) * 6).hex(), "tx"])
                (got,) = sb.LsUpParser(self.W).feed(b"".join(sent))
                self.assertEqual(bool(got[3] & sb.LS_LEAD_LEAVE), bool(leave))

    def test_no_hash_goes_up_and_an_unchanged_slot_only_every_upk_runs(self):
        a, b = self.slot(1), self.slot(1)[:10] + bytes([0x77, 0x01])     # b differs from a in its last word
        cmds = ["rx " + (sb.ls_down(0, bytes(24), bytes(24), self.W) + sb.ls_span(1, 30)).hex(), "v 1 0 0"]
        _, sent, _ = self.hook(2, self.W).run(2, cmds + ["pad %s" % s.hex() for s in [a] * 7 + [b] * 7])
        pkts = sb.LsUpParser(self.W).feed(b"".join(sent))
        self.assertEqual([p[0] for p in pkts], [0, 5, 7, 10])
        self.assertEqual([p[2] & sb.LS_VALID for p in pkts], [0, sb.LS_VALID, sb.LS_VALID, sb.LS_VALID])
        self.assertEqual([p[1] for p in pkts], [int.from_bytes(x, "big") for x in (a, a, b, b)])


class Sysres(unittest.TestCase):
    """ls_sysres (sysres_host.c): with Aether's guard installed (0x0600026C = 0x060003C0) HIRQ DCHG is cleared and the
    console jumps to the guard; otherwise, or with LS_NO_GUARD, SMPC SYSRES as Aether's igrstub sends it: a continuing
    INTBACK broken first (SR bit 5: IREG0 = 0x40), the command 6 HBLANK-IN edges after a fresh V-BLANK-IN (300 us,
    SMPC manual p.28), and again every frame until the console resets. LS_SYSRES_SHORT (Bomberman) keeps one SYSRES."""

    SF, SR = "r8 20100063", "r8 20100061"
    SEND = ["w8 20100063 01", "w8 2010001f 0d"]
    OLD = [SF] * 3 + SEND
    GUARD = ["r32 0600026c", "w16 25890008 ffdf", "jmp 060003c0"]
    BUILDS = ("", "-DLS_NO_GUARD", "-DLS_IGR_DIAG", "-DLS_SYSRES_SHORT")

    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = {}
        for flag in cls.BUILDS:
            exe = os.path.join(cls.tmp, "sysres" + flag)
            flags = ["-DLS_NO_GUARD", flag] if flag == "-DLS_SYSRES_SHORT" else [flag] * bool(flag)
            subprocess.check_call([shutil.which("cc"), "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-o", exe] +
                                  flags + [os.path.join(HERE, "sysres_host.c")])
            cls.exe[flag] = exe

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def lines(self, word, flag="", home="sealed", ignored=0, sr=0, line=0, stuck=False):
        out = subprocess.run([self.exe[flag], "%08x" % word, home, str(ignored), "%x" % sr, str(line)] +
                             ["stuck"] * stuck, stdout=subprocess.PIPE, universal_newlines=True, timeout=20,
                             check=True).stdout
        return out.strip().split("\n")

    @classmethod
    def sysres(cls, tries=1, intback=False):
        """The accesses of `tries` SYSRES commands, the console resetting on the last ("at" lines left out)."""
        out = [cls.SF] * 3 + [cls.SR] + (["w8 20100001 40"] + [cls.SF] * 4) * intback + cls.SEND
        return out + ([cls.SF] * 4 + [cls.SR] + cls.SEND) * (tries - 1)

    def split(self, out):
        """(the accesses, [(frame, HBLANK-IN edges since its V-BLANK-IN)] at each command); each command in V-BLANK."""
        at = [tuple(int(x) for x in l.split()[1:]) for l in out if l.startswith("at ")]
        for frame, hbl in at:
            self.assertGreaterEqual(hbl, 6, at)                 # >= 300 us after V-BLANK-IN
            self.assertLess(hbl, 263 - 224, at)                 # still in that V-BLANK
        return [l for l in out if not l.startswith("at ")], at

    def diag(self, word, home="sealed"):
        """(the report's bytes, the accesses after it) of an LS_IGR_DIAG build."""
        out = self.lines(word, "-DLS_IGR_DIAG", home)
        self.assertEqual(out[:2], ["mask", "r32 0600026c"])
        tx = [l for l in out[2:] if l.startswith("tx ")]
        self.assertEqual(out[2:2 + len(tx)], tx)
        return bytes(int(l[3:], 16) for l in tx), out[2 + len(tx):]

    def test_the_guard_installed_clears_dchg_then_jumps_to_it(self):
        self.assertEqual(self.lines(0x060003C0), ["mask", "r32 0600026c", "w16 25890008 ffdf", "jmp 060003c0"])

    def test_no_guard_is_sysres(self):
        for word in (0x00001A40, 0, 0x060003C4, 0x060003BF, 0xFFFFFFFF):     # a BIOS SYS_EXECDMP, nothing, near misses
            out, at = self.split(self.lines(word))
            self.assertEqual(out, ["mask", "r32 0600026c"] + self.sysres(), hex(word))
            self.assertEqual(at, [(0, 6)], hex(word))

    def test_ls_no_guard_never_looks_and_is_sysres(self):
        out, at = self.split(self.lines(0x060003C0, "-DLS_NO_GUARD"))
        self.assertEqual(out, ["mask"] + self.sysres())
        self.assertEqual(at, [(0, 6)])

    def test_sysres_waits_for_a_fresh_vblank_in(self):
        """Started in active display, a line before a V-BLANK (its SF and SR reads take that line), at its start, inside
        it or late in it: the next V-BLANK-IN."""
        for line, frame in ((0, 0), (222, 0), (224, 1), (230, 1), (258, 1), (262, 1)):
            for flag in ("", "-DLS_NO_GUARD"):
                _, at = self.split(self.lines(0, flag, line=line))
                self.assertEqual(at, [(frame, 6)], (line, flag))

    def test_a_continuing_intback_is_broken_first(self):
        for flag, head in (("", ["mask", "r32 0600026c"]), ("-DLS_NO_GUARD", ["mask"])):
            out, at = self.split(self.lines(0, flag, sr=0x20))
            self.assertEqual(out, head + self.sysres(intback=True), flag)
            self.assertEqual(at, [(0, 6)], flag)
            out, _ = self.split(self.lines(0, flag, sr=0xDF))           # every other SR bit: no break
            self.assertEqual(out, head + self.sysres(), flag)

    def test_sysres_again_every_frame_until_the_console_resets(self):
        for flag, head in (("", ["mask", "r32 0600026c"]), ("-DLS_NO_GUARD", ["mask"])):
            for ignored in (1, 2, 5):
                out, at = self.split(self.lines(0, flag, ignored=ignored))
                self.assertEqual(out, head + self.sysres(ignored + 1), (flag, ignored))
                self.assertEqual(at, [(f, 6) for f in range(ignored + 1)], (flag, ignored))

    def test_a_stuck_smpc_still_gets_the_command_each_try(self):
        out, at = self.split(self.lines(0, "-DLS_NO_GUARD", ignored=2, stuck=True))
        self.assertEqual(out, ["mask"] + (self.SEND) * 3)               # SF and SR reads are not printed when stuck
        self.assertEqual(len(at), 3)
        self.assertEqual(sorted(set(f for f, _ in at)), [f for f, _ in at])     # a later frame each time

    def test_sysres_short_is_the_old_single_sysres(self):
        """Bomberman's hook (no room): SF waited, SF = 1, COMREG = SYSRES once; no SR, no TVSTAT."""
        self.assertEqual(self.lines(0x060003C0, "-DLS_SYSRES_SHORT"), ["mask"] + self.OLD)
        self.assertEqual(self.lines(0, "-DLS_SYSRES_SHORT", sr=0x20, line=230), ["mask"] + self.OLD)

    def test_igr_diag_reports_the_guard_and_the_stub_then_leaves_as_before(self):
        last = (0xFFFFFFA5 - sum(0x2F00 * i + 0x4F22 for i in range(0x151))) & 0xFFFFFFFF
        cases = ((0x060003C0, "sealed", "060003C0 (guard)", "FFFFFFA5 (sealed)", self.GUARD),
                 (0x060003C0, "broken", "060003C0 (guard)", "000000A5 (BROKEN)", self.GUARD),
                 (0x00001A40, "sealed", "00001A40 (NOT the guard)", "FFFFFFA5 (sealed)", None))
        for word, home, g, s, rest in cases:
            line, after = self.diag(word, home)
            if rest is None:
                after, at = self.split(after)
                rest = ["r32 0600026c"] + self.sysres()
                self.assertEqual(at, [(0, 6)])
            self.assertEqual(after, rest, (word, home))
            self.assertEqual(sb.IgrDiag().feed(line), ["IGR diag: leave execdmp=%s stub sum=%s first=00004F22 last=%08X"
                                                       % (g, s, last)], (word, home))
            self.assertFalse(set(line) & {0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0x7D, 0x2B}, line)
            self.assertEqual(sb.LsUpParser(2).feed(line), [])
            self.assertEqual(sb.Decoder().feed(line), [])

    def test_igr_diag_off_sends_nothing(self):
        for flag in ("", "-DLS_NO_GUARD"):
            self.assertFalse([l for l in self.lines(0x060003C0, flag) if l.startswith("tx ")], flag)


if __name__ == "__main__":
    unittest.main()
