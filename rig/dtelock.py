#!/usr/bin/env python3
"""dtelock.py: a disc re-attaching to a call locked at one UART divisor, in the Mac Beetle rig (emu/dlink.py).

  dtelock.py build OUT [GAME SRC.cue]  SBLB4 in OUT: the lobby disc with its own dial at divisor 4 (a copy of the tree);
                                       GAME: also OUT/g4/online/GAME, that game's disc whose switchboard dials at 4
  dtelock.py run OUT CASE [CASE...]    CASE: lock{4,8}-{hint4,hint8,nosd,nosat}

DTE_SELF=PATH (with {lock} in it): one disc, built to dial at the lock, is reset onto its own call (Beetle boots a game
disc swapped in after a reset as an audio CD, so switchboard.bin's re-attach is run this way).
Each case boots an m3u of [the dialler, build/SBLOBBY]: SBLB4 (lock4) or build/SBLOBBY (lock8) dials the helper, then
disc 1 is put in and the console reset with the call held (dlink --drop-on-boot --keep-on-reset). The fake Satiator's SD
holds aether/ONLINE.INI with dte=4 or dte=8 (hint4, hint8), no file (nosd), or there is no Satiator (nosat). Read back:
the helper's "dte:" lines (the SBDTE line after each HELLO) and dlink's "B garbled" lines (bytes sent at a divisor other
than the call's). Ports: control 7791, helper 20041, its UDP 20042, LAN 20043, web 20044.
RIG (env): a beetle-modem kit with the fake Satiator (default rig-main); NLB: the daemon's bridge (default
Saturn_NetLink main). Exit 0 when every case meets its expectation."""
import json, os, re, shutil, socket, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
NETLINK = Path("/Users/r11/Projects/retro/mister/cores/Saturn_NetLink")
RIG = Path(os.environ.get("RIG", str(NETLINK / ".claude/worktrees/rig-main/netlink/beetle-modem")))
NLB = Path(os.environ.get("NLB", str(NETLINK / "netlink/bridge")))
LIBS = Path(os.environ.get("SATURN_LIBS", "/Users/r11/Projects/retro/saturn/libs"))
CTL = 7791
DIAL = "    g_dte.div = SB_DTE_DEFAULT;\n    g_dte.tries = 0;\n    if (!link_init(SATURN_IO_MODE_DIAL"
DIAL_SB = "    cfg.advanced.fixed_baud_divisor = g_dte.div = SB_DTE_DEFAULT;\n    cfg.advanced.clock_ms = dial_clock;"
# (lock, sd) -> the re-attach's SBDTE (div, source, try); None: the disc hangs up at 4, then dials (the daemon standing in
# for the DreamPi takes that +++ as its own escape, so the far end never frees its line here)
EXPECT = {("4", "hint4"): ("4", "file", "1"), ("8", "hint8"): ("8", "file", "1"), ("8", "hint4"): ("8", "file", "2"),
          ("8", "nosat"): ("8", "no Satiator", "1"), ("8", "nosd"): ("8", "no file", "1"),
          ("4", "nosat"): None, ("4", "hint8"): None}


def build(out, game=None, game_cue=None):
    out = Path(out).resolve()
    tree = out / "tree"
    shutil.rmtree(tree, ignore_errors=True)
    shutil.copytree(SWB, tree, ignore=shutil.ignore_patterns(".git", "build", ".claude", "__pycache__"))
    src = (tree / "lobby/main.c").read_text()
    if src.count(DIAL) != 1:
        sys.exit("dtelock: the lobby's dial is not where this expects it")
    (tree / "lobby/main.c").write_text(src.replace(DIAL, DIAL.replace("SB_DTE_DEFAULT", "4")))
    msrc = (tree / "main.c").read_text()
    if msrc.count(DIAL_SB) != 1:
        sys.exit("dtelock: the switchboard's dial is not where this expects it")
    (tree / "main.c").write_text(msrc.replace(DIAL_SB, DIAL_SB.replace("SB_DTE_DEFAULT", "4")))
    subprocess.check_call(["docker", "run", "--rm", "--platform", "linux/amd64", "-v", "%s:/workspace" % tree,
                           "-v", "%s:/libs:ro" % LIBS, "-w", "/workspace", "lobby-saturn-build:latest",
                           "make", "build/lobby.bin", "build/switchboard.bin", "LOBBY_VERSION=dte4"],
                          stdout=subprocess.DEVNULL)
    if game:
        subprocess.check_call([sys.executable, "-I", str(tree / "mkonline.py"), game, game_cue, str(out / "g4")],
                              env=dict(os.environ, SATURN_LIBS=str(LIBS)))
    subprocess.check_call([sys.executable, "-I", str(SWB / "lobby/mkdisc.py"), str(tree / "build/lobby.bin"),
                           str(out / "SBLB4"), "--name", "SBLB4"], env=dict(os.environ, SATURN_LIBS=str(LIBS)))
    print("built", out / "SBLB4")


