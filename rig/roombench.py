#!/usr/bin/env python3
"""roombench.py: rooms on the bench. The lobby disc on the MiSTer (R11), the Satiator menu in the Mac rig (MAC), and
headless room players (rig/roombots.py: BOT3-BOT8 and WATCH), all on saturn.dreampipe.net and the LAN.

  roombench.py start OUT --cue MENU_CUE [--media DIR]   Mac rig (SD: Online/SBLB, Online/SBBOMB) + the bots
  roombench.py stop [OUT]
  roombench.py bots OUT LINE...                          a command for rig/roombots.py ("all join MAC", "quit")
  roombench.py padd start|stop | mpress BTN...           the MiSTer's one virtual pad (rig/padd.py, /tmp/padfifo)
  roombench.py tap BTN... [--shot L]                     short presses on the Mac (the panel repeats a held direction)
  roombench.py goto ROW [--shot L] | mgoto OUT ROW       the Mac's / MiSTer's panel cursor to a screen row (screenshots)
  roombench.py mac [BTN...] [@FRAMES] [--shot L] | both OUT L | mshot OUT L | mload MGL | pro unbind|rebind | mlog SINCE

The run, step by step (each step's checks read the helpers' logs): MAC creates a public room and picks Bomberman; R11
joins it from the room list on the lobby disc; the bots take seats and WATCH watches; MAC (the host) moves R11 to
another seat; MAC starts and every console goes into Bomberman. Then MAC makes a private room, invites R11, R11
accepts on the lobby disc, MAC picks Last Bronx and starts: both consoles go into the game through the relay.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lobbydisc as ld  # noqa: E402
from lobbydisc import ask, both, frames, mshot, pro, press, ssh, utc  # noqa: E402,F401

SWB, RIG, NLB, CTL = ld.SWB, ld.RIG, ld.NLB, ld.CTL
BOTS = "BOT3,BOT4,BOT5,BOT6,BOT7,BOT8,WATCH"


def start(out, media, cue):
    out = Path(out).resolve()
    sd, mac = out / "sd", out / "mac"
    for folder in ("SBLB", "SBBOMB"):
        (sd / "Online" / folder).mkdir(parents=True)
        for f in (Path(media) / folder).iterdir():
            if f.suffix.lower() != ".desc":
                os.link(f, sd / "Online" / folder / f.name)
    mac.mkdir()
    (mac / "netlink_player.txt").write_text("MAC\n")
    ini = out / "mac-netlink.ini"
    ini.write_text("[helper]\ncode = 7926\nport = 20011\npath = %s\nargs = --state-file %s\n"
                   % (SWB / "helper/sbhelper.py", mac / "sbhelper_state.json"))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(RIG), NLB=str(NLB), SS_SATIATOR_DIR=str(sd),
               PROBE_SRC=os.environ.get("PROBE_SRC", str(ld.PROBE_SRC)))
    p = subprocess.Popen([str(RIG / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(cue), "--out", str(mac),
                          "--control", str(CTL), "--ini", str(ini), "--real-lan"], stdout=open(mac / "stdout.log", "w"),
                         stderr=subprocess.STDOUT, env=env, start_new_session=True)
    q = subprocess.Popen(["/usr/bin/python3", str(SWB / "rig/roombots.py"), str(out / "bots"), "--names", BOTS,
                          "--port", "20014", "--real-lan"], stdout=open(out / "bots.log", "w"), stderr=subprocess.STDOUT,
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), start_new_session=True)
    (out / "pids").write_text("%d %d" % (p.pid, q.pid))
    print("dlink %d, bots %d, out %s" % (p.pid, q.pid, out))


def stop(out=None):
    pids = (Path(out) / "pids").read_text().split() if out and (Path(out) / "pids").exists() else []
    for pid in pids:
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(5)
    for pat in ("emu/dlink.py", "rig/roombots.py", "worker_probe.py", str(SWB / "helper/sbhelper.py")):
        subprocess.run(["pkill", "-f", pat])
        time.sleep(1)


def bots(out, *lines):
    path = Path(out).resolve() / "bots" / "cmd"
    path.write_text("".join(l + "\n" for l in lines))


def padd(action):
    if action == "start":
        subprocess.run(["scp", "-q", str(SWB / "rig/padd.py"), "mister:/tmp/padd.py"], check=True)
        print(ssh("cp /media/fat/tools/pad.py /tmp/pad.py; cd /tmp; (nohup python3 /tmp/padd.py /tmp/padfifo"
                  " > /tmp/padd.log 2>&1 &); sleep 3; pgrep -f padd.py"))
    else:
        print(ssh("echo quit > /tmp/padfifo; sleep 1; pkill -f /tmp/padd.py; rm -f /tmp/padfifo /tmp/padd.py /tmp/pad.py"
                  " /tmp/padd.log; echo stopped"))


def tap(*buttons):
    """Short presses: the panel repeats a direction held 20 frames."""
    for b in buttons:
        held = 6 if b.upper() in ("UP", "DOWN", "LEFT", "RIGHT") else 14     # buttons do not repeat
        ask(dict(frames=held, buttons=[ld.BTN[b.upper()]]))
        ask(dict(frames=12))


def cursor_row(png):
    """The list row the panel's cursor glyph is on (the glyph sits left of the list), or None."""
    from PIL import Image
    im = Image.open(png).convert("RGB")
    best = max(range(23), key=lambda i: sum(1 for x in range(14, 31) for y in range(24 + 8 * i, 32 + 8 * i)
                                           if sum(im.getpixel((x, y))) < 200))
    y0 = 24 + 8 * best
    return best if any(sum(im.getpixel((x, y))) < 200 for x in range(14, 31) for y in range(y0, y0 + 8)) else None


