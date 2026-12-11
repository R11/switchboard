#!/usr/bin/env python3
"""sbhelper unit and socket tests, with fault injection.  /usr/bin/python3 -m unittest -v (from helper/tests)
SBHELPER_UNDER_TEST / SBFRAME_UNDER_TEST run them against other copies (prove_fail.py)."""

import importlib.util
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from wrongrate import rate_change

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

GAME = 0xA007FED9


def hello_body(ver=1, caps=3, game=GAME, title=b"DIE HARD ARCADE"):
    return bytes([ver]) + struct.pack(">II", caps, game) + bytes([len(title)]) + title


def lenstr(s):
    return bytes([len(s)]) + s


def stuffed_crc(raw):
    """A frame with a deliberately wrong CRC, stuffed correctly."""
    c = sb.crc16(raw) ^ 0x0101
    out = bytearray([0xA5])
    for b in raw + bytes([c >> 8, c & 0xFF]):
        out += bytes([0x7D, b ^ 0x20]) if b in (0xA5, 0x7D, 0x2B) else bytes([b])
    return bytes(out)


class Framing(unittest.TestCase):
    def test_crc_vector(self):
        self.assertEqual(sb.crc16(b"123456789"), 0x29B1)

    def test_roundtrip_and_stuffing(self):
        rnd = random.Random(7)
        for _ in range(300):
            body = bytes(rnd.choice([0xA5, 0x7D, 0x2B, 0x00, rnd.randrange(256)]) for _ in range(rnd.randrange(0, 127)))
            t, s = rnd.randrange(256), rnd.randrange(256)
            f = sb.encode(t, s, body)
            self.assertEqual(f[0], 0xA5)
            self.assertNotIn(0xA5, f[1:])
            self.assertNotIn(0x2B, f)
            self.assertEqual(sb.Decoder().feed(f), [(t, s, body)])

    def test_too_long(self):
        with self.assertRaises(ValueError):
            sb.encode(1, 1, bytes(127))

    def test_byte_at_a_time(self):
        d = sb.Decoder()
        f = sb.encode(0x10, 9, lenstr(b"A+B"))
        got = []
        for b in f:
            got += d.feed(bytes([b]))
        self.assertEqual(got, [(0x10, 9, lenstr(b"A+B"))])

    def test_bad_crc_dropped_next_frame_kept(self):
        d = sb.Decoder()
        raw = bytes([4, 0x12, 5, 0xAA, 0xBB])
        out = d.feed(stuffed_crc(raw) + sb.encode(0x12, 6))
        self.assertEqual(out, [(0x12, 6, b"")])
        self.assertEqual(d.stats["bad_crc"], 1)

    def test_every_single_bit_flip_rejected(self):
        f = sb.encode(0x01, 3, hello_body())
        for i in range(1, len(f)):
            for bit in range(8):
                g = bytearray(f)
                g[i] ^= 1 << bit
                self.assertEqual(sb.Decoder().feed(bytes(g)), [], "flip byte %d bit %d accepted" % (i, bit))

    def test_short_frame_cut_by_next_sync(self):
        d = sb.Decoder()
        f = sb.encode(0x11, 1, struct.pack(">I", GAME) + lenstr(b"X"))
        out = d.feed(f[:5] + sb.encode(0x12, 2))
        self.assertEqual(out, [(0x12, 2, b"")])
        self.assertEqual(d.stats["aborted"], 1)

    def test_truncated_at_end_then_resync(self):
        d = sb.Decoder()
        self.assertEqual(d.feed(sb.encode(0x12, 1)[:-1]), [])
        self.assertEqual(d.feed(sb.encode(0x12, 2)), [(0x12, 2, b"")])

    def test_bad_length(self):
        for ln in (0, 1, 129, 200):
            d = sb.Decoder()
            self.assertEqual(d.feed(bytes([0xA5, ln]) + b"\x01\x02\x03" + sb.encode(0x12, 4)), [(0x12, 4, b"")])
            self.assertEqual(d.stats["bad_len"], 1)

    def test_garbage_between_frames(self):
        rnd = random.Random(3)
        frames = [sb.encode(0x12, i) for i in range(20)]
        stream = b"".join(bytes(rnd.choice([b for b in range(256) if b != 0xA5]) for _ in range(rnd.randrange(40))) + f
                          for f in frames)
        self.assertEqual([s for _, s, _ in sb.Decoder().feed(stream)], list(range(20)))

    def test_random_garbage_never_crashes(self):
        rnd = random.Random(11)
        d = sb.Decoder()
        for _ in range(200):
            d.feed(bytes(rnd.randrange(256) for _ in range(rnd.randrange(64))))
        self.assertEqual(d.feed(sb.encode(0x12, 77)), [(0x12, 77, b"")])

    def test_plus_plus_plus_between_frames(self):
        d = sb.Decoder()
        out = d.feed(sb.encode(0x12, 1) + b"+++" + sb.encode(0x12, 2) + b"+++ATH0\r")
        self.assertEqual([s for _, s, _ in out], [1, 2])
        self.assertEqual(d.stats["escapes"], 2)

    def test_raw_plus_inside_frame_cuts_it(self):
        d = sb.Decoder()
        f = sb.encode(0x10, 1, lenstr(b"ABC"))
        self.assertEqual(d.feed(f[:4] + b"+++" + f[4:]), [])
        self.assertEqual(d.stats["aborted"], 1)
        self.assertEqual(d.stats["escapes"], 1)

    def test_bad_escape_cuts_frame(self):
        d = sb.Decoder()
        d.feed(bytes([0xA5, 0x7D, 0x41]))
        self.assertEqual(d.stats["aborted"], 1)
        d = sb.Decoder()
        self.assertEqual(d.feed(bytes([0xA5, 0x7D, 0x41, 2, 0x12, 1]) + sb.encode(0x12, 3)), [(0x12, 3, b"")])
        self.assertEqual(d.stats["aborted"], 1)

    def test_reattach_sync_run(self):
        self.assertEqual(sb.Decoder().feed(b"\xA5" * 8 + sb.encode(0x01, 1, hello_body())),
                         [(0x01, 1, hello_body())])


