#!/usr/bin/env python3
"""Notes: a line of text from one player's page to its room or the lobby, over the helpers' own links.
Simulated internet (test_lobby's Net, fake clock).  /usr/bin/python3 -m unittest -v test_notes"""

import importlib.util
import json
import struct
import unittest

import test_lobby
import test_web

sb = test_web.sb
POST = test_web.POST


class Notes(test_web.Page):
    def setUp(self):
        super().setUp()
        self.sent = []                  # (sender's public ip, its LAN ip) of every D_NOTE put on the net
        self.lose = 0                   # D_NOTE datagrams still to lose
        deliver = self.net.deliver

        def spy(src, data, dst):
            if data[:4] == sb.DGRAM and data[4] == sb.D_NOTE:
                self.sent.append(src)
                if self.lose:
                    self.lose -= 1
                    return
            deliver(src, data, dst)
        self.net.deliver = spy

    def note(self, w, text, **kw):
        return self.do(w, op="note", text=text, **kw)

    def notes(self, w):
        return [(n["from"], n["me"], n["room"], n["text"]) for n in self.get(w)["notes"]]

    def raw(self, frm, to, seq, text_bytes, scope=0):
        """A D_NOTE straight onto frm's link to `to`, past frm's own page and its limit."""
        p = frm.peers[to.hid]
        frm._send(sb.D_NOTE, struct.pack(">IB", seq, scope) + bytes([len(text_bytes)]) + text_bytes, p)


