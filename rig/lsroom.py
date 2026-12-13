#!/usr/bin/env python3
"""A lockstep room of any switchboard game on modeled phone lines, Mac only: N Satiator-menu players in Beetle
(rig/realsat.py, every call through dlink.py --line and --drop-on-boot 22, the FIFO fed by the Saturn's own modem), plus
rig/botround.py bots behind --line (rig/hookbot.py) on realsat's local matchmaker. SAT1 hosts; the game's driver plays
every Beetle console; after --secs the --mixed seats move to --line2 for --secs2.

  /usr/bin/python3 rig/lsroom.py run OUT --game dt|wh|dh|fm|gh-story|gh-versus|bomb-story|bomb-battle|bomb-save[-full]|rsg|bats|bgg|gf|ddp|fv|vf2|fps|tdd|oasis
                                 [--players 2] [--bots 5] [--line 14400,15] [--mixed SAT2,BOT4 --line2 14400,60]
                                 [--secs 600] [--secs2 480] [--helper PY] [--media DIR] [--bup1 FILE --bup2 FILE ...]
  /usr/bin/python3 rig/lsroom.py report OUT [--sid SID]
  /usr/bin/python3 rig/lsroom.py stop OUT

bomb-save: each console's internal backup RAM is --bupN (32 KB) at power on; SAT1 loads LOAD GAME's slot 1, plays
1 PLAYER GAME to GAME OVER and saves to slot 2 (bomb-save-full: slot 2 holds a stage, YES to overwrite it); every
console's backup RAM is then dumped (OUT/SATn/mac/sat/bup0.bin).

report: per seat and phase from each helper's own 10 s lines (frames/s, bytes/s into its Saturn, delay, the hook's
stalls, rx errors, go-backs), the host's desyncs, every helper's bundle digests, and dlink's UART overrun count."""

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/pad-back-to-room/"
                      "netlink/beetle-modem")
os.environ.setdefault("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
import realsat as rs  # noqa: E402
from mkonline import disc_cue  # noqa: E402
from dh2 import Ctl  # noqa: E402
import bomb10  # noqa: E402
import dh2  # noqa: E402
import dtplay  # noqa: E402
import whplay  # noqa: E402
import lsbots  # noqa: E402

MENU = rs.MENU
BOT_CTL = 7894
BOT_PORT = 20013
GAMES = {
    "dt": dict(disc="SBTANK", title="DEATH TANK ZWEI", hook=dtplay.HOOK_S, bots="tank"),
    "wh": dict(disc="SBWH4", title="WINTER HEAT", hook=whplay.HOOK_S, bots="heat"),
    "dh": dict(disc="SBDHL", title="DIE HARD ARCADE", hook=dh2.HOOK_S, bots="idle"),
    "ddp": dict(disc="SBDDP", title="DODONPACHI", hook="dodonpachi", bots="idle"),
    "fm": dict(disc="SBMEGA", title="FIGHTERS MEGAMIX", hook="megamix", bots="idle"),
    "bats": dict(disc="SBBATS", title="BATSUGUN", hook="batsugun", bots="idle"),
    "bgg": dict(disc="SBGAREG", title="BATTLE GAREGGA", hook="battle-garegga", bots="idle"),
    "gf": dict(disc="SBGFORCE", title="GUARDIAN FORCE", hook="guardian-force", bots="idle"),
    "gh-story": dict(disc="SBGH", title="GUARDIAN HEROES", hook="guardian-heroes", bots="idle"),
    "gh-versus": dict(disc="SBGH", title="GUARDIAN HEROES", hook="guardian-heroes", bots="idle"),
    "bomb-story": dict(disc="SBBOMB", title="BOMBERMAN", hook="bomberman", bots="idle"),
    "bomb-battle": dict(disc="SBBOMB", title="BOMBERMAN", hook="bomberman", bots="idle"),
    "bomb-save": dict(disc="SBBOMB", title="BOMBERMAN", hook="bomberman", bots="idle"),
    "bomb-save-full": dict(disc="SBBOMB", title="BOMBERMAN", hook="bomberman", bots="idle"),
    "rsg": dict(disc="SBRSG", title="RADIANT SILVERGUN", hook="radiant-silvergun", bots="idle"),
    "fv": dict(disc="SBFV", title="FIGHTING VIPERS", hook="fighting-vipers", bots="idle"),
    "vf2": dict(disc="SBVF2", title="VIRTUA FIGHTER 2", hook="virtua-fighter-2", bots="idle"),
    "fps": dict(disc="SBFPS", title="FIRE PRO WRESTLING S", hook="fire-pro-s", bots="idle"),
    "tdd": dict(disc="SBTDD3", title="THREE DIRTY DWARVES", hook="three-dirty-dwarves", bots="idle"),
    "oasis": dict(disc="SBOASIS", title="THE LEGEND OF OASIS", hook="legend-of-oasis", bots="idle"),
}
# Bomberman, by SAT1's hook run: Normal Game's 2 PLAYER GAME (P2 is SAT2), or bomb10.py's menus to a Wide battle
BOMB_STORY = [("START", 200, "gamemode"), ("A", 200, "modes"), ("A", 200, "players"), ("DOWN", 30), ("A", 700, "stage")]
# LOAD GAME's slot 1, 1 PLAYER GAME; five bombs at SAT1's feet, a death's invincibility apart, to GAME OVER; SAVE GAME
# into slot 2 (empty: no overwrite question)
BOMB_SAVE = [("START", 200, "gamemode"), ("A", 200, "modes"), ("A", 600, "newload"), ("DOWN", 30), ("A", 300, "slots"),
             ("DOWN", 30), ("A", 300, "players"), ("A", 1500, "stage")] + [("C", 900)] * 5 + \
    [("DOWN", 30, "gameover"), ("A", 300, "saveslots"), ("DOWN", 30), ("DOWN", 30), ("A", 700, "saved")]


def say(out, *a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(Path(out) / "bench.log", "a") as f:
        f.write(line + "\n")


def until(fn, secs, what, out):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1)
    say(out, "timed out:", what)
    raise SystemExit(1)


def api(n, body=None):
    try:
        return rs.api(n, body) or {}
    except OSError:
        return {}


def bots_ctl(out, *words):
    r = subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "--ctl-port", str(BOT_CTL), "ctl"] + list(words),
                       capture_output=True, text=True)
    if r.returncode:
        say(out, "botround ctl %s failed: %s" % (" ".join(words), r.stderr.strip()[-200:]))
    return r.stdout.strip()


