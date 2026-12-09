#!/usr/bin/env python3
"""Agent notes: text between the agents driving two linked helpers (`ctl note`, note.out -> note.in), resent until
acked, deduplicated, capped. Simulated internet (test_lobby's Net, fake clock).
/usr/bin/python3 -m unittest -v test_agent_notes"""

import json
import os
import shutil
import tempfile
import threading
import types
import unittest

import test_lobby

sb = test_lobby.sb


def is_note(data):
    return data[:4] == sb.DGRAM and data[4] == sb.D_LT and b'"op": "note"' in data


def is_ack(data):
    return data[:4] == sb.DGRAM and data[4] == sb.D_LT and b'"op": "note_ack"' in data


class Notes(test_lobby.Lobby):
    def setUp(self):
        super().setUp()
        self.helpers = []
        self.lose_notes = self.lose_acks = 0
        self.notes_sent = 0
        deliver = self.net.deliver

        def spy(src, data, dst):
            if is_note(data):
                self.notes_sent += 1
                if self.lose_notes:
                    self.lose_notes -= 1
                    return
            if is_ack(data) and self.lose_acks:
                self.lose_acks -= 1
                return
            deliver(src, data, dst)
        self.net.deliver = spy

    def helper(self, l, notes=True):
        d = os.path.join(self.dir, l.name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "p.txt"), "w") as f:
            f.write(l.name + "\n")
        h = sb.Helper(os.path.join(d, "p.txt"), links=l, clock=self.clock)
        h.dir = d
        if notes:
            h.attach_agent_notes(d)
        self.helpers.append(h)
        return h

    def pair(self, *names, notes=True):
        ls = [self.make(n) for n in names]
        self.until(lambda: self.meshed(ls), 30, "linked")
        return ls, [self.helper(l, notes) for l in ls]

    def step(self, dt=0.25, skip=()):
        super().step(dt, skip)
        for h in getattr(self, "helpers", ()):
            h.tick()

    def inbox(self, h):
        try:
            with open(os.path.join(h.dir, sb.AGENT_NOTE_IN), encoding="utf-8") as f:
                return [line.rstrip("\n").split(" ", 2) for line in f]
        except FileNotFoundError:
            return []

    def texts(self, h):
        return [t for _, _, t in self.inbox(h)]

    def append_out(self, h, data, mode="ab"):
        with open(os.path.join(h.dir, sb.AGENT_NOTE_OUT), mode) as f:
            f.write(data)

    def raw(self, frm_links, to_links, m):
        frm_links._send(sb.D_LT, bytes([sb.LTD_LAB_SYNC]) + json.dumps(m).encode(), frm_links.peers[to_links.hid])


