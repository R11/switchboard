#!/usr/bin/env python3
"""lobbydisc.py: the lobby disc (SATURN ONLINE) on the MiSTer against the Satiator menu in the Mac Beetle rig.

  lobbydisc.py start OUT --cue MENU_CUE [--media DIR]   Mac rig: the menu (SD: Online/SBLB, Online/SBTOUGE) + PEER
  lobbydisc.py run OUT --cue MENU_CUE [--media DIR]     the whole bench below, with checks; stops everything after
  lobbydisc.py stop
  lobbydisc.py mac [BTN...] [@FRAMES] [--shot L] | both OUT L | mshot OUT L | mpad LINE... | mload MGL | pro unbind|rebind

run: the MiSTer loads netlink-mgl/sb-lobby.mgl (its helper and daemon as installed); the Mac menu and PEER (a headless
player, rig/peer.py) join through saturn.dreampipe.net and the LAN. Shots of the lobby disc and the menu's Online panel
side by side; PEER asks R11 (declined with B on the lobby disc), then MAC asks R11, accepted from the MiSTer pad; R11 picks Last Bronx on
the lobby disc: the MiSTer's helper loads SBLB, the Mac menu gets LOAD and boots SBLB, both reach the game with no
press. Then the Mac is reset: the MiSTer's helper sees MAC leave the game and loads the lobby disc again.
The MiSTer's Switch Pro pad is unbound for the virtual pad and bound again at the end; the core goes back to the menu.
"""
import json, os, re, signal, socket, subprocess, sys, time
from pathlib import Path

from kit import PROBE_SRC

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
RIG = Path(os.environ.get("RIG_DIR", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/"
                                     "fake-satiator-p2/netlink/beetle-modem"))