class Logic(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "netlink_player.txt")
        self.h = sb.Helper(self.path)
        self.call = self.h.new_call()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def ask(self, t, seq, body=b"", call=None):
        r = self.h.handle(call or self.call, t, seq, body)
        if r is None:
            return None
        out = sb.Decoder().feed(r)
        self.assertEqual(len(out), 1)
        return out[0]

    def welcome(self, seq=1, call=None):
        t, s, body = self.ask(sb.T_HELLO, seq, hello_body(), call)
        self.assertEqual((t, s), (sb.T_WELCOME, seq))
        ver, caps, n = body[0], struct.unpack(">I", body[1:5])[0], body[5]
        name = body[6:6 + n].decode()
        self.assertEqual(len(body), 6 + n + 4)
        return ver, caps, name

    def test_hello_welcome_without_name(self):
        self.assertEqual(self.welcome(), (sb.VERSION, sb.CAPS & ~(sb.CAP_PEERS | sb.CAP_PLAY), ""))
        self.assertEqual((self.h.game, self.h.title), (GAME, "DIE HARD ARCADE"))

    def test_seq_echoed(self):
        self.welcome(seq=200)
        self.assertEqual(self.ask(sb.T_POLL, 33)[:2], (sb.T_STATE, 33))

    def test_old_saturn_refused(self):
        self.assertEqual(self.ask(sb.T_HELLO, 1, hello_body(ver=0)), (sb.T_ERROR, 1, bytes([sb.E_VERSION, sb.VERSION])))
        self.assertEqual(self.ask(sb.T_POLL, 2)[2][0], sb.E_NEED_HELLO)

    def test_short_hello(self):
        self.assertEqual(self.ask(sb.T_HELLO, 1, b"\x01\x00")[2][0], sb.E_BAD_BODY)
        self.assertEqual(self.ask(sb.T_HELLO, 1, hello_body()[:-3])[2][0], sb.E_BAD_BODY)

    def test_requests_need_hello(self):
        for t in (sb.T_SET_NAME, sb.T_MY_GAME, sb.T_POLL, sb.T_BYE):
            self.assertEqual(self.ask(t, 5, lenstr(b"BOB"))[2][0], sb.E_NEED_HELLO)
        self.assertFalse(os.path.exists(self.path))

    def test_set_name_persists_and_survives_a_new_helper(self):
        self.welcome()
        self.assertEqual(self.ask(sb.T_SET_NAME, 2, lenstr(b"RYAN")), (sb.T_OK, 2, b"\x00\x00"))
        with open(self.path) as f:
            self.assertEqual(f.read(), "RYAN\n")
        self.assertEqual(self.welcome(seq=3)[2], "RYAN")
        h2 = sb.Helper(self.path)       # helper restarted: a power-cycled host
        self.h = h2
        self.assertEqual(self.welcome(seq=4, call=h2.new_call())[2], "RYAN")

    def test_name_rules(self):
        self.welcome()
        for good in (b"ATH0", b"A", b"AB CD.!?_-09", b"Z"):
            self.assertEqual(self.ask(sb.T_SET_NAME, 1, lenstr(good))[0], sb.T_OK, good)
        for bad in (b"", b"   ", b"lower", b"ABCDEFGHIJKLM", b"A+B", b"A\x00", b"\xff"):
            self.assertEqual(self.ask(sb.T_SET_NAME, 1, lenstr(bad))[2][0], sb.E_BAD_NAME, bad)
        self.assertEqual(self.ask(sb.T_SET_NAME, 1, b"\x05AB")[2][0], sb.E_BAD_NAME)    # length past the body
        with open(self.path) as f:
            self.assertEqual(f.read(), "Z\n")

    def test_store_failure_reported(self):
        self.h = sb.Helper(os.path.join(self.dir, "missing", "p.txt"))
        self.welcome(call=self.call)
        self.assertEqual(self.ask(sb.T_SET_NAME, 1, lenstr(b"BOB"))[2][0], sb.E_STORE)

    def test_daemon_written_file_is_read(self):
        with open(self.path, "w") as f:
            f.write("  mister one \n")
        self.assertEqual(self.welcome()[2], "MISTER ONE")
        with open(self.path, "w") as f:
            f.write("bad*name\n")
        self.assertEqual(self.welcome()[2], "")

    def test_my_game(self):
        self.welcome()
        body = struct.pack(">I", 0x299ABC16) + lenstr(b"LAST BRONX")
        self.assertEqual(self.ask(sb.T_MY_GAME, 7, body)[0], sb.T_OK)
        self.assertEqual((self.h.game, self.h.title), (0x299ABC16, "LAST BRONX"))
        self.assertEqual(self.ask(sb.T_MY_GAME, 8, b"\x00\x01")[2][0], sb.E_BAD_BODY)

    def test_poll_state_has_no_peers(self):
        self.welcome()
        self.assertEqual(self.ask(sb.T_POLL, 9), (sb.T_STATE, 9, b"\x00\x00"))

    def test_unknown_types_ignored(self):
        self.welcome()
        for t in (0x00, 0x1B, 0x23, 0x39, 0x7E, 0xFF):
            self.assertIsNone(self.h.handle(self.call, t, 1, b""))


