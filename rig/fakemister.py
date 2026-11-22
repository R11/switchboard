#!/usr/bin/env python3
"""A MiSTer's MiSTer_cmd for a console that is not one: the helper runs with --mister-cmd FIFO --mgl-dir DIR, and each
load_core it sends names an MGL whose cue this reads and hands to on_load (the console then "resets" into that disc).
Used by rig/botround.py and rig/macemu.py."""

import os
import re
import select
import threading
from pathlib import Path


def mgl_cue(mgl_path):
    """The cue an MGL loads, or None."""
    try:
        m = re.search(r'path="([^"]+)"', Path(mgl_path).read_text())
    except OSError:
        return None
    return m.group(1).replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&") if m else None


class FakeMister:
    """Reads load_core lines from a FIFO. Each command gets a new FIFO (a new inode), as MiSTer Main makes a new
    MiSTer_cmd when it restarts for a core: the helper waits for that before it sends again."""

    def __init__(self, fifo, on_load, log=lambda msg: None):
        self.fifo, self.on_load, self.log = Path(fifo), on_load, log
        self.stopping = threading.Event()
        self._make()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _make(self):
        try:
            self.fifo.unlink()
        except FileNotFoundError:
            pass
        os.mkfifo(str(self.fifo))

    def _run(self):
        while not self.stopping.is_set():
            r = os.open(str(self.fifo), os.O_RDONLY | os.O_NONBLOCK)
            w = os.open(str(self.fifo), os.O_WRONLY)        # our own writer: no EOF spin between the helper's writes
            buf = b""
            try:
                while b"\n" not in buf and not self.stopping.is_set():
                    if select.select([r], [], [], 0.5)[0]:
                        buf += os.read(r, 4096)
            finally:
                os.close(w)
                os.close(r)
            if self.stopping.is_set():
                return
            self._make()
            line = buf.decode(errors="replace").strip()
            m = re.match(r"load_core (.+)$", line)
            cue = mgl_cue(m.group(1).strip()) if m else None
            self.log("MiSTer_cmd: %s -> %s" % (line, cue))
            if cue:
                self.on_load(cue)

    def close(self):
        self.stopping.set()
        self.thread.join(2)
        try:
            self.fifo.unlink()
        except FileNotFoundError:
            pass
