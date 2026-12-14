#!/usr/bin/env python3
"""MACEMU: a real Saturn player on the Mac. The lobby disc runs in Beetle (emu/dlink.py: the MiSTer daemon behind the
emulated modem, a real sbhelper on the real LAN and room -1), with no cartridge and a live pad. The helper's load_core
goes to a fake MiSTer_cmd (rig/fakemister.py): the disc it names is swapped in and the Saturn reset, as a MiSTer reloads.
Its name and identity (state dir) are kept across runs, so peers see the same player come back.

  /usr/bin/python3 rig/macemu.py start [--dir /tmp/macemu] [--online DIR] [--name MACEMU] [--helper rig/sbdiag.py]
  /usr/bin/python3 rig/macemu.py ctl idle|select|walk|play|busy    pad modes, as rig/botround.py's
  /usr/bin/python3 rig/macemu.py ctl tap A [DOWN ...]              short presses: A B C X Y Z L R START UP DOWN LEFT RIGHT
  /usr/bin/python3 rig/macemu.py ctl hold A+C 60                   hold buttons N frames
  /usr/bin/python3 rig/macemu.py ctl shot [LABEL]                  a screenshot; prints its path
  /usr/bin/python3 rig/macemu.py ctl status | disc N | discs | peek 06005700 200 [ADDR N ...]
  /usr/bin/python3 rig/macemu.py stop

--online: a folder of disc folders (each with one .cue), e.g. SBLOBBY (build/SBLOBBY) and SBBOMB; the first disc booted is
SBLOBBY.
--satiator SD: a Satiator console instead (the kit's fake Satiator, RIG): SD holds AetherOnlineGames/<disc>/ with
out.desc, the helper has no launcher (as a DreamPi's), and the console boots --boot (a folder in SD/AetherOnlineGames,
or a .cue in SD such as autoboot.cue for a menu on the card, e.g. Aether) first.
--cd: a plain CD console (no launcher, no Satiator): it boots --boot from --online and its player swaps discs by hand.
--line BPS,MS and --drop-on-boot SECS: emu/dlink.py's line model. --ports DL,CTL,UDP,WEB[,CALL]: more players on one Mac.
The companion page for this player is on the Mac's LAN address, http://10.0.0.22:7927/ on the bench (join rooms there,
or with the pad)."""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SWB / "emu"))
from fakemister import FakeMister  # noqa: E402
from kit import kit  # noqa: E402
from padserver import Pad, listen, lid, say, serve_ctl, swap, wait_port  # noqa: E402
import padserver  # noqa: E402
sys.path.insert(0, str(SWB))
from mkonline import disc_name  # noqa: E402
LOBBY = ("SBLOBBY", disc_name("SBLOBBY").upper())     # the lobby disc's folder, either name

NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
DL, CTL, UDP, WEB, CALL = 7792, 7793, 20012, 7927, 20011


def discs(online):
    """[cue] in boot order: the lobby disc first."""
    out = []
    for d in sorted(Path(online).iterdir()):
        cues = sorted(d.glob("*.cue")) if d.is_dir() else []
        if cues:
            out.append(cues[0])
    out.sort(key=lambda c: c.parent.name.upper() not in LOBBY)
    return out


