#!/usr/bin/env python3
"""rig/sbdiag.py: a sized D7 dump comes out whole however the serial stream is cut.
/usr/bin/python3 -m unittest -v test_sbdiag"""

import importlib.util
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="sbdiag-test-")
os.environ["SBDIAG_DIR"] = TMP
spec = importlib.util.spec_from_file_location("sbdiag", os.path.join(HERE, "..", "..", "rig", "sbdiag.py"))
sbdiag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sbdiag)

PAYLOAD = bytes((i * 7 + 3) & 0xFF for i in range(0x108))
STALL = bytes.fromhex("A5560000C0D7")      # a real Megamix stall packet: its check byte is D7


class Console:
    feed = None
    sid = 0x6AF61D97
    seat = 1


def feed(stream, n):
    passed = bytearray()
    sbdiag._from_saturn = lambda self, data: passed.extend(data)
    c = Console()
    for i in range(0, len(stream), n):
        sbdiag.from_saturn(c, stream[i:i + n])
    d = c._dg
    if d["f"] is not None:
        d["f"].close()
    with open(d["name"], "rb") as f:
        return f.read(), bytes(passed)


class SizedDump(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def check(self, before, after):
        stream = before + b"\xd7" * 4 + len(PAYLOAD).to_bytes(4, "big") + PAYLOAD + after
        for n in (1, 2, 3, 5, 7, 8, 9, 64, len(stream)):
            got, passed = feed(stream, n)
            self.assertEqual(got, PAYLOAD, "chunks of %d" % n)
            self.assertTrue(passed.startswith(before) and passed.endswith(after), "chunks of %d" % n)
            self.assertNotIn(PAYLOAD[:8], passed)       # stray mark bytes may pass; the parser resyncs on A5

    def test_a_dump_after_ordinary_bytes(self):
        self.check(bytes.fromhex("A5560000C001") * 3, bytes.fromhex("A5570000C002"))

    def test_a_dump_right_after_a_packet_ending_in_d7(self):
        self.check(STALL * 3, STALL)


if __name__ == "__main__":
    unittest.main()
