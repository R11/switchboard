#!/usr/bin/env python3
"""Builds the test kit's card zip: sbtest-card/ with cardkit.py, README.txt, MANIFEST.json (every file's md5 and size,
the pins, the discs' match ids) and payload/ (the card's files as they go on it).
  python3 mkkit.py OUT.zip --aether BUILD --disc DIR [--disc DIR ...] [--spec kit.json]
BUILD is an Aether card build: autoboot.iso and aether/ (no menu.bin; aether/MUSIC, SAVES, trip and the files Aether
rewrites itself are left out). Each DIR is one pinned disc folder (its name is the disc's, e.g. SBWH4P), copied to
AetherOnlineGames/<name>/; its Track 01 must have kit.json's md5. aether/DEBUG.INI (Aether online at boot, remote pad)
and aether/SETTINGS.INI (per-game saves off) are added. A PLACEHOLDER in kit.json goes into the zip, and cardkit
refuses it."""

import argparse
import hashlib
import json
import os
import sys
import zipfile

from cardkit import SNAPSHOT

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = "sbtest-card"
PH = "PLACEHOLDER"
# never in a kit: the 1 GB music, saves, and the files Aether rewrites itself (they stay the tester's)
SKIP_DIRS = ("aether/MUSIC/", "aether/SAVES/", "aether/trip/")
# the user's decision (2026-12-10): the test card runs with per-game saves off, so the Saturn's own save memory is never
# swapped; saves_first is explicit because without it Aether reads saves as on (R11/Aether menu/src/settings.c:162-166).
# cardkit backs up the tester's own SETTINGS.INI and restore puts it back.
SETTINGS = b"saves=off\nsaves_first=share\n"


def skipped(rel):
    return rel in SNAPSHOT or rel.endswith(".NEW") or rel.startswith(SKIP_DIRS)


def md5(b):
    return hashlib.md5(b).hexdigest()


def walk(root):
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            yield os.path.relpath(p, root).replace(os.sep, "/"), p


def payload(aether, discs, spec):
    """rel -> bytes for the card, or raises ValueError."""
    out = {}
    for rel, p in walk(aether):
        if rel.lower() == "menu.bin":
            raise ValueError("%s has a menu.bin: the kit never writes one" % aether)
        if (rel == "autoboot.iso" or rel.startswith("aether/")) and not skipped(rel):
            with open(p, "rb") as f:
                out[rel] = f.read()
    if "autoboot.iso" not in out:
        raise ValueError("%s has no autoboot.iso" % aether)
    out["aether/DEBUG.INI"] = b""
    out["aether/SETTINGS.INI"] = SETTINGS
    for d in discs:
        name = os.path.basename(os.path.normpath(d))
        want = spec["discs"].get(name)
        if want is None:
            raise ValueError("%s is not one of kit.json's discs (%s)" % (name, ", ".join(sorted(spec["discs"]))))
        tracks = [rel for rel, _ in walk(d) if "(Track 01)" in rel]
        if len(tracks) != 1:
            raise ValueError("%s: expected one (Track 01) file, found %d" % (name, len(tracks)))
        for rel, p in walk(d):
            with open(p, "rb") as f:
                out["AetherOnlineGames/%s/%s" % (name, rel)] = f.read()
        got = md5(out["AetherOnlineGames/%s/%s" % (name, tracks[0])])
        if want["track01_md5"] != PH and got != want["track01_md5"]:
            raise ValueError("%s: Track 01 md5 %s is not the pinned %s" % (name, got, want["track01_md5"]))
    return out


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out")
    ap.add_argument("--aether", required=True)
    ap.add_argument("--disc", action="append", default=[])
    ap.add_argument("--spec", default=os.path.join(HERE, "kit.json"))
    a = ap.parse_args(argv)
    with open(a.spec) as f:
        spec = json.load(f)
    try:
        files = payload(a.aether, a.disc, spec)
    except (OSError, ValueError) as e:
        print("mkkit: %s; no zip written" % e)
        return 1
    discs = dict((os.path.basename(os.path.normpath(d)), {"match_id": spec["discs"][os.path.basename(
        os.path.normpath(d))]["match_id"]}) for d in a.disc)
    manifest = {"format": 1, "pins": {"switchboard": spec["switchboard_pin"], "aether": spec["aether_pin"]},
                "discs": discs, "files": dict((r, {"md5": md5(b), "size": len(b)}) for r, b in files.items())}
    if PH in json.dumps(manifest):
        print("mkkit: kit.json still has PLACEHOLDERs: this zip is for testing the kit only; cardkit refuses it")
    tmp = a.out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(HERE, "cardkit.py"), TOP + "/cardkit.py")
        z.write(os.path.join(HERE, "README.txt"), TOP + "/README.txt")
        z.writestr(TOP + "/MANIFEST.json", json.dumps(manifest, indent=1, sort_keys=True))
        for rel, b in sorted(files.items()):
            z.writestr(TOP + "/payload/" + rel, b)
    os.replace(tmp, a.out)
    print("mkkit: wrote %s (%d files, %d MB)" % (a.out, len(files), sum(len(b) for b in files.values()) >> 20))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