class Socket(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "netlink_player.txt")
        self.srv = sb.Server(sb.Helper(self.path), "127.0.0.1", 0)
        self.stop = False
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def loop(self):
        while not self.stop:
            self.srv.step(0.05)

    def tearDown(self):
        self.stop = True
        self.t.join()
        self.srv.close()
        shutil.rmtree(self.dir)

    def connect(self):
        s = socket.create_connection(self.srv.addr, timeout=2)
        return s, sb.Decoder()

    def recv_frame(self, s, d):
        while True:
            out = d.feed(s.recv(4096))
            if out:
                return out[0]

    def test_session_over_tcp_with_noise(self):
        s, d = self.connect()
        s.sendall(b"\r\nCONNECT 28800\r\n" + b"\xA5" * 8 + bytes([0x7D, 0x41]) + sb.encode(0x01, 1, hello_body()))
        self.assertEqual(self.recv_frame(s, d)[:2], (sb.T_WELCOME, 1))
        s.sendall(stuffed_crc(bytes([5, 0x10, 2, 3]) + b"BAD") + sb.encode(0x10, 3, lenstr(b"ATH0")))
        self.assertEqual(self.recv_frame(s, d), (sb.T_OK, 3, b"\x00\x00"))
        s.sendall(b"+++")
        time.sleep(0.1)
        s.sendall(b"ATH0\r")
        s.close()
        s, d = self.connect()            # the Saturn redials: same helper, name kept
        s.sendall(sb.encode(0x01, 1, hello_body()))
        t, _, body = self.recv_frame(s, d)
        self.assertEqual(body[6:6 + body[5]], b"ATH0")
        s.close()

    def test_bye_ends_the_call(self):
        s, d = self.connect()
        s.sendall(sb.encode(0x01, 1, hello_body()))
        self.assertEqual(self.recv_frame(s, d)[0], sb.T_WELCOME)
        s.sendall(sb.encode(sb.T_BYE, 2, b"\x00"))
        self.assertEqual(self.recv_frame(s, d)[:2], (sb.T_OK, 2))
        s.sendall(b"+++")                           # its hang-up follows; the call takes it, then ends it
        t0 = time.monotonic()
        s.settimeout(sb.BYE_LINGER_S + 2)
        self.assertEqual(s.recv(10), b"")
        self.assertGreater(time.monotonic() - t0, sb.BYE_LINGER_S - 1)
        s.close()

    def test_silence_after_loading_ends_the_call(self):
        s, d = self.connect()
        s.sendall(sb.encode(0x01, 1, hello_body(ver=5)))
        self.assertEqual(self.recv_frame(s, d)[0], sb.T_WELCOME)
        s.sendall(sb.encode(sb.T_LOADING, 2, struct.pack(">IB", GAME, 0)))
        self.assertEqual(self.recv_frame(s, d)[:2], (sb.T_OK, 2))
        t = time.monotonic()
        s.settimeout(sb.LOADING_DROP_S + 2)
        self.assertEqual(s.recv(10), b"")
        self.assertGreaterEqual(time.monotonic() - t, sb.LOADING_DROP_S - 0.1)
        s.close()

    def test_new_call_replaces_old(self):
        a, _ = self.connect()
        b, d = self.connect()
        b.sendall(sb.encode(0x01, 1, hello_body()))
        self.assertEqual(self.recv_frame(b, d)[0], sb.T_WELCOME)
        a.settimeout(2)
        self.assertEqual(a.recv(10), b"")          # old call closed by the helper
        a.close()
        b.close()


