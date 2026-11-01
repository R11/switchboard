#!/usr/bin/env python3
"""Break sbhelper.py / sbframe.c one way at a time and check test_sbhelper.py fails each time."""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PY = os.path.join(REPO, "helper", "sbhelper.py")
C = os.path.join(REPO, "sbframe.c")

MUTATIONS = [
    (PY, "crc init", "def crc16(data, crc=0xFFFF):", "def crc16(data, crc=0x0000):"),
    (PY, "CRC not checked", "if crc16(raw[:-2]) != (raw[-2] << 8 | raw[-1]):", "if False:"),
    (PY, "2B not stuffed", "STUFFED = (SYNC, ESC, PLUS)", "STUFFED = (SYNC, ESC)"),
    (PY, "raw 2B inside a frame kept", "            if b == PLUS:\n                self._abort()", "            if False:\n                self._abort()"),
    (PY, "A5 does not cut a frame", "                if self.buf:\n                    self._abort()", "                if False:\n                    self._abort()"),
    (PY, "bad escape accepted", "if b not in STUFFED:", "if False:"),
    (PY, "LEN not range-checked", "if len(self.buf) == 1 and not MIN_LEN <= b <= MAX_LEN:", "if False:"),
    (PY, "+++ not seen", "if self.plus_run == 3:", "if self.plus_run == 4:"),
    (PY, "name not stored", "                self.player.save(name)", "                pass"),
    (PY, "name not validated", "            if not NAME_RE.fullmatch(name):\n                log.info(\"SET_NAME %r refused\"",
     "            if not name:\n                log.info(\"SET_NAME %r refused\""),
    (PY, "stored name not upper-cased", "name = f.read().strip().upper()", "name = f.read().strip()"),
    (PY, "WELCOME seq not echoed", "encode(T_WELCOME, seq,", "encode(T_WELCOME, 0,"),
    (PY, "WELCOME without the name", "bytes([len(nb)]) + nb +", "bytes([0]) +"),
    (PY, "requests before HELLO served", "        if not call[\"hello\"]:", "        if False:"),
    (PY, "old Saturn accepted", "if ver < MIN_SATURN_VERSION:", "if False:"),
    (PY, "unknown types answered", "if ftype not in (T_SET_NAME, T_MY_GAME, T_POLL, T_BYE):", "if False:"),
    (PY, "MY_GAME not recorded", "        self.game, self.title = game, _ascii(title)", "        pass"),
    (PY, "old call kept open", "            self._close(\"replaced by a new call\")", "            pass"),
    (PY, "env port ignored", "default=int(os.environ.get(\"SBHELPER_PORT\", \"20011\"))", "default=20011"),
    (PY, "env player file ignored", "default=os.environ.get(\"SBHELPER_PLAYER_FILE\") or", "default=None or"),
    (C, "C crc poly", "^ 0x1021", "^ 0x1020"),
    (C, "C 2B not stuffed", "b == SB_SYNC || b == SB_ESC || b == SB_PLUS", "b == SB_SYNC || b == SB_ESC"),
    (C, "C CRC not checked", "if (sb_crc16(d->buf, len) != c) { d->bad++; return false; }", ""),
    (C, "C bad escape accepted", "if (!stuffed(b)) { cut(d); return false; }", ""),
    (C, "C LEN not range-checked", "if (d->n == 1 && (b < 2 || b > SB_MAX_LEN)) { cut(d); return false; }", ""),
]


def main():
    caught = 0
    tmp = tempfile.mkdtemp()
    try:
        for path, what, old, new in MUTATIONS:
            src = open(path).read()
            if src.count(old) != 1:
                print("STALE  %s: pattern found %d times" % (what, src.count(old)))
                continue
            dst = os.path.join(tmp, os.path.basename(path))
            with open(dst, "w") as f:
                f.write(src.replace(old, new))
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            env["SBHELPER_UNDER_TEST" if path == PY else "SBFRAME_UNDER_TEST"] = dst
            r = subprocess.run([sys.executable, "-m", "unittest", "test_sbhelper"], cwd=HERE, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            ok = r.returncode != 0
            caught += ok
            print("%s  %s" % ("caught" if ok else "MISSED", what))
    finally:
        shutil.rmtree(tmp)
    print("%d of %d mutations caught" % (caught, len(MUTATIONS)))
    return 0 if caught == len(MUTATIONS) else 1


if __name__ == "__main__":
    sys.exit(main())
