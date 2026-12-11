#!/usr/bin/env python3
"""--debug-remote: `sbhelper.py ctl` on the helper's unix socket, PAD to a disc that says CAP_DEBUG (a control frame
before a reply, or LT_CTRL in the link test stream), LOAD to a menu, and sbc.c / smpcpad.c taking PAD on the host.
/usr/bin/python3 -m unittest -v test_debug_remote"""

import importlib.util
import os
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import sys
import threading
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
SUT = os.environ.get("SBHELPER_UNDER_TEST") or os.path.join(REPO, "helper", "sbhelper.py")
_spec = importlib.util.spec_from_file_location("sbhelper", SUT)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)

GAME = 0xA007FED9
LT_MATCH = 0x4C4E4B54
CAP_DEBUG, CAP_LOADS_DISCS, CAP_LINKTEST, CAP_MENU_RETURN = 0x10000, 0x100, 0x1000, 0x2000
T_PAD, LTC_PAD = 0x60, 0x13


def hello_body(caps, game=GAME, title=b"DIE HARD ARCADE", ver=5):
    return bytes([ver]) + struct.pack(">II", caps, game) + bytes([len(title)]) + title


class Wire(unittest.TestCase):
    def test_pad_body_layout(self):
        self.assertEqual(sb.pad_body(3, 0x000F, 20), bytes([3, 0x00, 0x0F, 20]))
        self.assertEqual(sb.pad_body(256, 0x8004, 300), bytes([0, 0x80, 0x04, 255]))

    def test_buttons(self):
        self.assertEqual(sb.parse_pad("A"), 0x0004)
        self.assertEqual(sb.parse_pad("a+b+c+start"), 0x000F)
        self.assertEqual(sb.parse_pad("UP,R"), 0x8010)
        self.assertEqual(sb.parse_pad("0x0800"), 0x0800)
        self.assertEqual(sb.pad_names(0x000F), "B+C+A+START")
        with self.assertRaises(ValueError):
            sb.parse_pad("A+Q")

    def test_frame_round_trip(self):
        f = sb.encode(sb.T_PAD, 0, sb.pad_body(7, 0x0008, 8))
        self.assertEqual(sb.Decoder().feed(f), [(T_PAD, 0, bytes([7, 0, 8, 8]))])
        p = sb.lt_pack(sb.LT_CTRL, bytes([sb.LTC_PAD]) + sb.pad_body(7, 0x0008, 8), 0)
        self.assertEqual(sb.LtParser().feed(p), [(sb.LT_CTRL, bytes([LTC_PAD, 7, 0, 8, 8]), len(p))])


