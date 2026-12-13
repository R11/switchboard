#!/usr/bin/env python3
"""The roster gen (CAP_ROSTER): a lobby Saturn's POLL says the gen of the rows it holds, and while it stands STATE
carries no rows; pings for such a client come in PING_STEPS. Old clients and old helpers keep the old exchange.
/usr/bin/python3 -m unittest -v test_roster   (ROSTER_TABLE=1 prints the bytes-on-the-line table)"""

import os
import struct
import unittest

import test_lobby
import test_rooms

sb = test_rooms.sb
ROSTER = 0x80000            # written out: a changed CAP_ROSTER fails here
SAT = 0x25F                 # the lobby disc's HELLO caps (sbc.h SB_CAPS | PANEL_CAPS) before CAP_ROSTER
AETHER = 0x435F             # Aether's menu (onglue.h OM_GLUE_CAPS) before CAP_ROSTER


def trailer(body):
    n = body[1]
    return n, body[2 + 20 * n:]


class Roster(test_rooms.Rooms):
    def helper(self, l, caps, title=b"SATURN ONLINE", ver=5):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        h.call = h.new_call()
        hello = bytes([ver]) + struct.pack(">II", caps, 0) + bytes([len(title)]) + title
        t, _, w = sb.Decoder().feed(h.handle(h.call, sb.T_HELLO, 1, hello))[0]
        self.assertEqual(t, sb.T_WELCOME)
        return h, struct.unpack(">I", w[1:5])[0]

    def poll(self, h, start=0, held=None):
        body = bytes([start, 0]) + (b"" if held is None else bytes([held]))
        t, _, st = sb.Decoder().feed(h.handle(h.call, sb.T_POLL, 1, body))[0]
        self.assertEqual(t, sb.T_STATE)
        return st

    def gen(self, st):
        n, tr = trailer(st)
        return tr[13]


class Helper(Roster):
    def test_welcome_says_it_and_only_a_lobby_hello_with_it_is_a_roster_client(self):
        a, b = self.group("ANNA", "BEN")
        for caps, ver, want in ((SAT | ROSTER, 5, True), (SAT, 5, False), (SAT | ROSTER, 4, False)):
            h, welcome = self.helper(a, caps, ver=ver)
            self.assertTrue(welcome & ROSTER)
            self.assertEqual(a.roster_client, want, (hex(caps), ver))

    def test_an_unchanged_roster_is_one_short_state(self):
        a, b, c = self.group("ANNA", "BEN", "CARL")
        h, _ = self.helper(a, SAT | ROSTER)
        first = self.poll(h, held=0)
        n, tr = trailer(first)
        g = tr[13]
        self.assertEqual((n, tr[0], len(tr)), (2, 2, 14))
        self.assertNotEqual(g, 0)
        again = self.poll(h, held=g)
        self.assertEqual(len(again), 2 + 13 + 1)
        n2, tr2 = trailer(again)
        self.assertEqual((n2, tr2[0], tr2[1], tr2[13]), (0, 2, 0, g))     # no rows, the total, page 0, the gen
        self.assertEqual(tr2[2:13], tr[2:13])                            # lobby, partner, want, gens, secs as ever
        self.advance(10.0)
        self.assertEqual(self.poll(h, held=g)[1], 0)
        self.assertEqual(self.poll(h, held=(g % 255) + 1)[1], 2)         # another gen held: the rows

    def test_an_ask_moves_the_gen(self):
        a, b = self.group("ANNA", "BEN")
        h, _ = self.helper(a, SAT | ROSTER)
        g = self.gen(self.poll(h, held=0))
        b.ask_peer(next(p.idx for p in b.peers.values() if p.hid == a.hid))
        self.advance(1.5)
        st = self.poll(h, held=g)
        self.assertEqual(st[1], 1)
        self.assertNotEqual(self.gen(st), g)
        self.assertTrue(st[2 + 7] & sb.R_THEY_ASKED)

    def test_later_pages_always_carry_their_rows(self):
        ls = self.group("ANNA", "B1", "B2", "B3", "B4", "B5", "B6")
        h, _ = self.helper(ls[0], SAT | ROSTER)
        g = self.gen(self.poll(h, held=0))
        st = self.poll(h, start=sb.STATE_PAGE, held=g)
        n, tr = trailer(st)
        self.assertEqual((n, tr[1], tr[13]), (1, sb.STATE_PAGE, g))

    def test_an_old_client_gets_the_old_layout_whatever_its_poll_carries(self):
        a, b, c = self.group("ANNA", "BEN", "CARL")
        h, _ = self.helper(a, SAT)
        for held in (None, 0, 1, 77):
            st = self.poll(h, held=held)
            self.assertEqual((st[1], len(st)), (2, 2 + 40 + 13))

    def test_a_pings_client_gets_steps_that_hold_through_jitter(self):
        a, b = self.group("ANNA", "BEN")
        h, _ = self.helper(a, AETHER | ROSTER, title=b"AETHER")
        self.assertTrue(a.pings_client and a.roster_client)
        pb = a.peers[b.hid]
        a.shown = lambda: [pb]                   # the INFO the simulated net carries does not move rtt from here on
        pb.ping_step, pb.rtt = None, 0.040

        def ping(st):
            n, tr = trailer(st)
            self.assertEqual(len(tr), 14 + 2 * n)                        # the gen, then a u16 a row, no count
            return struct.unpack(">H", tr[14:16])[0] if n else None

        st = self.poll(h, held=0)
        g = self.gen(st)
        self.assertEqual(ping(st), 50)
        for ms in (0.058, 0.064, 0.036, 0.051):  # within 15 ms of the step's edges: the same step, the same gen
            pb.rtt = ms
            self.assertEqual(self.poll(h, held=g)[1], 0, ms)
        pb.rtt = 0.066
        st = self.poll(h, held=g)
        self.assertEqual((st[1], ping(st)), (1, 120))
        self.assertNotEqual(self.gen(st), g)
        pb.rtt = None
        self.assertEqual(ping(self.poll(h, held=0)), 0xFFFF)

    def test_five_rows_with_pings_fill_the_body_exactly(self):
        ls = self.group("ANNA", "B1", "B2", "B3", "B4", "B5", "B6")
        h, _ = self.helper(ls[0], AETHER | ROSTER, title=b"AETHER")
        st = self.poll(h, held=0)
        self.assertEqual((st[1], len(st)), (sb.STATE_PAGE, sb.MAX_LEN - 2))
        self.assertTrue(all(v in sb.PING_STEPS + (0xFFFF,) for v in struct.unpack(">5H", st[-10:])))

    def test_a_step_moves_only_past_its_hold(self):
        for i, top in enumerate(sb.PING_STEPS):
            lo = sb.PING_STEPS[i - 1] if i else 0
            hold = max(15, int(top * sb.PING_HOLD))
            self.assertTrue(sb.ping_in_step(top + hold, i))
            self.assertFalse(sb.ping_in_step(top + hold + 1, i))
            if i:
                self.assertTrue(sb.ping_in_step(lo - max(15, int(lo * sb.PING_HOLD)) + 1, i))
                self.assertFalse(sb.ping_in_step(lo - max(15, int(lo * sb.PING_HOLD)), i))


