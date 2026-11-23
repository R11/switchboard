#!/usr/bin/env python3
"""sbhelper with the lockstep bench instruments: run it in place of helper/sbhelper.py (same arguments).

  SBDIAG_DIR (default /tmp/sbdiag): where it writes
    hashes.csv         every state hash the host gets: frame, seat, hash, monotonic time
    <sid>-r<run>-s<seat>-<time>.bin   work RAM high (1 MB) from our Saturn, sent by a DIAG hook build
                       (patches/bomberman: DIAG=1 ./build.sh) once it has been held about 2 s at one run;
                       a D7 x4 mark carries its own byte count (patches/megamix DIAG: work RAM high and two backup RAM sums)
  SBDIAG_HOLD_ON_DESYNC=1, or a file DIR/hold-on-desync: at the first desync the host writes <session>.hold (needs
  --session; the file need not exist), so every console stops a few runs later and a DIAG build dumps there.
  A Beetle console sends its dump at the line rate (minutes); `macemu.py ctl peek` reads its RAM at once.

sbhelper.py is imported from SBHELPER_PY, else beside this file, else ../helper/.
"""
import importlib.util
import logging
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("SBHELPER_PY") or next(
    p for p in (os.path.join(HERE, "sbhelper.py"), os.path.join(HERE, "..", "helper", "sbhelper.py"))
    if os.path.exists(p))
spec = importlib.util.spec_from_file_location("sbhelper", SRC)
sb = importlib.util.module_from_spec(spec)
sys.modules["sbhelper"] = sb
spec.loader.exec_module(sb)

DIR = os.environ.get("SBDIAG_DIR", "/tmp/sbdiag")
HOLD = os.environ.get("SBDIAG_HOLD_ON_DESYNC") == "1" or os.path.exists(os.path.join(DIR, "hold-on-desync"))
MARK = b"\xd6" * 4
MARK2 = b"\xd7" * 4            # then a byte count u32: a sized dump (patches/megamix DIAG: block hashes)
SIZE = 0x100000
os.makedirs(DIR, exist_ok=True)
log = logging.getLogger("sbdiag")
hashes = open(os.path.join(DIR, "hashes.csv"), "a")

_put_hash = sb.LsRelay.put_hash


def put_hash(self, seat, frame, h):
    hashes.write("%d,%s,%d,%.3f\n" % (frame, seat, h, time.monotonic()))
    hashes.flush()
    first = self.first_desync
    _put_hash(self, seat, frame, h)
    if HOLD and first is None and self.first_desync is not None and getattr(self, "hold_path", None):
        self.hold = self.next + 2
        with open(self.hold_path, "w") as f:
            f.write("%d\n" % self.hold)
        log.info("sbdiag: first desync at frame %d; hold at %d", frame, self.next + 2)


sb.LsRelay.put_hash = put_hash

_from_saturn = sb.Lockstep.from_saturn


def from_saturn(self, data):
    d = self.__dict__.setdefault("_dg", {"tail": b"", "f": None, "left": 0, "name": None})
    while data:
        if d["f"] is not None:
            take = data[:d["left"]]
            d["f"].write(take)
            d["left"] -= len(take)
            data = data[len(take):]
            if not d["left"]:
                d["f"].close()
                d["f"] = None
                log.info("sbdiag: wrote %s", d["name"])
            continue
        held = d.pop("held", False)
        both = d["tail"] + data
        i = both.find(MARK)
        j = both.find(MARK2)
        while j >= 0 and both[j + 4:j + 5] == MARK2[:1]:    # a D7 just before the mark (a packet's check byte)
            j += 1
        size = SIZE
        if j >= 0 and (i < 0 or j < i) and len(both) >= j + 8:
            i, size = j, int.from_bytes(both[j + 4:j + 8], "big")
            both = both[:j + 4] + both[j + 8:]
        elif j >= 0 and (i < 0 or j < i):        # the byte count has not all arrived: keep the mark back
            k = len(d["tail"])
            if j > k:
                _from_saturn(self, both[k:j])
            d["tail"] = both[j:]
            d["held"] = True
            return
        if i < 0:
            d["tail"] = both[-7:]
            _from_saturn(self, data)
            return
        k = 0 if held else len(d["tail"])
        if i > k:
            _from_saturn(self, both[k:i])
        d["tail"] = b""
        run = self.feed.run if self.feed else -1
        d["name"] = os.path.join(DIR, "%08X-r%d-s%s-%d.bin" % (self.sid or 0, run, self.seat, int(time.time())))
        d["f"] = open(d["name"], "wb")
        d["left"] = size
        log.info("sbdiag: our Saturn is dumping work RAM at run %d -> %s", run, d["name"])
        data = both[i + 4:]


sb.Lockstep.from_saturn = from_saturn

_begin = sb.Lockstep._begin


def _begin_hook(self, *a, **kw):
    _begin(self, *a, **kw)
    if self.relay is not None and self.path:
        self.relay.hold_path = self.path + ".hold"


sb.Lockstep._begin = _begin_hook

if __name__ == "__main__":
    sys.argv[0] = SRC
    sys.exit(sb.main())