class Delivery(Notes):
    def test_a_note_reaches_the_lobby_shows_on_the_page_and_is_logged(self):
        (a, b, c), (wa, wb, wc) = self.pages("A", "B", "C")
        with self.assertLogs("sbhelper", "INFO") as got:
            self.assertEqual(self.note(wa, "hello from A"), (200, {"ok": True, "arg": 2}))
            self.advance(0.5)
        self.assertIn("note from A: hello from A", "\n".join(got.output))
        for w in (wb, wc):
            self.assertEqual(self.notes(w), [("A", False, False, "hello from A")])
        self.assertEqual(self.notes(wa), [("A", True, False, "hello from A")])
        n = self.get(wb)["notes"][0]
        self.assertEqual((n["id"], n["t"]), (a.hid.hex(), int(self.wall())))
        self.assertIn('id="noteform"', wa.page.decode())

    def test_in_a_room_a_note_goes_to_its_members_only(self):
        (a, b, c), (wa, wb, wc) = self.pages("A", "B", "C")
        self.do(wa, op="create")
        self.advance(2.5)
        self.do(wb, op="join", room=self.get(wb)["rooms"][0]["id"])
        self.until(lambda: len(a.rooms.room().members) == 2, 5, "B joins")
        self.assertEqual(self.note(wa, "room only"), (200, {"ok": True, "arg": 1}))
        self.advance(0.5)
        self.assertEqual((self.notes(wb), self.notes(wc)), ([("A", False, True, "room only")], []))

    def test_the_ring_keeps_the_last_twenty(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        for i in range(sb.NOTE_KEEP + 3):
            self.assertEqual(self.note(wa, "n%d" % i)[0], 200)
            self.advance(1.0)
        got = [t for _, _, _, t in self.notes(wb)]
        self.assertEqual(got, ["n%d" % i for i in range(3, sb.NOTE_KEEP + 3)])

    def test_nobody_linked_is_refused(self):
        (a,), (wa,) = self.pages("A")
        self.assertEqual(self.note(wa, "anyone?"), (409, {"ok": False, "error": "Nobody to send it to."}))


class Limits(Notes):
    def test_the_page_sends_a_burst_of_five_then_one_a_second(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        codes = [self.note(wa, "x%d" % i)[0] for i in range(7)]
        self.assertEqual(codes, [200] * 5 + [409] * 2)
        self.advance(1.0)
        self.assertEqual(self.note(wa, "later")[0], 200)
        self.assertEqual(self.note(wa, "too soon")[0], 409)
        self.advance(0.5)
        self.assertEqual(len(self.notes(wb)), 6)

    def test_a_flooding_sender_is_cut_at_the_receiver_and_counted(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        for seq in range(1, 9):
            self.raw(a, b, seq, b"flood %d" % seq)
        self.advance(0.25)
        st = self.get(wb)
        self.assertEqual(([n["text"] for n in st["notes"]], st["notes_dropped"]),
                         (["flood %d" % i for i in range(1, 6)], 3))
        self.advance(1.0)
        self.raw(a, b, 9, b"after a second")
        self.advance(0.25)
        self.assertEqual(self.get(wb)["notes"][-1]["text"], "after a second")

    def test_text_is_printable_ascii_and_at_most_80(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.assertEqual(self.note(wa, "  café\tdone\x01  ")[0], 200)
        self.advance(1.0)
        self.raw(a, b, 77, b"bell\x07 \xffend")
        self.advance(0.5)
        self.assertEqual([t for _, _, _, t in self.notes(wb)], ["caf??done?", "bell? ?end"])
        self.assertEqual(self.note(wa, "y" * sb.NOTE_MAX)[0], 200)
        for bad in ("y" * (sb.NOTE_MAX + 1), "   ", "", 42, None):
            self.assertEqual(self.note(wa, bad)[0], 400, repr(bad))
        self.raw(a, b, 78, b"z" * (sb.NOTE_MAX + 1))     # a longer one on the wire is not taken
        self.advance(0.5)
        self.assertEqual(self.notes(wb)[-1][3], "y" * sb.NOTE_MAX)


class Copies(Notes):
    def test_each_note_goes_twice_and_shows_once(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.note(wa, "once")
        self.advance(0.5)
        self.assertEqual((len(self.sent), self.notes(wb)), (2, [("A", False, False, "once")]))
        self.assertEqual(b.notes.copies, 1)

    def test_a_lost_first_copy_still_arrives(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.lose = 1
        self.note(wa, "lossy")
        self.advance(0.5)
        self.assertEqual(self.notes(wb), [("A", False, False, "lossy")])

    def test_a_replayed_sequence_number_is_dropped_and_a_new_one_taken(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        self.raw(a, b, 500, b"first")
        self.raw(a, b, 500, b"first again")
        self.raw(a, b, 501, b"second")
        self.advance(0.5)
        self.assertEqual([t for _, _, _, t in self.notes(wb)], ["first", "second"])


class PageRules(Notes):
    def post(self, w, headers, client="192.168.1.30"):
        status, _, _, _ = w.handle("POST", "/api/do", "", headers, json.dumps({"op": "note", "text": "hi"}).encode(),
                                   client)
        return status

    def test_the_note_op_keeps_the_pages_rules(self):
        (a, b), (wa, wb) = self.pages("A", "B")
        no_header = {k: v for k, v in POST.items() if k != "x-switchboard"}
        self.assertEqual(self.post(wa, no_header), 403)
        self.assertEqual(self.post(wa, dict(POST, **{"content-type": "text/plain"})), 403)
        self.assertEqual(self.post(wa, dict(POST, host="evil.example:7926")), 403)
        self.assertEqual(self.post(wa, POST, client="8.8.8.8"), 403)
        self.advance(0.5)
        self.assertEqual((self.notes(wa), self.notes(wb), self.sent), ([], [], []))
        self.assertEqual(self.post(wa, POST), 200)


def older_module():
    """sbhelper as a helper from before notes receives them: the same code without the D_NOTE branch."""
    with open(test_lobby.SUT) as f:
        src = f.read()
    branch = "        elif dtype == D_NOTE:\n            self.notes.on_datagram(p, body)\n"
    assert src.count(branch) == 1
    spec = importlib.util.spec_from_loader("sbhelper_old", loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src.replace(branch, ""), test_lobby.SUT + " (older)", "exec"), mod.__dict__)
    return mod


class OlderHelper(Notes):
    def test_a_helper_without_notes_ignores_them_and_keeps_its_link(self):
        old = older_module()
        real = sb.Links
        sb.Links = old.Links            # the next make() is an older helper on the same net
        try:
            o = self.make("OLD")
        finally:
            sb.Links = real
        a, b = self.make("A"), self.make("B")
        self.until(lambda: self.meshed([a, b, o]), 40, "linked")
        wa = self.page(a)
        before = dict(o.stats)
        self.assertEqual(self.note(wa, "to everyone"), (200, {"ok": True, "arg": 2}))
        self.advance(0.5)
        self.assertEqual(b.notes.view()["notes"][0]["text"], "to everyone")
        self.assertEqual(o.notes.view()["notes"], [])
        self.assertEqual((o.stats["bad_tag"], o.stats["replayed"]), (before["bad_tag"], before["replayed"]))
        a.set_local(name="A2")
        self.advance(sb.LOSS_S + 2)
        self.assertEqual(o.peers[a.hid].state, "linked")
        self.assertEqual(a.peers[o.hid].state, "linked")
        self.assertEqual(o.peers[a.hid].name, "A2")


if __name__ == "__main__":
    unittest.main()
