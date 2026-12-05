#!/usr/bin/env python3
"""emu/beetle_probe.py and rig/simprobe.py find worker_probe.py beside the kit (KIT_RIG/../scripts/link-probe/) when
PROBE_SRC is unset, and add their lines to it.  python -m unittest -v test_probes"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent.parent
EMU = Path(os.environ.get("SBEMU_UNDER_TEST") or TESTS.parent)
STUB = """import sys
def opts(v, opts, i):
  if True:
   if b'jit' in v[i].key:opts[v[i].key]=b'disabled'
def step(q, modem, result):
  if 'rx_capacity' in q:
    pass
  result['frame']=modem.frame
print("STUB", sys.argv[1])
"""


class Probes(unittest.TestCase):
    def run_probe(self, script):
        tmp = Path(tempfile.mkdtemp(prefix="probe-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "kit" / "beetle-modem").mkdir(parents=True)
        (tmp / "kit" / "scripts" / "link-probe").mkdir(parents=True)
        (tmp / "kit" / "scripts" / "link-probe" / "worker_probe.py").write_text(STUB)
        env = {k: v for k, v in os.environ.items() if k != "PROBE_SRC"}
        env["KIT_RIG"] = str(tmp / "kit" / "beetle-modem")
        return subprocess.run([sys.executable, str(script), "d.cue"], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=30).stdout.decode()

    def test_beetle_probe_reads_the_kits_worker_probe(self):
        self.assertEqual(self.run_probe(EMU / "beetle_probe.py").strip(), "STUB d.cue")

    def test_simprobe_reads_the_kits_worker_probe(self):
        self.assertEqual(self.run_probe(REPO / "rig" / "simprobe.py").strip(), "STUB d.cue")


if __name__ == "__main__":
    unittest.main()