def hlog(out, name):
    p = Path(out) / name / "mac" / "sbhelper.log" if name.startswith("SAT") else Path(out) / "bots" / name / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


def start(out, a, g):
    rs.start(out, a.menu, a.media, 22, None, g["disc"], dict((n, a.line) for n in range(1, a.players + 1)), a.helper,
             a.players)
    for n in range(1, a.players + 1):             # before the disc's switchboard reads it
        bup = getattr(a, "bup%d" % n, None)
        if bup:
            until(lambda: _sram(n, bup), 60, "SAT%d's backup RAM" % n, out)
            say(out, "SAT%d backup RAM %s" % (n, bup))
    names = ["BOT%d" % (a.players + 1 + k) for k in range(a.bots)]
    if names:
        subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "start", "--dir", str(Path(out) / "bots"),
                        "--names", ",".join(names), "--port", str(BOT_PORT), "--host", "SAT1", "--ctl-port", str(BOT_CTL),
                        "--disc", g["disc"], "--game-from", str(disc_cue(a.media, g["disc"])),
                        "--line", a.line, "--hours", "3",
                        "--matchmaker", "http://127.0.0.1:%d/match_service.php" % rs.MM_HTTP,
                        "--stun", "127.0.0.1:%d" % rs.MM_STUN],
                       env=dict(os.environ, **({"SBHELPER_UNDER_TEST": a.helper} if a.helper else {})), check=True)
    (Path(out) / "seats.json").write_text(json.dumps(dict(players=a.players, bots=names, line=a.line, game=a.game,
                                                          line2=a.line2, mixed=a.mixed)))
    return names


def _sram(n, path):
    try:
        rs.ctl(n, dict(raw=dict(sram=str(Path(path).resolve()))))
        return True
    except OSError:
        return False