def ctl(req, timeout=30):
    s = socket.create_connection(("127.0.0.1", CTL), timeout=timeout)
    s.sendall((json.dumps(req) + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = s.recv(65536)
        if not chunk:
            break
        buf += chunk
    s.close()
    return json.loads(buf or b"{}")


def lines(path, pat):
    try:
        return [ln for ln in Path(path).read_text(errors="replace").splitlines() if re.search(pat, ln)]
    except FileNotFoundError:
        return []


def wait_for(path, pat, n, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        got = lines(path, pat)
        if len(got) >= n:
            return got
        time.sleep(0.5)
    return lines(path, pat)


def run_case(out, case):
    lock, sd = re.fullmatch(r"lock([48])-(hint4|hint8|nosd|nosat)", case).groups()
    d = Path(out).resolve() / case
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    lobby = os.environ.get("DTE_LOBBY") or str(SWB / "build/SBLOBBY/SBLOBBY.cue")
    first = (Path(out).resolve() / "SBLB4/SBLB4.cue") if lock == "4" else lobby
    if os.environ.get("DTE_SELF"):          # one disc that dialled at the lock reboots onto its own call
        first = os.environ["DTE_SELF"].replace("{lock}", lock)
        (d / "discs.m3u").write_text("%s\n" % first)
    else:
        (d / "discs.m3u").write_text("%s\n%s\n" % (first, os.environ.get("DTE_DISC") or lobby))
    (d / "netlink.ini").write_text("[helper]\ncode = 7926\nport = 20041\npath = %s\nargs = --udp-port 20042 "
                                   "--lan-ports 20043-20043 --web-port 20044 --lobby-return off\n" %
                                   (SWB / "helper/sbhelper.py"))
    env = dict(os.environ, RIG=str(RIG), NLB=str(NLB), PYTHONDONTWRITEBYTECODE="1")
    env.pop("SS_SATIATOR_DIR", None)
    if sd != "nosat":
        card = d / "sd"
        (card / "aether").mkdir(parents=True)
        if sd != "nosd":
            (card / "aether/ONLINE.INI").write_text("at_start=0\npop_all=1\nret=0\ndte=%s\nmodem=0\nati=00000000\n"
                                                     % sd[-1])
        env["SS_SATIATOR_DIR"] = str(card)
    log = open(d / "stdout.log", "w")
    p = subprocess.Popen([str(RIG / ".venv/bin/python"), str(SWB / "emu/dlink.py"), str(d / "discs.m3u"), "--out",
                          str(d), "--control", str(CTL), "--ini", str(d / "netlink.ini"), "--drop-on-boot", "22",
                          "--keep-on-reset", "--line", "14400,60"], env=env, stdout=log, stderr=subprocess.STDOUT)
    helper_log, rig_log = d / "sbhelper.log", d / "rig.log"
    res = {"case": case}
    try:
        wait_for(helper_log, r"HELLO ver", 1, 120)
        dial = wait_for(helper_log, r"dte: div", 1, 3)
        res["dial"] = dial[0].split("dte: ", 1)[1] if dial else None
        time.sleep(3)
        n_hello, n_dte = len(lines(helper_log, r"HELLO ver")), len(lines(helper_log, r"dte: div"))
        swap = () if os.environ.get("DTE_SELF") else (dict(eject=True), dict(disc=1), dict(eject=False))
        for raw in swap + (dict(reset=True),):
            ctl({"raw": raw})
            ctl({"frames": 10})
        t0 = time.time()
        hellos = wait_for(helper_log, r"HELLO ver", n_hello + 1, 150)
        got = wait_for(helper_log, r"dte: div", n_dte + 1, 3) if len(hellos) > n_hello else []
        res["reattach"] = got[n_dte].split("dte: ", 1)[1] if len(got) > n_dte else None
        if len(hellos) > n_hello:     # the helper's log clock and ours are the same host's
            h = hellos[n_hello]
            t = time.mktime(time.strptime(h[:19], "%Y-%m-%d %H:%M:%S")) + int(h[20:23]) / 1000.0
            res["reset_to_hello_s"] = round(t - t0, 2)
        res["garbled"] = [ln.split("UART divisor", 1)[1] for ln in lines(rig_log, r"B garbled")]
        res["hangups"] = [ln[9:] for ln in lines(rig_log, r"call drops")]
        res["dials"] = len(lines(rig_log, r"the Saturn dials"))
    finally:
        try:
            ctl({"quit": True}, timeout=5)
        except OSError:
            pass
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
    want = EXPECT[(lock, sd)]
    m = re.match(r"div (\d+) \(([^)]*)\), (try (\d)|dialled here)", res.get("reattach") or "")
    if want is None:
        res["ok"] = any("+++ then 'ATH0'" in h for h in res["hangups"]) and res["dials"] > 0
    else:
        res["ok"] = bool(m) and (m.group(1), m.group(2), m.group(4)) == want
        if want[2] == "1":
            res["ok"] = res["ok"] and not res["garbled"]
    print(json.dumps(res, indent=1), flush=True)
    return res["ok"]


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "build":
        build(*sys.argv[2:5])
        return 0
    if len(sys.argv) >= 4 and sys.argv[1] == "run":
        oks = [run_case(sys.argv[2], c) for c in sys.argv[3:]]
        print("%d of %d cases as expected" % (sum(oks), len(oks)))
        return 0 if all(oks) else 1
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
