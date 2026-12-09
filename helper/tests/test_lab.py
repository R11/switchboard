#!/usr/bin/env python3
"""Lab mode (notes/lab-interface.md): helper/labwire.py's codec against the disc's linktest/lab*.c built for the host
(clab_main.c: a fake clock, UART and Satiator), message by message and probe by probe, and the SD record read back.
/usr/bin/python3 -m unittest -v test_lab"""

import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_e2e  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "helper"))
sb = test_e2e.sb
if os.environ.get("LABWIRE_UNDER_TEST"):               # prove_fail.py: a mutated labwire.py
    import importlib.util
    _spec = importlib.util.spec_from_file_location("labwire", os.environ["LABWIRE_UNDER_TEST"])
    lw = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(lw)
else:
    import labwire as lw  # noqa: E402
lw.sb = sb
LABC = os.environ.get("LABC_UNDER_TEST")          # prove_fail.py: one of linktest/lab*.c, mutated
SES = 0x1234ABCD
HS = lw.hstamp(123456789, 987654321)
FIELD = 3730


def head(pkt):
    got = sb.LtParser(lw.LAB_MIN).feed(pkt)
    assert len(got) == 1, got
    return got[0][1]


class Disc:
    exe = None

    @classmethod
    def build(cls, tmp):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        srcs = [os.path.join(REPO, "linktest", f) for f in ("lab.c", "labsd.c", "labprobe.c", "labseat.c", "labwire.c",
                                                            "lt.c")]
        if LABC:
            srcs = [LABC if os.path.basename(s) == os.path.basename(LABC) else s for s in srcs]
        cls.exe = os.path.join(tmp, "clab")
        san = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"] if sys.platform == "darwin" else []
        subprocess.check_call([cc, "-std=gnu99", "-Wall", "-Werror", "-Wno-unused-parameter", "-g", "-DLAB_HOST_TEST"] +
                              san + ["-I",
                               os.path.join(HERE, "stub"), "-I", REPO, "-I", os.path.join(REPO, "linktest"), "-o",
                               cls.exe, os.path.join(HERE, "clab_main.c"), os.path.join(REPO, "sbframe.c")] + srcs)

    def __init__(self, card=None):
        self.cmds = ["card %s" % card] if card else []

    def ctrl(self, pkt):
        self.cmds.append("ctrl " + head(pkt).hex())

    def do(self, *cmds):
        self.cmds += list(cmds)

    def run(self):
        """The whole script in one process (its state lives there); "mark NAME" splits what it sent."""
        out = subprocess.run([self.exe], input="\n".join(self.cmds) + "\n", stdout=subprocess.PIPE,
                             universal_newlines=True, check=True, timeout=120).stdout.split("\n")
        self.cmds = []
        self.lines = [(l.split(" ", 1) + [""])[:2] for l in out if l]
        self.msgs, self.marks, at = [], {}, None
        for k, v in self.lines:
            if k == "MARK":
                at = v
                self.marks[at] = len(self.msgs)
            elif k == "TX":
                b = bytes.fromhex(v)
                m = lw.parse(b[0], b[1:])
                if m:
                    m["mark"] = at
                    self.msgs.append(m)
        self.up = b"".join(bytes.fromhex(v) for k, v in self.lines if k == "UP")
        self.exists = [v == "1" for k, v in self.lines if k == "EXISTS"]
        return self.msgs

    def of(self, typ, mark=False):
        return [m for m in self.msgs if m["type"] == typ and (mark is False or m["mark"] == mark)]

    def results(self, mark=False):
        r = lw.Results()
        return [w for w in (r.add(m) for m in self.of(lw.T_RESULT, mark)) if w]


def step(seq, probe, params=b"", budget=0, sstep=1, attempt=0, session=SES):
    return lw.step(session, seq, sstep, probe, attempt, HS, budget, params)