class Ctl(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.t = 1000.0
        self.srv = sb.Server(sb.Helper(os.path.join(self.dir, "p.txt"), shelf=sb.GameShelf(folders=[])),
                             "127.0.0.1", 0, clock=lambda: self.t)
        self.path = sb.ctl_path(os.path.join(self.dir, "sbhelper_state.json"))
        self.srv.debug = sb.DebugRemote(self.srv, self.path)
        self.srv.helper.debug_caps = sb.CAP_DEBUG

    def tearDown(self):
        self.srv.close()
        shutil.rmtree(self.dir)

    def ctl_start(self, *words):
        box = {}
        th = threading.Thread(target=lambda: box.update(r=sb.ctl_request(self.path, list(words), timeout=5)))
        th.start()
        for _ in range(50):             # until the helper has it
            self.srv.step(0.02)
            if not self.srv.debug.clients and (self.srv.debug.jobs or "r" in box):
                break
        return th, box

    def ctl_end(self, th, box):
        for _ in range(100):
            if "r" in box:
                break
            self.srv.step(0.02)
        th.join(5)
        return box["r"]

    def ctl(self, *words):
        return self.ctl_end(*self.ctl_start(*words))

    def frames(self, s, d, n=1):
        s.setblocking(False)
        out = []
        for _ in range(100):
            self.srv.step(0.02)
            try:
                out += d.feed(s.recv(4096))
            except BlockingIOError:
                pass
            if len(out) >= n:
                return out
        self.fail("frames %r" % out)

    def call(self, caps, game=GAME, title=b"DIE HARD ARCADE"):
        s = socket.create_connection(self.srv.addr, timeout=2)
        d = sb.Decoder()
        s.sendall(sb.encode(sb.T_HELLO, 1, hello_body(caps, game, title)))
        t, _, body = self.frames(s, d)[0]
        self.assertEqual(t, sb.T_WELCOME)
        self.addCleanup(s.close)
        return s, d, struct.unpack(">I", body[1:5])[0]

    def test_socket_is_private_and_status_answers(self):
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        code, text = self.ctl("status")
        self.assertEqual(code, 0)
        self.assertIn("call: none", text)
        self.assertIn("where: no call", text)

    def test_status_names_the_disc_and_its_hello(self):
        self.call(0x5F | CAP_DEBUG)
        self.t += 2.5
        code, text = self.ctl("status")
        self.assertIn("where: disc A007FED9 DIE HARD ARCADE", text)
        self.assertIn("last_hello: 2.5 s ago, caps 0001005F", text)
        self.assertIn("remote_pad: yes", text)

    def test_welcome_says_debug(self):
        _, _, caps = self.call(0x5F | CAP_DEBUG)
        self.assertTrue(caps & CAP_DEBUG)

    def test_pad_goes_before_the_reply_to_the_next_request(self):
        s, d, _ = self.call(0x5F | CAP_DEBUG)
        th, box = self.ctl_start("pad", "A+B", "8")
        self.assertNotIn("r", box)                   # queued until the disc asks something
        s.sendall(sb.encode(sb.T_POLL, 2, b"\x00\x00"))
        got = self.frames(s, d, 2)
        self.assertEqual(got[0], (T_PAD, 0, bytes([1, 0x00, 0x05, 8])))
        self.assertEqual(got[1][:2], (sb.T_STATE, 2))
        code, text = self.ctl_end(th, box)
        self.assertEqual(code, 0, text)
        self.assertTrue(text.startswith("ok pad B+A 8 (seq 1), sent before the reply to 12"), text)

    def test_an_aether_test_card_is_remote_drivable(self):
        """The orchestrated-test chain (the user's requirement, 2026-12-11): release Aether with DEBUG.INI on a test card
        HELLOs with CAP_DEBUG and CAP_UNATTENDED (Aether onglue.c; its caps 0x435F), and a helper run with --debug-remote
        drives it: WELCOME says CAP_DEBUG, ctl status says remote_pad: yes, and a ctl pad reaches the console. The idle
        rule's bit (#20 item 20) must not take any of that away."""
        s, d, caps = self.call(0x435F | CAP_DEBUG | sb.CAP_UNATTENDED, title=b"AETHER")
        self.assertTrue(caps & CAP_DEBUG)
        self.assertIn("remote_pad: yes", self.ctl("status")[1])
        th, box = self.ctl_start("pad", "A", "8")
        s.sendall(sb.encode(sb.T_POLL, 2, b"\x00\x00"))
        self.assertEqual(self.frames(s, d, 2)[0][0], T_PAD)
        self.assertEqual(self.ctl_end(th, box)[0], 0)

    def test_the_next_pad_waits_for_the_last_ones_hold(self):
        s, d, _ = self.call(0x5F | CAP_DEBUG)
        th, box = self.ctl_start("pad", "START", "50")
        s.sendall(sb.encode(sb.T_POLL, 2, b"\x00\x00"))
        self.assertEqual(self.frames(s, d, 2)[0][0], T_PAD)
        self.ctl_end(th, box)
        th, box = self.ctl_start("pad", "A")
        s.sendall(sb.encode(sb.T_POLL, 3, b"\x00\x00"))
        self.assertEqual([f[0] for f in self.frames(s, d)], [sb.T_STATE])       # START still held on the disc
        self.t += 1.2
        s.sendall(sb.encode(sb.T_POLL, 4, b"\x00\x00"))
        got = self.frames(s, d, 2)
        self.assertEqual(got[0], (T_PAD, 0, bytes([2, 0, 4, sb.PAD_FIELDS])))
        self.assertEqual(self.ctl_end(th, box)[0], 0)

    def test_a_disc_without_the_cap_is_refused(self):
        self.call(0x5F)
        code, text = self.ctl("pad", "A")
        self.assertEqual(code, 1)
        self.assertIn("does not take the remote pad", text)

    def test_unknown_button_and_no_call(self):
        self.assertIn("no call", self.ctl("pad", "A")[1])
        self.call(0x5F | CAP_DEBUG)
        code, text = self.ctl("pad", "A+Q")
        self.assertEqual(code, 1)
        self.assertIn("unknown button 'Q'", text)

    def test_not_delivered_in_time(self):
        self.call(0x5F | CAP_DEBUG)
        th, box = self.ctl_start("pad", "A")
        self.t += sb.CTL_WAIT_S + 0.1
        code, text = self.ctl_end(th, box)
        self.assertEqual(code, 1)
        self.assertIn("not delivered", text)

    def test_in_a_lockstep_game_pad_and_menu_go_to_our_seat_and_load_is_refused(self):
        self.call(0x5F | CAP_DEBUG)
        got = []
        ls = types.SimpleNamespace(ctl_pad=lambda pad, fields, what: got.append((pad, fields)) or "ok %s" % what)
        self.srv.debug._lockstep = lambda: ls
        self.srv.conn["mode"] = "lockstep"
        try:
            self.assertEqual(self.ctl("pad", "A+UP", "12"), (0, "ok pad A+UP 12"))
            self.assertEqual(self.ctl("menu")[0], 0)
            self.assertEqual(got, [(0x14, 12), (sb.PAD_ABCS, sb.PAD_COMBO_FIELDS)])
            code, text = self.ctl("load", "SBLINK")
            self.assertEqual(code, 1)
            self.assertIn("in a game (lockstep mode)", text)
            self.srv.conn["mode"] = "relay"
            code, text = self.ctl("pad", "A")
            self.assertEqual(code, 1)
            self.assertIn("in a game (relay mode)", text)
            self.assertEqual(len(got), 2)
        finally:
            self.srv.conn["mode"] = "control"

    def test_menu_holds_the_combo(self):
        s, d, _ = self.call(0x5F | CAP_DEBUG)
        th, box = self.ctl_start("menu")
        s.sendall(sb.encode(sb.T_POLL, 2, b"\x00\x00"))
        self.assertEqual(self.frames(s, d, 2)[0], (T_PAD, 0, bytes([1, 0, 0x0F, sb.PAD_COMBO_FIELDS])))
        self.assertEqual(self.ctl_end(th, box)[0], 0)

    def test_menu_without_the_pad_is_a_load_back(self):
        s, d, _ = self.call(0x5F | CAP_MENU_RETURN)
        th, box = self.ctl_start("menu")
        s.sendall(sb.encode(sb.T_POLL, 2, b"\x00\x00"))
        t, seq, body = self.frames(s, d)[0]
        self.assertEqual((t, seq, body[:5]), (sb.T_LOAD, 2, struct.pack(">IB", sb.LOBBY_PICK, sb.LOAD_RETURN)))
        self.assertEqual(self.ctl_end(th, box)[0], 0)

    def test_load_sblink_from_the_menu(self):
        s, d, _ = self.call(0x5F | CAP_LOADS_DISCS | CAP_DEBUG, game=0, title=b"AETHER")
        part = struct.pack(">I", GAME) + b"\x0fDIE HARD ARCADE" + struct.pack(">I", LT_MATCH) + b"\x09LINK TEST"
        s.sendall(sb.encode(sb.T_MY_GAMES, 2, bytes([1, 0, 2, 0, 2]) + part))
        self.assertEqual(self.frames(s, d)[0][0], sb.T_OK)
        self.assertIn("ok already at the menu", self.ctl("menu")[1])
        th, box = self.ctl_start("load", "SBLINK")
        s.sendall(sb.encode(sb.T_POLL, 3, b"\x00\x00"))
        t, seq, body = self.frames(s, d)[0]
        self.assertEqual((t, seq), (sb.T_LOAD, 3))
        self.assertEqual(body, struct.pack(">IB", LT_MATCH, sb.LOAD_OWN) + b"\x09LINK TEST\x00")
        code, text = self.ctl_end(th, box)
        self.assertEqual(code, 0, text)
        self.assertIn("load 4C4E4B54 LINK TEST", text)
        self.assertEqual(self.ctl("load", "NOPE")[0], 1)

    def test_pad_in_the_link_test_stream(self):
        s, d, _ = self.call(0x5F | CAP_LINKTEST | CAP_DEBUG, game=LT_MATCH, title=b"LINK TEST")
        s.sendall(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.assertEqual(self.frames(s, d)[0][:2], (sb.T_GO_ACK, 2))
        self.assertIn("link test stream", self.ctl("status")[1])
        th, box = self.ctl_start("pad", "A+B+C+START", "20")
        code, text = self.ctl_end(th, box)
        self.assertEqual(code, 0, text)
        p, got = sb.LtParser(), []
        for _ in range(50):
            self.srv.step(0.02)
            try:
                got += p.feed(s.recv(4096))
            except BlockingIOError:
                pass
            if any(sync == sb.LT_CTRL and h[0] == LTC_PAD for sync, h, _ in got):
                break
        self.assertIn(bytes([LTC_PAD, 1, 0, 0x0F, 20]), [h for sync, h, _ in got if sync == sb.LT_CTRL])

    def test_a_held_link_test_stream_is_tried_again_not_spun(self):
        """A lab window holds every byte sent to the Saturn (_to_saturn False): the pad goes after it, same seq."""
        s, d, _ = self.call(0x5F | CAP_LINKTEST | CAP_DEBUG, game=LT_MATCH, title=b"LINK TEST")
        s.sendall(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.frames(s, d)
        lt, sent, real = self.srv.helper.lt, [], self.srv.helper.lt._ctl_out
        lt._ctl_out = lambda typ, body: sent.append(body) and False
        th, box = self.ctl_start("pad", "A")
        self.assertEqual(len(sent), 1)
        self.assertGreater(self.srv.debug.next_due(), 0.05)
        lt._ctl_out = lambda typ, body: sent.append(body) or real(typ, body)
        self.t += 0.2
        code, text = self.ctl_end(th, box)
        self.assertEqual(code, 0, text)
        self.assertEqual([b[0] for b in sent], [1, 1])


class LabHooks(Ctl):
    """--lab with --debug-remote (DebugRemote._lab, driven here with a stand-in Lab; the Server's own lab hooks stay
    off): our menu back online is sent SBLINK; --lab-loop sends an ended session's SBLINK back to the menu and starts
    the next session's Lab once its call is down."""

    def lab(self, ended=False, stopped=None, phase=None, session=True):
        s = types.SimpleNamespace(ended=ended, stopped=stopped) if session else None
        return types.SimpleNamespace(session=s, sid=0x1234567, games=types.SimpleNamespace(phase=phase),
                                     opts=types.SimpleNamespace(session=0x1234567), sb=sb,
                                     log=types.SimpleNamespace(close=lambda: None))

    def menu(self):
        s, d, _ = self.call(0x5F | CAP_LOADS_DISCS | CAP_DEBUG, game=0, title=b"AETHER")
        part = struct.pack(">I", LT_MATCH) + b"\x09LINK TEST"
        s.sendall(sb.encode(sb.T_MY_GAMES, 2, bytes([1, 0, 1, 0, 1]) + part))
        self.assertEqual(self.frames(s, d)[0][0], sb.T_OK)
        return s, d

    def poll(self, s, d, seq):
        s.sendall(sb.encode(sb.T_POLL, seq, b"\x00\x00"))
        return self.frames(s, d)[0]

    def test_the_menu_back_online_is_sent_sblink(self):
        s, d = self.menu()
        lab = self.lab(session=False)
        self.srv.debug._lab(lab)
        self.assertFalse(self.srv.debug.jobs)                 # not before its first POLL
        self.assertEqual(self.poll(s, d, 3)[0], sb.T_STATE)
        self.srv.debug._lab(lab)
        t, _, body = self.poll(s, d, 4)
        self.assertEqual((t, body[:5]), (sb.T_LOAD, struct.pack(">IB", LT_MATCH, sb.LOAD_OWN)))
        self.srv.debug._lab(lab)
        self.assertEqual(self.poll(s, d, 5)[0], sb.T_STATE)  # once a HELLO

    def test_not_while_a_game_step_loads_its_disc_or_the_session_is_over(self):
        s, d = self.menu()
        self.poll(s, d, 3)
        for lab in (self.lab(phase="front"), self.lab(phase="game"), self.lab(ended=True),
                    self.lab(stopped="why")):
            self.srv.debug._lab(lab)
            self.assertFalse(self.srv.debug.jobs, lab)
        self.srv.helper.load = (LT_MATCH, sb.LOAD_OWN)         # the lab's own LOAD (lab_game's LINK phase) goes first
        self.srv.debug._lab(self.lab(phase="link"))
        self.assertFalse(self.srv.debug.jobs)
        self.srv.helper.load = None
        self.srv.debug._lab(self.lab(phase="link"))
        self.assertEqual(self.srv.debug.jobs[0]["game"], LT_MATCH)

    def test_lab_loop_goes_back_to_the_menu_then_starts_the_next_lab(self):
        made = []
        self.srv.debug.lab_loops, self.srv.debug.lab_attach = 2, lambda sbm, h, opts: made.append(opts)
        s, d, _ = self.call(0x5F | CAP_LINKTEST | CAP_DEBUG, game=LT_MATCH, title=b"LINK TEST")
        s.sendall(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.frames(s, d)
        lab = self.lab(ended=True)
        self.srv.debug._lab(lab)
        self.srv.debug.pump()
        p, got = sb.LtParser(), []
        for _ in range(20):
            self.srv.step(0.02)
            try:
                got += p.feed(s.recv(4096))
            except BlockingIOError:
                pass
        self.assertIn(bytes([LTC_PAD, 1, 0, 0x0F, sb.PAD_COMBO_FIELDS]), [h for y, h, _ in got if y == sb.LT_CTRL])
        self.srv.debug._lab(lab)
        self.assertEqual(made, [])                            # SBLINK still on the call
        s.close()
        for _ in range(20):
            self.srv.step(0.02)
        self.srv.debug._lab(lab)
        self.assertEqual(len(made), 1)
        self.assertEqual((made[0].session, made[0].loop, self.srv.debug.lab_loops), (None, 1, 1))

    def test_lab_loop_on_an_sblink_with_no_remote_pad_starts_the_next_session_on_the_call(self):
        """#20 (2EC449B, B 07:37:28): the loop sent A+B+C+START to an SBLINK (fc0a2a25) with no remote pad; it stayed in
        LINK TEST and the loop waited for its call to go down, for good. Without CAP_DEBUG in SBLINK's HELLO the next
        session begins at once on the same call (the disc takes a new session's IDENT), with no combo."""
        made = []

        def attach(sbm, h, opts):
            new = types.SimpleNamespace(opts=opts, gos=[])
            new.on_lt_go = new.gos.append
            made.append(new)
            return new
        self.srv.debug.lab_loops, self.srv.debug.lab_attach = 2, attach
        s, d, _ = self.call(0x5F | CAP_LINKTEST, game=LT_MATCH, title=b"LINK TEST")
        s.sendall(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.frames(s, d)
        lab = self.lab(ended=True)
        lab.ltgo_body = bytes([5, 0, 0])
        self.srv.debug._lab(lab)
        self.assertFalse(self.srv.debug.jobs)                 # no combo for a disc that cannot take it
        self.assertEqual(len(made), 1)
        self.assertEqual((made[0].opts.session, made[0].opts.loop, self.srv.debug.lab_loops), (None, 1, 1))
        self.assertEqual(made[0].gos, [bytes([5, 0, 0])])     # its session starts on the open call
        self.assertFalse(self.srv.debug.lab_looping)

    def test_no_loop_without_lab_loop(self):
        s, d, _ = self.call(0x5F | CAP_LINKTEST | CAP_DEBUG, game=LT_MATCH, title=b"LINK TEST")
        s.sendall(sb.encode(sb.T_LT_GO, 2, bytes([1, 0, 0])))
        self.frames(s, d)
        self.srv.debug.lab_attach = lambda *a: self.fail("a new Lab")
        self.srv.debug._lab(self.lab(ended=True))
        self.assertFalse(self.srv.debug.jobs)


class LabLoopHello(unittest.TestCase):
    """lab_mode: a Lab of --lab-loop session k takes the lab peer's hello of session k only."""

    def test_a_hello_from_another_loop_is_not_ours(self):
        sys.path.insert(0, os.path.dirname(SUT))
        import lab_mode
        d = tempfile.mkdtemp()
        try:
            h = sb.Helper(os.path.join(d, "p.txt"))
            opts = lab_mode.Options(dir=None, role="B", plan=[])
            opts.loop = 1
            lab = lab_mode.attach(sb, h, opts)
            lab._on_peer(dict(op="hello", role="A", session="0ABCDEF", loop=0))
            self.assertIsNone(lab.sid)
            self.assertIsNone(lab.peer_state.get("hello"))
            lab._on_peer(dict(op="hello", role="A", session="0ABCDEF", loop=1))
            self.assertEqual(lab.sid, 0xABCDEF)
            self.assertEqual(lab._hello()["loop"], 1)
        finally:
            shutil.rmtree(d)


class Off(unittest.TestCase):
    """Without --debug-remote nothing changes: no socket, no CAP_DEBUG, no PAD."""

    def test_off_by_default(self):
        self.assertFalse(sb.build_parser().parse_args([]).debug_remote)
        d = tempfile.mkdtemp()
        try:
            srv = sb.Server(sb.Helper(os.path.join(d, "p.txt")), "127.0.0.1", 0)
            self.assertIsNone(srv.debug)
            h = srv.helper
            call = h.new_call()
            w = sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, hello_body(0x5F | CAP_DEBUG)))[0]
            self.assertFalse(struct.unpack(">I", w[2][1:5])[0] & CAP_DEBUG)
            srv.close()
            self.assertEqual(os.listdir(d), [])
        finally:
            shutil.rmtree(d)


class CClient(unittest.TestCase):
    """sbc.c built for the host (csbc_main.c): PAD taken in its wait for a reply, held for its fields, only after a
    WELCOME with CAP_DEBUG."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.bin = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.bin, "csbc")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-D_POSIX_C_SOURCE=200809L",
                               "-I", os.path.join(HERE, "stub"), "-I", REPO, "-o", cls.exe,
                               os.path.join(HERE, "csbc_main.c"),
                               os.environ.get("SBC_UNDER_TEST") or os.path.join(REPO, "sbc.c"),
                               os.path.join(REPO, "sbframe.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.bin)

    def setUp(self):
        self.h = sb.Helper(os.path.join(tempfile.mkdtemp(), "p.txt"), shelf=sb.GameShelf(folders=[]))
        self.h.call = self.h.new_call()
        self.before = b""               # written ahead of the next reply (a PAD)
        self.pad_seq = 0                # PAD's frame seq: None = the request's own
        self.to_c, self.c_in = os.pipe()
        self.c_out, self.from_c = os.pipe()
        self.p = subprocess.Popen([self.exe, str(self.to_c), str(self.from_c)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, pass_fds=(self.to_c, self.from_c))
        os.close(self.to_c)
        os.close(self.from_c)
        self.dec = sb.Decoder()

    def tearDown(self):
        self.p.stdin.close()
        self.p.wait()
        self.p.stdout.close()
        os.close(self.c_in)
        os.close(self.c_out)

    def sat(self, line):
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()
        out = self.p.stdout.fileno()
        while True:
            ready = select.select([out, self.c_out], [], [], 10)[0]
            if not ready:
                raise AssertionError("no answer to " + line)
            if self.c_out in ready:
                for t, seq, body in self.dec.feed(os.read(self.c_out, 4096)):
                    reply = self.h.handle(self.h.call, t, seq, body) or b""
                    if self.before:
                        pre = sb.Decoder().feed(self.before)[0]
                        reply = sb.encode(pre[0], seq if self.pad_seq is None else self.pad_seq, pre[2]) + reply
                        self.before = b""
                    if reply:
                        os.write(self.c_in, reply)
            elif out in ready:
                return self.p.stdout.readline().decode().strip()

    def pad(self, seq, pad, fields):
        self.before = sb.encode(sb.T_PAD, 0, sb.pad_body(seq, pad, fields))

    def hello(self, debug=True):
        self.h.debug_caps = sb.CAP_DEBUG if debug else 0
        self.assertEqual(self.sat("hello 1005F 4 0 LOBBY")[:2], "ok")

    def held(self):
        """(frame, remote pad) after the last poll."""
        f, held = self.sat("rpad").split()
        return int(f), int(held, 16)

    def test_pad_before_a_poll_reply_is_held_for_its_fields(self):
        self.hello()
        self.pad(1, 0x0005, 8)
        self.assertEqual(self.sat("poll_sb")[0], "1")      # the STATE after it is still the reply
        f, held = self.held()
        self.assertEqual(held, 0x0005)
        self.assertEqual(self.sat("rpad_at %d" % (f + 8)), "0")     # taken at f or before: over 8 fields on

    def test_a_pad_with_the_requests_seq_is_not_the_reply(self):
        self.hello()
        self.pad(1, 0x0008, 8)
        self.pad_seq = None                             # the same seq as the POLL it comes before
        self.assertEqual(self.sat("poll")[0], "1")
        self.assertEqual(self.held()[1], 0x0008)

    def test_ignored_without_debug_in_the_welcome(self):
        self.hello(debug=False)
        self.pad(1, 0x0005, 8)
        self.assertEqual(self.sat("poll_sb")[0], "1")
        self.assertEqual(self.held()[1], 0)

    def test_a_repeated_seq_is_ignored_a_new_one_taken(self):
        self.hello()
        self.pad(4, 0x0004, 1)
        self.sat("poll_sb")
        self.pad(4, 0x0008, 200)
        self.sat("poll_sb")
        self.assertEqual(self.held()[1], 0)            # the first one's one field is over; its repeat changed nothing
        self.pad(5, 0x0008, 200)
        self.sat("poll_sb")
        self.assertEqual(self.held()[1], 0x0008)

    def test_fields_0_releases(self):
        self.hello()
        self.pad(1, 0x0004, 200)
        self.sat("poll_sb")
        self.pad(2, 0x0004, 0)
        self.sat("poll_sb")
        self.assertEqual(self.held()[1], 0)

    def test_lt_ctrl_body_through_sbc_pad_in(self):
        self.hello()
        self.assertEqual(self.sat("padin 03000F14"), "f")   # the link test's LTC_PAD body: seq 3, A+B+C+Start, 20


if __name__ == "__main__":
    unittest.main()
