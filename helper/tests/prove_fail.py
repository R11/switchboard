#!/usr/bin/env python3
"""Break sbhelper.py / sbframe.c one way at a time and check the tests fail each time (about 15 minutes)."""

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
    (PY, "unknown types answered", "if ftype not in self.KNOWN:", "if False:"),
    (PY, "MY_GAME not recorded", "        self.game, self.title = game, _ascii(title)", "        pass"),
    (PY, "old call kept open", "            self._close(\"replaced by a new call\")", "            pass"),
    (PY, "env port ignored", "default=int(os.environ.get(\"SBHELPER_PORT\", \"20011\"))", "default=20011"),
    (PY, "env player file ignored", "default=os.environ.get(\"SBHELPER_PLAYER_FILE\") or", "default=None or"),
    (PY, "loss threshold doubled", "if p.state == \"linked\" and now - p.last_rx > LOSS_S:",
     "if p.state == \"linked\" and now - p.last_rx > 2 * LOSS_S:"),
    (PY, "no keepalive", "p.next_info = self.clock() + INFO_S", "p.next_info = self.clock() + 100 * INFO_S"),
    (PY, "BYE not sent", "            self._send(D_BYE, b\"\\x00\", p.addr)", "            pass"),
    (PY, "BYE ignored", "            p.state, p.since = \"gone\", now\n", "            pass\n"),
    (PY, "HELLO accepted when not finding", "        return self.find is not None", "        return True"),
    (PY, "known peer linked again", "        if p is not None and p.state != \"gone\":", "        if False:"),
    (PY, "broadcast target not checked", "if target and (self.ext is None or target != self.ext[1]):", "if False:"),
    (PY, "no same-NAT fallback", "lan = opp[1] if opp[0] == ext[0] else 0", "lan = 0"),
    (PY, "HELLO not answered", "        if not flags & HELLO_REPLY:\n            self._hello(addr, reply=True)",
     "        if False:\n            self._hello(addr, reply=True)"),
    (PY, "known reported as new", "known = p.gen < self.find.gen", "known = False"),
    (PY, "lost not shown", "where = {\"lost\": W_LOST, \"gone\": W_GONE}.get(p.state, p.where)", "where = p.where"),
    (PY, "call end not away", "            self.links.set_local(where=W_AWAY)", "            pass"),
    (PY, "changes wait for keepalive", "            if p.state in (\"linked\", \"lost\"):\n                self._info(p)",
     "            if False:\n                self._info(p)"),
    (PY, "drop keeps the peer", "            del self.peers[p.hid]\n            log.info(\"hung up on", 
     "            p.state = p.state\n            log.info(\"hung up on"),
    (PY, "STUN port not unXORed", "^ (STUN_MAGIC >> 16)", "^ 0"),
    (PY, "room ignored", "        room = room or self.room", "        room = \"00\""),
    (PY, "peer cap ignored", "        return len(self.active()) >= MAX_PEERS", "        return False"),
    (PY, "lost peer never comes back", "        if p.state == \"lost\":\n            log.info(\"%s is back after %.1fs\", p.label(), now - p.since)\n            p.state, p.since = \"linked\", now\n        if dtype",
     "        if False:\n            pass\n        if dtype"),
    (PY, "INFO not parsed", "        p.name, p.where, p.game, p.title = name, where, game, title", "        pass"),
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
        only = os.environ.get("PROVE_ONLY")          # e.g. PROVE_ONLY="peer cap" to rerun a few
        for path, what, old, new in MUTATIONS:
            if only and not any(o in what for o in only.split(",")):
                continue
            src = open(path).read()
            if src.count(old) != 1:
                print("STALE  %s: pattern found %d times" % (what, src.count(old)))
                continue
            dst = os.path.join(tmp, os.path.basename(path))
            with open(dst, "w") as f:
                f.write(src.replace(old, new))
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            env["SBHELPER_UNDER_TEST" if path == PY else "SBFRAME_UNDER_TEST"] = dst
            mods = ["test_sbhelper"] + (["test_links", "test_e2e"] if path == PY else [])
            r = subprocess.run([sys.executable, "-m", "unittest", "-f"] + mods, cwd=HERE, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
            ok = r.returncode != 0
            caught += ok
            print("%s  %s" % ("caught" if ok else "MISSED", what))
    finally:
        shutil.rmtree(tmp)
    total = sum(1 for m in MUTATIONS if not only or any(o in m[1] for o in only.split(",")))
    print("%d of %d mutations caught" % (caught, total))
    return 0 if caught == total else 1


if __name__ == "__main__":
    sys.exit(main())
