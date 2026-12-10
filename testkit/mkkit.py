#!/usr/bin/env python3
"""Builds the test kit's card zip: sbtest-card/ with cardkit.py, README.txt (room and script filled in from kit.json),
MANIFEST.json (every file's md5 and size, the pins, the discs' match ids) and payload/ (the card's files as they go
on it). Files are streamed, never held in memory, so a kit of several GB builds on a small machine.
  python3 mkkit.py OUT.zip --aether BUILD --disc DIR[=NAME] [--disc ...] [--data DIR] [--online-idx FILE] [--spec kit.json]
BUILD is an Aether card build: autoboot.iso and aether/ (no menu.bin; aether/MUSIC, SAVES, trip and the files Aether
rewrites itself are left out). Each DIR is one pinned disc folder, copied whole to AetherOnlineGames/<NAME>/ (NAME
defaults to the folder's own name and must be one of kit.json's discs); exactly one (Track 01) file, with kit.json's
md5. --data DIR adds Aether's generic files (GAMES.DB, VRTILES.BIN, LOADBG.BIN, TERMS.TXT) for a card that has no
Aether yet; never a card's own ART.PAK or the music. --online-idx FILE: its lines for exactly the kit's discs become
aether/ONLINE.IDX (a disc without a line is refused). aether/ONLINE.INI ("Go online at start") and aether/SETTINGS.INI
(per-game saves off) are added; aether/DEBUG.INI (unbounded redial, the helper's remote pad) only with --debug, for our
own consoles, never a friend's. A PLACEHOLDER in kit.json goes into the zip, and cardkit refuses it."""

import argparse
import hashlib
import json
import os
import struct
import sys
import zipfile

from cardkit import SNAPSHOT

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = "sbtest-card"
PH = "PLACEHOLDER"
CHUNK = 1 << 20
# never in a kit: the 1 GB music, saves, and the files Aether rewrites itself (they stay the tester's)
SKIP_DIRS = ("aether/MUSIC/", "aether/SAVES/", "aether/trip/")
# the user's decision (2026-12-10): the test card runs with per-game saves off, so the Saturn's own save memory is never
# swapped; saves_first is explicit because without it Aether reads saves as on (R11/Aether menu/src/settings.c:162-166).
# cardkit backs up the tester's own SETTINGS.INI and restore puts it back.
SETTINGS = b"saves=off\nsaves_first=share\n"
# a friend's card goes online through Aether's own "Go online at start" (ONLINE.INI at_start=1, the layout of
# R11/Aether menu/app/onnet.c prefs_save); cardkit keeps the tester's own aside and puts it back. DEBUG.INI (online at
# boot with unbounded redial, and the helper's remote pad merged into pad 1) only with --debug, for our own consoles.
ONLINE_INI = b"at_start=1\npop_all=0\n"
DATA_FILES = ("VRTILES.BIN", "LOADBG.BIN", "TERMS.TXT")
# GAMES.DB is never in the payload: cardkit builds the card's own (format v2, with its LIBRARY.IDX) from the index
# source the kit carries (--omsat, --index-gamesdb). A v1 one anywhere is refused: the menu refuses v1.


def gamesdb_version(data):
    """A GAMES.DB header's format version (OMSATGDB, then a big-endian u16), or None if it is not one."""
    return struct.unpack(">H", data[8:10])[0] if len(data) >= 10 and data[:8] == b"OMSATGDB" else None


def tool_files(tools):
    """rel -> path for the stdlib omsat modules and the compat data the index build reads (no caches)."""
    out = {}
    for rel, path in walk(os.path.join(tools, "omsat")):
        if rel.endswith(".py") and "__pycache__" not in rel:
            out["omsat/" + rel] = path
    for rel, path in walk(os.path.join(tools, "data", "compat")):
        if rel.endswith(".json"):
            out["data/compat/" + rel] = path
    if "omsat/cardscan.py" not in out:
        raise ValueError("%s has no omsat/cardscan.py: give an Aether tools folder" % tools)
    return out
DEFAULT_URL = "https://raw.githubusercontent.com/R11/switchboard/<PIN>/helper/lab/sbtest.sh"


def skipped(rel):
    return rel in SNAPSHOT or rel.endswith(".NEW") or rel.startswith(SKIP_DIRS)