class KeepLine(unittest.TestCase):
    """--keep-line: after LOADING the call waits for the booted disc's reattach instead of the quiet hang-up."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.t = 1000.0
        self.srv = sb.Server(sb.Helper(os.path.join(self.dir, "p.txt")), "127.0.0.1", 0, clock=lambda: self.t)
        self.srv.keep_line_s = 60.0

    def tearDown(self):
        self.srv.close()
        shutil.rmtree(self.dir)

    def step(self, n=3):
        for _ in range(n):
            self.srv.step(0.02)

    def frame(self, s, d):
        s.setblocking(False)
        for _ in range(100):
            self.srv.step(0.02)
            try:
                data = s.recv(4096)
            except BlockingIOError:
                continue
            out = d.feed(data)
            if out:
                return out[0]
        self.fail("no frame")

    def loading(self):
        s = socket.create_connection(self.srv.addr, timeout=2)
        d = sb.Decoder()
        s.sendall(sb.encode(0x01, 1, hello_body(ver=5)))
        self.assertEqual(self.frame(s, d)[0], sb.T_WELCOME)
        s.sendall(sb.encode(sb.T_LOADING, 2, struct.pack(">IB", GAME, 0)))
        self.assertEqual(self.frame(s, d)[:2], (sb.T_OK, 2))
        return s, d

    def advance(self, secs):
        self.t += secs
        self.step()

    def test_the_disc_reattaches_on_the_kept_call(self):
        s, d = self.loading()
        with self.assertLogs(sb.log, "INFO") as logs:
            self.advance(sb.LOADING_DROP_S + 1)
            self.advance(20)
            self.assertIsNotNone(self.srv.conn, "hung up during the wait")
            s.sendall(b"\xA5" * 8 + sb.encode(0x01, 1, hello_body(ver=5)))      # the booted disc, carrier still up
            self.assertEqual(self.frame(s, d)[0], sb.T_WELCOME)
        text = "\n".join(logs.output)
        self.assertIn("keep-line: waiting for reattach", text)
        self.assertIn("keep-line: reattached after 24.0 s", text)
        self.advance(120)                   # back in control mode: no LOADING bound left to hang up on
        self.assertIsNotNone(self.srv.conn)
        s.close()

    def test_no_reattach_hangs_up_at_the_bound(self):
        s, d = self.loading()
        with self.assertLogs(sb.log, "INFO") as logs:
            self.advance(sb.LOADING_DROP_S + 1)
            self.advance(50)
            self.assertIsNotNone(self.srv.conn)
            self.advance(10)
            self.assertIsNone(self.srv.conn)
        self.assertIn("keep-line: no reattach after 64.0 s: hanging up", "\n".join(logs.output))
        s.settimeout(2)
        self.assertEqual(s.recv(10), b"")
        s.close()

    def test_off_by_default(self):
        self.assertEqual(sb.Server(sb.Helper(os.path.join(self.dir, "q.txt")), "127.0.0.1", 0).keep_line_s, 0.0)

    def test_an_igr_diag_line_is_logged_between_frames_and_split_across_reads(self):
        head = b"IGR1 060003C0 FFFFFFA5 00004F22 D6FD7BE3 00000100"
        line = head + b" %02X\r\n" % (sum(head) & 0xFF)
        s = socket.create_connection(self.srv.addr, timeout=2)
        d = sb.Decoder()
        with self.assertLogs(sb.log, "INFO") as logs:
            s.sendall(sb.encode(0x01, 1, hello_body(ver=5)) + line[:20])
            self.assertEqual(self.frame(s, d)[0], sb.T_WELCOME)
            s.sendall(line[20:] + sb.encode(sb.T_LOADING, 2, struct.pack(">IB", GAME, 0)))
            self.assertEqual(self.frame(s, d)[:2], (sb.T_OK, 2))
        self.assertIn("call 1: IGR diag: start front=aether execdmp=060003C0 (guard) stub sum=FFFFFFA5 (sealed) "
                      "first=00004F22 last=D6FD7BE3 -> kept", "\n".join(logs.output))
        s.close()
        self.assertEqual(sb.build_parser().parse_args([]).keep_line, 0.0)
        self.srv.keep_line_s = 0.0
        s, _ = self.loading()
        self.advance(sb.LOADING_DROP_S + 0.1)
        self.assertIsNone(self.srv.conn)
        s.close()


class KeepReturn(unittest.TestCase):
    """--keep-line: a disc's way back to its menu (BYE_KEEP) and a game's reset keep the call for the menu's HELLO."""
    setUp, tearDown, step, frame, advance = KeepLine.setUp, KeepLine.tearDown, KeepLine.step, KeepLine.frame, \
        KeepLine.advance

    def hello(self, s, d, seq=1):
        s.sendall(b"\xA5" * 8 + sb.encode(0x01, seq, hello_body(ver=5)))
        f = self.frame(s, d)
        self.assertEqual(f[0], sb.T_WELCOME)
        return struct.unpack(">I", f[2][1:5])[0]

    def bye(self, keep=True):
        s = socket.create_connection(self.srv.addr, timeout=2)
        d = sb.Decoder()
        self.assertTrue(self.hello(s, d) & sb.CAP_KEEP_LINE)
        s.sendall(sb.encode(sb.T_BYE, 2, bytes([sb.BYE_KEEP if keep else 0])))
        self.assertEqual(self.frame(s, d)[:2], (sb.T_OK, 2))
        return s, d

    def reset(self):
        """A lockstep call whose game reset our Saturn (the RESET went out LS_QUIET_S ago): the server's drop."""
        s = socket.create_connection(self.srv.addr, timeout=2)
        d = sb.Decoder()
        self.hello(s, d)
        c = self.srv.conn
        c.update(mode="lockstep", ls_dec=sb.Decoder(), reset_t=self.t)
        self.t += sb.LS_QUIET_S + 0.1
        self.srv._drop_line("our Saturn was reset: its line is free for its next call")
        return s, d

    def test_the_menu_reattaches_after_bye_keep(self):
        with self.assertLogs(sb.log, "INFO") as logs:
            s, d = self.bye()
            self.advance(6)
            self.assertIsNotNone(self.srv.conn, "hung up on BYE_KEEP")
            self.hello(s, d, 3)
        text = "\n".join(logs.output)
        self.assertIn("keep-line: return (BYE: the Saturn hangs up)", text)
        self.assertIn("keep-line: return: reattached after 6.0 s (HELLO)", text)
        self.advance(120)
        self.assertIsNotNone(self.srv.conn)
        s.close()

    def test_no_menu_after_bye_keep_hangs_up_at_the_bound(self):
        s, d = self.bye()
        with self.assertLogs(sb.log, "INFO") as logs:
            self.advance(55)
            self.assertIsNotNone(self.srv.conn)
            self.advance(10)
            self.assertIsNone(self.srv.conn)
        self.assertIn("keep-line: return: no reattach after 65.0 s: hanging up", "\n".join(logs.output))
        s.settimeout(2)
        self.assertEqual(s.recv(10), b"")
        s.close()

    def test_the_menu_reattaches_after_a_games_reset(self):
        with self.assertLogs(sb.log, "INFO") as logs:
            s, d = self.reset()
            self.advance(5)
            self.assertEqual(self.srv.conn["mode"], "control")
            self.hello(s, d, 3)
        text = "\n".join(logs.output)
        self.assertIn("keep-line: return (our Saturn was reset", text)
        self.assertIn("keep-line: return: reattached after 5.", text)
        s.close()

    def test_no_menu_after_a_games_reset_hangs_up_at_the_bound(self):
        s, d = self.reset()
        self.advance(55)
        self.assertIsNotNone(self.srv.conn)
        self.advance(10)
        self.assertIsNone(self.srv.conn)
        s.close()

    def test_off_by_default(self):
        self.srv.keep_line_s = 0.0
        with self.assertLogs(sb.log, "INFO") as logs:
            s = socket.create_connection(self.srv.addr, timeout=2)
            d = sb.Decoder()
            self.assertFalse(self.hello(s, d) & sb.CAP_KEEP_LINE)
            s.sendall(sb.encode(sb.T_BYE, 2, bytes([sb.BYE_KEEP])))       # a disc that sent it anyway: the call ends
            self.assertEqual(self.frame(s, d)[:2], (sb.T_OK, 2))
            self.step()
            self.assertIsNone(self.srv.conn)
            s.close()
            s, d = self.reset()
            self.assertIsNone(self.srv.conn)
            s.close()
        self.assertNotIn("keep-line", "\n".join(logs.output))

    def test_plain_bye_still_hangs_up(self):
        s, d = self.bye(keep=False)
        self.step()
        self.assertIsNone(self.srv.conn)
        s.close()


