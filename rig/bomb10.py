#!/usr/bin/env python3
"""A ten-seat Saturn Bomberman room on modeled phone lines, with the MiSTer as one seat. SAT1-SATn are Satiator
consoles in Beetle (rig/macemu.py --satiator), MACn MiSTer-style Beetle players that load discs by reset (macemu.py),
both behind dlink.py --line and --drop-on-boot; the rest are rig/botround.py bots on --line (rig/hookbot.py); R11 is the
MiSTer (its own call: the daemon's 1200 us pace). Real matchmaker room -1 and the real LAN, so the MiSTer sees everyone.
SAT1 hosts the room (P1) and drives the menus to a Wide battle; then every pad goes busy (rig/lsbots.busy_pad; the
MiSTer's virtual pad a direction every 0.07-0.27 s and A about once a second).

  /usr/bin/python3 rig/bomb10.py run OUT --media DIR [--sats 3] [--macs 1] [--bots 5] [--line 14400,15]
                                 [--secs 600] [--mixed SAT2,BOT8 --line2 14400,60 --secs2 600] [--no-mister] [--helper PY]
  /usr/bin/python3 rig/bomb10.py report OUT [--sid SID]
  /usr/bin/python3 rig/bomb10.py stop OUT

MEDIA holds SBLOBBY/ and SBBOMB/ (the NAS online discs). report: per console, per phase, from each helper's own 10 s
lines (its Saturn's link and hook counts), the host's desyncs and every helper's bundle digests, and the rig UART's own
overrun count (rig.log) beside the hook's rx errors."""

import argparse
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SWB))
from mkonline import disc_dir  # noqa: E402
KIT = os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/pad-back-to-room/"
                            "netlink/beetle-modem")
