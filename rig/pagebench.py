#!/usr/bin/env python3
"""pagebench.py: the browser companion on the bench. The lobby disc on the MiSTer (R11), the Satiator menu in the Mac
rig (MAC), headless room players (BOT3, BOT4, WATCH); every room action is a click on a page in headless Chromium.

  $RIG/.venv/bin/python rig/pagebench.py run OUT --cue MENU_CUE [--media DIR] [--mac-ip IP] [--tunnel]

--tunnel: open the MiSTer's page through `ssh -L 17926:10.0.0.60:7926` (macOS gives headless Chromium no Local Network
permission, so it cannot reach other LAN hosts; curl and phones can).

MAC's page (its helper on this Mac) is the host's, R11's (the MiSTer's helper) the other player's. From the pages:
MAC creates a room and picks Bomberman; R11 joins; MAC swaps R11 and BOT3; MAC moves BOT4 to watching; R11 takes an
open port; R11 asks for P1 and MAC gives it; MAC starts. Both consoles must go into Bomberman with no press. Page
shots at desktop and phone width (OUT/pages), console shots (OUT/pairs, MiSTer left). Checks read the helpers' logs.
The MiSTer's helper must already be this branch's; the core goes back to the menu at the end.
"""
import os, re, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lobbydisc as ld  # noqa: E402
import roombench as rb  # noqa: E402

DRIVE = Path(__file__).resolve().parent / "pagedrive.js"
PW = os.environ.get("PLAYWRIGHT", "/Users/r11/.npm/_npx/705bc6b22212b352")
BOMB = "BEA659FF"
L = ld.PEER_LABEL


def page(url, *steps, phone=False):
    r = subprocess.run(["node", str(DRIVE), url] + (["--phone"] if phone else []) + list(steps),
                       capture_output=True, text=True, env=dict(os.environ, PLAYWRIGHT=PW), timeout=120)
    out = r.stdout + r.stderr
    print(out.strip()[-900:], flush=True)
    return out