def goto(row, label=None):
    """Steps the Mac's panel cursor to a screen row, one checked press at a time."""
    for _ in range(60):
        now = cursor_row(frames(20, "%s_nav.png" % utc()))
        if now == row:
            return frames(30, "%s_%s.png" % (utc(), label) if label else None)
        tap("DOWN" if now is None or now < row else "UP")
    raise SystemExit("the cursor did not reach row %d" % row)


def mgoto(out, row):
    """The same on the MiSTer: a screenshot per step (about 5 s each)."""
    for _ in range(30):
        png = mshot(out, "nav")
        now = cursor_row(png) if png else None
        if png:
            png.unlink()
        if now == row:
            return True
        mpress("down" if now is None or now < row else "up")
        time.sleep(0.5)
    raise SystemExit("the MiSTer cursor did not reach row %d" % row)


def mpress(*buttons):
    """MiSTer presses: one pad.py virtual pad for the lot; directions on its left stick (the core maps that)."""
    lines = []
    for b in buttons:
        b = b.lower()
        lines += ["hold ls%s 0.1" % b if b in ("up", "down", "left", "right") else "press %s" % b, "wait 0.6"]
    ld.mpad(*lines)


def main():
    a = sys.argv[1:]
    cmd = a.pop(0) if a else ""
    media = a[a.index("--media") + 1] if "--media" in a else "/tmp/lobby-media"
    cue = Path(a[a.index("--cue") + 1]) if "--cue" in a else None
    if cmd == "start":
        start(a[0], media, cue)
    elif cmd == "stop":
        stop(a[0] if a else None)
    elif cmd == "bots":
        bots(a[0], *a[1:])
    elif cmd == "padd":
        padd(a[0])
    elif cmd == "mgoto":                     # mgoto OUT ROW
        mgoto(a[0], int(a[1]))
    elif cmd == "mpress":
        mpress(*a)
    elif cmd == "goto":                      # goto ROW [--shot L]: then "tap A"
        print(goto(int(a[0]), a[a.index("--shot") + 1] if "--shot" in a else None) or "")
    elif cmd == "tap":                       # tap BTN... [--shot L]
        label = a[a.index("--shot") + 1] if "--shot" in a else None
        tap(*[x for x in a if x not in ("--shot", label)])
        print(frames(60, "%s_%s.png" % (utc(), label) if label else None) or "")
    elif cmd in ("mac", "both", "mshot", "mload", "pro", "mlog", "mpad"):
        sys.argv = [sys.argv[0], cmd] + a
        ld.main()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