class Pure(unittest.TestCase):
    """labwire.c's functions and labwire.py's give the same answers."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        Disc.build(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ask(self, *cmds):
        out = subprocess.run([Disc.exe], input="\n".join(cmds) + "\n", stdout=subprocess.PIPE,
                             universal_newlines=True, check=True).stdout.split("\n")
        return [l for l in out if l]

    def test_crc32_is_zlibs(self):
        rng = random.Random(4)
        for data in (b"", b"123456789", bytes(rng.getrandbits(8) for _ in range(777))):
            self.assertEqual(int(self.ask("crc " + data.hex())[0], 16), lw.crc32(data))

    def test_a_record_reads_back_and_a_torn_one_stops_the_reader(self):
        payload = bytes(range(200))
        rec = bytes.fromhex(self.ask("seal 4 " + payload.hex())[0].split()[1])
        self.assertEqual(lw.records(rec + rec), ([(4, payload)] * 2, 2 * len(rec)))
        torn = rec + rec[:-1]
        self.assertEqual(lw.records(torn), ([(4, payload)], len(rec)))
        bad = bytearray(rec)
        bad[20] ^= 1
        self.assertEqual(lw.records(bytes(bad) + rec)[0], [])

    def test_stats_and_histograms(self):
        rng = random.Random(9)
        for n in (0, 1, 2, 5, 99, 100, 101, 1000):
            v = [rng.randrange(0, 0xFFFE) for _ in range(n)]
            got = tuple(int(x) for x in self.ask("stats " + " ".join(map(str, v)))[0].split())
            self.assertEqual(got, lw.stats(v), n)
            h = [rng.randrange(0, 50) for _ in range(64)]
            got = tuple(int(x) for x in self.ask("hist " + " ".join(map(str, h)))[0].split())
            self.assertEqual(got, lw.hist_stats(h))

    def test_span_in_256ths_of_a_field(self):
        for a, b in (((10, 100), (12, 1965)), ((5, 3000), (5, 3100)), ((7, 10), (6, 3000)), ((1, 0), (300, 0))):
            got = int(self.ask("span %d %d %d %d %d" % (a + b + (FIELD * 16,)))[0])
            self.assertEqual(got, lw.span256(a, b, FIELD * 16))
        self.assertEqual(lw.span256((10, 100), (12, 1965), FIELD * 16), 2 * 256 + 128)

    def test_pad_change_list(self):
        ch = [(0, 0x0100), (5, 0x0300), (9, 0)]
        blob = lw.pad_changes(ch)
        for run in (0, 4, 5, 8, 9, 100):
            self.assertEqual(int(self.ask("padat %d %s" % (run, blob.hex()))[0]), lw.pad_at(ch, run))

    def test_xor_frames_are_the_discs(self):
        self.assertEqual(self.ask("rand %d 12" % SES)[0], b"".join(lw.xor_frames(SES, 3, 4, 1)[0]).hex())
        self.assertEqual(self.ask("rand 0 5")[0], b"".join(lw.xor_frames(0, 5, 1, 1)[0]).hex())


class Steps(unittest.TestCase):
    """The disc's side of each message and probe, on the host."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        Disc.build(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.card = tempfile.mkdtemp(dir=self.tmp.name)
        os.mkdir(os.path.join(self.card, "aether"))
        self.man = b'{"front": "aether", "build": "3035ac6", "switchboard": "de3d59e"}'
        with open(os.path.join(self.card, "aether", "ONLINE.MAN"), "wb") as f:
            f.write(self.man)

    def record(self):
        path = os.path.join(self.card, "aether", "LAB", lw.record_name(SES))
        with open(path, "rb") as f:
            return f.read()

    def ident(self, d, seq=1):
        d.ctrl(step(seq, lw.P_IDENT, sstep=0))
        d.do("poll 2")
        d.ctrl(lw.grant(SES, seq, 3000))
        d.do("poll 3")

    def test_nothing_before_the_first_ident(self):
        d = Disc(self.card)
        for pkt in (step(1, lw.P_END), lw.ping(SES, 1, HS), lw.grant(SES, 1, 3000), lw.abort(SES)):
            d.ctrl(pkt)
        d.do("poll 3")
        self.assertEqual(d.run(), [])

    def test_ident_reads_the_card_in_the_granted_window_and_forwards_the_manifest(self):
        d = Disc(self.card)
        d.ctrl(step(1, lw.P_IDENT, sstep=0))
        d.do("poll 2", "exists /aether/LAB")
        d.ctrl(lw.grant(SES, 1, 3000))
        d.do("poll 3")
        d.run()
        ack = d.of(lw.T_ACK)
        self.assertEqual([(a["seq"], a["status"], a["flags"]) for a in ack], [(1, 0, lw.ACK_SD)])
        self.assertEqual(d.exists, [False], "the card before the window")
        done = d.of(lw.T_SDDONE)
        self.assertEqual(done[0]["status"], 0)
        res = d.results()
        self.assertEqual(len(res), 1)
        r = res[0]["result"]
        self.assertEqual((res[0]["status"], r["version"], r["go_ver"], r["lab_ver"], r["caps"], r["wire"]),
                         (0, "dev", 2, 1, 0x7FF, 1))
        self.assertEqual((r["satiator"], r["firmware"], r["aether"]), (True, "Host fake Satiator", True))
        self.assertEqual((r["manifest_status"], r["manifest"]), (0, self.man))
        self.assertTrue(r["manifest_ok"])

    def test_ident_without_a_manifest_or_a_satiator(self):
        os.remove(os.path.join(self.card, "aether", "ONLINE.MAN"))
        d = Disc(self.card)
        self.ident(d)
        d.run()
        res = d.results()[0]
        self.assertEqual((res["status"], res["result"]["manifest_status"]), (12, 12))
        d = Disc()
        self.ident(d)
        d.run()
        res = d.results()[0]
        self.assertEqual((res["status"], res["result"]["satiator"]), (11, False))

    def test_a_manifest_over_4096_bytes_is_status_13(self):
        """Agreed on #20 (17:10Z, 17:23Z): over 4,096 B is 13, "manifest too big" (a writer bug), not 10."""
        with open(os.path.join(self.card, "aether", "ONLINE.MAN"), "wb") as f:
            f.write(b"x" * 4097)
        d = Disc(self.card)
        self.ident(d)
        d.run()
        res = d.results()[0]
        self.assertEqual((res["status"], res["result"]["manifest_status"], res["result"]["manifest"]), (13, 13, b""))

    def test_a_big_manifest_comes_in_parts(self):
        self.man = bytes(range(256)) * 16
        with open(os.path.join(self.card, "aether", "ONLINE.MAN"), "wb") as f:
            f.write(self.man)
        d = Disc(self.card)
        self.ident(d)
        d.run()
        parts = d.of(lw.T_RESULT)
        self.assertGreater(len(parts), 5)
        self.assertTrue(all(len(p["raw"]) <= 1000 for p in parts))
        self.assertEqual(d.results()[0]["result"]["manifest"], self.man)

    def test_a_step_seq_runs_once_and_a_repeat_gets_its_ack_or_result_again(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_XOR, lw.xor_params(4, 8, 30)))
        d.do("poll 3")
        d.ctrl(step(2, lw.P_XOR, lw.xor_params(4, 8, 30)))
        d.do("poll 3")
        d.run()
        xor = [m for m in d.of(lw.T_RESULT) if m["probe"] == lw.P_XOR]
        self.assertEqual(len(d.of(lw.T_ACK)), 2)                # IDENT's and XOR's, not XOR's twice
        self.assertGreaterEqual(len(xor), 2)
        self.assertEqual(len({m["raw"] for m in xor}), 1, "the repeat is the same result, not a second run")

    def test_busy_unsupported_and_bad_params(self):
        d = Disc(self.card)
        d.ctrl(step(1, lw.P_IDENT, sstep=0))
        d.do("poll 2")
        d.ctrl(step(2, lw.P_END))                               # IDENT waits for its window
        d.do("poll 1")
        d.run()
        self.assertEqual([(a["seq"], a["status"]) for a in d.of(lw.T_ACK)], [(1, 0), (2, 6)])
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(3, 0x40))
        d.do("poll 2")
        d.ctrl(step(4, lw.P_FIFO, b"\x01"))
        d.do("poll 2")
        d.ctrl(step(5, lw.P_DECODE, lw.decode_params(10, 9, 0, 1, wire=2)))
        d.do("poll 2")
        d.run()
        self.assertEqual([(a["seq"], a["status"]) for a in d.of(lw.T_ACK)][1:], [(3, 4), (4, 5), (5, 4)])

    def test_ping_gets_a_pong_with_both_stamps(self):
        d = Disc(self.card)
        self.ident(d)
        d.do("poll 5")
        d.ctrl(lw.ping(SES, 77, HS))
        d.run()
        pong = d.of(lw.T_PONG)
        self.assertEqual(len(pong), 1)
        self.assertEqual((pong[0]["n"], pong[0]["state"]), (77, 0))
        got, sent = pong[0]["got"], pong[0]["sent"]
        self.assertGreater(got[0], 0)
        self.assertGreaterEqual(lw.span256(got, sent, FIELD * 16), 0)
        self.assertLess(sent[1], FIELD)

    def test_a_result_is_resent_every_second_ten_times_then_noted(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_END))
        d.do("poll 900")
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 3")
        d.run()
        ends = [m for m in d.of(lw.T_RESULT) if m["probe"] == lw.P_END]
        self.assertEqual(len(ends), 10)
        notes = [p for t, p in lw.records(self.record())[0] if t == lw.R_NOTE]
        self.assertIn(5, [n[0] for n in notes])

    def test_blobs_load_in_pieces_and_a_missing_piece_is_named(self):
        rows = [bytes(20)] + [bytes(random.Random(i).getrandbits(8) for _ in range(20)) for i in range(1, 300)]
        blob = lw.down_stream(rows)
        crc = lw.crc32(blob)
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        pieces = lw.load(SES, 3, blob)
        for p in pieces[:2] + pieces[3:]:
            d.ctrl(p)
        d.ctrl(step(2, lw.P_DECODE, lw.decode_params(10, 3, crc, 2)))
        d.do("poll 2")
        d.ctrl(pieces[2])
        d.ctrl(step(3, lw.P_DECODE, lw.decode_params(10, 3, crc, 2)))
        d.do("poll 3")
        d.run()
        acks = d.of(lw.T_ACK)[1:]
        self.assertEqual([(a["status"], a["arg"]) for a in acks], [(7, 2 * lw.PIECE), (0, 0)])
        r = [w for w in d.results() if w["probe"] == lw.P_DECODE][0]["result"]
        self.assertEqual(r["frames"], len(rows))
        self.assertEqual(r["crc"], lw.crc32(b"".join(rows)))
        self.assertLessEqual(r["ticks"][0], r["ticks"][1])
        self.assertLessEqual(r["ticks"][1], r["ticks"][2])

    def test_xor_repairs_every_group(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_XOR, lw.xor_params(5, 16, 40)))
        d.do("poll 3")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_XOR][0]["result"]
        self.assertEqual((r["correct"], r["groups"]), (40, 40))

    def test_fifo_counts_reads_losses_and_overruns(self):
        pat = bytes(0x30 + (i & 0x3F) for i in range(2000))
        lost = pat[:300] + pat[303:603]                          # three pattern bytes never sent
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_FIFO, lw.fifo_params(1, 0, 48, 1200, 0, 2, 30)))
        d.do("line 12", "sendat 2 " + lost.hex(), "poll 1")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_FIFO][0]["result"]["steps"]
        self.assertEqual(len(r), 2)
        self.assertEqual(sum(s["taken"] for s in r), len(lost))
        self.assertEqual(sum(s["lost"] for s in r), 3)
        self.assertEqual(sum(s["overruns"] for s in r), 0)
        self.assertEqual(sum(sum(s["hist"]) for s in r), 60)
        self.assertIn(max(s["most"] for s in r), (12, 13))     # 12 a field, a byte more where the pace and the field drift
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_FIFO, lw.fifo_params(1, 0, 48, 2400, 0, 1, 30)))
        d.do("line 40", "sendat 2 " + pat[:1000].hex(), "poll 1")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_FIFO][0]["result"]["steps"][0]
        self.assertGreater(r["overruns"], 0)
        self.assertGreater(r["lost"], 0)

    def test_fifo_hold_reads_nothing_in_the_pause_then_counts_what_the_path_held(self):
        """#20 step 2, the long pause: each rate step reads for pause_at fields, reads nothing for pause fields (3 s
        and more: no silence end), then drains. What it reads after the pause is what the path held; bytes past the
        UART's 16 with nothing to hold them are an overrun, and the intact count stops there."""
        pat = bytes(0x30 + (i & 0x3F) for i in range(400))
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_FIFO, lw.fifo_params(1, 0, 48, 1200, 0, 2, 240, pause_at=20, pause=200)))
        d.do("line 12", "sendat 2 " + pat[:60].hex(), "sendat 40 " + pat[60:72].hex(),
             "sendat 245 " + pat[72:132].hex(), "sendat 300 " + pat[132:172].hex(), "poll 1")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_FIFO][0]["result"]["steps"]
        self.assertEqual(len(r), 2)                             # 200 silent fields in a pause end nothing
        self.assertEqual(r[0]["hold"], dict(before=60, after=12, intact=12, first=12, drain=1))
        self.assertEqual((r[0]["overruns"], r[0]["lost"], r[0]["taken"]), (0, 0, 72))
        h = r[1]["hold"]
        self.assertEqual((h["before"], h["after"], h["first"], h["intact"]), (60, 16, 16, 0))
        self.assertGreater(r[1]["overruns"], 0)
        d = Disc(self.card)                                     # no pause: today's body, no hold
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_FIFO, lw.fifo_params(1, 0, 48, 1200, 0, 1, 30)))
        d.do("line 12", "sendat 2 " + pat[:100].hex(), "poll 1")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_FIFO][0]
        self.assertNotIn("hold", r["result"]["steps"][0])
        self.assertEqual(len(r["body"]), 1 + 111)

    def test_seat_stress_times_each_change_of_both_real_seats_and_checks_the_streams(self):
        """#20 step 2, input stress: a 2-seat SEAT window with both real seats' scripts. Each expected change gets
        the fields from its pad read (this console's field at the change's run) to the field it was applied and the
        runs between; a change the stream skipped is FF, one never applied FE; the CRC32 of each seat's distinct
        values applied, and of our own sent, are the stream checks."""
        D = 3
        own = [(0, 0), (5, 1), (7, 0), (9, 2), (15, 0)]
        peer = [(0, 0), (4, 0x100), (6, 0), (8, 0x200), (11, 0)]
        rows = []
        for R in range(30):
            a = lw.pad_at(own, R - D) if R >= D else 0
            if R in (12, 13):
                a = 0                                           # own run 9's change came 2 runs late
            b = lw.pad_at(peer, R - D) if R >= D else 0
            if R in (9, 10):
                b = 0x100                                       # peer run 6's release merged away
            rows.append(struct.pack(">HH", a, b))
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        ob, pb = lw.pad_changes(own), lw.pad_changes(peer)
        for blob, data in ((5, ob), (6, pb)):
            for p in lw.load(SES, blob, data):
                d.ctrl(p)
        params = lw.seat_params(0, 30, 5, lw.crc32(ob), seats=2, period=8, silence=20,
                                stress=dict(peer=1, blob=6, crc=lw.crc32(pb)))
        d.ctrl(step(2, lw.P_SEAT, params))
        d.do("line 14")
        prev = bytes(4)
        for f, row in enumerate(rows):
            d.do("sendat %d %s" % (f + 1, sb.ls_pad_reset(sb.ls_down(f, prev, row, 2)).hex()))
            prev = row
        d.do("poll 1")
        d.run()
        res = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]
        self.assertEqual(res["status"], 0)
        st = res["result"]["stress"]
        self.assertEqual((st["sent_crc"], st["sent_n"]), (lw.change_crc([1, 0, 2, 0]), 4))
        mine, theirs = st["seats"]
        self.assertEqual((mine["seat"], theirs["seat"]), (0, 1))
        self.assertEqual(mine["log"], [(3, 3), (3, 3), (5, 5), (3, 3)])
        self.assertEqual((mine["crc"], mine["applied"], mine["bad"]), (lw.change_crc([1, 0, 2, 0]), 4, 0))
        self.assertEqual(theirs["log"], [(3, 3), (lw.STRESS_SKIPPED,) * 2, (3, 3), (3, 3)])
        self.assertEqual((theirs["crc"], theirs["applied"], theirs["bad"]), (lw.change_crc([0x100, 0x200, 0]), 3, 0))
        d = Disc(self.card)                                     # the window ends first: FE for what never came
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        for blob, data in ((5, ob), (6, pb)):
            for p in lw.load(SES, blob, data):
                d.ctrl(p)
        d.ctrl(step(2, lw.P_SEAT, lw.seat_params(0, 12, 5, lw.crc32(ob), seats=2, period=8, silence=20,
                                                 stress=dict(peer=1, blob=6, crc=lw.crc32(pb)))))
        d.do("line 14")
        prev = bytes(4)
        for f, row in enumerate(rows[:12]):
            d.do("sendat %d %s" % (f + 1, sb.ls_pad_reset(sb.ls_down(f, prev, row, 2)).hex()))
            prev = row
        d.do("poll 1")
        d.run()
        st = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]["result"]["stress"]
        self.assertEqual(st["seats"][0]["log"], [(3, 3), (3, 3), (lw.STRESS_NONE,) * 2, (lw.STRESS_NONE,) * 2])

    def test_seat_stress_finds_its_place_again_after_more_changes_missed_than_it_looks_ahead(self):
        """Step 4 (#20, S92161FE, S5 input stress): at the 60 changes/s level the peer seat's changes matched up to a
        run of 8 skipped (STRESS_LOOK), then never again: 169 "never applied" and 138 "bad", values that did come but
        lay past the matcher's look-ahead from the last change it had matched, every one after it too. A burst of
        merged or lost changes longer than STRESS_LOOK must not stop the matching: the next value that is a change of
        the script at or before this run is found again, and the burst is counted skipped."""
        D = 3
        own = [(0, 0), (5, 1), (40, 0)]
        peer = [(0, 0)] + [(r, r) for r in range(1, 40)] + [(40, 0)]
        rows = []
        for R in range(50):
            a = lw.pad_at(own, R - D) if R >= D else 0
            k = R - D
            b = lw.pad_at(peer, 9 if 10 <= k <= 21 else k) if R >= D else 0     # runs 10-21: 12 changes merged
            rows.append(struct.pack(">HH", a, b))
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        ob, pb = lw.pad_changes(own), lw.pad_changes(peer)
        for blob, data in ((5, ob), (6, pb)):
            for p in lw.load(SES, blob, data):
                d.ctrl(p)
        d.ctrl(step(2, lw.P_SEAT, lw.seat_params(0, 50, 5, lw.crc32(ob), seats=2, period=8, silence=20,
                                                 stress=dict(peer=1, blob=6, crc=lw.crc32(pb)))))
        d.do("line 14")
        prev = bytes(4)
        for f, row in enumerate(rows):
            d.do("sendat %d %s" % (f + 1, sb.ls_pad_reset(sb.ls_down(f, prev, row, 2)).hex()))
            prev = row
        d.do("poll 1")
        d.run()
        theirs = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]["result"]["stress"]["seats"][1]
        log = theirs["log"]
        self.assertEqual(theirs["bad"], 0)
        self.assertEqual([x[0] == lw.STRESS_SKIPPED for x in log[9:21]], [True] * 12)       # changes of runs 10-21
        self.assertNotIn(lw.STRESS_NONE, [x[0] for x in log[21:40]])                        # 22-40 applied again

    def seat(self, rows, late=(), seats=10, fields=None, changes=(), period=8):
        """A SEAT window fed the helper's bundles, each sent a field before its run (late: those runs' bundles go five
        fields late; the line is one byte stream, so the bundles behind one wait for it, then come at once)."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        fields = fields or len(rows) + 30
        params = lw.seat_params(2, fields, period=period, silence=20)
        if changes:
            blob = lw.pad_changes(changes)
            for p in lw.load(SES, 5, blob):
                d.ctrl(p)
            params = lw.seat_params(2, fields, 5, lw.crc32(blob), period=period, silence=20)
        d.ctrl(step(2, lw.P_SEAT, params))
        d.do("line 14")                                         # under the FIFO's 16 a field: no overrun
        prev = bytes(seats * 2)
        for f, row in enumerate(rows):
            pkt = sb.ls_pad_reset(sb.ls_down(f, prev, row, 2))
            d.do("sendat %d %s" % (f + 1 + (5 if f in late else 0), pkt.hex()))
            prev = row
        d.do("poll 1")
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 2")
        d.run()
        return d, [w for w in d.results() if w["probe"] == lw.P_SEAT][0]

    def test_seat_plays_one_run_a_field_and_lists_its_stalls(self):
        rng = random.Random(7)
        rows, row = [], bytearray(20)
        for _ in range(60):
            if rng.random() < 0.4:
                s = rng.randrange(10)
                row[2 * s:2 * s + 2] = rng.getrandbits(16).to_bytes(2, "big")
            rows.append(bytes(row))
        d, res = self.seat(rows, late=(20,))
        r = res["result"]
        self.assertEqual(res["status"], 0)
        self.assertEqual(r["runs"], 60)
        long = [s for s in r["stall_list"] if s["fields"] > 1]
        self.assertEqual([s["run"] for s in long], [20, 60])            # 60: the wait that silence ended
        self.assertTrue(4 <= long[0]["fields"] <= 6)
        self.assertEqual(r["stalls"], len(r["stall_list"]))
        self.assertEqual(r["stall_fields"], sum(s["fields"] for s in r["stall_list"]))
        self.assertEqual(r["overruns"], 0)
        self.assertEqual(r["ended_by"], "silence")
        presses = [0] * 10
        prev = bytes(20)
        for row in rows:
            for s in range(10):
                a, b = int.from_bytes(prev[2 * s:2 * s + 2], "big"), int.from_bytes(row[2 * s:2 * s + 2], "big")
                presses[s] += bin(b & ~a & 0xFFFF).count("1")
            prev = row
        self.assertEqual(r["presses"], presses)
        crc, want = 0, []
        for i, row in enumerate(rows):
            crc = lw.crc32(row, crc)
            if (i + 1) % 8 == 0:
                want.append(crc)
        self.assertEqual(r["hashes"], len(want))
        self.assertEqual(r["last_hashes"], want[-8:])
        self.assertEqual(sum(r["hist"]), r["mean100"] and sum(r["hist"]))
        recs = [lw.bulk(p) for t, p in lw.records(self.record())[0] if t == lw.R_BULK]
        log = [x for p in recs if p[2] == 1 for x in p[3]["runs"]]
        self.assertEqual([x["run"] for x in log], list(range(60)))
        self.assertEqual([p[3]["hashes"] for p in recs if p[2] == 2], [want])

    def test_seat_sends_its_pads_up_as_a_hook_does(self):
        changes = [(0, 0x0001), (10, 0x0005), (30, 0)]
        rows = [bytes(20)] * 40
        d, res = self.seat(rows, changes=changes)
        ups = sb.LsUpParser(2).feed(d.up)
        self.assertGreaterEqual(len(ups), 40)
        first = {}
        for fr8, pad, info, _ in ups:
            first.setdefault(fr8, pad)
        self.assertEqual([first[r] for r in range(40)], [lw.pad_at(changes, r) for r in range(40)])
        self.assertEqual(res["result"]["sent_presses"], 2)

    def test_seat_ends_on_silence(self):
        rows = [bytes(20)] * 20
        d, res = self.seat(rows, fields=400)
        self.assertEqual((res["result"]["runs"], res["result"]["ended_by"]), (20, "silence"))

    def test_the_record_holds_every_message_as_sent_and_nothing_outside_a_window(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_XOR, lw.xor_params(2, 4, 5)))
        d.do("poll 3", "exists /aether/LAB/" + lw.record_name(SES))
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 2")
        d.ctrl(step(3, lw.P_END))
        d.do("poll 3")
        d.ctrl(lw.grant(SES, 3, 3000))
        d.do("poll 2")
        d.run()
        recs, end = lw.records(self.record())
        self.assertEqual(d.exists, [False])
        self.assertEqual(end, len(self.record()))
        kinds = [t for t, _ in recs]
        self.assertEqual(kinds[:4], [lw.R_HEAD, lw.R_STEP, lw.R_SDW, lw.R_RESULT])
        self.assertIn(lw.R_END, kinds)
        self.assertIn(lw.R_SDW, kinds)
        sent = {m["raw"] for m in d.of(lw.T_RESULT)}
        for t, p in recs:
            if t == lw.R_RESULT:
                self.assertEqual(p[0], lw.T_RESULT)
        self.assertTrue(sent <= {p[1:] for t, p in recs if t == lw.R_RESULT})

    def test_a_new_ident_starts_a_new_record_and_get_reads_it_back(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 3000))
        d.do("poll 2")
        d.do("mark get")
        d.ctrl(lw.get(SES, 0, 64))
        d.do("poll 2")
        d.ctrl(lw.grant(SES, 0xFFFF, 3000))
        d.do("poll 2")
        other = SES ^ 0x0F000000
        d.ctrl(lw.step(other, 1, 0, lw.P_IDENT, 0, HS, 0))
        d.do("poll 2")
        d.ctrl(lw.grant(other, 1, 3000))
        d.do("poll 3")
        d.ctrl(lw.grant(other, 1, 3000))
        d.do("poll 2")
        d.run()
        self.assertTrue(d.of(lw.T_SDREQ, "get"))
        self.assertEqual(d.of(lw.T_DATA)[0]["data"], self.record()[:64])
        self.assertTrue(os.path.exists(os.path.join(self.card, "aether", "LAB", lw.record_name(other))))

    def test_a_windows_own_note_asks_for_no_window(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 3000))
        d.do("poll 2", "mark after")
        d.do("poll 300")
        d.run()
        self.assertEqual(d.of(lw.T_SDREQ, "after"), [])

    def test_exit_writes_then_leaves(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_EXIT, b"\x01"))
        d.do("poll 2")
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 2")
        d.run()
        self.assertEqual([k for k, v in d.lines if k == "EXIT"], ["EXIT"])
        notes = [p for t, p in lw.records(self.record())[0] if t == lw.R_NOTE]
        self.assertEqual([n[0] for n in notes], [8])

    def test_dial_queries_after_hang_up_and_applies_before_the_dial(self):
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_DIAL, lw.dial_params(7, 1, 0, 3, 0, [(2, "AT&V1"), (1, "AT%C0"), (0, "ATI3")])))
        d.do("poll 3")
        d.run()
        r = [w for w in d.results() if w["probe"] == lw.P_DIAL][0]["result"]
        self.assertEqual(r["setup"], 7)
        self.assertEqual([(c["flags"], c["result"], c["text"]) for c in r["commands"]],
                         [(2, "OK", "AT&V1\nOK\n"), (1, "OK", "AT%C0\nOK\n"), (0, "OK", "ATI3\nOK\n")])
        self.assertEqual((r["connect"], r["atd_fields"], r["fallback"]), ("CONNECT 14400/LAPM", 600, False))

    def test_a_probe_only_command_never_changes_the_dial(self):
        """#20 (0FF11EF, B): S0's probe-only commands went out after the dial's ATZ, right before ATD, so the dial ran
        with the probe's settings (\\V1) and every attempt timed out. 00 and 02 run before the dial's ATZ, 01 after."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_DIAL, lw.dial_params(0, 0, 0, 0, 0, [(0, "AT\\V1"), (2, "AT&V"), (1, "AT%C0"),
                                                                    (0, "AT+MS=V22B")])))
        d.do("poll 3")
        d.run()
        seq = [v if k == "AT" else k for k, v in d.lines if k in ("AT", "REDIAL")]
        self.assertEqual(seq, ["AT\\V1", "AT&V", "AT+MS=V22B", "REDIAL", "AT%C0"])

    def test_dial_reports_the_fields_its_modem_io_kept_from_the_polled_count(self):
        """Rehearsal 1, N1: the polled count stops inside saturn-io's blocking dial (its UART writes wait on THRE at
        14,400 bps) while the interrupt counts on, so every DIAL read as "fields missed". The disc says how many of
        them the dial's own span holds (the checker exempts exactly those), and ATD -> CONNECT is the interrupt's
        count: 0 is a time, FFFF is "not measured"."""
        for atd, want in ((600, 600), (0, 0), (0xFFFFFFFF, None)):
            d = Disc(self.card)
            self.ident(d)
            d.ctrl(lw.grant(SES, 1, 0))
            d.do("atd %d" % atd, "dialblock 15")
            d.ctrl(step(2, lw.P_DIAL, lw.dial_params(7, 0, 0, 0, 0, [])))
            d.do("poll 3")
            d.run()
            w = [w for w in d.results() if w["probe"] == lw.P_DIAL][0]
            self.assertEqual((w["result"]["atd_fields"], w["result"]["dial_missed"]), (want, 15), atd)
            self.assertEqual(w["common"]["missed"], 15)

    def test_a_dials_error_counts_start_again_with_its_new_call(self):
        """Rehearsal 1, N11: a new call zeroes the link test's counters (reset_test), so a DIAL's common block read
        end less start below zero: 65533 overruns and bad packets. A counter the new call reset counts from that
        call."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.do("errors 5 4 6 2 0 1")
        d.ctrl(step(2, lw.P_DIAL, lw.dial_params(7, 0, 0, 0, 0, [])))
        d.do("poll 3")
        d.run()
        c = [w for w in d.results() if w["probe"] == lw.P_DIAL][0]["common"]
        self.assertEqual((c["overruns"], c["framing"], c["bad"]), (2, 0, 1))

    def test_dial_refuses_a_command_that_changes_a_modem_for_good(self):
        bad = ["AT&W", "at&w0", "ATZ&Y1", "AT&Z0=5551212", "AT**", "AT%!0102FF", "ATI3%!1", "at%!zz",
               "AT& W", "AT* *", "AT%!0A 1234", "AT&\tW"]      # a modem ignores spaces (V.250); a tab is no better
        good = ["AT%!0A", "at%!ff", "AT&V1", "AT\\N0", "AT%C0", "ATS7=60", "AT*5"]
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        for i, cmd in enumerate(bad):
            d.ctrl(step(10 + i, lw.P_DIAL, lw.dial_params(1, 0, 0, 0, 0, [(1, "ATI3"), (2, cmd)])))
            d.do("poll 1")
        d.run()
        self.assertEqual([a["status"] for a in d.of(lw.T_ACK)][1:], [5] * len(bad))
        for cmd in bad:
            self.assertTrue(lw.dial_refused(cmd), cmd)
        for cmd in good:
            self.assertFalse(lw.dial_refused(cmd), cmd)
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_DIAL, lw.dial_params(1, 0, 0, 0, 0, [(0, "AT%!0A"), (0, "AT*5")])))
        d.do("poll 3")
        d.run()
        self.assertEqual([a["status"] for a in d.of(lw.T_ACK)][1:], [0])

    def test_irq_0_runs_one_step_on_the_polled_count_and_turns_the_interrupt_back_on(self):
        blob = lw.down_stream([bytes(20)] * 4)
        for probe, params in ((lw.P_XOR, lambda irq: lw.xor_params(4, 8, 5, irq=irq)),
                              (lw.P_DECODE, lambda irq: lw.decode_params(10, 3, lw.crc32(blob), 1, irq=irq)),
                              (lw.P_FIFO, lambda irq: lw.fifo_params(1, 0, 48, 1200, 0, 1, 20, irq=irq))):
            for irq in (1, 0):
                d = Disc(self.card)
                self.ident(d)
                d.ctrl(lw.grant(SES, 1, 0))
                for p in lw.load(SES, 3, blob):
                    d.ctrl(p)
                d.do("mark run")
                d.ctrl(step(2, probe, params(irq)))
                d.do("poll 3")
                d.run()
                at = d.lines.index(["MARK", "run"])
                clk = [v for k, v in d.lines[at:] if k == "CLK"]
                self.assertEqual(clk, ["0", "1"] if irq == 0 else [], (lw.PROBES[probe], irq))
                acks = [a["status"] for a in d.of(lw.T_ACK)]
                self.assertEqual(acks[-1], 0, (lw.PROBES[probe], irq))
                self.assertTrue([w for w in d.results() if w["probe"] == probe], (lw.PROBES[probe], irq))

    def test_a_step_that_ends_on_a_field_edge_misses_no_field(self):
        """Rehearsal 1, N3: the interrupt counts a field at its edge, the polled count at the next tick_quiet; a probe
        that ends the moment the interrupt counted (labclk_next_field, FIFO's last field) froze its block one polled
        field short, "1 field missed". The block's ends take both counts after a poll."""
        blob = lw.down_stream([bytes(20)] * 4)
        for probe, params in ((lw.P_XOR, lw.xor_params(4, 8, 5)), (lw.P_DECODE, lw.decode_params(10, 3, lw.crc32(blob), 1)),
                              (lw.P_FIFO, lw.fifo_params(1, 0, 48, 1200, 0, 1, 20))):
            d = Disc(self.card)
            self.ident(d)
            d.ctrl(lw.grant(SES, 1, 0))
            for p in lw.load(SES, 3, blob):
                d.ctrl(p)
            d.ctrl(step(2, probe, params))
            d.do("poll 3")
            d.run()
            w = [w for w in d.results() if w["probe"] == probe]
            self.assertTrue(w, lw.PROBES[probe])
            self.assertEqual(w[0]["common"]["missed"], 0, lw.PROBES[probe])

    def test_a_blob_check_across_a_field_edge_misses_no_field(self):
        """#20 step 2's smoke (session C487AAF): DECODE (irq on) said "1 fields missed" on every attempt on both Beetles.
        Its run checks its blob's CRC again first: 2,931 B in 659 phi/128 ticks with no poll, longer than VBlank (~550),
        so a step that began ~100 ticks before an edge (where S4 HOLD x2 left it) let VBlank end before the next
        tick_quiet: the interrupt counted the field and the polled count never saw it (a debug build: missed 0 at the
        run's entry, 1 after lab_blob; the sort after labclk_next_field added none). The CRC polls the edge between
        pieces. The sort stays after labclk_next_field: it starts at VBlank-IN and its ~1,040 ticks end long before the
        next edge, where anywhere else they would outlast a VBlank too."""
        rng = random.Random(20)
        blob = lw.down_stream([bytes(rng.getrandbits(8) for _ in range(20)) for _ in range(150)])
        self.assertGreater(len(blob) * 9 // 40, 550 + 100)     # the CRC outlasts VBlank
        missed = {}
        for phase in range(0, FIELD, 50):
            d = Disc(self.card)
            self.ident(d)
            d.ctrl(lw.grant(SES, 1, 0))
            for p in lw.load(SES, 3, blob):
                d.ctrl(p)
            d.do("vblank 550")
            d.ctrl(step(2, lw.P_DECODE, lw.decode_params(10, 3, lw.crc32(blob), 1)))
            d.do("phase %d" % phase, "poll 3")
            d.run()
            w = [w for w in d.results() if w["probe"] == lw.P_DECODE]
            self.assertTrue(w, phase)
            missed[phase] = w[0]["common"]["missed"]
        self.assertEqual({p: m for p, m in missed.items() if m}, {})

    def test_a_seat_window_whose_runs_stall_misses_no_field(self):
        """Step 4 (#20, S5 on both consoles, Beetle and a real Saturn alike): SEAT "missed" fields in about 23% of its
        stalls (A 2,598 of 11,256, stress 632 of 2,709; R11's B 2,305 and 520), and none in FIFO, HOLD or XOR. lsnet.h's
        ls_send waits for THRE, the transmit FIFO empty, with no poll: a run played the moment a stall ends (its edge
        passed during the stall) sends its pad behind the stall's last packet, and a stall sends LS_STALL behind that,
        so up to 14 bytes leave the UART at the line's rate (145 ticks a byte at 14,400 bps) at any point of the field,
        past VBlank's 550: the polled count never sees that edge. SEAT polls the edge at every LSR read."""
        for line in (5, 9):                                     # bundles slower than a field: stalls end anywhere
            d = Disc(self.card)
            self.ident(d)
            d.ctrl(lw.grant(SES, 1, 0))
            d.ctrl(step(2, lw.P_SEAT, lw.seat_params(2, 300, period=8, silence=60)))
            d.do("line %d" % line, "vblank 550", "txbyte 145", "gaps")
            prev = bytes(20)
            for f in range(120):
                d.do("sendat %d %s" % (f + 2, sb.ls_pad_reset(sb.ls_down(f, prev, bytes(20), 2)).hex()))
            d.do("poll 1", "gaps")
            d.ctrl(lw.grant(SES, 2, 3000))
            d.do("poll 2")
            d.run()
            w = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]
            gaps = [v for k, v in d.lines if k == "GAPS"][1].split()
            self.assertGreater(w["result"]["stalls"], 100, line)
            self.assertEqual(w["common"]["missed"], 0, line)
            self.assertLessEqual(int(gaps[1]), 1, line)        # one a run before (a stall each): "poll 1"'s own field

    def test_a_full_record_buffer_costs_a_seat_window_no_field(self):
        """#20 (0FF11EF, A, S5 10 seats fixed 12 #0): 151 KB of records carried into the window; once the 248 KB buffer
        was full, every log_flush (each 120 runs) ran drop_bulk's memmove over ~240 KB, ~100 ms on a real SH-2: 6
        field edges missed at runs 10201, 10321, 10441, ... (clab's lab_host_move: that cost a byte)."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.do("recfill 253000 1200")                         # the buffer full of the earlier steps' run logs
        d.ctrl(step(2, lw.P_SEAT, lw.seat_params(2, 400, period=8, silence=60)))
        d.do("line 14", "vblank 550")
        prev = bytes(20)
        for f in range(420):
            d.do("sendat %d %s" % (f + 1, sb.ls_pad_reset(sb.ls_down(f, prev, bytes(20), 2)).hex()))
        d.do("poll 1")
        d.ctrl(lw.grant(SES, 2, 0))
        d.do("poll 2", "recstat")
        d.run()
        fill = [v for k, v in d.lines if k == "RECFILL"][0].split()
        self.assertGreater(int(fill[1]), 240000, fill)
        w = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]
        self.assertGreaterEqual(w["result"]["runs"], 360, (w["result"]["ended_by"], w["common"]["missed"]))
        self.assertEqual(w["common"]["missed"], 0, w["result"].get("missed_at"))

    def test_the_record_buffer_wraps_and_drops_its_oldest_run_logs_in_order(self):
        """The record buffer is a ring: full, it drops the oldest BULK and keeps every other record; what reaches the
        card is whole records, in the order they were added."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.do("recfill 200000 1000")
        for i in range(12):                                 # windows drain the front; more BULKs wrap past the end
            d.ctrl(lw.grant(SES, 0, 3000))
            d.do("poll 2", "recfill %d 1000" % (200000 + 6000 * (i + 1)))
        d.ctrl(step(2, lw.P_XOR, lw.xor_params(2, 4, 5)))
        d.do("poll 3")
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 2")
        for _ in range(40):
            d.ctrl(lw.grant(SES, 0, 3000))
            d.do("poll 2")
        d.do("recstat")
        d.run()
        self.assertLess(int([v for k, v in d.lines if k == "REC"][-1].split()[0]), 64)    # the last window's own SDW
        recs, end = lw.records(self.record())
        self.assertEqual(end, len(self.record()))           # every record whole
        kinds = [t for t, _ in recs]
        self.assertEqual(kinds[0], lw.R_HEAD)
        self.assertIn(lw.R_RESULT, kinds)
        self.assertIn(lw.R_NOTE, kinds)                     # LAB_NOTE_DROPPED
        bulks = [int.from_bytes(p[:2], "big") for t, p in recs if t == lw.R_BULK]
        added = int([v for k, v in d.lines if k == "RECFILL"][-1].split()[0])
        dropped = [p for t, p in recs if t == lw.R_NOTE and p[0] == 6]           # LAB_NOTE_DROPPED
        self.assertGreater(len(dropped), 20)
        self.assertEqual(bulks, sorted(set(bulks)))                              # in the order they were added
        self.assertEqual(len(bulks) + len(dropped), added)                      # each one written or noted dropped

    def test_a_missed_field_is_reported_where_it_was(self):
        """Step 4 (#20, user's request): a step's "fields missed" was a count only, so where a window lost its edges
        (B: 3-520 a SEAT window, A: 0-1) could not be told without the card's file. The disc lists the first ones:
        the field from the step's start, the run, where the code was when it polled next, and how many."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(2, lw.P_SEAT, lw.seat_params(2, 60, period=8, silence=60)))
        d.do("line 14", "dropedge 20")
        prev = bytes(20)
        for f in range(70):
            d.do("sendat %d %s" % (f + 1, sb.ls_pad_reset(sb.ls_down(f, prev, bytes(20), 2)).hex()))
        d.do("poll 1")
        d.ctrl(lw.grant(SES, 2, 3000))
        d.do("poll 2")
        d.run()
        w = [w for w in d.results() if w["probe"] == lw.P_SEAT][0]
        self.assertEqual(w["common"]["missed"], 1)
        at = w["result"]["missed_at"]
        self.assertEqual(len(at), 1, at)
        self.assertTrue(18 <= at[0]["field"] <= 24, at)
        self.assertEqual(at[0]["n"], 1)
        self.assertIn(at[0]["where"], ("loop", "stall", "uart"))
        self.assertTrue(10 <= at[0]["run"] <= 24, at)

    def test_the_stream_parser_starts_clean_after_a_raw_window_and_after_a_silent_second(self):
        """Rehearsal 1, N6: after an S5 raw window the disc ignored 13 GRANTs (22 s and more). Its stream parser was
        left inside a packet the window cut off (a LAB_LOAD's 191 bytes, from rig.log: any cut there swallows 2 to 13
        GRANTs of 12 bytes), and took the GRANTs as that packet's bytes. A raw window's end drops a packet in
        progress, and so does a second with no byte while no step runs (a packet's bytes come together; the helper
        sends a GRANT every 2 s)."""
        blob = lw.down_stream([bytes(20)] * 4)
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.do("poll 2", "mark fifo")
        d.ctrl(step(2, lw.P_FIFO, lw.fifo_params(1, 0, 48, 1200, 0, 1, 20)))
        d.do("poll 1", "mark idle")
        d.ctrl(lw.grant(SES, 2, 0))
        d.do("poll 30", "mark quiet", "poll 40", "mark end")
        d.run()
        parts, at = {}, None
        for k, v in d.lines:
            if k == "MARK":
                at = v.strip()
            elif k == "PARSER":
                parts[at] = parts.get(at, 0) + 1
        self.assertGreaterEqual(parts.get("fifo", 0), 1)          # the FIFO's raw window ended
        self.assertEqual(parts.get("idle", 0), 0)                 # under a second with no byte
        self.assertGreaterEqual(parts.get("quiet", 0), 1)         # a second and more

    def test_a_stopped_session_says_so_on_the_screen(self):
        """Rehearsal 1, N7: the gate's stop left "S0 IDENT done: ok" on the screen. ABORT FFFF reason 2 says it."""
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.abort(SES, 0xFFFF, 1))
        d.do("mark stop")
        d.ctrl(lw.abort(SES, 0xFFFF, 2))
        d.do("poll 1")
        d.run()
        at = d.lines.index(["MARK", "stop"])
        said = [v for k, v in d.lines if k == "SAY"]
        self.assertNotIn("helper stopped", " ".join(v for k, v in d.lines[:at] if k == "SAY"))
        self.assertIn("5 Lab: the helper stopped (see its log)", said)           # C_RED

    def test_the_summary_screen_shows_the_helpers_verdict(self):
        """Rehearsal 1, N12: the summary said "steps 37 ok 37" (status 0 each) while the checker passed 3. END's
        params carry the helper's count, and the screen shows it under the disc's.
        Rehearsal 2, O4: the disc's line counted END itself (26, ok 23) beside the helper's 25 attempts before END.
        Both lines now count the steps before END, each labelled with what it counts: the disc the steps it ran
        and their status 0 (END's own body), the helper its attempts and the ones that passed its check."""
        for done, steps, colour in ((3, 37, 5), (37, 37, 4)):
            d = Disc(self.card)
            self.ident(d)
            d.ctrl(lw.grant(SES, 1, 0))
            d.ctrl(step(2, lw.P_XOR, lw.xor_params(4, 8, 5)))
            d.do("poll 3")
            d.ctrl(lw.grant(SES, 2, 0))
            d.ctrl(step(3, 0x7F))                       # refused (unsupported): never run
            d.do("poll 2")
            d.ctrl(step(4, lw.P_END, struct.pack(">HH", done, steps)))
            d.do("poll 2", "draw")
            d.run()
            rows = [r.split(" ", 1)[1] for r in (v for k, v in d.lines if k == "ROW")]
            end = [w for w in d.results() if w["probe"] == lw.P_END][0]["result"]
            self.assertEqual((end["steps"], end["ok"]), (2, 2))         # IDENT and XOR; the refused one never ran
            self.assertIn("3 SUMMARY of the steps before END", rows)
            self.assertIn("1 DISC: ran 2, status ok 2, unacked 0", rows)
            self.assertIn("%d HELPER CHECK: %d of %d attempts passed" % (colour, done, steps), rows)
            self.assertTrue(all(len(r.split(" ", 1)[1]) <= 40 for r in rows), rows)

    def test_the_summary_screen_shows_the_helpers_measurements(self):
        """#20 step 2: END's params carry the helper's summary lines after its counts; the disc draws them under its
        own lines, readable off a TV, and the STEP record keeps them on the card."""
        lines = ["RTT ms modem A med 95 p95 120", "HOLDS UP TO 10800 B", "INPUT 30 changes/s intact YES"]
        d = Disc(self.card)
        self.ident(d)
        d.ctrl(lw.grant(SES, 1, 0))
        d.ctrl(step(4, lw.P_END, lw.end_params(1, 1, lines)))
        d.do("poll 2", "draw")
        d.ctrl(lw.grant(SES, 4, 3000))
        d.do("poll 2")
        d.run()
        rows = [r.split(" ", 1)[1] for r in (v for k, v in d.lines if k == "ROW")]
        for l in lines:
            self.assertIn("0 " + l, rows)
        self.assertIn("4 HELPER CHECK: 1 of 1 attempts passed", rows)
        self.assertTrue(all(len(r.split(" ", 1)[1]) <= 40 for r in rows), rows)
        rec = [p for t, p in lw.records(self.record())[0] if t == lw.R_STEP]
        self.assertTrue(any(lines[1].encode() in p for p in rec))

    def test_fields_missed_is_signed(self):
        """R13: the interrupt's count less the polled count, an i16: negative when the polled count is ahead."""
        block = lambda missed: struct.pack(">IHIHhIHIHHH", 10, 1, 20, 2, missed, 3730 * 16, 0, 0, 0, 0, 0)  # noqa
        self.assertEqual(lw.common(block(-3))["missed"], -3)
        self.assertEqual(lw.common(block(7))["missed"], 7)