def run(out, media, cue, mac_ip, tunnel=False):
    out = Path(out).resolve()
    out.mkdir(parents=True)
    shots = out / "pages"
    shots.mkdir()
    mac, r11 = "http://%s:7926/" % mac_ip, "http://10.0.0.60:7926/"
    fwd = None
    if tunnel:
        fwd = subprocess.Popen(["ssh", "-N", "-L", "17926:10.0.0.60:7926", "mister"])
        r11 = "http://127.0.0.1:17926/"
    hl = out / "mac/sbhelper.log"
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    try:
        ld.ssh("echo 'load_core /media/fat/netlink-mgl/sb-lobby.mgl' > /dev/MiSTer_cmd")
        time.sleep(30)
        ld.expect("the MiSTer's helper serves its page", re.search(r"companion page on http://10\.0\.0\.60:7926/",
                                                                  ld.mister_log(since)), ld.mister_log(since)[-400:])
        rb.start(out, media, cue)
        time.sleep(15)
        ld.frames(1500)
        ok = ld.until(lambda: re.search(r"R11 in a menu 00000000 'SATURN ONLINE'", ld.text(hl)) and
                      len(re.findall(r"BOT3|BOT4|WATCH", ld.text(hl))) >= 3, 240)
        ld.expect("MAC's helper linked R11 and the bots", ok, ld.text(hl)[-400:])
        ld.expect("MAC's helper serves its page", re.search(r"companion page on http://%s:7926/" % re.escape(mac_ip),
                                                            ld.text(hl)))
        ld.frames(600)
        page(mac, "shot:%s/1_lobby_mac_desktop.png" % shots)
        page(r11, "shot:%s/1_lobby_r11_phone.png" % shots, phone=True)

        page(mac, "click:Create a room", "click:Pick a game", "game:BOMBERMAN", "shot:%s/2_mac_picked.png" % shots)
        ld.frames(300)
        page(r11, "until:MAC's room", "row:MAC's room:Join", "shot:%s/3_r11_joined_phone.png" % shots, phone=True)
        rb.bots(out, "BOT3 join MAC", "BOT4 join MAC", "WATCH watch MAC")
        time.sleep(8)
        ld.frames(300)
        page(mac, "until:WATCHING (1)", "shot:%s/4_mac_room_full.png" % shots)
        mlog = ld.text(hl)
        ld.expect("from the page: room created, Bomberman picked, R11 and the bots in",
                  re.search(r"companion: create .*-> OK", mlog) and re.search(r"companion: game game=%d -> OK" %
                                                                              int(BOMB, 16), mlog)
                  and re.search(r"R11%s joined" % L, mlog) and re.search(r"WATCH%s joined" % L, mlog), mlog[-1200:])

        page(mac, "row:R11:Move", "shot:%s/5a_mac_moving_r11_phone.png" % shots, "tap:BOT3",
             "shot:%s/5b_mac_swapped_phone.png" % shots, phone=True)
        page(mac, "row:BOT4:Watch", "shot:%s/6_mac_bot4_watching.png" % shots)
        ld.frames(120)
        page(r11, "row:P5:Take", "shot:%s/7_r11_took_p5_phone.png" % shots, phone=True)
        ld.frames(120)
        page(r11, "row:MAC:Ask for P1", "shot:%s/8_r11_asked_phone.png" % shots, phone=True)
        ld.frames(120)
        page(mac, "until:asks for P1", "shot:%s/9a_mac_request.png" % shots, "click:Give P1",
             "shot:%s/9b_mac_gave_p1.png" % shots)
        ld.frames(120)
        page(r11, "shot:%s/9c_r11_in_p1.png" % shots)
        mlog = ld.text(hl)
        ld.expect("from the pages: swap, bench, take, ask, give",
                  all(re.search(p, mlog) for p in (r"room \w+: R11 to P\d", r"room \w+: BOT4 watches",
                                                   r"room \w+: R11%s took P5" % L, r"room \w+: R11%s asks for P1" % L,
                                                   r"room \w+: gave P1 for R11")), mlog[-1500:])
        ld.both(out, "10_before_start")
        page(mac, "click:Start SATURN BOMBERMAN", "shot:%s/11_mac_started.png" % shots)
        for i in range(1, 7):
            time.sleep(8)
            ld.frames(300)
            ld.both(out, "12_after_start_%d" % i)
            page(mac, "shot:%s/13_mac_in_game_%d.png" % (shots, i))
        page(r11, "shot:%s/14_r11_in_game_phone.png" % shots, phone=True)
        mlog, klog = ld.text(hl), ld.mister_log(since)
        ld.expect("Mac: started from the page, LOAD, pending start, in the session",
                  all(re.search(p, mlog) for p in (r"companion: start +-> OK", r"start %s" % BOMB,
                                                   r"our Saturn is told to load it", r"lockstep \w+: our Saturn said GO")),
                  mlog[-1500:])
        ld.expect("MiSTer: loaded SBBOMB, pending start, in the session",
                  all(re.search(p, klog) for p in (r"loading .*SBBOMB", r"HELLO ver \d caps \w+ game %s" % BOMB,
                                                   r"lockstep \w+: our Saturn said GO")), klog[-1500:])
    finally:
        rb.bots(out, "quit")
        time.sleep(2)
        rb.stop(out)
        ld.ssh("echo 'load_core /media/fat/menu.rbf' > /dev/MiSTer_cmd")
        if fwd:
            fwd.terminate()
    bad = [n for n, ok in ld.results if not ok]
    print("%d checks, %d failed" % (len(ld.results), len(bad)))
    return 1 if bad else 0


def main():
    a = sys.argv[1:]
    if not a or a[0] != "run":
        raise SystemExit(__doc__)
    media = a[a.index("--media") + 1] if "--media" in a else "/tmp/lobby-media"
    mac_ip = a[a.index("--mac-ip") + 1] if "--mac-ip" in a else "10.0.0.22"
    sys.exit(run(a[1], media, Path(a[a.index("--cue") + 1]), mac_ip, "--tunnel" in a))


if __name__ == "__main__":
    main()