def marker_hello(seq=1, caps=3):
    return b"\xA5" * 8 + sb.encode(0x01, seq, hello_body(ver=5, caps=caps))


class WrongRate(unittest.TestCase):
    """A re-attach try at the wrong UART divisor: what the call's modem passes on is noise to the helper."""

    def test_the_model_is_the_identity_at_the_same_rate(self):
        data = bytes(range(256))
        self.assertEqual(rate_change(data, 8, 8), data)
        self.assertEqual(rate_change(data, 4, 4), data)
        self.assertNotEqual(rate_change(data, 4, 8), data)

    def test_garbage_from_the_wrong_rate_then_a_valid_hello_is_accepted(self):
        pluses = 0
        for title in (b"DIE HARD ARCADE", b"LINK TEST", b"SATURN ONLINE", b"BOMBERMAN", b"GUARDIAN HEROES"):
            for caps, seq in ((3, 1), (0x0002E0FF, 2), (0x7FFFF, 3)):
                body = hello_body(ver=5, caps=caps, title=title)
                hello = b"\xA5" * 8 + sb.encode(0x01, seq, body)
                for tx, rx in ((4, 8), (8, 4)):
                    for lead in range(1, 40):
                        junk = rate_change(hello * 4, tx, rx, lead)
                        self.assertTrue(junk)
                        self.assertNotIn(0xA5, junk)            # so no frame starts inside it
                        pluses += junk.count(b"+")
                        d = sb.Decoder()
                        self.assertEqual(d.feed(junk + hello), [(0x01, seq, body)])
                        self.assertEqual(d.stats["escapes"], 0, (title, caps, tx, rx, lead))
        self.assertGreater(pluses, 0)                           # the sweep reaches the decoder's plus counting

    def test_a_wrong_rate_try_cut_short_by_the_right_one(self):
        hello = marker_hello()
        for tx, rx in ((4, 8), (8, 4)):
            junk = rate_change(hello * 4, tx, rx)
            for cut in range(1, len(junk), 7):
                self.assertEqual(sb.Decoder().feed(junk[:cut] + hello), [(0x01, 1, hello_body(ver=5))], (tx, rx, cut))

    def test_a_wrong_rate_try_never_holds_the_modems_escape(self):
        for title in (b"DIE HARD ARCADE", b"LINK TEST", b"SATURN ONLINE", b"BOMBERMAN"):
            hello = b"\xA5" * 8 + sb.encode(0x01, 1, hello_body(ver=5, caps=0x0002E0FF, title=title))
            for tx, rx in ((4, 8), (8, 4)):
                for lead in range(1, 40):
                    self.assertNotIn(b"+++", rate_change(hello * 4, tx, rx, lead), (title, tx, rx, lead))