class LabClk(unittest.TestCase):
    def clk(self, *args):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        tmp = tempfile.mkdtemp()
        try:
            exe = os.path.join(tmp, "clabclk")
            subprocess.check_call([cc, "-std=gnu99", "-Wall", "-Werror", "-O1", "-DLAB_HOST_TEST", "-I", REPO, "-I",
                                   os.path.join(REPO, "linktest"), "-include",
                                   os.path.join(HERE, "stub", "labclk_io.h"), "-o", exe,
                                   os.path.join(HERE, "clabclk_main.c"), os.path.join(REPO, "linktest", "labclk.c")])
            return subprocess.run([exe] + list(args), stdout=subprocess.PIPE, universal_newlines=True, check=True,
                                  timeout=60).stdout.split()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_with_the_interrupt_off_the_next_field_is_the_polled_edge(self):
        """irq 0 (R16): labclk_next_field polls tick_quiet, so it ends on the polled field edge, not after its whole
        bound with nothing read (review of #27, finding 5)."""
        self.assertEqual(self.clk(), ["40", "1"])

    def test_ticks_per_field_survive_timed_spans_in_every_field(self):
        """Rehearsal 1, N2: XOR and DECODE time a span at phi/8 every few microseconds, and each span dropped the next
        field's sample, so their ticks per field read 0 with the interrupt on. A span's extra ticks (15 of every 16
        counted at phi/8) come off the field's instead, so every field is a sample and the rate is the field's."""
        for spans in ("0", "1", "30"):
            self.assertEqual(self.clk("tpf", spans), [str(3730 * 16)], spans)

    def test_the_next_field_waits_for_the_polled_edge_too(self):
        """Rehearsal 2, N3's residual: DECODE and XOR (irq on) missed 1 field on some attempts (A's XOR, B's DECODE
        and XOR; their retries passed, so "the first attempt" was only which ones got retried). Both end with
        labclk_next_field, which returned the moment the interrupt counted the field, then sort their samples for
        ~4 ms with no poll: VBlank (~2.5 ms) was over before the polled count looked, when the interrupt came just
        after a tick_quiet's TVSTAT read. It now polls on until the polled edge is seen too."""
        self.assertEqual(self.clk("race"), ["1", "1"])

    def test_the_interrupt_back_on_does_not_count_the_field_the_polled_edge_did(self):
        """Rehearsal 1, N3: every irq 0 step said "1 field missed". The VBlank-IN latched while it was masked is taken
        at once on unmask, a field the polled edge had already counted; labclk_on clears that latch first."""
        self.assertEqual(self.clk("offon"), ["9", "9"])


if __name__ == "__main__":
    unittest.main()