def md5_file(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def walk(root):
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            yield os.path.relpath(p, root).replace(os.sep, "/"), p


def disc_arg(arg):
    """DIR or DIR=NAME -> (DIR, NAME)."""
    d, _, name = arg.partition("=")
    return d, name or os.path.basename(os.path.normpath(d))


def payload(aether, discs, spec, data=None, online_idx=None, debug=False):
    """rel -> a source path, or bytes; raises ValueError."""
    out = {}
    for rel, p in walk(aether):
        if rel.lower() == "menu.bin":
            raise ValueError("%s has a menu.bin: the kit never writes one" % aether)
        if rel.upper() == "AETHER/GAMES.DB":
            with open(p, "rb") as f:
                v = gamesdb_version(f.read(10))
            if v is not None and v < 2:
                raise ValueError("%s is GAMES.DB format version 1, which the menu refuses" % p)
            continue                                    # never shipped: cardkit builds the card's own
        if (rel == "autoboot.iso" or rel.startswith("aether/")) and not skipped(rel):
            out[rel] = p
    if "autoboot.iso" not in out:
        raise ValueError("%s has no autoboot.iso" % aether)
    if data:
        for n in DATA_FILES:
            if os.path.isfile(os.path.join(data, n)):
                out["aether/" + n] = os.path.join(data, n)
    if debug:
        out["aether/DEBUG.INI"] = b""
    out["aether/ONLINE.INI"] = ONLINE_INI
    out["aether/SETTINGS.INI"] = SETTINGS
    names = []
    for arg in discs:
        d, name = disc_arg(arg)
        want = spec["discs"].get(name)
        if want is None:
            raise ValueError("%s is not one of kit.json's discs (%s)" % (name, ", ".join(sorted(spec["discs"]))))
        tracks = [rel for rel, _ in walk(d) if "(Track 01)" in rel]
        bins = [rel for rel, _ in walk(d) if rel.lower().endswith(".bin")]
        if not tracks and len(bins) == 1:           # a single-file disc (SBLINK.bin): its one .bin is Track 01
            tracks = bins
        if len(tracks) != 1:
            raise ValueError("%s: expected one (Track 01) file, found %d" % (name, len(tracks)))
        for rel, p in walk(d):
            out["AetherOnlineGames/%s/%s" % (name, rel)] = p
        got = md5_file(os.path.join(d, tracks[0]))
        if want["track01_md5"] != PH and got != want["track01_md5"]:
            raise ValueError("%s: Track 01 md5 %s is not the pinned %s" % (name, got, want["track01_md5"]))
        names.append(name)
    if online_idx:
        with open(online_idx, "rb") as f:
            lines = f.read().splitlines(True)
        keep, found = [], set()
        for line in lines:
            for name in names:
                if ("AetherOnlineGames/%s/\t" % name).encode() in line:
                    keep.append(line)
                    found.add(name)
        missing = [n for n in names if n not in found]
        if missing:
            raise ValueError("%s has no line for %s" % (online_idx, ", ".join(missing)))
        out["aether/ONLINE.IDX"] = b"".join(keep)
    return out, names


def readme(spec):
    with open(os.path.join(HERE, "README.txt"), encoding="utf-8") as f:
        text = f.read()
    url = spec.get("sbtest_url") or DEFAULT_URL.replace("<PIN>", spec.get("switchboard_pin", PH))
    return text.replace("<ROOM>", str(spec.get("room", "98"))).replace("<SBTEST_URL>", url).encode("utf-8")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out")
    ap.add_argument("--aether", required=True)
    ap.add_argument("--disc", action="append", default=[])
    ap.add_argument("--data")
    ap.add_argument("--online-idx")
    ap.add_argument("--spec", default=os.path.join(HERE, "kit.json"))
    ap.add_argument("--debug", action="store_true", help="our own consoles only: add aether/DEBUG.INI (remote pad)")
    ap.add_argument("--omsat", help="an Aether tools folder (omsat + data/compat): cardkit builds the card's index")
    ap.add_argument("--index-gamesdb", help="the GAMES.DB (format v2) the card's own is built from (with --omsat)")
    a = ap.parse_args(argv)
    with open(a.spec) as f:
        spec = json.load(f)
    try:
        files, names = payload(a.aether, a.disc, spec, a.data, a.online_idx, a.debug)
    except (OSError, ValueError) as e:
        print("mkkit: %s; no zip written" % e)
        return 1
    tools = {}
    if a.omsat or a.index_gamesdb:
        try:
            if not (a.omsat and a.index_gamesdb):
                raise ValueError("--omsat and --index-gamesdb go together")
            tools = tool_files(a.omsat)
            with open(a.index_gamesdb, "rb") as f:
                v = gamesdb_version(f.read(10))
            if v != 2:
                raise ValueError("%s is GAMES.DB format version %s, not 2" % (a.index_gamesdb, v))
            tools["GAMES.DB"] = a.index_gamesdb
        except (OSError, ValueError) as e:
            print("mkkit: %s; no zip written" % e)
            return 1
    sums = {}
    for rel, src in files.items():
        b = src if isinstance(src, bytes) else None
        sums[rel] = {"md5": hashlib.md5(b).hexdigest() if b is not None else md5_file(src),
                     "size": len(b) if b is not None else os.path.getsize(src)}
    manifest = {"format": 1, "debug": a.debug, **({"index": {"tools": "tools", "gamesdb": "tools/GAMES.DB"}}
                                                    if tools else {}), "pins": {"switchboard": spec["switchboard_pin"], "aether": spec["aether_pin"]},
                "discs": dict((n, {"match_id": spec["discs"][n]["match_id"]}) for n in names), "files": sums}
    if PH in json.dumps(manifest):
        print("mkkit: kit.json still has PLACEHOLDERs: this zip is for testing the kit only; cardkit refuses it")
    tmp = a.out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        z.write(os.path.join(HERE, "cardkit.py"), TOP + "/cardkit.py")
        z.writestr(TOP + "/README.txt", readme(spec))
        z.writestr(TOP + "/MANIFEST.json", json.dumps(manifest, indent=1, sort_keys=True))
        for rel, src in sorted(tools.items()):
            z.write(src, TOP + "/tools/" + rel)
        for rel, src in sorted(files.items()):
            arc = TOP + "/payload/" + rel
            if isinstance(src, bytes):
                z.writestr(arc, src)
            else:       # disc images and the ISO barely compress: stored, which is also far faster
                stored = rel.lower().endswith((".bin", ".iso"))
                z.write(src, arc, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
    os.replace(tmp, a.out)
    print("mkkit: wrote %s (%d files, %d MB of payload)" % (a.out, len(files), sum(s["size"] for s in sums.values())
                                                             >> 20))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