class CBase(Roster):
    setUpClass = classmethod(test_rooms.RoomsC.setUpClass.__func__)
    tearDownClass = classmethod(test_rooms.RoomsC.tearDownClass.__func__)

    def client(self, l, caps=SAT | ROSTER, title="SATURN ONLINE"):
        pf = os.path.join(self.dir, l.name + ".txt")
        with open(pf, "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(pf, links=l, shelf=sb.GameShelf(folders=[]), clock=self.clock)
        h.call = h.new_call()
        c = test_lobby.CClient(self.exe, h)
        self.addCleanup(c.close)
        self.assertEqual(c("hello %X 4 0 %s" % (caps, title))[:4], "ok " + l.name[0])
        return h, c

    def polls(self, c, since):
        return [body for t, body in c.sent[since:] if t == sb.T_POLL]



class RosterC(CBase):
    """sbc.c (csbc_main.c) against a real Helper: pages as panel_poll and Aether's onglue.c read them."""

    def seven(self):
        return self.group("ANNA", "B1", "B2", "B3", "B4", "B5", "B6")

    def test_held_rows_cost_one_poll_and_stay(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        self.assertEqual(c("pollall"), "1 2 6")
        rows = c("rows")
        k = len(c.sent)
        self.assertEqual(c("pollall"), "1 1 6")
        self.assertEqual(c("rows"), rows)
        (poll,) = self.polls(c, k)
        self.assertEqual((len(poll), poll[2]), (3, int(c("rgen").split()[0])))
        self.assertNotEqual(poll[2], 0)

    def test_a_change_is_read_in_full(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        c("pollall")
        ls[6].set_local(name="RENAMED")
        self.advance(3.0)
        self.assertEqual(c("pollall"), "1 2 6")
        self.assertIn(":RENAMED:", c("rows"))
        self.assertEqual(c("pollall"), "1 1 6")

    def test_a_change_between_pages_is_not_held(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        real = ls[0].state_body

        def change_after_page_0(*a, **k):
            body = real(*a, **k)
            if body[1] and body[2 + 20 * body[1] + 1] == 0:
                next(iter(ls[0].peers.values())).name = "MOVED"
            return body
        ls[0].state_body = change_after_page_0
        self.assertEqual(c("pollall"), "1 2 6")
        self.assertEqual(c("rgen").split()[0], "0")
        ls[0].state_body = real
        self.assertEqual(c("pollall"), "1 2 6")                          # read again in full
        self.assertEqual(c("pollall"), "1 1 6")

    def test_an_unfinished_pass_is_not_held(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        self.assertEqual(c("poll"), "1 0 6")                             # page 0 only: rows 5 and 6 still to come
        self.assertEqual(c("pollall"), "1 2 6")
        self.assertNotIn("|0::", c("rows"))

    def test_a_new_hello_offers_no_gen(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        c("pollall")
        self.assertEqual(c("pollall"), "1 1 6")
        self.assertEqual(c("hello %X 4 0 SATURN ONLINE" % (SAT | ROSTER))[:4], "ok A")
        k = len(c.sent)
        self.assertEqual(c("pollall"), "1 2 6")
        self.assertEqual(self.polls(c, k)[0][2], 0)

    def test_a_zeroed_state_offers_no_gen(self):
        ls = self.seven()
        h, c = self.client(ls[0])
        c("pollall")
        c("forget")
        self.assertEqual(c("pollall"), "1 2 6")

    def test_an_old_helper_gets_the_old_poll_and_pages(self):
        ls = self.seven()
        caps = sb.CAPS
        self.addCleanup(setattr, sb, "CAPS", caps)
        sb.CAPS = caps & ~ROSTER
        h, c = self.client(ls[0])
        rows = None
        for _ in range(3):
            k = len(c.sent)
            self.assertEqual(c("pollall"), "1 2 6")
            self.assertEqual([len(p) for p in self.polls(c, k)], [2, 2])
            rows = rows or c("rows")
            self.assertEqual(c("rows"), rows)

    def test_an_old_client_pages_as_before(self):
        ls = self.seven()
        h, c = self.client(ls[0], SAT)
        for _ in range(2):
            k = len(c.sent)
            self.assertEqual(c("pollall"), "1 2 6")
            self.assertEqual([len(p) for p in self.polls(c, k)], [2, 2])

    def test_aethers_menu_reads_the_stepped_pings(self):
        ls = self.seven()
        h, c = self.client(ls[0], AETHER | ROSTER, "AETHER")
        self.assertEqual(c("pollall"), "1 2 6")
        got = {x.split(":")[0]: int(x.split(":")[1]) for x in c("pings").split("|")[1:]}
        self.assertEqual(got, {ls[0].shown_name(p): ls[0].ping_stepped(p) for p in ls[0].shown()})
        self.assertTrue(set(got.values()) <= set(sb.PING_STEPS))

    def test_every_rows_ping_is_read_whatever_the_gen(self):
        ls = self.seven()
        h, c = self.client(ls[0], AETHER | ROSTER, "AETHER")
        ls[0].roster_gens = lambda key, content: 1          # where an older layout had the count: 1 of 5 rows
        self.assertEqual(c("pollall"), "1 2 6")
        self.assertNotIn(":65535", c("pings"))


class Bytes(CBase):
    """Bytes on the line, both ways, stuffed frames: one lobby read (every page) before and after CAP_ROSTER."""

    def cycle(self, c):
        c("bytes")
        r = c("pollall")
        self.assertEqual(r[0], "1")
        tx, rx = map(int, c("bytes").split())
        return tx + rx, int(r.split()[1])

    def measure(self, peers, caps, title):
        ls = self.group(*["P%02d" % i for i in range(peers + 1)])
        a = ls[0]
        self.assertEqual(len(a.shown()), peers)
        h, c = self.client(a, caps, title)
        self.cycle(c)
        idle = self.cycle(c)
        ls[peers].set_local(name="NEWNAME")
        self.until(lambda: any(p.name == "NEWNAME" for p in a.peers.values()), 10, "renamed")
        change = self.cycle(c)
        return idle, change

    def test_the_table(self):
        out = []
        for peers in (2, 10, 20):
            row = [peers]
            for caps, title in ((AETHER, "AETHER"), (AETHER | ROSTER, "AETHER"), (SAT, "SATURN ONLINE"),
                                (SAT | ROSTER, "SATURN ONLINE")):
                (idle, n_idle), (change, n_change) = self.measure(peers, caps, title)
                self.tearDown()
                self.setUp()
                row += [idle, n_idle, change, n_change]
            out.append(row)
            old_idle, new_idle = row[1], row[5]
            self.assertEqual(row[6], 1)                                  # held: one POLL, whatever the size
            if peers >= 10:
                self.assertLess(new_idle * 4, old_idle)
        if os.environ.get("ROSTER_TABLE"):
            print("\npeers | Aether before: idle (polls) change | after: idle change | panel before: idle change | "
                  "after: idle change   (bytes per read, both ways)")
            for r in out:
                print("%5d | %4d (%d) %4d (%d) | %4d (%d) %4d (%d) | %4d (%d) %4d (%d) | %4d (%d) %4d (%d)" % tuple(r))


if __name__ == "__main__":
    unittest.main()