def start(a):
    M = Path(a.dir)
    state = M / "state"
    state.mkdir(parents=True, exist_ok=True)
    (M / "mgl").mkdir(exist_ok=True)
    out = M / ("run-" + time.strftime("%H%M%S"))
    mac = out / "mac"
    mac.mkdir(parents=True)
    cur = M / "current"
    if cur.is_symlink() or cur.exists():
        cur.unlink()
    cur.symlink_to(out)
    player = state / "netlink_player.txt"
    if not player.exists():
        player.write_text(a.name + "\n")
    (mac / "netlink_player.txt").write_text(player.read_text())
    if a.cd:
        ds = [c for c in discs(a.online) if c.parent.name.upper() in (a.boot.upper(), disc_name(a.boot.upper()).upper())]
        if not ds:
            raise SystemExit("%s/%s: no disc to boot" % (a.online, a.boot))
    elif a.satiator and (Path(a.satiator) / a.boot).is_file():
        ds = [Path(a.satiator) / a.boot] + discs(Path(a.satiator) / "AetherOnlineGames")
    elif a.satiator:
        ds = [c for c in discs(Path(a.satiator) / "AetherOnlineGames")
              if c.parent.name.upper() in (a.boot.upper(), disc_name(a.boot.upper()).upper())]
        if not ds:
            raise SystemExit("%s/AetherOnlineGames/%s: no disc to boot" % (a.satiator, a.boot))
    else:
        ds = discs(a.online)
    if not ds or not (a.satiator or a.cd) and ds[0].parent.name.upper() not in LOBBY:
        raise SystemExit("%s: needs an SBLOBBY folder (build/SBLOBBY) and the game discs" % a.online)
    (M / "discs.m3u").write_text("".join("%s\n" % d for d in ds))
    (M / "discs.json").write_text(json.dumps([str(d) for d in ds]))
    ini = out / "mac-netlink.ini"
    launch = "" if a.satiator or a.cd else "--games %s --mister-cmd %s --mgl-dir %s " % (a.online, M / "MiSTer_cmd", M / "mgl")
    ini.write_text("[helper]\ncode = 7926\nport = %d\npath = %s\nargs = --state-file %s --player-file %s "
                   "--udp-port %d %s--web-port %d %s\n"
                   % (CALL, os.path.abspath(a.helper) if a.helper else SWB / "helper/sbhelper.py",
                      state / "sbhelper_state.json", player, UDP, launch, WEB, a.helper_args))
    q = subprocess.Popen(["/usr/bin/python3", "-I", str(Path(__file__).resolve()), "serve", "--dir", str(M),
                          "--ports", a.ports, "--busy-seat", str(a.busy_seat)] + (["--satiator", a.satiator] if a.satiator else []) +
                         (["--cd"] if a.cd else []),
                         stdout=open(out / "pad.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(2)
    k = Path(a.kit) if a.kit else kit()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", RIG=str(k), NLB=str(NLB))
    if a.satiator:
        env["SS_SATIATOR_DIR"] = os.path.abspath(a.satiator)
    line = (["--line", a.line] if a.line else []) + (["--drop-on-boot", str(a.drop_on_boot)] if a.drop_on_boot else []) + \
        (["--fifo-hold"] if a.fifo_hold else [])
    p = subprocess.Popen([str(k / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(M / "discs.m3u"), "--out",
                          str(mac), "--control", str(DL), "--ini", str(ini), "--real-lan"] + line,
                         stdout=open(mac / "stdout.log", "w"), stderr=subprocess.STDOUT, env=env, start_new_session=True)
    (M / "pids").write_text("%d %d" % (p.pid, q.pid))
    print("dlink %d (kit %s), pad server %d, out %s, discs: %s" % (p.pid, k, q.pid, out,
                                                                   ", ".join(d.parent.name for d in ds)))


def serve(a):
    M = Path(a.dir)
    ds = json.loads((M / "discs.json").read_text())
    pad = Pad(DL, a.busy_seat)

    def on_load(cue):
        name = Path(cue).parent.name.upper()
        idx = [i for i, d in enumerate(ds) if Path(d).parent.name.upper() == name]
        if not idx:
            say("load_core of %s: not one of %s" % (cue, ", ".join(Path(d).parent.name for d in ds)))
            return
        threading.Thread(target=swap, args=(pad, idx[0], name), daemon=True).start()
    mister = None if a.satiator or a.cd else FakeMister(M / "MiSTer_cmd", on_load, say)
    wait_port(DL, 60)                   # dlink's control port: the Saturn is up
    threading.Thread(target=pad.run, daemon=True).start()
    if a.satiator and len(ds) > 1 and Path(ds[0]).parent.resolve() == Path(a.satiator).resolve():
        threading.Thread(target=lid, args=(pad, M / "current/mac/worker-stderr.log", ds, a.satiator),
                         daemon=True).start()
    srv = listen(CTL)
    say("pad server on %d" % CTL)
    try:
        serve_ctl(srv, pad, ds)
    finally:
        if mister:
            mister.close()


def ctl(words):
    r = padserver.ctl(CTL, words)
    print("not running" if r is None else r)
    return 1 if r is None else 0


def stop(a):
    M = Path(a.dir)
    pids = (M / "pids").read_text().split() if (M / "pids").exists() else []
    for pid in pids:
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    time.sleep(3)
    for pat in ("beetle_probe.py %s" % M, "mgl-dir %s/mgl" % M, "macemu.py serve --dir %s" % M, "%s/discs.m3u" % M,
                "state-file %s/state" % M):
        subprocess.run(["pkill", "-f", pat])
    print("stopped")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("start", "serve", "ctl", "stop"))
    ap.add_argument("words", nargs="*")
    ap.add_argument("--dir", default=os.environ.get("MACEMU_DIR", "/tmp/macemu"))
    ap.add_argument("--online", default=None, help="disc folders (default: DIR/online)")
    ap.add_argument("--name", default="MACEMU")
    ap.add_argument("--helper", help="the helper to run (default helper/sbhelper.py; rig/sbdiag.py for instruments)")
    ap.add_argument("--helper-args", default="", help="more helper arguments, e.g. --session /tmp/x.json")
    ap.add_argument("--satiator", metavar="SD", help="a Satiator console with this SD folder (see above)")
    ap.add_argument("--boot", default="SBBOMB", help="--satiator, --cd: the folder the console boots first")
    ap.add_argument("--cd", action="store_true", help="a plain CD console: --boot from --online, no launcher, no Satiator")
    ap.add_argument("--kit", help="the Beetle kit (default rig/kit.py's; the fake Satiator needs one that has it)")
    ap.add_argument("--line", metavar="BPS,MS")
    ap.add_argument("--drop-on-boot", type=float, metavar="SECS")
    ap.add_argument("--fifo-hold", action="store_true", help="dlink.py --fifo-hold: the line model without the modem's DTE")
    ap.add_argument("--busy-seat", type=int, default=0, help="busy mode's pattern (rig/lsbots.busy_pad's seat)")
    ap.add_argument("--ports", default="7792,7793,20012,7927,20011", help="DL,CTL,UDP,WEB[,CALL]: the dlink control, "
                    "pad, helper UDP, page and local-call ports")
    a = ap.parse_args()
    global DL, CTL, UDP, WEB, CALL
    ports = [int(x) for x in a.ports.split(",")]
    DL, CTL, UDP, WEB = ports[:4]
    CALL = ports[4] if len(ports) > 4 else 20011
    a.dir = os.path.abspath(a.dir)
    a.online = os.path.abspath(a.online or os.path.join(a.dir, "online"))
    if a.cmd == "start":
        start(a)
    elif a.cmd == "serve":
        serve(a)
    elif a.cmd == "ctl":
        return ctl(a.words)
    else:
        stop(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