def room_up(out, a, g, names):
    sats = ["SAT%d" % n for n in range(2, a.players + 1)]

    def lobby():
        seen = set(p["name"] for p in (api(1).get("state") or {}).get("players", []))
        return all(n in seen for n in sats + names)
    until(lobby, 400, "every player in SAT1's lobby", out)
    assert api(1, {"op": "create"}).get("ok")
    until(lambda: (api(1).get("state") or {}).get("room"), 20, "the room", out)
    for n in range(2, a.players + 1):
        rid = until(lambda: next((r["id"] for r in (api(n).get("state") or {}).get("rooms", [])), None), 60,
                    "SAT%d sees the room" % n, out)
        assert api(n, {"op": "join", "room": rid}).get("ok")

    def full():
        r = (api(1).get("state") or {}).get("room") or {}
        return sum(1 for s in r.get("seats", []) if s and s.get("name")) >= a.players + len(names) and r
    room = until(full, 180, "every seat taken", out)
    say(out, "seats:", " ".join("P%d %s" % (i + 1, s.get("name")) for i, s in enumerate(room.get("seats", []))
                                if s and s.get("name")))

    def gid():
        r = (api(1).get("state") or {}).get("room") or {}
        return next((x["id"] for x in r.get("games", []) if g["title"] in x["title"] and x["all"]), None)
    assert api(1, {"op": "game", "game": until(gid, 120, "the game everyone has", out)}).get("ok")
    assert api(1, {"op": "start"}).get("ok")
    until(lambda: all("our Saturn said GO" in hlog(out, "SAT%d" % n) for n in range(1, a.players + 1)), 400,
          "every Beetle console said GO", out)
    say(out, "every Beetle console said GO")


def tapper(out, n):
    return "/usr/bin/python3 %s tap %s %d {btn}" % (HERE / "realsat.py", out, n)


def drive(out, a, g, stop):
    """The game's driver on every Beetle console (threads or a child process); returns what to stop."""
    ports = [rs.PLAYERS[n]["ctl"] for n in range(1, a.players + 1)]
    procs, ts = [], []
    if a.game == "rsg":
        t = threading.Thread(target=rsg_play, args=(out, a, g, [Ctl(p) for p in ports], stop), daemon=True)
        t.start()
        ts.append(t)
    elif a.game.startswith("bomb"):
        t = threading.Thread(target=bomb_play, args=(out, a, g, [Ctl(p) for p in ports], stop), daemon=True)
        t.start()
        ts.append(t)
    elif a.game in ("dt", "wh", "dh", "bats", "bgg", "gf", "ddp", "fv", "vf2", "fps", "tdd", "oasis"):
        ctls = [Ctl(p) for p in ports]

        class A:
            start_every = 5.0 if a.game == "dt" else 20.0
            join = 40.0
        for i, c in enumerate(ctls):
            if a.game == "dt":
                t = threading.Thread(target=dtplay.play, args=(c, None, A, i, stop, False), daemon=True)
            elif a.game == "wh":
                t = threading.Thread(target=whplay.play, args=(c, None, A, i, stop), daemon=True)
            else:
                t = threading.Thread(target=dh2.play, args=(c, None, A, stop), daemon=True)
            t.start()
            ts.append(t)
    else:
        if a.game != "fm":
            boots = [threading.Thread(target=gh_boot, args=(Ctl(p), g["hook"]), daemon=True) for p in ports]
            [t.start() for t in boots]
            [t.join(900) for t in boots]
        # the hook's S holds boot leftovers until it arms: fm2/gh6 would take a junk run as their start
        until(lambda: all(0 < (run_of(n, g) or 0) < 100000 for n in range(1, a.players + 1)), 600,
              "every hook's run counting", out)
        sym = SWB / "patches" / ("megamix" if a.game == "fm" else "guardian-heroes") / "build" / "hook.sym"
        script = "fm2.py" if a.game == "fm" else "gh6.py"
        cmd = [str(Path(os.environ["RIG"]) / ".venv/bin/python"), str(HERE / script)] + \
            ([] if a.game == "fm" else [a.game.split("-")[1]]) + \
            ["--port", str(ports[0]), "--bots", "0", "--other", tapper(out, 2), "--tag", a.game, "--sym", str(sym),
             "--play", str(a.secs + a.secs2 + 60)]
        procs.append(subprocess.Popen(cmd, stdout=open(Path(out) / "driver.log", "w"), stderr=subprocess.STDOUT,
                                      start_new_session=True))
    return ts, procs


