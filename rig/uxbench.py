#!/usr/bin/env python3
"""uxbench.py: the user's MiSTer lobby run, with checks: Saturn Online.mgl, the cursor over headings, a game picked
from Games (rooms first) opens a room, a headless player (rig/roombots.py on the Mac) joins, the host starts, a reset
(a core reload of the game's MGL: MiSTer_cmd has no reset) lands in that disc's panel with no second load, Load the
lobby disc loads it.

  /usr/bin/python3 rig/uxbench.py OUT [--game-mgl netlink-mgl/sb-bomb.mgl]

The MiSTer's Switch Pro pad is unbound for the virtual pad and bound again at the end; the core goes back to the menu.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lobbydisc as ld  # noqa: E402

LOG = "/media/fat/Scripts/.netlink/sbhelper.log"
GAMES = "/media/fat/Scripts/.netlink/sbhelper_games.json"     # the helper's shelf: the panel's Games list
LINK_TEST = 0x4C4E4B54


def games_row(title):
    """(downs from the Games screen's first row to TITLE, its match id): the panel lists our games but the link test
    in title order."""
    games = sorted((g["title"], g["id"]) for g in json.loads(ld.ssh("cat %s" % GAMES)) if g["id"] != LINK_TEST)
    k = [t for t, _ in games].index(title)
    return k, games[k][1]


def mlog(since):
    return "\n".join(l for l in ld.ssh("cat %s" % LOG).splitlines() if l[:19] >= since)


def now():
    return ld.ssh("date -u '+%Y-%m-%d %H:%M:%S'").strip()


def moves(*steps):
    lines = []
    for s in steps:
        lines += ["hold ls%s 0.1" % s if s in ("up", "down", "left", "right") else "press %s" % s, "wait 0.6"]
    ld.mpad(*lines)
    time.sleep(1)


def until(pat, since, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        m = re.search(pat, mlog(since))
        if m:
            return m
        time.sleep(3)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--game-mgl", default="netlink-mgl/sb-bomb.mgl")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True)
    bots = out / "bots"
    bots.mkdir()
    ld.pro("unbind")
    bot = None
    try:
        t0 = now()
        ld.ssh("echo 'load_core /media/fat/_Console/Saturn Online.mgl' > /dev/MiSTer_cmd")
        ld.expect("the lobby disc called its helper", until(r"HELLO ver 5 caps 0000025F game 00000000", t0, 60))
        time.sleep(3)
        ld.mshot(out, "01_lobby")
        moves("down")                                   # from Create over the Rooms heading: Players
        ld.mshot(out, "02_down_over_the_heading")
        downs, bomb = games_row("SATURN BOMBERMAN")
        moves("down", "a", *(["down"] * downs))         # Games, then Bomberman (test_uxbench_route)
        ld.mshot(out, "03_on_bomberman")
        t1 = now()
        moves("a")
        ld.expect("a game picked from Games: CREATE then GAME, no load_core",
                  until(r"ROOM_DO 6 0 %08X -> OK" % bomb, t1, 20) and "load_core" not in mlog(t1), mlog(t1)[-400:])
        ld.mshot(out, "04_room_waits")

        bot = subprocess.Popen(["/usr/bin/python3", str(HERE / "roombots.py"), str(bots), "--names", "BOT5", "--port",
                                "20016", "--real-lan"], stdout=open(out / "bots.log", "w"), stderr=subprocess.STDOUT,
                               env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        time.sleep(30)
        (bots / "cmd").write_text("BOT5 join R11\n")
        ld.expect("BOT5 joined the room", until(r"room \w+: BOT5.* joined", t1, 120), mlog(t1)[-400:])
        time.sleep(3)
        ld.mshot(out, "05_someone_is_in")
        t2 = now()
        moves(*(["down"] * 10), "a")
        ld.expect("Start: the helper loads the game through _Console/.sbhelper.mgl",
                  until(r"load_core /media/fat/_Console/\.sbhelper\.mgl sent", t2, 30), mlog(t2)[-400:])
        ld.expect("the game disc's panel took the pending start: lockstep GO",
                  until(r"lockstep \w+: our Saturn said GO", t2, 90), mlog(t2)[-600:])
        time.sleep(20)
        ld.mshot(out, "06_in_the_game")

        t3 = now()
        ld.ssh("echo 'load_core /media/fat/%s' > /dev/MiSTer_cmd" % a.game_mgl)     # the reset stand-in
        ld.expect("reset: the game disc's panel came back and nothing reloads",
                  until(r"its switchboard is the lobby panel; no reload", t3, 60), mlog(t3)[-600:])
        time.sleep(40)
        ld.expect("reset: no load_core after it (one restart)", "load_core" not in mlog(t3), mlog(t3)[-600:])
        ld.mshot(out, "07_after_reset_the_panel")
        # the bot's game plays on (its helper idles our seat), so the room rightly stays PLAYING here

        t4 = now()
        moves("b", "right", "up", "a")                  # panel/tests test_uxbench_route
        ld.expect("Back to lobby: PICK the lobby, load_core",
                  until(r"PICK the lobby: loading online/SBLOBBY/SBLOBBY.cue", t4, 20) and
                  until(r"load_core /media/fat/_Console/\.sbhelper\.mgl sent", t4, 20), mlog(t4)[-400:])
        ld.expect("the lobby disc is back", until(r"HELLO ver 5 caps 0000025F game 00000000", t4, 60))
        time.sleep(4)
        ld.mshot(out, "08_back_in_the_lobby")
        ld.expect("the MGL Main last loaded is the hidden one in _Console",
                  ld.ssh("ls -a /media/fat/_Console | grep -c '^\\.sbhelper\\.mgl$'").strip() == "1")
    finally:
        if bot:
            (bots / "cmd").write_text("quit\n")
            time.sleep(6)
            bot.terminate()
        ld.ssh("echo 'load_core /media/fat/menu.rbf' > /dev/MiSTer_cmd")
        time.sleep(5)
        ld.pro("rebind")
    bad = [n for n, ok in ld.results if not ok]
    print("%d checks, %d failed" % (len(ld.results), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