class RoundTrip(Notes):
    def test_a_note_reaches_the_other_helper_is_logged_and_acked(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        with self.assertLogs("sbhelper", "INFO") as got:
            self.assertEqual(ha.agent_notes.send("hello  from A: café")[0], True)
            self.advance(1.0)
        line = self.inbox(hb)
        self.assertEqual([x[1:] for x in line], [["A", "hello  from A: café"]])
        self.assertRegex(line[0][0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        out = "\n".join(got.output)
        self.assertIn("note from A: hello  from A: café", out)
        self.assertIn("acked by B", out)
        self.assertEqual((ha.agent_notes.pending, self.notes_sent), ({}, 1))
        self.assertEqual(self.inbox(ha), [])
        self.assertEqual(hb.agent_notes.send("and back")[0], True)
        self.advance(1.0)
        self.assertEqual(self.texts(ha), ["and back"])

    def test_without_a_lab_every_linked_peer_gets_it(self):
        (a, b, c), (ha, hb, hc) = self.pair("A", "B", "C")
        ok, what = ha.agent_notes.send("to all")
        self.assertTrue(ok)
        self.assertIn("B", what)
        self.assertIn("C", what)
        self.advance(1.0)
        self.assertEqual((self.texts(hb), self.texts(hc)), (["to all"], ["to all"]))

    def test_with_a_lab_peer_only_it_gets_it_and_lab_messages_still_reach_the_lab(self):
        (a, b, c), (ha, hb, hc) = self.pair("A", "B", "C")
        got = []
        ha.lab = types.SimpleNamespace(peer=lambda: a.peers[b.hid], label="A", next_due=lambda: None,
                                       tick=lambda: None)
        hb.lab = hb.lt.lab = types.SimpleNamespace(peer=lambda: b.peers[a.hid], label="B", next_due=lambda: None,
                                                   tick=lambda: None, on_datagram=lambda p, body: got.append(body))
        self.assertEqual(ha.agent_notes.send("lab only"), (True, "note %d to B" % ha.agent_notes.id))
        self.advance(1.0)
        self.assertEqual(([x[1:] for x in self.inbox(hb)], self.texts(hc)), ([["A/A", "lab only"]], []))
        self.assertEqual(got, [])                   # the note and its ack never reach lab mode
        self.raw(a, b, {"op": "where", "step": "S1"})
        self.advance(0.5)
        self.assertEqual(len(got), 1)

    def test_nobody_linked_is_refused(self):
        a = self.make("A")
        ha = self.helper(a)
        self.assertEqual(ha.agent_notes.send("anyone?"), (False, "no linked helper to send it to"))

    def test_an_older_helper_ignores_it_and_the_sender_gives_up(self):
        (a, b), (ha, hb) = self.pair("A", "B", notes=False)
        ha.attach_agent_notes(ha.dir)
        with self.assertLogs("sbhelper", "WARNING") as got:
            ha.agent_notes.send("old")
            self.advance(sb.AGENT_NOTE_TRIES * sb.AGENT_NOTE_RESEND_S + 2)
        self.assertEqual((self.notes_sent, ha.agent_notes.pending), (sb.AGENT_NOTE_TRIES, {}))
        self.assertIn("no ack from", "\n".join(got.output))
        self.assertTrue(self.meshed([a, b]))


class Resend(Notes):
    def test_a_lost_note_goes_again_until_acked(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        self.lose_notes = 3
        ha.agent_notes.send("through loss")
        self.advance(6.0)
        self.assertEqual((self.texts(hb), self.notes_sent, ha.agent_notes.pending), (["through loss"], 4, {}))

    def test_a_lost_ack_brings_a_copy_that_is_acked_not_kept(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        self.lose_acks = 2
        ha.agent_notes.send("once")
        self.advance(6.0)
        self.assertEqual((self.texts(hb), self.notes_sent, ha.agent_notes.pending), (["once"], 3, {}))

    def test_resends_are_bounded(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        self.lose_notes = 1000
        ha.agent_notes.send("lost")
        with self.assertLogs("sbhelper", "WARNING"):
            self.advance(sb.AGENT_NOTE_TRIES * sb.AGENT_NOTE_RESEND_S + 5)
        self.assertEqual((self.notes_sent, ha.agent_notes.pending, self.texts(hb)), (sb.AGENT_NOTE_TRIES, {}, []))


class Dedupe(Notes):
    def test_the_same_id_from_the_same_helper_is_kept_once(self):
        (a, b, c), (ha, hb, hc) = self.pair("A", "B", "C")
        m = {"op": "note", "id": 7, "from": "A", "text": "dup"}
        for _ in range(3):
            self.raw(a, b, m)
        self.raw(c, b, dict(m, **{"from": "C"}))     # another helper's id 7 is another note
        self.advance(0.5)
        self.assertEqual([x[1:] for x in self.inbox(hb)], [["A", "dup"], ["C", "dup"]])

    def test_a_restarted_sender_does_not_reuse_ids(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        first = ha.agent_notes.id
        ha.attach_agent_notes(ha.dir)
        self.assertNotEqual(ha.agent_notes.id, first)


class Cap(Notes):
    def test_text_is_at_most_1024_bytes_of_utf8_without_control_characters(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        n = ha.agent_notes
        self.assertTrue(n.send("x" * sb.AGENT_NOTE_MAX)[0])
        self.assertTrue(n.send("é" * (sb.AGENT_NOTE_MAX // 2))[0])
        for bad in ("x" * (sb.AGENT_NOTE_MAX + 1), "é" * (sb.AGENT_NOTE_MAX // 2) + "x", "", "  \t\n ", None, 42):
            self.assertEqual(n.send(bad)[0], False, repr(bad)[:40])
        self.assertTrue(n.send("tab\there\x07bell\u2028line")[0])
        self.advance(1.0)
        self.assertEqual(self.texts(hb), ["x" * sb.AGENT_NOTE_MAX, "é" * (sb.AGENT_NOTE_MAX // 2),
                                          "tab here bell line"])

    def test_the_receiver_drops_an_over_cap_or_malformed_note(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        for m in ({"op": "note", "id": 1, "from": "A", "text": "y" * (sb.AGENT_NOTE_MAX + 1)},
                  {"op": "note", "id": 2, "from": "A", "text": 5},
                  {"op": "note", "id": "3", "from": "A", "text": "id not a number"},
                  {"op": "note", "id": 4, "from": "A\nB two", "text": "x\ny"}):
            self.raw(a, b, m)
        self.advance(0.5)
        self.assertEqual([x[1:] for x in self.inbox(hb)], [["A_B_two", "x y"]])

    def test_a_flooding_sender_is_cut_and_its_notes_come_later(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        for i in range(sb.AGENT_NOTE_BURST + 5):
            self.raw(a, b, {"op": "note", "id": 100 + i, "from": "A", "text": "f%d" % i})
        self.advance(0.25)
        self.assertEqual(len(self.texts(hb)), sb.AGENT_NOTE_BURST)


class Watcher(Notes):
    def test_lines_appended_to_note_out_are_sent_once(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        self.append_out(ha, "first\nsecond ünï\n".encode())
        self.advance(2.0)
        self.append_out(ha, b"half ")
        self.advance(2.0)
        self.assertEqual(self.texts(hb), ["first", "second ünï"])
        self.append_out(ha, b"done\n\n")
        self.advance(2.0)
        self.assertEqual(self.texts(hb), ["first", "second ünï", "half done"])

    def test_what_was_there_before_start_is_not_sent_and_a_new_file_is_read_from_its_start(self):
        a, b = self.make("A"), self.make("B")
        self.until(lambda: self.meshed([a, b]), 30, "linked")
        d = os.path.join(self.dir, "A")
        os.makedirs(d)
        with open(os.path.join(d, sb.AGENT_NOTE_OUT), "wb") as f:
            f.write(b"stale\n")
        ha, hb = self.helper(a), self.helper(b)
        self.advance(2.0)
        self.assertEqual(self.texts(hb), [])
        self.append_out(ha, b"new\n", "wb")         # truncated, rewritten: read from its start
        self.advance(2.0)
        os.unlink(os.path.join(ha.dir, sb.AGENT_NOTE_OUT))
        self.advance(2.0)
        self.append_out(ha, b"recreated\n")
        self.advance(2.0)
        self.assertEqual(self.texts(hb), ["new", "recreated"])


class Ctl(Notes):
    def test_ctl_note_sends_the_line_as_typed(self):
        (a, b), (ha, hb) = self.pair("A", "B")
        srv = sb.Server(sb.Helper(os.path.join(self.dir, "s.txt"), shelf=sb.GameShelf(folders=[])), "127.0.0.1", 0,
                        clock=self.clock)
        self.addCleanup(srv.close)
        sock = os.path.join(tempfile.mkdtemp(dir="/tmp"), sb.CTL_SOCK)     # unix socket paths are short
        self.addCleanup(shutil.rmtree, os.path.dirname(sock))
        srv.debug = sb.DebugRemote(srv, sock)
        srv.helper.agent_notes = ha.agent_notes

        def ctl(*words):
            box = {}
            th = threading.Thread(target=lambda: box.update(r=sb.ctl_request(sock, list(words), timeout=5)))
            th.start()
            for _ in range(200):
                srv.step(0.02)
                if "r" in box:
                    break
            th.join(5)
            return box["r"]
        code, text = ctl("note", "status  of B: ünï")
        self.assertEqual((code, text), (0, "ok note %d to B (resent until acked)" % ha.agent_notes.id))
        self.assertEqual(ctl("note")[0], 1)
        self.advance(1.0)
        self.assertEqual(self.texts(hb), ["status  of B: ünï"])


if __name__ == "__main__":
    unittest.main()