SIM_CORE = os.environ.get("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
MISTER_WEB = "http://10.0.0.60:7926"
MDIR = "/media/fat/Scripts/.netlink"
PRO = "0003:057E:2009"
HOOK_SYM = SWB / "patches" / "bomberman" / "build" / "hook.sym"    # the build the NAS SBBOMB was made with
UDP = (20011, 20012, 20013, 20014, 20015, 20016, 20017, 20018, 20019)    # the LAN announce range (sbhelper LAN_PORTS)
TITLE = "BOMBERMAN"
# from the title (START, GAME MODE, BATTLE GAME) to a Wide battle: (tap, then runs to wait, a screenshot label)
MENU = [("START", 200), ("A", 200), ("DOWN", 30), ("A", 700, "stadium"), ("A", 150), ("A", 120), ("RIGHT", 30, "wide"), ("A", 90, "players"), ("A", 60),
        ("A", 60), ("A", 90), ("A", 90), ("A", 90), ("A", 90), ("A", 90), ("A", 180), ("A", 90, "select")]
AFTER_SELECT = [("A", 600, "picked"), ("A", 120), ("A", 640, "stage"), ("A", 600, "battle")]


def say(out, *a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(Path(out) / "bench.log", "a") as f:
        f.write(line + "\n")


def ssh(cmd, timeout=60):
    return subprocess.run(["ssh", "mister", cmd], capture_output=True, text=True, timeout=timeout).stdout


def consoles(sats, macs):
    out = []
    for i in range(sats + macs):
        n = i + 1
        name = "SAT%d" % n if i < sats else "MAC%d" % n
        out.append(dict(name=name, sat=i < sats, dl=17800 + 10 * n, ctl=17801 + 10 * n, udp=UDP[i], web=17930 + n,
                        call=21000 + 10 * n))
    return out


def lan_addr():
    """The Mac's LAN address: a --real-lan helper's page listens there, not on 127.0.0.1."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.0.0.60", 9))
        return s.getsockname()[0]
    finally:
        s.close()


def api(c, body=None):
    url = (MISTER_WEB if c == "R11" else "http://%s:%d" % (lan_addr(), c["web"])) + "/api/" + (
        "do" if body is not None else "state")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Switchboard": "1"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")
    except OSError:
        return {}


def mctl(c, *words):
    s = socket.create_connection(("127.0.0.1", c["ctl"]), timeout=300)
    f = s.makefile("rw")
    f.write(" ".join(words) + "\n")
    f.flush()
    r = f.readline().strip()
    s.close()
    return r


def dl(c, req):
    s = socket.create_connection(("127.0.0.1", c["dl"]), timeout=300)
    f = s.makefile("rw")
    f.write(json.dumps(req) + "\n")
    f.flush()
    r = json.loads(f.readline())
    s.close()
    return r


def hook_run():
    """lsnet.h's S.run, S's first word."""
    return next(int(w[0], 16) for w in (l.split() for l in open(HOOK_SYM)) if len(w) == 3 and w[2] == "_S")


def run_of(c):
    try:
        a = hook_run()
        r = json.loads(mctl(c, "peek", "%08X" % a, "4"))
        return int((r.get("mem") or {}).get("%08X" % a, "0") or "0", 16)
    except (OSError, ValueError):
        return None


def until(fn, secs, what, out):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(2)
    say(out, "timed out:", what)
    raise SystemExit(1)


def bots_ctl(out, *words):
    r = subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "--ctl-port", "7891", "ctl"] + list(words),
                       capture_output=True, text=True)
    if r.returncode:
        say(out, "botround ctl %s failed: %s" % (" ".join(words), r.stderr.strip()[-200:]))
    return r.stdout.strip()


def hlog(c):
    p = Path(c["dir"]) / "current" / "mac" / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


MBUSY = r'''
import os, random, sys, time
random.seed(10)
f = open("/tmp/padfifo", "w", buffering=1)
dirs = ("up", "down", "left", "right")
nxt_a = time.time() + 1
while not os.path.exists("/tmp/mbusy.stop"):
    t = random.uniform(0.07, 0.27)
    if time.time() >= nxt_a:
        nxt_a = time.time() + random.uniform(0.7, 1.3)
        f.write("press a\n")
        time.sleep(0.25)
    f.write("hold %s %.2f\n" % (random.choice(dirs), t))
    time.sleep(t + 0.05)
'''


def mister_start(out):
    print(ssh("for d in /sys/bus/hid/drivers/nintendo/%s*; do b=$(basename $d); echo $b > /sys/bus/hid/drivers/nintendo/"
              "unbind; echo unbound $b; done" % PRO))
    subprocess.run(["scp", "-q", str(HERE / "padd.py"), "mister:/tmp/padd.py"], check=True)
    ssh("cp /media/fat/tools/pad.py /tmp/pad.py; cd /tmp; (nohup python3 /tmp/padd.py /tmp/padfifo > /tmp/padd.log 2>&1 &)"
        "; sleep 3")
    ssh("echo 'load_core /media/fat/_Console/Saturn Online.mgl' > /dev/MiSTer_cmd")
    say(out, "MiSTer: Switch Pro unbound, padd up, Saturn Online loading")


def mister_busy(on):
    if on:
        ssh("rm -f /tmp/mbusy.stop; cat > /tmp/mbusy.py <<'EOF'\n%s\nEOF\n(nohup python3 /tmp/mbusy.py > /dev/null 2>&1 &)"
            % MBUSY)
    else:
        ssh("touch /tmp/mbusy.stop; sleep 1; kill $(ps | grep /tmp/mbusy.py | grep -v grep | awk '{print $1}') 2>/dev/null; rm -f /tmp/mbusy.py /tmp/mbusy.stop")


def mister_press(btn, n=1, gap=1.0):
    for _ in range(n):
        ssh("echo 'press %s' > /tmp/padfifo" % btn)
        time.sleep(gap)


def mister_stop():
    mister_busy(False)
    print(ssh("echo quit > /tmp/padfifo; sleep 1; kill $(ps | grep /tmp/padd.py | grep -v grep | awk '{print $1}') 2>/dev/null; rm -f /tmp/padfifo /tmp/padd.py /tmp/pad.py "
              "/tmp/padd.log; echo 'load_core /media/fat/menu.rbf' > /dev/MiSTer_cmd; sleep 4; for b in $(ls "
              "/sys/bus/hid/devices | grep %s); do [ -e /sys/bus/hid/drivers/nintendo/$b ] || echo $b > "
              "/sys/bus/hid/drivers/nintendo/bind 2>/dev/null; done; sleep 2; echo bound: $(ls "
              "/sys/bus/hid/drivers/nintendo | grep %s)" % (PRO, PRO)))


def start(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cs = consoles(a.sats, a.macs)
    media = Path(a.media).resolve()
    env = dict(os.environ, RIG=KIT, SIM_CORE=SIM_CORE, PYTHONDONTWRITEBYTECODE="1")
    for i, c in enumerate(cs):
        d = out / c["name"]
        c["dir"] = str(d)
        if c["sat"]:
            src = disc_dir(media, "SBBOMB")
            sd = d / "sd" / "AetherOnlineGames" / src.name
            if not sd.exists():
                sd.mkdir(parents=True)
                for f in src.iterdir():
                    os.link(f, sd / f.name)
            where = ["--satiator", str(d / "sd"), "--boot", "SBBOMB"]
        else:
            on = d / "online"
            if not on.exists():
                for disc in ("SBLOBBY", "SBBOMB"):
                    src = disc_dir(media, disc)
                    (on / src.name).mkdir(parents=True)
                    for f in src.iterdir():
                        os.link(f, on / src.name / f.name)
            where = ["--online", str(on)]
        (d / "state").mkdir(parents=True, exist_ok=True)
        (d / "state" / "netlink_player.txt").write_text(c["name"] + "\n")
        subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "start", "--dir", str(d), "--name", c["name"],
                        "--kit", KIT, "--line", a.line, "--drop-on-boot", "22", "--busy-seat", str(i)] +
                       (["--fifo-hold"] if a.fifo_hold else []) + [
                        "--ports", "%d,%d,%d,%d,%d" % (c["dl"], c["ctl"], c["udp"], c["web"], c["call"])] + where +
                       (["--helper", a.helper] if a.helper else []), env=env, check=True)
    nb = a.bots
    names = ["BOT%d" % (len(cs) + 2 + k) for k in range(nb)]
    if nb:
        subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "start", "--dir", str(out / "bots"),
                        "--names", ",".join(names), "--port", str(UDP[len(cs)]), "--host", "SAT1", "--ctl-port", "7891",
                        "--game-from", str(media / "SBBOMB" / "SBBOMB.cue"), "--line", a.line, "--hours", "3"],
                       env=dict(os.environ, **({"SBHELPER_UNDER_TEST": a.helper} if a.helper else {})), check=True)
    (out / "consoles.json").write_text(json.dumps(dict(consoles=cs, bots=names, mister=not a.no_mister, line=a.line)))
    if not a.no_mister:
        mister_start(out)
    return out, cs, names


def room_up(out, cs, names, mister):
    host = cs[0]
    others = [c["name"] for c in cs[1:]] + names + (["R11"] if mister else [])

    def lobby():
        st = api(host).get("state") or {}
        seen = set(p["name"] for p in st.get("players", []))
        return all(n in seen for n in others)
    until(lobby, 400, "every player in SAT1's lobby", out)
    say(out, "everyone in the lobby")
    assert api(host, {"op": "create"}).get("ok")
    until(lambda: (api(host).get("state") or {}).get("room"), 20, "the room", out)
    for c in cs[1:] + (["R11"] if mister else []):
        rid = until(lambda: next((r["id"] for r in (api(c).get("state") or {}).get("rooms", [])
                                  if (r.get("host") or {}).get("name") == "SAT1"), None), 60,
                    "%s sees the room" % (c if c == "R11" else c["name"]), out)
        r = api(c, {"op": "join", "room": rid})
        say(out, "join", c if c == "R11" else c["name"], r)
        time.sleep(1)

    def full():
        r = (api(host).get("state") or {}).get("room") or {}
        return sum(1 for s in r.get("seats", []) if s and s.get("name")) >= 1 + len(others) and r

    def gid():
        r = (api(host).get("state") or {}).get("room") or {}
        return next((g["id"] for g in r.get("games", []) if TITLE in g["title"] and g.get("all")), None)
    room = until(full, 120, "ten seats taken", out)
    say(out, "seats:", " ".join("P%d %s" % (i + 1, s.get("name")) for i, s in enumerate(room.get("seats", [])) if s))
    assert api(host, {"op": "game", "game": until(gid, 120, "the game everyone has", out)}).get("ok")
    assert api(host, {"op": "start"}).get("ok")
    say(out, "start pressed")

    def all_go():
        return all("our Saturn said GO" in hlog(c) for c in cs)
    until(all_go, 400, "every Beetle console said GO", out)
    if mister:
        until(lambda: "our Saturn said GO" in ssh("grep -c 'said GO' %s/sbhelper.log >/dev/null; tail -n 400 "
                                                 "%s/sbhelper.log" % (MDIR, MDIR)), 300, "the MiSTer said GO", out)
    say(out, "every console said GO")


def wait_runs(c, n, out):
    r0 = run_of(c) or 0
    end = time.time() + max(60, n / 10)
    while time.time() < end:
        r = run_of(c)
        if r is not None and r >= r0 + n:
            return r
        time.sleep(0.25)
    say(out, "SAT1 run stuck at", run_of(c), "waiting for", r0 + n)
    return run_of(c)


def menus(out, cs, mister):
    host = cs[0]
    until(lambda: (run_of(host) or 0) > 900, 600, "SAT1 at the title", out)
    for tap, n, *shot in MENU:
        mctl(host, "hold", tap, "4")         # rig/bomberman harness.py's press: 4 fields
        wait_runs(host, n, out)
        if shot:
            say(out, "SAT1", shot[0], mctl(host, "shot", shot[0]))
    bots_ctl(out, "select")
    for c in cs[1:]:
        mctl(c, "select")
    if mister:
        mister_press("a", 3)
    for tap, n, *shot in AFTER_SELECT:
        mctl(host, "hold", tap, "4")         # rig/bomberman harness.py's press: 4 fields
        wait_runs(host, n, out)
        if shot:
            say(out, "SAT1", shot[0], mctl(host, "shot", shot[0]))
        if shot and shot[0] == "picked":
            bots_ctl(out, "idle")
            for c in cs[1:]:
                mctl(c, "idle")


def busy(out, cs, names, mister, on, pads="busy"):
    mode = pads if on else "idle"
    if names:
        bots_ctl(out, mode)
    for c in cs:
        mctl(c, mode)
    if mister:
        mister_busy(on)
    say(out, "every pad", mode)


def phase(out, cs, secs, tag):
    end = time.time() + secs
    k = 0
    while time.time() < end:
        time.sleep(min(60, max(1, end - time.time())))
        k += 1
        say(out, tag, "%d s" % (secs - max(0, end - time.time())), " ".join(
            "%s run %s" % (c["name"], run_of(c)) for c in cs), "shot", mctl(cs[0], "shot", "%s-%02d" % (tag, k)))


def run(a):
    out, cs, names = start(a)
    t = dict(start=time.time())
    try:
        room_up(out, cs, names, not a.no_mister)
        t["go"] = time.time()
        menus(out, cs, not a.no_mister)
        busy(out, cs, names, not a.no_mister, True, a.pads)
        t["p1"] = time.time()
        phase(out, cs, a.secs, "p1")
        t["p1_end"] = time.time()
        if a.mixed and a.secs2:
            for n in a.mixed.split(","):
                n = n.strip().upper()
                c = next((c for c in cs if c["name"] == n), None)
                if c:
                    dl(c, {"line": a.line2})
                else:
                    bots_ctl(out, n, "line", a.line2)
            say(out, "lines now", a.line2, "for", a.mixed)
            t["p2"] = time.time()
            phase(out, cs, a.secs2, "p2")
            t["p2_end"] = time.time()
        busy(out, cs, names, not a.no_mister, False)
    finally:
        (out / "times.json").write_text(json.dumps(t))
        if not a.keep:
            stop(out)
    report(out)


def stop(out):
    out = Path(out).resolve()
    meta = json.loads((out / "consoles.json").read_text()) if (out / "consoles.json").exists() else {}
    for c in meta.get("consoles", []):
        subprocess.run(["/usr/bin/python3", str(HERE / "macemu.py"), "stop", "--dir", c["dir"]])
    if meta.get("bots"):
        subprocess.run(["/usr/bin/python3", str(HERE / "botround.py"), "stop", "--dir", str(out / "bots"),
                        "--ctl-port", "7891"])
    if meta.get("mister"):
        mister_stop()
    print("stopped")


LINE = re.compile(r"^(\S+ \S+) sbhelper INFO lockstep (\w{8}): (\d+) frames/s, Saturn link (\d+) B/s up (\d+) B/s down; "
                  r"frame (\d+), delay (\d+); our Saturn: run (-?\d+), .*?(\d+) go-backs \((\d+) bundles resent\).*?"
                  r"round trip (\S+)(?: ms)?, (?:loop \S+(?: ms)?, )?hook (.*?); its counts: stalls (\d+), drops (\d+), rx errors (\d+)(.*)$")


def parse(text, sid=None):
    rows = []
    for ln in text.splitlines():
        m = LINE.match(ln)
        if not m or (sid and m.group(2) != sid):
            continue
        g = m.groups()
        rows.append(dict(t=g[0], sid=g[1], fps=int(g[2]), up=int(g[3]), down=int(g[4]), frame=int(g[5]),
                         delay=int(g[6]), run=int(g[7]), goback=int(g[8]), resent=int(g[9]), rtt=g[10],
                         hook=g[11][:2], stalls=int(g[12]), drops=int(g[13]), rx=int(g[14]), rest=g[15]))
    return rows


def digests(text, sid):
    out, cur = [], None
    for ln in text.splitlines():
        if "lockstep %s" % sid in ln or "session %s" % sid in ln:
            cur = sid
        m = re.search(r"bundles 0-(\d+) digest (\w+)", ln)
        if m and cur == sid:
            out.append((int(m.group(1)), m.group(2)))
    return out


def report(out, sid=None):
    out = Path(out).resolve()
    meta = json.loads((out / "consoles.json").read_text())
    texts = {}
    for c in meta["consoles"]:
        p = Path(c["dir"]) / "current" / "mac" / "sbhelper.log"
        texts[c["name"]] = (p.read_text(errors="replace") if p.exists() else "", Path(c["dir"]) / "current" / "mac")
    for n in meta.get("bots", []):
        p = out / "bots" / n / "sbhelper.log"
        texts[n] = (p.read_text(errors="replace") if p.exists() else "", None)
    if meta.get("mister"):
        mt = out / "mister-sbhelper.log"
        try:
            mt.write_text(ssh("cat %s/sbhelper.log" % MDIR, timeout=120))
        except subprocess.TimeoutExpired:
            pass
        texts["R11"] = (mt.read_text(errors="replace") if mt.exists() else "", None)
    host = texts[meta["consoles"][0]["name"]][0]
    if not sid:
        sids = re.findall(r"lockstep (\w{8}): \d+ frames/s", host)
        sid = sids[-1] if sids else None
    print("session %s, line %s" % (sid, meta.get("line")))
    t = json.loads((out / "times.json").read_text()) if (out / "times.json").exists() else {}
    wins = [("p1", t.get("p1"), t.get("p1_end")), ("p2", t.get("p2"), t.get("p2_end"))]
    summary = {}
    for name, (text, mac) in texts.items():
        rows = parse(text, sid)
        over = None
        if mac is not None and (mac / "rig.log").exists():
            ov = re.findall(r"UART overrun total (\d+)", (mac / "rig.log").read_text(errors="replace"))
            over = int(ov[-1]) if ov else 0
        dg = digests(text, sid)
        summary[name] = dict(digest=dg[-1] if dg else None, uart_overruns=over, phases={})
        for tag, t0, t1 in wins:
            if not t0:
                continue
            sel = [r for r in rows if t0 <= time.mktime(time.strptime(r["t"][:19], "%Y-%m-%d %H:%M:%S")) <= t1]
            if name == "R11":       # the MiSTer's log is in UTC; its rows are picked by the Mac window shifted
                off = time.localtime(t0).tm_gmtoff
                sel = [r for r in rows if t0 <= time.mktime(time.strptime(r["t"][:19], "%Y-%m-%d %H:%M:%S")) + off
                       <= t1]
            if len(sel) < 2:
                continue
            a, b = sel[0], sel[-1]
            ph = dict(n=len(sel), fps_med=statistics.median(r["fps"] for r in sel[1:]),
                      fps_min=min(r["fps"] for r in sel[1:]),
                      down_med=statistics.median(r["down"] for r in sel[1:]), down_max=max(r["down"] for r in sel[1:]),
                      up_med=statistics.median(r["up"] for r in sel[1:]),
                      delay="%d-%d" % (min(r["delay"] for r in sel), max(r["delay"] for r in sel)),
                      delay_end=b["delay"], stalls=b["stalls"] - a["stalls"], rx=b["rx"] - a["rx"],
                      gobacks=b["goback"] - a["goback"], rtt=b["rtt"], hook=b["hook"],
                      frames=b["frame"] - a["frame"], secs=len(sel) * 10 - 10)
            dm = re.findall(r"desyncs (\d+)", b["rest"])
            if dm:
                ph["desyncs"] = int(dm[-1])
            summary[name]["phases"][tag] = ph
    (out / "report.json").write_text(json.dumps(summary, indent=1))
    for tag in ("p1", "p2"):
        print("\n%s: console  fps(med/min)  down B/s(med/max)  up B/s  delay(range,end)  stalls  rx errors  go-backs  "
              "round trip  hook" % tag)
        for name, s in summary.items():
            ph = s["phases"].get(tag)
            if not ph:
                continue
            print("  %-6s %3s/%-3s  %5s/%-5s  %4s  %6s,%-3s %6d %6d %6d  %8s  %s%s" % (
                name, ph["fps_med"], ph["fps_min"], ph["down_med"], ph["down_max"], ph["up_med"], ph["delay"],
                ph["delay_end"], ph["stalls"], ph["rx"], ph["gobacks"], ph["rtt"], ph["hook"],
                "  desyncs %d" % ph["desyncs"] if "desyncs" in ph else ""))
    print("\ndigests:", json.dumps({n: s["digest"] for n, s in summary.items()}))
    print("rig UART overruns (dlink's own count):", json.dumps({n: s["uart_overruns"] for n, s in summary.items()
                                                                if s["uart_overruns"] is not None}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("run", "report", "stop"))
    ap.add_argument("out")
    ap.add_argument("--media", default="/tmp/sbonline-wh4")
    ap.add_argument("--sats", type=int, default=3)
    ap.add_argument("--macs", type=int, default=1)
    ap.add_argument("--bots", type=int, default=5)
    ap.add_argument("--line", default="14400,15")
    ap.add_argument("--line2", default="14400,60")
    ap.add_argument("--mixed", default="")
    ap.add_argument("--secs", type=float, default=600)
    ap.add_argument("--secs2", type=float, default=0)
    ap.add_argument("--no-mister", action="store_true")
    ap.add_argument("--pads", default="busy", choices=("busy", "play"), help="every pad in battle (play: bot_pad)")
    ap.add_argument("--fifo-hold", action="store_true", help="Beetle consoles without the modem's DTE (dlink --fifo-hold)")
    ap.add_argument("--helper", help="the sbhelper every Mac seat runs (default this checkout's)")
    ap.add_argument("--keep", action="store_true", help="leave everything running at the end")
    ap.add_argument("--sid")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "report":
        report(a.out, a.sid)
    else:
        stop(a.out)


if __name__ == "__main__":
    main()
