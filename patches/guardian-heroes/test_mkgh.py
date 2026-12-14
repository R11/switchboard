#!/usr/bin/env python3
"""mkgh.py against the retail disc, on the host: what the online disc unlocks.

  ./build.sh && GH_CUE="Guardian Heroes (USA).cue" /usr/bin/python3 -m unittest -v test_mkgh
(skipped without GH_CUE or build/hook.bin). Never writes to GH_CUE's folder."""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
import mkdisc  # noqa: E402
import mkgh  # noqa: E402

CUE = os.environ.get("GH_CUE")


def disc_file(t, name):
    pvd = t.user(16)
    root = struct.unpack("<I", pvd[158:162])[0], struct.unpack("<I", pvd[166:170])[0]
    rec = next(r for r in mkdisc.records(t, *root) if r[1] == name)
    return t.extent(*rec[2:4])


def word(blob, base, at):
    return struct.unpack(">H", blob[at - base:at - base + 2])[0]


@unittest.skipUnless(CUE and (HERE / "build" / "hook.bin").exists(), "needs GH_CUE and ./build.sh")
class Unlocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="gh-test-")
        for f in mkdisc.parse_cue(Path(CUE))[1:]:
            (Path(cls.tmp) / f).touch()     # the audio tracks: never read here
        subprocess.run(["/usr/bin/python3", "-I", str(HERE / "mkgh.py"), CUE, cls.tmp, "--plain", "--name", "T",
                        "--hook", str(HERE / "build" / "hook.bin")], check=True, stdout=subprocess.DEVNULL)
        cls.t = mkdisc.Track(Path(cls.tmp) / "T (Track 01).bin")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_fresh_save_stores_1_for_every_unlock(self):
        """0x06004B1C: the roster, the 16 versus stage bytes, the 7 endings and the option tier take r14 (1)."""
        krnl = disc_file(self.t, "0KRNL.BIN")
        for at in (0x06004B60, 0x06004B68, 0x06004B6E, 0x06004B88, 0x06004B90, 0x06004BA0):
            self.assertEqual(word(krnl, mkgh.KRNL_BASE, at), 0x25E0, "%08X" % at)      # mov.b r14,@r5
        self.assertEqual(word(krnl, mkgh.KRNL_BASE, 0x06004B52), 0x21E0)               # mov.b r14,@r1 (0x0601D7CE)

    def test_every_versus_stage_and_the_option_tier_whatever_the_save(self):
        """A save made before this disc: VSTART's stage steps and OPTION's tier no longer read the save's locks."""
        vs = disc_file(self.t, "VSTART.BIN")
        for at in (0x06064946, 0x06064970):
            self.assertEqual(word(vs, mkgh.OVERLAY_BASE, at), 0xE001)                 # mov #1,r0
            self.assertEqual(word(vs, mkgh.OVERLAY_BASE, at + 2), 0x2008)             # tst r0,r0: the step takes it
        self.assertEqual(word(disc_file(self.t, "OPTION.BIN"), mkgh.OVERLAY_BASE, 0x060607F8), 0xE101)    # mov #1,r1

    def test_the_movie_steps_and_text2_rides_on_bup_chk(self):
        """DEMO.BIN's vblank-in calls hook_step for its pad step; BUP_CHK.BIN ends with the hook's .text2 (copied to
        0x06002E00 by hook_ovl)."""
        sym = mkgh.symbols(HERE / "build" / "hook.sym")
        demo = disc_file(self.t, "DEMO.BIN")
        self.assertEqual(struct.unpack(">I", demo[0x53C:0x540])[0], sym["_hook_step"])
        hook = (HERE / "build" / "hook.bin").read_bytes()
        text2 = hook[sym["_hook_end"] - mkgh.HOOK_BASE:]
        self.assertEqual(len(text2), sym["_text2_end"] - sym["_text2"])
        self.assertEqual(disc_file(self.t, "BUP_CHK.BIN")[mkgh.BUPCHK_SIZE:], text2)


if __name__ == "__main__":
    unittest.main()