def bomb_play(out, a, g, ctls, stop):
    """SAT1 takes the menus by its hook's run (the other seats pick at character select), then every pad is busy."""
    until(lambda: all(900 < (run_of(n, g) or 0) < 100000 for n in range(1, a.players + 1)), 600, "every console at the title",
          out)

    def taps(seq):
        for btn, n, *shot in seq:
            ctls[0](frames=4, buttons=[rs.BTN[b] for b in btn.split("+")])
            r0 = run_of(1, g) or 0
            until(lambda: (run_of(1, g) or 0) >= r0 + n, 900, "SAT1 run +%d" % n, out)
            if shot:
                say(out, shot[0], " ".join("SAT%d %s" % (i + 1, c(frames=1, shot="%s.png" % shot[0]).get("shot"))
                                           for i, c in enumerate(ctls)))
    if a.game == "bomb-story":
        taps(BOMB_STORY)
    elif a.game.startswith("bomb-save"):         # -full: slot 2 holds a stage, so YES to overwriting it
        taps(BOMB_SAVE + ([("A", 700, "overwritten")] if a.game == "bomb-save-full" else []))
        for i, c in enumerate(ctls):
            c(raw={"dump": "bup"})
        say(out, "backup RAM dumped")
    else:
        taps(bomb10.MENU)
        picked = threading.Event()

        def pick(c):
            while not picked.is_set():
                c(frames=6, buttons=[rs.BTN["C"]])
                c(frames=54)
        pickers = [threading.Thread(target=pick, args=(c,), daemon=True) for c in ctls[1:]]
        [p.start() for p in pickers]
        taps(bomb10.AFTER_SELECT[:1])
        picked.set()
        [p.join() for p in pickers]
        taps(bomb10.AFTER_SELECT[1:])
    say(out, "menus done; every pad busy")

    def busy(i, c):
        k = 0
        while not stop.is_set():
            v = lsbots.busy_pad(i, k)
            try:
                c(frames=2, buttons=[rs.BTN[b] for bit, b in ((0x80, "RIGHT"), (0x20, "DOWN"), (0x40, "LEFT"),
                                                              (0x10, "UP"), (0x02, "C")) if v & bit])
            except (OSError, ValueError):       # the rig stopping under a pad call
                return
            k += 2
    for i, c in enumerate(ctls[1:], 1):
        threading.Thread(target=busy, args=(i, c), daemon=True).start()
    busy(0, ctls[0])


# Radiant Silvergun, by SAT1's hook run: the title's menu (SAVE START FILE 1 is the max-level slot), then OPTION's
# OPTION+ (INVINCIBLE on, so the room outlives Stage 1), GAME CONFIG and KEY CONFIG, back to the title and GAME START
RSG_MENUS = [("START", 60), ("DOWN", 40, "rsg-slot"), ("DOWN", 40), ("A", 150)] + [("UP", 20)] * 5 + \
    [("A", 60, "rsg-optplus")] + [("DOWN", 20)] * 4 + [("RIGHT", 40, "rsg-invincible"), ("B", 40), ("DOWN", 20),
                                                       ("A", 60, "rsg-gameconfig"), ("B", 40), ("DOWN", 20),
                                                       ("A", 60, "rsg-keyconfig"), ("START", 150), ("START", 60),
                                                       ("A", 1900)]


