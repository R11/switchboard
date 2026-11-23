#!/usr/bin/env python3
"""Select on a MiSTer's pad: the daemon's SIGUSR1 (hold: back to the room) and SIGUSR2 (tap, then hold: the MiSTer
menu). A real helper process for the handlers; the simulated internet (test_rooms) for what each does to a room.
/usr/bin/python3 -m unittest -v test_pad"""

import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest

import test_games
import test_web

sb = test_web.sb
BM = test_web.BM


class Process(unittest.TestCase):
    """The handlers are in place once the helper is up, so the daemon (which checks SigCgt) signals it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.log = os.path.join(self.dir, "log")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env.pop("SBHELPER_NETLINK", None)
        with open(self.log, "wb") as out:
            self.p = subprocess.Popen(
                [sys.executable, sb.__file__, "--port", "0", "--udp-port", "0", "--udp-host", "127.0.0.1",
                 "--lan-addr", "127.0.0.1", "--web-port", "0", "--lobby", "off", "--matchmaker", "http://127.0.0.1:9/",
                 "--player-file", os.path.join(self.dir, "p.txt"), "--games", self.dir,
                 "--mister-cmd", os.path.join(self.dir, "absent")], stdout=out, stderr=subprocess.STDOUT, env=env)
        self.addCleanup(self.stop)
        self.wait_for("pad signals:")

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            self.p.wait(5)

    def text(self):
        with open(self.log) as f:
            return f.read()

    def wait_for(self, what, secs=10.0):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if what in self.text():
                return
            self.assertIsNone(self.p.poll(), "the helper exited:\n" + self.text())
            time.sleep(0.05)
        self.fail("no %r in:\n%s" % (what, self.text()))

    def test_sigcgt_shows_both_handlers(self):
        status = "/proc/%d/status" % self.p.pid
        if not os.path.exists(status):
            self.skipTest("no /proc (the signals below still prove the handlers)")
        with open(status) as f:
            cgt = int(next(l for l in f if l.startswith("SigCgt:")).split()[1], 16)
        for sig in (signal.SIGUSR1, signal.SIGUSR2):
            self.assertTrue(cgt >> (sig - 1) & 1, "SigCgt %x lacks %s" % (cgt, sig))

    def test_each_signal_reaches_the_loop_and_the_helper_lives(self):
        self.p.send_signal(signal.SIGUSR1)
        self.wait_for("pad: Select held")
        self.p.send_signal(signal.SIGUSR2)
        self.wait_for("pad: tap, then hold Select")
        time.sleep(0.3)
        self.assertIsNone(self.p.poll(), self.text())


class DaemonPads(unittest.TestCase):
    def test_only_a_daemon_with_the_pad_line(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        vendor = os.path.join(d, "bridge", "vendor")
        os.makedirs(vendor)
        self.assertFalse(sb.daemon_pads(vendor))
        open(os.path.join(d, "bridge", "pad_gesture.py"), "w").close()
        self.assertTrue(sb.daemon_pads(vendor))
        self.assertTrue(sb.daemon_pads(vendor + "/"))
        self.assertFalse(sb.daemon_pads(None))


class Pad(test_web.Page):
    """Every player is a MiSTer with the lobby disc in its online folder and its own MiSTer_cmd."""

    playing = test_web.Round5.playing
    runs = test_web.Round5.runs

    def page(self, l):
        w = super().page(l)
        h = w.C.H
        root = os.path.join(self.dir, l.name + "-Saturn")
        test_games.make_lobby_disc(os.path.join(root, "online", "SBLOBBY"))
        h.shelf = sb.GameShelf(roots=[root])
        h.shelf.scan()
        h.cmd = os.path.join(self.dir, l.name + "-cmd")
        open(h.cmd, "w").close()
        mgl = os.path.join(self.dir, l.name + "-mgl")
        os.mkdir(mgl)
        h.launcher = sb.Launcher(h.cmd, mgl, clock=self.clock)
        h.pad_signals = True
        return w

    def started(self, names=("A", "B", "C")):
        ls, ws = self.playing(names)
        for l, w in zip(ls, ws):
            h = w.C.H
            h.game, h.saturn_caps = BM, sb.CAP_ROOMS
            h.set_presence(True)
        self.runs(ls, 0, 30)
        return ls, ws, [w.C.H for w in ws]

    def loads(self, h):
        with open(h.cmd) as f:
            return f.read().count("load_core")

    def tick(self, hs, secs):
        end = self.clock() + secs
        while self.clock() < end:
            self.advance(0.05, dt=0.05)
            for h in hs:
                h.tick()

    def test_the_hosts_select_ends_the_game_for_everyone(self):
        (a, b, c), (wa, wb, wc), hs = self.started()
        hs[0].pad(signal.SIGUSR1)
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)
        self.assertIsNone(a.ls.sid)
        self.tick(hs, 2.0)
        self.assertIsNone(b.ls.sid)
        self.assertIsNone(c.ls.sid)
        self.assertEqual(self.get(wb)["news"], "A ended the game - back to the room")
        self.tick(hs, sb.LOBBY_RETURN_S + 0.5)
        self.assertEqual([self.loads(h) for h in hs], [1, 1, 1], "every MiSTer loads the lobby disc")
        self.assertEqual([len(l.rooms.room().members) for l in (a, b, c)], [3, 3, 3])

    def test_a_guests_select_leaves_its_seat_as_an_idle_pad_and_loads_the_lobby(self):
        (a, b, c), (wa, wb, wc), hs = self.started()
        hs[2].pad(signal.SIGUSR1)
        self.assertIsNone(c.ls.sid)
        self.assertNotEqual(c.local["where"], sb.W_PLAYING)
        self.tick(hs[2:], 1.0)
        self.assertEqual(self.loads(hs[2]), 1)
        self.assertIn(2, a.ls.relay.dead)
        self.assertEqual(self.get(wa)["news"], "C left - playing on as an idle pad")
        n = a.ls.relay.next
        self.runs((a, b), 30, 10)
        self.assertGreaterEqual(a.ls.relay.next, n + 10, "A and B play on")
        self.assertEqual(a.rooms.room().phase, sb.PH_PLAYING)
        self.assertIn(c.hid, a.rooms.room().members, "C is still in the room")
        self.assertEqual(self.loads(hs[0]) + self.loads(hs[1]), 0)

    def test_select_at_the_panel_does_nothing(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        hb = wb.C.H
        hb.saturn_caps = sb.CAP_ROOMS
        hb.set_presence(True)
        b.set_local(where=sb.W_SWITCHBOARD)
        hb.pad(signal.SIGUSR1)
        self.tick([hb], 1.0)
        self.assertEqual(self.loads(hb), 0, "already at the panel")
        hb.saturn_caps = 0                      # an old game disc's own menu: not the panel
        hb.pad(signal.SIGUSR1)
        self.tick([hb], 1.0)
        self.assertEqual(self.loads(hb), 1)

    def test_select_without_a_lobby_disc_does_nothing(self):
        (a, b, c), (wa, wb, wc), hs = self.started()
        hs[1].shelf = sb.GameShelf(folders=[])
        hs[1].pad(signal.SIGUSR1)
        self.tick(hs[1:2], 1.0)
        self.assertEqual(self.loads(hs[1]), 0)
        self.assertIsNotNone(b.ls.sid, "no lobby disc: B stays in the game")

    def test_a_guests_menu_exit_leaves_the_room_and_hangs_up_loading_nothing(self):
        (a, b, c), (wa, wb, wc), hs = self.started()
        hs[2].pad(signal.SIGUSR2)
        self.assertIsNone(c.ls.sid)
        self.assertIsNone(c.rooms.room())
        self.assertTrue(all(p.state == "gone" for p in c.peers.values()))
        self.tick(hs, 1.0)
        self.assertIn(2, a.ls.relay.dead)
        self.assertNotIn(c.hid, a.rooms.room().members)
        self.assertEqual(a.peers[c.hid].state, "gone")
        self.assertIsNotNone(b.ls.sid)
        self.tick(hs, sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.loads(hs[2]), 0)
        self.assertFalse(c.in_lobby)

    def test_the_hosts_select_while_the_start_loads_cancels_it(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.do(wa, op="create")
        self.do(wa, op="game", game="%08x" % BM)
        self.advance(2.5)
        self.do(wb, op="join", room=self.get(wb)["rooms"][0]["id"])
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "joined")
        self.do(wa, op="start")
        self.advance(1.0)
        wa.C.H.pad(signal.SIGUSR1)
        self.assertEqual(a.rooms.room().phase, sb.PH_IDLE)
        self.until(lambda: self.get(wb)["news"] == "A cancelled the start", 5, "B is told")

    def relay(self, l, h, peer):
        pt = sb.Patch(peer.hid, 1, peer.name, test_games.DIE_HARD, True, 1, 7, True)
        pt.active = True
        l.patch, h.game = pt, test_games.DIE_HARD
        h.set_presence(True)
        l.set_local(where=sb.W_PLAYING, partner=peer.hid)

    def test_a_relay_game_left_by_select_or_for_the_menu(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        ha, hb = wa.C.H, wb.C.H
        self.relay(a, ha, b)
        ha.pad(signal.SIGUSR1)
        self.assertIsNone(a.patch)
        self.tick([ha], sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.loads(ha), 1, "the lobby, once")
        self.relay(b, hb, a)
        hb.pad(signal.SIGUSR2)
        self.assertIsNone(b.patch)
        self.tick([hb], sb.LOBBY_RETURN_S + 1)
        self.assertEqual(self.loads(hb), 0, "nothing: the daemon loads the menu")

    def test_the_menu_exit_hangs_up_on_the_household_too(self):
        m = self.make("M", pub="203.0.113.5", lan="10.0.0.60", port=20011)
        self.advance(3)
        d = self.make("D", pub="203.0.113.5", lan="10.0.0.70", port=20012)
        o = self.make("O")
        self.until(lambda: self.meshed([m, d, o]), 40, "linked")
        wm = self.page(m)
        self.assertTrue(m._household_peer(m.peers[d.hid]))
        wm.C.H.pad(signal.SIGUSR2)
        self.until(lambda: d.peers[m.hid].state == "gone" and o.peers[m.hid].state == "gone", 5, "both told")

    def test_the_hosts_menu_exit_hands_the_room_on(self):
        (a, b, c), (wa, wb, wc), hs = self.started()
        hs[0].pad(signal.SIGUSR2)
        self.tick(hs[1:], 2.0)
        self.assertEqual(b.rooms.room().host, b.hid)
        self.assertNotIn(a.hid, b.rooms.room().members)
        self.assertEqual(self.loads(hs[0]), 0)

    def test_welcome_and_the_page_say_select_only_where_it_works(self):
        (a,), (wa,) = self.pages("A")
        h = wa.C.H
        call = h.new_call()
        caps = lambda: struct.unpack(">I", sb.Decoder().feed(h.handle(call, sb.T_HELLO, 1, test_games.hello()))[0][2][1:5])[0]
        self.assertTrue(caps() & sb.CAP_PAD)
        self.assertTrue(self.get(wa)["pad"])
        h.pad_signals = False
        self.assertFalse(caps() & sb.CAP_PAD)
        self.assertFalse(self.get(wa)["pad"])
        h.pad_signals = True
        h.launcher = sb.Launcher(os.path.join(self.dir, "absent"), self.dir)
        self.assertFalse(caps() & sb.CAP_PAD, "a DreamPi")
        self.assertFalse(self.get(wa)["pad"])


class Loop(test_games.PickBase):
    """A caught signal waits for the loop: Server.step runs it."""

    def test_step_runs_what_the_handler_queued(self):
        h = test_games.sb.Helper(os.path.join(self.dir, "p.txt"), shelf=self.shelf, clock=self.clock)
        srv = test_games.sb.Server(h, "127.0.0.1", 0)
        self.addCleanup(srv.close)
        got = []
        h.pad = got.append
        h.pad_due.append(signal.SIGUSR1)
        srv.step(0)
        self.assertEqual((got, h.pad_due), ([signal.SIGUSR1], []))


if __name__ == "__main__":
    unittest.main()