class KeepLineWrongRate(unittest.TestCase):
    """--keep-line: a disc whose first re-attach try is at the wrong divisor re-attaches on its second."""
    setUp, tearDown, step, frame, advance, loading = KeepLine.setUp, KeepLine.tearDown, KeepLine.step, \
        KeepLine.frame, KeepLine.advance, KeepLine.loading

    def test_a_wrong_rate_try_then_the_right_one_reattaches_once(self):
        for tx, rx in ((4, 8), (8, 4)):
            s, d = self.loading()
            with self.assertLogs(sb.log, "INFO") as logs:
                self.advance(sb.LOADING_DROP_S + 1)
                s.sendall(rate_change(marker_hello() * 4, tx, rx))
                self.advance(3)
                self.assertIsNotNone(self.srv.conn)
                s.sendall(marker_hello())
                self.assertEqual(self.frame(s, d)[0], sb.T_WELCOME)
            text = "\n".join(logs.output)
            self.assertEqual(text.count("keep-line: reattached after"), 1, (tx, rx))
            s.close()
            self.srv.close()
            self.setUp()


class KeepReturnWrongRate(unittest.TestCase):
    """--keep-line: the menu's or the disc's re-attach after BYE_KEEP or a game's reset, its first try at the wrong
    divisor."""
    setUp, tearDown, step, frame, advance = KeepLine.setUp, KeepLine.tearDown, KeepLine.step, KeepLine.frame, \
        KeepLine.advance
    hello, bye, reset = KeepReturn.hello, KeepReturn.bye, KeepReturn.reset

    def check(self, start, why):
        with self.assertLogs(sb.log, "INFO") as logs:
            s, d = start()
            self.advance(3)
            s.sendall(rate_change(marker_hello(3) * 4, 4, 8))
            self.advance(3)
            self.assertIsNotNone(self.srv.conn)
            self.hello(s, d, 3)
        text = "\n".join(logs.output)
        self.assertIn(why, text)
        self.assertEqual(text.count("reattached after"), 1)
        self.assertNotIn("relay", text)
        s.close()

    def test_the_menu_reattaches_after_bye_keep_and_a_wrong_rate_try(self):
        self.check(self.bye, "keep-line: return: reattached after 6.0 s (HELLO)")

    def test_the_menu_reattaches_after_a_games_reset_and_a_wrong_rate_try(self):
        self.check(self.reset, "keep-line: return: reattached after 6.")


