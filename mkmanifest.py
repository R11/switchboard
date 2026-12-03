#!/usr/bin/env python3
"""Write games.json, the release's list of online discs, from the discs mkonline.py and build.sh made.

  mkmanifest.py ONLINE_DIR --commit SHA [-o games.json]

ONLINE_DIR holds one folder per disc (<DISC>/<DISC>.cue), as mkonline.py writes them, plus SBLOBBY and SBLINK.
Match ids, disc titles and the switchboard version are read from the discs; names and sources come from
mkonline.py's GAMES, seats and method from the helper's ROOM_GAMES. See docs/patch-your-own.md, games.json.
"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "helper"))
from mkonline import GAMES, first_file, md5  # noqa: E402
import sbhelper  # noqa: E402

SCHEMA = 1
MIN_PLAYERS = 2
PER_SATURN = 1          # one console is one seat (notes/design.md, Rooms)
NO_GAME = {"SBLOBBY": "Saturn Online", "SBLINK": "Link Test"}
VERSION = re.compile(rb"\0v(\d{6}|dev)\0")     # main.c's "v" LOBBY_VERSION


def disc_version(blob):
    found = set(VERSION.findall(blob))
    return found.pop().decode() if len(found) == 1 else None


def entry(online, disc):
    cue = Path(online) / disc / (disc + ".cue")
    if not cue.is_file():
        raise SystemExit("%s: missing" % cue)
    t1 = md5(first_file(cue))
    read = sbhelper.read_disc(str(cue))
    if disc in NO_GAME:
        return {"disc": disc, "match_id": "%08X" % read[0] if read else None, "name": NO_GAME[disc],
                "disc_title": read[1] if read else None, "method": "none", "seats": None, "min_players": None,
                "players_per_saturn": None, "source": None, "track01_md5": t1}, None
    if read is None:
        raise SystemExit("%s: no switchboard payload" % cue)
    g = GAMES[disc]
    seats, kind = sbhelper.game_seats(read[1])[:2]
    method = "lockstep" if kind == sbhelper.K_LOCKSTEP else "relay"
    if (method == "lockstep") != bool(g.patch):
        raise SystemExit("%s: title %r gives %s in the helper's ROOM_GAMES, but mkonline.py %s it" %
                         (disc, read[1], method, "hooks" if g.patch else "does not hook"))
    return {"disc": disc, "match_id": "%08X" % read[0], "name": g.name, "disc_title": read[1], "method": method,
            "seats": seats, "min_players": MIN_PLAYERS, "players_per_saturn": PER_SATURN,
            "source": {"image": g.source, "track01_md5": g.md5}, "track01_md5": t1}, \
        disc_version(sbhelper.xband_blob(str(cue)))


def manifest(online, commit, version=None):
    discs, seen = [], set()
    for disc in list(GAMES) + list(NO_GAME):
        e, v = entry(online, disc)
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("online", help="the folder holding <DISC>/<DISC>.cue for every disc")
    ap.add_argument("--commit", required=True, help="the switchboard commit the discs were built from")
    ap.add_argument("--version", help="the switchboard version, when the discs' own cannot be read")
    ap.add_argument("-o", "--out", default=str(HERE / "games.json"))
    a = ap.parse_args()
    text = dumps(manifest(a.online, a.commit, a.version))
    Path(a.out).write_text(text, encoding="utf-8")
    print("%s: %d discs" % (a.out, text.count('"disc":')))


if __name__ == "__main__":
    main()
