#!/usr/bin/env python3
"""Write games.json, the release's list of online discs, from the discs mkonline.py and build.sh made.

  mkmanifest.py ONLINE_DIR --commit SHA [-o games.json]
  mkmanifest.py --check ONLINE_DIR [-o games.json]

ONLINE_DIR (mkonline.py's OUTDIR/AetherOnlineGames) holds one folder per release disc (mkonline.py's GAMES made from a
retail image, in the folder mkonline.py names it: disc_cue), plus SBLOBBY and SBLINK.
Match ids, disc titles and the switchboard version are read from the discs; names are mkaether.py's DISPLAY_NAMES
(what a player sees), sources come from mkonline.py's GAMES, seats and method from the helper's ROOM_GAMES, fixed_delay (only for a game that has one) from its
ROOM_FIXED_DELAY. --check: whether each disc in ONLINE_DIR is the listed one, by its Track 01 md5 and match id. See
docs/patch-your-own.md, games.json.
"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "helper"))
from mkonline import GAMES, UNBUILT, UTILITY, disc_cue, disc_name, track01_md5  # noqa: E402
import sbhelper  # noqa: E402

SCHEMA = 2
MIN_PLAYERS = 2
PER_SATURN = 1          # one console is one seat (notes/design.md, Rooms)
NO_GAME = UTILITY
RELEASE = [d for d, g in GAMES.items() if g.retail and d not in UNBUILT]
VERSION = re.compile(rb"\0v(\d{6}|dev)\0")     # main.c's "v" LOBBY_VERSION


def disc_version(blob):
    found = set(VERSION.findall(blob))
    return found.pop().decode() if len(found) == 1 else None


def read(online, disc):
    cue = disc_cue(online, disc)
    if not cue.is_file():
        raise SystemExit("%s: missing" % cue)
    t1 = track01_md5(cue)
    read = sbhelper.read_disc(str(cue))
    if disc in NO_GAME:
        return {"disc": disc, "match_id": "%08X" % read[0] if read else None, "name": disc_name(disc),
                "disc_title": read[1] if read else None, "method": "none", "seats": None, "min_players": None,
                "players_per_saturn": None, "source": None, "track01_md5": t1}, None
    if read is None:
        raise SystemExit("%s: no switchboard payload" % cue)
    g = GAMES[disc]
    if not g.retail:
        raise SystemExit("%s: made from %s, not a retail release; a release's discs are made from retail images only" %
                         (disc, g.source))
    seats, kind = sbhelper.game_seats(read[1], read[0])[:2]
    method = "lockstep" if kind == sbhelper.K_LOCKSTEP else "relay"
    if (method == "lockstep") != bool(g.patch):
        raise SystemExit("%s: title %r gives %s in the helper's ROOM_GAMES, but mkonline.py %s it" %
                         (disc, read[1], method, "hooks" if g.patch else "does not hook"))
    e = {"disc": disc, "match_id": "%08X" % read[0], "name": disc_name(disc), "disc_title": read[1], "method": method,
         "seats": seats, "min_players": MIN_PLAYERS, "players_per_saturn": PER_SATURN}
    fixed = sbhelper.game_fixed_delay(read[1], read[0])
    if fixed is not None:
        e["fixed_delay"] = fixed    # only where set, so every other entry and schema 2 readers stay as they were
    e.update(source={"image": g.source, "track01_md5": g.md5}, track01_md5=t1)
    return e, disc_version(sbhelper.xband_blob(str(cue)))


def manifest(online, commit, version=None):
    discs, seen = [], set()
    for disc in RELEASE + list(NO_GAME):
        e, v = read(online, disc)
        discs.append(e)
        if disc in GAMES:
            seen.add(v)
    if version is None:
        if len(seen) != 1 or None in seen:
            raise SystemExit("switchboard versions on the discs: %s; one build per release (or --version)" %
                             sorted(str(v) for v in seen))
        version = seen.pop()
    return {"schema": SCHEMA, "switchboard": {"version": version, "commit": commit}, "discs": discs}


def dumps(m):
    return json.dumps(m, indent=2, ensure_ascii=False) + "\n"


def check(online, m):
    """[(disc, ok)] for every listed disc found in online: ok when its Track 01 md5 and match id are the file's."""
    out = []
    for d in m["discs"]:
        cue = disc_cue(online, d["disc"])
        if not cue.is_file():
            continue
        read_ = sbhelper.read_disc(str(cue))
        ok = ("%08X" % read_[0] if read_ else None) == d["match_id"] and track01_md5(cue) == d["track01_md5"]
        out.append((d["disc"], ok))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("online", help="the AetherOnlineGames folder mkonline.py wrote, holding every disc")
    ap.add_argument("--commit", help="the switchboard commit the discs were built from")
    ap.add_argument("--version", help="the switchboard version, when the discs' own cannot be read")
    ap.add_argument("--check", action="store_true", help="check ONLINE_DIR's discs against the file instead")
    ap.add_argument("-o", "--out", default=str(HERE / "games.json"))
    a = ap.parse_args()
    if a.check:
        found = check(a.online, json.loads(Path(a.out).read_text(encoding="utf-8")))
        for disc, ok in found:
            print("%-8s %s" % (disc, "this release's disc" if ok else "NOT this release's disc"))
        sys.exit(0 if found and all(ok for _, ok in found) else 1)
    if not a.commit:
        ap.error("--commit is required")
    text = dumps(manifest(a.online, a.commit, a.version))
    Path(a.out).write_text(text, encoding="utf-8")
    print("%s: %d discs" % (a.out, text.count('"disc":')))


if __name__ == "__main__":
    main()