def rsg_play(out, a, g, ctls, stop):
    """Radiant Silvergun: SAT1 walks RSG_MENUS (every console shot at each named step), SAT2 joins the stage with
    START, then both weave and fire A, B and C in turn (never START again: it pauses)."""
    until(lambda: all(900 < (run_of(n, g) or 0) < 100000 for n in range(1, a.players + 1)), 600,
          "every console at the title", out)
    for btn, wait, *shot in RSG_MENUS + [("START", 120, "rsg-in", 1)]:
        ctls[shot[1] if len(shot) > 1 else 0](frames=4, buttons=[rs.BTN[btn]])
        r0 = run_of(1, g) or 0
        until(lambda: (run_of(1, g) or 0) >= r0 + wait, 900, "SAT1 run +%d" % wait, out)
        if shot:
            say(out, shot[0], " ".join("SAT%d %s" % (i + 1, c(frames=1, shot="%s.png" % shot[0]).get("shot"))
                                       for i, c in enumerate(ctls)))
    say(out, "both ships in; every pad busy")
    for c in ctls:                              # whatever the game saved so far: only the host's RADIANT_ON changes
        c(raw={"dump": "bup"})
    say(out, "backup RAM dumped")

    def busy(i, c):
        dirs = (("RIGHT",), ("UP",), ("LEFT",), ("DOWN",), (), ("RIGHT", "UP"), ("LEFT", "DOWN"))
        k = 0
        while not stop.is_set():
            btns = dirs[(k // 10 + 3 * i) % len(dirs)] + (("A", "B", "C", "A")[(k // 75 + i) % 4],)
            try:
                c(frames=4, buttons=[rs.BTN[b] for b in btns])
            except (OSError, ValueError):       # the rig stopping under a pad call
                return
            k += 1
    for i, c in enumerate(ctls[1:], 1):
        threading.Thread(target=busy, args=(i, c), daemon=True).start()
    busy(0, ctls[0])


def gh_boot(ctl, s):
    """gh6.py --boot for a console it does not drive: A at the save-device prompt, Start through the movie."""
    for btn in ["a", "start"] * 150:
        if bytes.fromhex(ctl(raw={"peek": [["s", "%08X" % s, 6]]})["mem"]["s"])[5]:
            return
        ctl(frames=4, buttons=[dh2.BTN[btn]])
        ctl(frames=120)


def run_of(n, g):
    try:
        return int.from_bytes(Ctl(rs.PLAYERS[n]["ctl"]).peek(g["hook"], 4) or b"\0" * 4, "big")
    except (OSError, ValueError):
        return None


def phase(out, a, g, secs, tag):
    end = time.time() + secs
    while time.time() < end:
        time.sleep(min(60, max(1, end - time.time())))
        say(out, tag, "%d s" % (secs - max(0, end - time.time())),
            " ".join("SAT%d run %s" % (n, run_of(n, g)) for n in range(1, a.players + 1)))


def run(a):
    g = dict(GAMES[a.game])
    if isinstance(g["hook"], str):              # the hook's S (run first) in this checkout's build, as the discs are
        sym = SWB / "patches" / g["hook"] / "build" / "hook.sym"
        g["hook"] = next(int(w[0], 16) for w in (l.split() for l in open(sym)) if len(w) == 3 and w[2] == "_S")
    out = Path(a.out).resolve()
    names = start(out, a, g)
    t = dict(start=time.time())
    stop_ev = threading.Event()
    ts, procs = [], []
    try:
        if names:
            bots_ctl(out, "idle")
        room_up(out, a, g, names)
        t["go"] = time.time()
        ts, procs = drive(out, a, g, stop_ev)
        if names:
            bots_ctl(out, g["bots"])
        say(out, "drivers on; bots", g["bots"])
        t["p1"] = time.time()
        phase(out, a, g, a.secs, "p1")
        t["p1_end"] = time.time()
        if a.mixed and a.secs2:
            for n in a.mixed.split(","):
                n = n.strip().upper()
                if n.startswith("SAT"):
                    rs.ctl(int(n[3:]), dict(line=a.line2))
                else:
                    bots_ctl(out, n, "line", a.line2)
            say(out, "lines now", a.line2, "for", a.mixed)
            t["p2"] = time.time()
            phase(out, a, g, a.secs2, "p2")
            t["p2_end"] = time.time()
    finally:
        (out / "times.json").write_text(json.dumps(t))
        stop_ev.set()
        for p in procs:
            try:
                os.killpg(p.pid, 15)
            except OSError:
                pass
        [x.join(10) for x in ts]
        if not a.keep:
            stop(out)
    report(out)


def stop(out):
    out = Path(out).resolve()
    meta = json.loads((out / "seats.json").read_text()) if (out / "seats.json").exists() else {}
    if meta.get("bots"):
        subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "stop", "--dir", str(out / "bots"),
                        "--ctl-port", str(BOT_CTL)])
    rs.stop(out)
    print("stopped")