class DteLines(unittest.TestCase):
    def line(self, head):
        return head + b" %02X\r\n" % (sum(head) & 0xFF)

    def test_dte_and_ati_lines_are_logged_split_and_noisy(self):
        stream = (b"junk\xa5\x06" + self.line(b"SBDTE 4 F 1 12") + bytes(range(200)) +
                  self.line(b"SBATI SEGA NetLink Adapter MP1.00") + self.line(b"SBATI ") + self.line(b"SBDTE 8 D 0 0"))
        dd, got = sb.DteDiag(), []
        for i in range(len(stream)):
            got += dd.feed(stream[i:i + 1])
        self.assertEqual(got, ["dte: div 4 (file), try 1, pre-dial 12 fields", "ati: 'SEGA NetLink Adapter MP1.00'",
                               "ati: ''", "dte: div 8 (default), dialled here, pre-dial 0 fields"])

    def test_a_changed_byte_is_dropped(self):
        a = bytearray(self.line(b"SBDTE 8 N 2 0"))
        a[6] = ord("4")
        self.assertEqual(sb.DteDiag().feed(bytes(a)), [])

    def test_the_lines_are_noise_to_the_frame_parser(self):
        for ln in (self.line(b"SBDTE 4 F 1 12"), self.line(b"SBATI SEGA NetLink Adapter MP1.00")):
            d = sb.Decoder()
            self.assertEqual(d.feed(ln + sb.encode(0x12, 4)), [(0x12, 4, b"")])
            self.assertEqual(d.stats["escapes"], 0)

    def test_the_line_from_the_c_side_is_the_line_parsed_here(self):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("no host cc")
        tmp = tempfile.mkdtemp()
        try:
            exe = os.path.join(tmp, "csbdte")
            subprocess.check_call([cc, "-std=gnu99", "-DSBDTE_HOST", "-I", os.path.join(HERE, "stub"), "-I", REPO, "-o", exe,
                                   os.path.join(HERE, "csbdte_main.c"), os.path.join(REPO, "sbdte.c")])
            out = subprocess.run([exe, "line", "4", "F", "2", "0"], stdout=subprocess.PIPE, check=True).stdout
        finally:
            shutil.rmtree(tmp)
        self.assertEqual(sb.DteDiag().feed(out.rstrip(b"\n") + b"\r\n"), ["dte: div 4 (file), try 2, pre-dial 0 fields"])

    def test_the_server_logs_the_line_after_hello(self):
        srv = KeepLine("setUp")
        srv.setUp()
        try:
            s = socket.create_connection(srv.srv.addr, timeout=2)
            d = sb.Decoder()
            with self.assertLogs(sb.log, "INFO") as logs:
                s.sendall(sb.encode(0x01, 1, hello_body(ver=5)) + self.line(b"SBDTE 4 F 2 0"))
                self.assertEqual(srv.frame(s, d)[0], sb.T_WELCOME)
                srv.step()
            self.assertIn("call 1: dte: div 4 (file), try 2, pre-dial 0 fields", "\n".join(logs.output))
            s.close()
        finally:
            srv.tearDown()


