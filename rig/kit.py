#!/usr/bin/env python3
"""The Beetle modem kit the rig runs on, printed when run: RIG, else Saturn_NetLink main's netlink/beetle-modem once it
has a built core, local/bios and a .venv, else the receive-calls worktree (which has them). Importing it points
PROBE_SRC (emu/beetle_probe.py) at main's worker_probe.py, which the receive-calls kit lacks."""
import os
import sys
from pathlib import Path

NETLINK = Path("/Users/r11/Projects/retro/mister/cores/Saturn_NetLink")
MAIN = NETLINK / "netlink" / "beetle-modem"
FALLBACK = NETLINK / ".claude" / "worktrees" / "receive-calls" / "netlink" / "beetle-modem"
PROBE_SRC = NETLINK / "netlink" / "scripts" / "link-probe" / "worker_probe.py"
os.environ.setdefault("PROBE_SRC", str(PROBE_SRC))


def runnable(p):
    return all((p / x).exists() for x in ("core-source/mednafen_saturn_libretro.dylib", "local/bios", ".venv/bin/python"))


def kit():
    if os.environ.get("RIG"):
        return Path(os.environ["RIG"])
    return MAIN if runnable(MAIN) or not runnable(FALLBACK) else FALLBACK


if __name__ == "__main__":
    k = kit()
    if k != MAIN and not os.environ.get("RIG"):
        print("kit: %s is not built (core, local/bios, .venv); using %s" % (MAIN, k), file=sys.stderr)
    print(k)