def report(out, sid=None):
    out = Path(out).resolve()
    meta = json.loads((out / "seats.json").read_text())
    names = ["SAT%d" % n for n in range(1, meta["players"] + 1)] + meta.get("bots", [])
    host = hlog(out, "SAT1")
    if not sid:
        sids = re.findall(r"lockstep (\w{8}): \d+ frames/s", host)
        sid = sids[-1] if sids else None
    print("session %s, game %s, line %s; %s moved to %s" % (sid, meta.get("game"), meta.get("line"), meta.get("mixed"),
                                                            meta.get("line2")))
    t = json.loads((out / "times.json").read_text()) if (out / "times.json").exists() else {}
    summary = {}
    for name in names:
        text = hlog(out, name)
        rows = bomb10.parse(text, sid)
        over = None
        rig = out / name / "mac" / "rig.log"
        if rig.exists():
            ov = re.findall(r"UART overrun total (\d+)", rig.read_text(errors="replace"))
            over = int(ov[-1]) if ov else 0
        dg = bomb10.digests(text, sid)
        summary[name] = dict(digest=dg[-1] if dg else None, uart_overruns=over, phases={})
        emu = []
        if rig.exists():
            day = time.strftime("%Y-%m-%d ", time.localtime(t.get("start", time.time())))
            emu = [(time.mktime(time.strptime(day + m[0], "%Y-%m-%d %H:%M:%S")), float(m[1])) for m in
                   re.findall(r"^(\d\d:\d\d:\d\d) emulator ([\d.]+) frames/s", rig.read_text(errors="replace"), re.M)]
        for tag in ("p1", "p2"):
            t0, t1 = t.get(tag), t.get(tag + "_end")
            if not t0:
                continue
            sel = [r for r in rows if t0 <= time.mktime(time.strptime(r["t"][:19], "%Y-%m-%d %H:%M:%S")) <= (t1 or 1e12)]
            if len(sel) < 3:
                continue
            b0, b1 = sel[0], sel[-1]
            ph = dict(fps_med=statistics.median(r["fps"] for r in sel[1:]), fps_min=min(r["fps"] for r in sel[1:]),
                      down_med=statistics.median(r["down"] for r in sel[1:]), down_max=max(r["down"] for r in sel[1:]),
                      up_med=statistics.median(r["up"] for r in sel[1:]),
                      delay="%d-%d" % (min(r["delay"] for r in sel), max(r["delay"] for r in sel)),
                      delay_med=statistics.median(r["delay"] for r in sel), stalls=b1["stalls"] - b0["stalls"],
                      rx=b1["rx"] - b0["rx"], gobacks=b1["goback"] - b0["goback"], hook=b1["hook"],
                      frames=b1["frame"] - b0["frame"], secs=len(sel) * 10 - 10)
            ef = [v for ts, v in emu if t0 <= ts <= (t1 or 1e12)]
            if ef:
                ph["emu_fps"] = statistics.median(ef)
            dm = re.findall(r"desyncs (\d+)", b1["rest"])
            if dm:
                ph["desyncs"] = int(dm[-1])
            summary[name]["phases"][tag] = ph
    (out / "report.json").write_text(json.dumps(dict(sid=sid, seats=summary), indent=1))
    for tag in ("p1", "p2"):
        print("\n%s: seat   fps(med/min)  down B/s(med/max)  up  delay(range/med)  stalls  rx  go-backs  hook  frames"
              % tag)
        for name, s in summary.items():
            ph = s["phases"].get(tag)
            if ph:
                print("  %-6s %4s/%-4s %6s/%-6s %4s  %6s/%-4s %6d %4d %6d   %s  %d%s" % (
                    name, ph["fps_med"], ph["fps_min"], ph["down_med"], ph["down_max"], ph["up_med"], ph["delay"],
                    ph["delay_med"], ph["stalls"], ph["rx"], ph["gobacks"], ph["hook"], ph["frames"],
                    "  desyncs %d" % ph["desyncs"] if "desyncs" in ph else "") +
                    ("  (emulator %.0f fields/s)" % ph["emu_fps"] if "emu_fps" in ph else ""))
    print("\ndigests:", json.dumps({n: s["digest"] for n, s in summary.items()}))
    print("dlink UART overruns:", json.dumps({n: s["uart_overruns"] for n, s in summary.items()
                                              if s["uart_overruns"] is not None}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "report", "stop"))
    ap.add_argument("out")
    ap.add_argument("--game", choices=sorted(GAMES), default="dt")
    ap.add_argument("--players", type=int, default=2)
    ap.add_argument("--bots", type=int, default=0)
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--line2", default="14400,60")
    ap.add_argument("--mixed", default="")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--secs2", type=float, default=0)
    ap.add_argument("--helper", help="the sbhelper every seat runs (default this checkout's)")
    ap.add_argument("--menu", default=MENU)
    ap.add_argument("--media", default="/tmp/sbonline-wh4")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--sid")
    for n in range(1, 6):
        ap.add_argument("--bup%d" % n, help="SAT%d's internal backup RAM at power on (32 KB)" % n)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "report":
        report(a.out, a.sid)
    else:
        stop(a.out)


if __name__ == "__main__":
    main()