class Process(unittest.TestCase):
    def test_launch_contract_env(self):
        d = tempfile.mkdtemp()
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            pf = os.path.join(d, "netlink_player.txt")
            env = dict(os.environ, SBHELPER_HOST="127.0.0.1", SBHELPER_PORT=str(port), SBHELPER_PLAYER_FILE=pf,
                       SBHELPER_NETLINK=d, SBHELPER_UDP_PORT="0")
            p = subprocess.Popen([sys.executable, SUT], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                for _ in range(50):
                    try:
                        s = socket.create_connection(("127.0.0.1", port), timeout=2)
                        break
                    except OSError:
                        time.sleep(0.1)
                dec = sb.Decoder()
                s.sendall(sb.encode(0x01, 1, hello_body()) + sb.encode(0x10, 2, lenstr(b"PROC")))
                got = []
                while len(got) < 2:
                    got += dec.feed(s.recv(4096))
                self.assertEqual([g[0] for g in got], [sb.T_WELCOME, sb.T_OK])
                s.close()
                with open(pf) as f:
                    self.assertEqual(f.read(), "PROC\n")
            finally:
                p.terminate()
                out = p.communicate(timeout=5)[0].decode()
            self.assertIn("listening on 127.0.0.1:%d" % port, out)
            self.assertIn("HELLO ver 1 caps 00000003 game A007FED9", out)
            self.assertIn("SET_NAME 'PROC' stored", out)
        finally:
            shutil.rmtree(d)

    def test_matchmaker_falls_back_when_netlink_py_cannot_import(self):
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "netlink.py"), "w") as f:
                f.write("import requests_absent_here\n")
            sys.modules.pop("netlink", None)
            mm = sb.default_matchmaker(d)
            self.assertIsInstance(mm, sb.HttpMatchmaker)
            self.assertEqual(mm.url, "https://saturn.dreampipe.net/match_service.php")
            self.assertTrue(mm.UA.startswith("Mozilla/5.0"))
        finally:
            sys.path[:] = [p for p in sys.path if not p.startswith(d)]
            sys.modules.pop("netlink", None)
            shutil.rmtree(d)


class CrossCheckC(unittest.TestCase):
    """sbframe.c (the Saturn's framing) against this file's, built for the host."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.dir, "cframe")
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-I", REPO, "-o", cls.exe,
                               os.path.join(HERE, "cframe_main.c"),
                               os.environ.get("SBFRAME_UNDER_TEST") or os.path.join(REPO, "sbframe.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_encode_matches(self):
        rnd = random.Random(5)
        for _ in range(60):
            body = bytes(rnd.choice([0xA5, 0x7D, 0x2B, rnd.randrange(256)]) for _ in range(rnd.randrange(0, 127)))
            t, s = rnd.randrange(256), rnd.randrange(256)
            out = subprocess.check_output([self.exe, "enc", str(t), str(s), body.hex()]).decode().strip()
            self.assertEqual(out, sb.encode(t, s, body).hex())

    def c_decode(self, stream):
        out = subprocess.run([self.exe, "dec"], input=bytes(stream).hex().encode(), stdout=subprocess.PIPE,
                             check=True).stdout.decode().split("\n")
        frames = [tuple(l.split(" ")) for l in out if l and not l.startswith("bad")]
        return frames, int([l for l in out if l.startswith("bad")][0].split()[1])

    def test_drop_counts_match(self):
        f = sb.encode(0x12, 1, b"\x7d\xa5")
        cases = [(bytes([0xA5, 0x7D, 0x41]), 1), (bytes([0xA5, 0x01]), 1), (bytes([0xA5, 0x81]), 1),
                 (f[:4] + b"+", 1), (f[:3] + f, 1), (stuffed_crc(bytes([2, 0x12, 1])), 1), (f, 0), (b"+++" + f, 0)]
        for stream, want in cases:
            d = sb.Decoder()
            d.feed(stream)
            py = d.stats["aborted"] + d.stats["bad_crc"] + d.stats["bad_len"]
            self.assertEqual((py, self.c_decode(stream)[1]), (want, want), stream.hex())

    def test_decode_matches_under_faults(self):
        rnd = random.Random(9)
        stream = bytearray()
        for i in range(80):
            f = bytearray(sb.encode(rnd.randrange(256), i, bytes(rnd.randrange(256) for _ in range(rnd.randrange(40)))))
            fault = rnd.randrange(6)
            if fault == 1:
                f[rnd.randrange(1, len(f))] ^= 1 << rnd.randrange(8)
            elif fault == 2:
                f = f[:rnd.randrange(1, len(f))]
            elif fault == 3:
                f = bytearray(b"+++") + f
            elif fault == 4:
                f = bytearray(rnd.randrange(256) for _ in range(rnd.randrange(20))) + f
            stream += f
        py = sb.Decoder().feed(bytes(stream))
        out = subprocess.run([self.exe, "dec"], input=stream.hex().encode(), stdout=subprocess.PIPE,
                             check=True).stdout.decode().split("\n")
        c = [tuple(l.split(" ")) for l in out if l and not l.startswith("bad")]
        self.assertGreater(len(py), 40)
        self.assertEqual(c, [(str(t), str(s), b.hex()) for t, s, b in py])


if __name__ == "__main__":
    unittest.main()