NLB = Path(os.environ.get("NLB", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/bridge"))
CTL = 7788
BTN = dict(A=0, X=1, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, B=8, Y=9, Z=10, C=11, L=12, R=13)
PRO = "0003:057E:2009"
MDIR = "/media/fat/Scripts/.netlink"
LAST_BRONX = "299ABC16"
PEER_LABEL = r"#\d+\([^)]*\)"
results = []


def expect(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  -- " + str(detail)[:400]), flush=True)
    return ok


def text(p):
    return Path(p).read_text(errors="replace") if Path(p).exists() else ""


def utc():
    return time.strftime("%H%M%S", time.gmtime())


def ssh(cmd, **kw):
    return subprocess.run(["ssh", "mister", cmd], capture_output=True, text=True, **kw).stdout


def ask(req):
    s = socket.create_connection(("127.0.0.1", CTL))
    f = s.makefile("rw")
    f.write(json.dumps(req) + "\n")
    f.flush()
    r = json.loads(f.readline())
    s.close()
    return r


def frames(n, shot=None):
    return ask(dict(frames=n, shot=shot) if shot else dict(frames=n)).get("shot")


def press(*names):
    for b in names:
        ask(dict(frames=20, buttons=[BTN[b]]))
        ask(dict(frames=10))


def until(cond, secs=120, step=60):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        v = cond()
        if v:
            return v
        frames(step)
    return None


def mshot(out, label):
    dest = Path(out) / "mister"
    dest.mkdir(parents=True, exist_ok=True)
    # a write to MiSTer_cmd can block while a core loads: retry instead of waiting
    f = ssh("d=/media/fat/screenshots/Saturn; mkdir -p $d; old=$(ls -t $d | head -1); for i in 1 2 3 4 5 6; do"
            " timeout 5 sh -c 'echo screenshot > /dev/MiSTer_cmd'; sleep 2; new=$(ls -t $d | head -1);"
            " [ \"$new\" != \"$old\" ] && echo $new && break; done").strip()
    if not f:
        print("no MiSTer screenshot")
        return None
    local = dest / ("%s_%s" % (label, f))
    subprocess.run(["scp", "-q", "mister:/media/fat/screenshots/Saturn/" + f, str(local)], check=True)
    ssh("rm -f '/media/fat/screenshots/Saturn/%s'" % f)
    return local


def both(out, label):
    """The MiSTer (left) and the Mac (right), back to back: OUT/pairs/LABEL.png."""
    from PIL import Image
    k = mshot(out, label)
    m = frames(1, "%s_%s.png" % (utc(), label))
    if not k:
        return m
    a, b = Image.open(k).convert("RGB"), Image.open(m).convert("RGB")
    b = b.resize((round(b.width * a.height / b.height), a.height))
    pair = Image.new("RGB", (a.width + b.width + 8, a.height))
    pair.paste(a, (0, 0))
    pair.paste(b, (a.width + 8, 0))
    (Path(out) / "pairs").mkdir(exist_ok=True)
    pair.save(Path(out) / "pairs" / (label + ".png"))
    return m


def pro(action):
    if action == "unbind":
        print(ssh("for d in /sys/bus/hid/drivers/nintendo/%s*; do b=$(basename $d); echo $b > /tmp/lbd-pro.txt;"
                  " echo $b > /sys/bus/hid/drivers/nintendo/unbind; echo unbound $b; done" % PRO))
    else:
        print(ssh("for b in $(ls /sys/bus/hid/devices | grep %s); do"
                  " [ -e /sys/bus/hid/drivers/nintendo/$b ] || echo $b > /sys/bus/hid/drivers/nintendo/bind 2>/dev/null;"
                  " done; rm -f /tmp/lbd-pro.txt; sleep 2; echo bound: $(ls /sys/bus/hid/drivers/nintendo | grep %s)"
                  % (PRO, PRO)))


def mpad(*lines):
    script = "\n".join(lines) + "\nwait 1\n"
    subprocess.run(["ssh", "mister", "cat > /tmp/lbd-pad.txt && cd /tmp && PAD_SETTLE=3 python3 /media/fat/tools/pad.py "
                    "script /tmp/lbd-pad.txt; rm -f /tmp/lbd-pad.txt"], input=script, text=True)


def mister_log(since):
    return "\n".join(l for l in ssh("cat %s/sbhelper.log" % MDIR).splitlines() if l[:19] >= since)


def start(out, media, cue):
    out = Path(out).resolve()
    sd, mac = out / "sd", out / "mac"
    for folder in ("SBLB", "SBTOUGE"):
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
               PROBE_SRC=os.environ.get("PROBE_SRC", str(PROBE_SRC)))
    p = subprocess.Popen([str(RIG / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(cue), "--out", str(mac),
                          "--control", str(CTL), "--ini", str(ini), "--real-lan"], stdout=open(mac / "stdout.log", "w"),
                         stderr=subprocess.STDOUT, env=env, start_new_session=True)
    q = subprocess.Popen(["/usr/bin/python3", str(SWB / "rig/peer.py"), str(out / "peer"), "PEER", "--port", "20013",
                          "--game", "lb", "--real-lan"], stdout=open(out / "peer.log", "w"), stderr=subprocess.STDOUT,
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), start_new_session=True)
    (out / "pids").write_text("%d %d" % (p.pid, q.pid))
    print("dlink %d, peer %d, out %s" % (p.pid, q.pid, out))


def stop(out=None):
    pids = (Path(out) / "pids").read_text().split() if out and (Path(out) / "pids").exists() else []
    for pid, sig in zip(pids, (signal.SIGTERM, signal.SIGINT)):    # peer.py stops its helper on SIGINT
        try:
            os.kill(int(pid), sig)
        except ProcessLookupError:
            pass
    time.sleep(5)
    for pat in ("emu/dlink.py", "rig/peer.py", "worker_probe.py", str(SWB / "helper/sbhelper.py")):
        subprocess.run(["pkill", "-f", pat])
        time.sleep(1)


def run(out, media, cue):
    out = Path(out).resolve()
    out.mkdir(parents=True)
    hl, pl = out / "mac/sbhelper.log", out / "peer.log"
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    pro("unbind")
    try:
        ssh("echo 'load_core /media/fat/netlink-mgl/sb-lobby.mgl' > /dev/MiSTer_cmd")
        time.sleep(30)
        m = re.search(r"HELLO ver 5 caps 0000005F game 00000000 'SATURN ONLINE'", mister_log(since))
        expect("the lobby disc booted on the MiSTer and called its helper (HELLO game 0, SATURN ONLINE)", m,
               mister_log(since)[-300:])
        mshot(out, "1_lobby_alone")
        start(out, media, cue)
        time.sleep(15)
        frames(1500)
        m = until(lambda: re.search(r"R11 in a menu 00000000 'SATURN ONLINE'", text(hl)) and
                  re.search(r"PEER in the switchboard", text(hl)), 240)
        expect("the Mac helper linked R11 (the lobby disc) and PEER", m, text(hl)[-400:])
        press("B")
        frames(30)
        press(*(["DOWN"] * 5), "A")                     # the menu's Online panel
        frames(300)
        both(out, "2_lobby_disc_vs_menu_panel")
        m = re.search(r"MAC in a menu 00000000 'SATIATOR MENU'", mister_log(since))
        expect("the MiSTer's helper lists MAC in a menu", m)

        (out / "peer" / "ask").write_text("R11")       # PEER asks: the prompt on the lobby disc, declined with B
        m = until(lambda: re.search(r"ASK R11 -> 7e", text(pl)), 30, 30)
        time.sleep(4)
        both(out, "3_peer_asks_r11")
        mpad("press b")
        m = until(lambda: re.search(r"declined PEER%s's ask" % PEER_LABEL, mister_log(since)), 30, 30)
        expect("PEER's ask popped up on the lobby disc and B declined it", m, mister_log(since)[-300:])

        press("UP", "UP", "A")                          # R11's row, linked after PEER: two rows above the first game
        frames(30)
        press("A")                                      # Ask to play
        m = until(lambda: re.search(r"asked R11%s to play" % PEER_LABEL, text(hl)), 30, 30)
        expect("MAC asked R11 from the menu", m, text(hl)[-300:])
        time.sleep(3)
        both(out, "5_mac_asks_r11")
        mpad("press a")                                 # Accept, on the lobby disc
        m = until(lambda: re.search(r"accepted MAC%s's ask" % PEER_LABEL, mister_log(since)), 30, 30)
        expect("R11 accepted on the lobby disc (MiSTer pad)", m, mister_log(since)[-300:])
        time.sleep(3)
        frames(120)
        both(out, "6_partners")

        dials = len(re.findall(r"dialing '7926'", text(out / "mac/daemon.log")))
        mpad("press a")                                 # the first playable game: LAST BRONX
        for i in range(1, 6):
            time.sleep(6)
            frames(300)
            both(out, "8_after_pick_%d" % i)
        log, mlog = text(hl), mister_log(since)
        expect("MiSTer: PICK loaded SBLB, its HELLO had the pending start, relay to MAC",
               all(re.search(p, mlog) for p in (r"PICK %s .*; loading online/SBLB/SBLB.cue" % LAST_BRONX,
                                                r"HELLO ver 5 caps \w+ game %s" % LAST_BRONX,
                                                r"pending start: %s with MAC" % LAST_BRONX,
                                                r"relay \w+ to MAC%s begins" % PEER_LABEL)), mlog[-800:])
        expect("Mac: the partner's pick came as LOAD, the disc's HELLO had the pending start, relay to R11",
               all(re.search(p, log) for p in (r"partner's pick %s: our Saturn is told to load it" % LAST_BRONX,
                                               r"HELLO ver 5 caps \w+ game %s" % LAST_BRONX,
                                               r"pending start: %s with R11" % LAST_BRONX,
                                               r"relay \w+ to R11%s begins" % PEER_LABEL)), log[-800:])
        expect("Mac: one dial of 7926 for the whole session",
               dials == 1 == len(re.findall(r"dialing '7926'", text(out / "mac/daemon.log"))), dials)

        ask(dict(raw=dict(reset=True)))                 # MAC leaves the game: the Mac console resets to the menu
        for i in range(1, 5):
            frames(600)
            time.sleep(4)
            both(out, "9_after_mac_left_%d" % i)
        mlog = mister_log(since)
        expect("MiSTer: MAC left the game, so its helper loaded the lobby disc again",
               re.search(r"game %s over \(MAC%s left the game\): back to the lobby disc online/SBLOBBY/SBLOBBY.cue"
                         % (LAST_BRONX, PEER_LABEL), mlog) and
               len(re.findall(r"HELLO ver 5 caps 0000005F game 00000000 'SATURN ONLINE'", mlog)) >= 2, mlog[-800:])
    finally:
        stop(out)
        ssh("echo 'load_core /media/fat/menu.rbf' > /dev/MiSTer_cmd")
        time.sleep(5)
        pro("rebind")
    bad = [n for n, ok in results if not ok]
    print("%d checks, %d failed" % (len(results), len(bad)))
    return 1 if bad else 0


def main():
    a = sys.argv[1:]
    cmd = a.pop(0) if a else ""
    media = a[a.index("--media") + 1] if "--media" in a else "/tmp/lobby-media"
    cue = Path(a[a.index("--cue") + 1]) if "--cue" in a else None
    if cmd == "start":
        start(a[0], media, cue)
    elif cmd == "run":
        sys.exit(run(a[0], media, cue))
    elif cmd == "stop":
        stop(a[0] if a else None)
    elif cmd == "mac":                       # mac [BTN...] [@FRAMES] [--shot LABEL]
        label = a[a.index("--shot") + 1] if "--shot" in a else None
        n = 1
        for x in [x for x in a if x not in ("--shot", label)]:
            if x.startswith("@"):
                n = int(x[1:])
            else:
                press(x.upper())
        print(frames(n, "%s_%s.png" % (utc(), label) if label else None) or "")
    elif cmd == "both":                      # both OUT LABEL
        print(both(a[0], a[1]))
    elif cmd == "mshot":                     # mshot OUT LABEL
        print(mshot(a[0], a[1]))
    elif cmd == "mpad":                      # mpad "press a" "hold lsdown 0.2" ...
        mpad(*a)
    elif cmd == "mload":                     # mload MGL (in /media/fat/netlink-mgl/)
        ssh("echo 'load_core /media/fat/netlink-mgl/%s' > /dev/MiSTer_cmd" % a[0])
    elif cmd == "pro":                       # pro unbind | rebind
        pro(a[0])
    elif cmd == "mlog":                      # mlog SINCE (UTC "YYYY-MM-DD HH:MM:SS")
        print(mister_log(" ".join(a)))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
