#!/usr/bin/env python3
"""bupraw.c (the switchboard's read of one save from the internal backup RAM) against images laid out as the BIOS
keeps them: Yabause's bios.c BUP code is the reference for the layout."""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))


def image(saves):
    """saves: [(name, comment, lang, date, data, blocks)] with blocks[0] the first block; a 32 KB logical image."""
    img = bytearray(32768)
    img[0:16] = b"BackUpRam Format"
    for name, comment, lang, date, data, blocks in saves:
        stream = b"".join(struct.pack(">H", b) for b in blocks[1:]) + b"\0\0" + data
        first = blocks[0] * 64
        img[first:first + 4] = b"\x80\0\0\0"
        img[first + 4:first + 15] = name.ljust(11, b"\0")
        img[first + 15] = lang
        img[first + 16:first + 26] = comment.ljust(10, b"\0")
        img[first + 26:first + 34] = struct.pack(">II", date, len(data))
        head, stream = stream[:30], stream[30:]
        img[first + 34:first + 34 + len(head)] = head
        for b in blocks[1:]:
            piece, stream = stream[:60], stream[60:]
            img[b * 64:b * 64 + 4] = b"\0\0\0\0"
            img[b * 64 + 4:b * 64 + 4 + len(piece)] = piece
        assert not stream, "not enough blocks"
    return bytes(img)


class BupRaw(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host cc")
        cls.tmp = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.tmp, "bupraw")
        subprocess.check_call([cc, "-std=c99", "-Wall", "-Werror", "-I", REPO, "-o", cls.exe,
                               os.path.join(HERE, "cbupraw_main.c"), os.path.join(REPO, "bupraw.c")])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def find(self, img, name, cap=None, default=None):
        args = [str(cap or 8192)] + ([default.hex()] if default is not None else []) if cap or default is not None else []
        out = subprocess.run([self.exe, name] + args, input=img, stdout=subprocess.PIPE, check=True).stdout.split()
        return int(out[0]), bytes.fromhex(out[1].decode()) if len(out) > 1 else b""

    def test_a_save_scattered_over_blocks_comes_back_whole_with_its_dir(self):
        data = bytes((i * 7 + 3) & 0xFF for i in range(1396))
        blocks = [9] + [40 - k for k in range(25)]       # the list itself runs into a second block
        img = image([(b"OTHER", b"X", 0, 1, b"x" * 100, [3, 4, 5]),
                     (b"FI.MEGAMIX", b"TERRY_MM", 1, 0x01785B03, data, blocks)])
        n, out = self.find(img, "FI.MEGAMIX")
        self.assertEqual(n, 36 + len(data))
        self.assertEqual(out[36:], data)
        self.assertEqual(out[:11], b"FI.MEGAMIX\0")
        self.assertEqual(out[12:22], b"TERRY_MM\0\0")
        self.assertEqual(out[23], 1)
        self.assertEqual(struct.unpack(">IIH", out[24:34]), (0x01785B03, len(data), len(blocks)))

    def test_no_such_save_is_none_and_a_prefix_is_not_a_name(self):
        img = image([(b"FI.MEGAMIX2", b"", 0, 0, b"abc", [2])])
        self.assertEqual(self.find(img, "FI.MEGAMIX")[0], 0)
        self.assertEqual(self.find(image([]), "FI.MEGAMIX")[0], 0)

    def test_too_long_or_a_list_past_the_ram_is_refused(self):
        img = image([(b"FI.MEGAMIX", b"", 0, 0, b"z" * 200, [2, 3, 4, 5])])
        self.assertEqual(self.find(img, "FI.MEGAMIX", 36 + 199)[0], -1)
        bad = bytearray(img)
        bad[2 * 64 + 34:2 * 64 + 36] = struct.pack(">H", 600)
        self.assertEqual(self.find(bytes(bad), "FI.MEGAMIX")[0], -1)

    def test_a_session_gets_the_own_save_else_the_disc_default(self):
        own = b"own save " * 10
        default = b"FIGHTERS_ON\0FI.MEGAMIX\0" + bytes(13) + b"D" * 50
        img = image([(b"FIGHTERS_ON", b"", 0, 0, own, [2, 3, 4])])
        self.assertEqual(self.find(img, "FIGHTERS_ON", default=default), (36 + len(own), self.find(img, "FIGHTERS_ON")[1]))
        self.assertEqual(self.find(image([]), "FIGHTERS_ON", default=default), (len(default), default))
        self.assertEqual(self.find(image([]), "FIGHTERS_ON", default=b""), (0, b""))     # FDP4: no default, none
        broken = image([(b"FIGHTERS_ON", b"", 0, 0, b"z" * 200, [2, 3, 4, 5])])
        self.assertEqual(self.find(broken, "FIGHTERS_ON", 36 + 199, default), (len(default), default))
        self.assertEqual(self.find(image([]), "FIGHTERS_ON", 35 + 50, default)[0], 0)    # a default past MAX: none
        self.assertEqual(self.find(image([]), "FIGHTERS_ON", default=default[:35])[0], 0)   # shorter than a BupDir

    def test_the_rigs_backup_ram_images_read_back_here_and_there(self):
        """rig/lsharness.py's bup_image (the save rig tests' power-on backup RAM) and bup_file (their read of what the
        BIOS wrote) against this reader and image(): two writers and two readers of one layout."""
        sys.path.insert(0, os.path.join(REPO, "rig"))
        sys.path.insert(0, REPO)
        import lsharness
        import mkdisc
        for n in (1, 25, 26, 85, 86, 0x574, 0x8C8):
            data = bytes((i * 13 + n) & 0xFF for i in range(n))
            f = mkdisc.bup_dir("WINTERHT_ON", "SegaSports", data, 1, 0x01785B03) + data
            img = lsharness.bup_image([mkdisc.bup_dir("OTHER", "X", b"o" * 70) + b"o" * 70, f])
            got, out = self.find(img, "WINTERHT_ON")
            self.assertEqual((got, out[36:], out[:32]), (36 + n, data, f[:32]), n)
            self.assertEqual(lsharness.bup_file(img, b"WINTERHT_ON"), data, n)
            blocks = [7] + list(range(40, 39 + self.blocks_for(n)))
            ours = image([(b"WINTERHT_ON", b"SegaSports", 1, 0x01785B03, data, blocks)])
            self.assertEqual(lsharness.bup_file(ours, b"WINTERHT_ON"), data, n)

    @staticmethod
    def blocks_for(n):
        k = 1
        while 30 + 60 * (k - 1) < 2 * (k - 1) + 2 + n:
            k += 1
        return k


if __name__ == "__main__":
    unittest.main()
