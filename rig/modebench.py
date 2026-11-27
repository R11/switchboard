#!/usr/bin/env python3
"""One input-delay-mode bench on the realsat rig: two Satiator-menu players on one line model, a room in the given delay
mode started from the host's companion page, play, a slow spell mid-session, more play; then the numbers.

  /usr/bin/python3 rig/modebench.py run OUT --game bomberman|diehard --mode adaptive|fixed|breaks --line 14400,15
                                    --spell-ms 150 [--menu CUE] [--media DIR] [--settle 100] [--spell 20] [--after 100]
  /usr/bin/python3 rig/modebench.py analyze OUT

Play: Bomberman goes to a battle with rig/bm8.py (seat 1's pad), then both bots change their pad every 10 frames
(directions, C drops a bomb); Die Hard plays as rig/dh2.py does (walk, punch, Start every 20 s). In every mode both
bots let go of every button for 2.5 s each 30 s (the same timeline everywhere), and console 1 taps B about once a second.
Presses entered: B's rising edges in console 1's held buttons (dlink's watch.log); handed: the B bit rising in the pads
the hook gives the game (Bomberman's logical pad 0x06006070, Die Hard's hook state); read: in the game's own pad block.
Runs: the hook's own run counter, watched every frame on both consoles, per wall second and per 60 emulated fields (the
emulator slows while a hook polls the UART in a wait, so a wait's rate lies between the two). Stalls: the hooks' counts
from the host's 10 s lines."""

import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# the kit with the fake Satiator, and rig/smpccore.sh's core (the DreamPi line sees NETLINKOFF), as SBDHL's bench
os.environ.setdefault("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/pad-back-to-room/"
                      "netlink/beetle-modem")
os.environ.setdefault("SIM_CORE", "/tmp/dhsmpc/mednafen_saturn_libretro.dylib")
import realsat as rs  # noqa: E402
from kit import kit  # noqa: E402

MENU = "/private/tmp/rhw/satmenu/tools/testdisc/build/menutest.cue"
MEDIA = "/tmp/macemu/online"
GAMES = {
    "bomberman": dict(disc="SBBOMB", title="BOMBERMAN", pad=("06006070", 2, 0, 0x01), runs=("06005D24", "06005FF8")),
    "diehard": dict(disc="SBDHL", title="DIE HARD ARCADE 2P", pad=("0609FCB8", 2, None, None), runs=("06002200", "06002300"),
                    handed=("06002200", 0xD0), step=("0609FC1C", 4)),
}
B_MASK = 1 << rs.BTN["B"]
PAUSE_EVERY, PAUSE_S = 30.0, 2.5


class Ctl:
    def __init__(self, n):
        self.s = socket.create_connection(("127.0.0.1", rs.PLAYERS[n]["ctl"]), timeout=300)
        self.f = self.s.makefile("rw")
        self.lock = threading.Lock()

    def __call__(self, **req):
        with self.lock:
            self.f.write(json.dumps(req) + "\n")
            self.f.flush()
            return json.loads(self.f.readline())


def say(out, *a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(Path(out) / "bench.log", "a") as f:
        f.write(line + "\n")


def until(fn, secs, what):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1)
    raise SystemExit("timed out: %s" % what)


def hlog(out, n):
    p = Path(out) / ("SAT%d" % n) / "mac" / "sbhelper.log"
    return p.read_text(errors="replace") if p.exists() else ""


def api(n, body=None):
    try:
        return rs.api(n, body) or {}
    except OSError:                     # the helper starts with the menu's first call
        return {}


def room_up(out, game, mode):
    def lobby():
        s1, s2 = api(1).get("state"), api(2).get("state")
        return s1 and s2 and any(p["name"] == "SAT2" and p.get("invite") for p in s1["players"])
    until(lobby, 240, "both players in the lobby")
    api(1, {"op": "create"})
    def gid():
        r = (api(1).get("state") or {}).get("room") or {}
        return next((g["id"] for g in r.get("games", []) if game["title"] in g["title"] and g["all"]), None)
    until(lambda: (api(1).get("state") or {}).get("room"), 20, "the room")
    rid = until(lambda: next((r["id"] for r in (api(2).get("state") or {}).get("rooms", [])), None), 30, "SAT2 sees it")
    assert api(2, {"op": "join", "room": rid})["ok"]
    gid = until(gid, 60, "the game everyone has")
    assert api(1, {"op": "game", "game": gid})["ok"]
    assert api(1, {"op": "delay", "mode": mode})["ok"], "the delay mode"
    until(lambda: (api(2).get("state") or {}).get("room"), 20, "SAT2 is in")
    until(lambda: api(2)["state"]["room"].get("delay_mode") == mode, 20, "SAT2 sees the mode")
    assert api(1, {"op": "start"})["ok"]
    until(lambda: "our Saturn said GO" in hlog(OUT, 1) and "our Saturn said GO" in hlog(OUT, 2), 240, "both in the game")


def bot(ctl, n, kind, stop, t0):
    rnd = random.Random(n)
    dirs = ["UP", "DOWN", "LEFT", "RIGHT"]
    k = 0
    start_next = time.time() + 2
    while not stop.is_set():
        t = time.time() - t0
        if t % PAUSE_EVERY < PAUSE_S:           # every pad still: the same for every mode
            ctl(frames=10)
            continue
        if n == 1 and k % 6 == 0:
            ctl(frames=8, buttons=[rs.BTN["B"]])
            ctl(frames=10)
            k += 1
            continue
        if kind == "bomberman":
            b = [rnd.choice(dirs)] + (["C"] if rnd.random() < 0.25 else ["A"] if rnd.random() < 0.1 else [])
            ctl(frames=10, buttons=[rs.BTN[x] for x in b])
        else:
            if time.time() >= start_next:      # as rig/dh2.py: the title, P2's join, a continue
                start_next = time.time() + 20
                btns = ["START"]
            else:
                d = ("RIGHT", "RIGHT", None, "LEFT", "DOWN", None, None, "UP")[(k // 3) % 8]
                btns = ([d] if d else []) + (["A"] if k % 3 == 0 else [])
            ctl(frames=8, buttons=[rs.BTN[x] for x in btns])
        k += 1


def find_runs(ctl, lo, hi):
    """The hook's run count: the aligned word in its state that went up by 15-70 a second (a hook's address moves
    with its build)."""
    def dump():
        r = ctl(raw=dict(peek=[["s", lo, int(hi, 16) - int(lo, 16)]]))
        return time.time(), bytes.fromhex(r["mem"]["s"])
    t0, a = dump()
    ctl(frames=120)
    t1, b = dump()
    for i in range(0, len(a) - 3, 4):
        x, y = int.from_bytes(a[i:i + 4], "big"), int.from_bytes(b[i:i + 4], "big")
        if 15 <= (y - x) / (t1 - t0) <= 70 and y < 1 << 24:
            return "%08X" % (int(lo, 16) + i)
    return None


def dh_prelude(ctls, secs):
    """Die Hard: Start every 4 s on both through the intro, the title and P2's join."""
    end = time.time() + secs
    while time.time() < end:
        for c in ctls:
            c(frames=6, buttons=[rs.BTN["START"]])
        for c in ctls:
            c(frames=60)
        for c in ctls:
            c(frames=6, buttons=[rs.BTN["A"]])
        for c in ctls:
            c(frames=120)


def run(out, game_name, mode, line, spell_ms, menu, media, settle, spell, after):
    global OUT
    OUT = out
    g = GAMES[game_name]
    rs.start(out, menu, media, 22, None, g["disc"], {1: line, 2: line}, None, 2)
    tl = dict(game=game_name, mode=mode, line=line, spell_ms=spell_ms)
    try:
        say(out, "started", game_name, mode, line)
        room_up(out, g, mode)
        tl["go"] = time.time()
        say(out, "both said GO")
        ctls = [Ctl(1), Ctl(2)]
        if game_name == "bomberman":
            k = kit()
            subprocess.run([str(k / ".venv/bin/python"), str(HERE / "bm8.py"), "--port", str(rs.PLAYERS[1]["ctl"]),
                            "--battle-shots", "1", "--tag", "bm", "--at-select",
                            "/usr/bin/python3 %s tap %s 2 A" % (HERE / "realsat.py", out)],
                           env=dict(os.environ, RIG=str(k)), check=False, stdout=open(Path(out) / "bm8.log", "w"),
                           stderr=subprocess.STDOUT)
            for i in range(8):                  # the lockstep runs slower than bm8's frame counts: pick, stage, go
                for c in ctls:
                    c(frames=6, buttons=[rs.BTN["A"]])
                ctls[0](frames=150, shot="bm-pre%d.png" % i)
        else:
            dh_prelude(ctls, 75)
            say(out, "fields per step after the prelude:", ctls[0](raw=dict(peek=[["x", "0609FC1C", 4]]))["mem"]["x"])
        tl["play"] = time.time()
        runs = find_runs(ctls[0], *g["runs"])
        tl["runs_at"] = runs
        say(out, "in play; the hook's run count at", runs)
        watch = [["pad", g["pad"][0], g["pad"][1]]] + ([["runs", runs, 4]] if runs else []) + \
            ([["hook", g["handed"][0], g["handed"][1]]] if g.get("handed") else []) + \
            ([["step", g["step"][0], g["step"][1]]] if g.get("step") else [])
        for c in ctls:
            c(watch=watch)
        stop = threading.Event()
        t0 = time.time()
        ts = [threading.Thread(target=bot, args=(c, i + 1, game_name, stop, t0), daemon=True) for i, c in enumerate(ctls)]
        [t.start() for t in ts]
        time.sleep(settle)
        bps = line.split(",")[0]
        tl["load_before"] = os.getloadavg()
        tl["spell_start"] = time.time()
        for n in (1, 2):
            rs.ctl(n, dict(line="%s,%d" % (bps, spell_ms)))
        say(out, "spell", "%s,%d" % (bps, spell_ms))
        time.sleep(spell)
        for n in (1, 2):
            rs.ctl(n, dict(line=line))
        tl["spell_end"] = time.time()
        tl["load_spell"] = os.getloadavg()
        say(out, "spell over")
        time.sleep(after)
        stop.set()
        [t.join(10) for t in ts]
        for c in ctls:
            c(frames=60)                        # the last presses reach both games
            c(watch=[])
        tl["end"] = time.time()
        for i, c in enumerate(ctls):
            c(frames=1, shot="end%d.png" % (i + 1))
    finally:
        (Path(out) / "timeline.json").write_text(json.dumps(tl, indent=1))
        rs.stop(out)
    analyze(out)


def ts_of(line):
    m = re.match(r"(\d+)-(\d+)-(\d+) (\d+):(\d+):(\d+),(\d+)", line)
    if not m:
        return None
    y, mo, d, h, mi, s, ms = map(int, m.groups())
    return time.mktime((y, mo, d, h, mi, s, 0, 0, -1)) + ms / 1000.0


def delays(text, mode):
    """[(t, delay in play)] from the host's log: each change made (in breaks mode, those at a break) and each 10 s line."""
    out = []
    for ln in text.splitlines():
        t = ts_of(ln)
        m = re.search(r"input delay (\d+) -> (\d+) frames (at|from) frame", ln)
        if t and m and (mode != "breaks" or "a break" in ln):
            out.append((t, int(m.group(2)), "change"))
        m = re.search(r"frames/s, .*?; frame (\d+), delay (\d+);", ln)
        if t and m:
            out.append((t, int(m.group(2)), "report"))
    return out


def watch_rows(path):
    rows = []
    cur = {}
    for ln in open(path):
        f = ln.split()
        if len(f) < 3:
            continue
        for c in f[3:]:
            k, _, v = c.partition("=")
            cur[k] = bytes.fromhex(v)
        rows.append((float(f[0]), int(f[1]), int(f[2], 16), dict(cur)))
    return rows


def presses(rows, off, mask, var="pad"):
    """(time, frame, the hook's run) where the B bit of var rises."""
    out, prev = [], False
    for t, fr, held, mem in rows:
        v = mem.get(var)
        on = bool(v and v[off] & mask)
        if on and not prev:
            out.append((t, fr, int.from_bytes(mem["runs"], "big") if "runs" in mem else None))
        prev = on
    return out


def runs_rate(rows, a, b, per_frame=False):
    """The hook's runs per wall second, or (per_frame) per 60 emulated fields: the host's load slows the emulator
    itself, which the second does not count."""
    sel = [(t, fr, int.from_bytes(m["runs"], "big")) for t, fr, held, m in rows if "runs" in m and a <= t <= b]
    if len(sel) < 2 or sel[-1][0] - sel[0][0] < 1:
        return None
    if per_frame:
        return 60.0 * (sel[-1][2] - sel[0][2]) / max(1, sel[-1][1] - sel[0][1])
    return (sel[-1][2] - sel[0][2]) / (sel[-1][0] - sel[0][0])


def speed(rows, a, b):
    """The game's speed against its own pace: fields its steps were meant to take (Die Hard's fields per step, else 1)
    over the fields the emulator ran; 1.0 is full speed, whatever the game's step rate."""
    want, prev, first, last = 0, None, None, None
    for t, fr, held, m in rows:
        if "runs" not in m or not a <= t <= b:
            continue
        r = int.from_bytes(m["runs"], "big")
        if prev is not None and r > prev:
            want += (r - prev) * max(1, int.from_bytes(m.get("step", b"\0\0\0\1"), "big") & 0xFF)
        prev = r
        first = fr if first is None else first
        last = fr
    return None if first is None or last == first else want / (last - first)


def emu_fps(rows, a, b):
    sel = [(t, fr) for t, fr, held, m in rows if a <= t <= b]
    return None if len(sel) < 2 else (sel[-1][1] - sel[0][1]) / (sel[-1][0] - sel[0][0])


def find_bit_both(rows1, rows2, var, want):
    """As find_bit, for a bit both consoles see rise the same number of times (the bundle's pad, not this console's)."""
    best = None
    size = max((len(m.get(var, b"")) for _, _, _, m in rows1[:50]), default=2)
    for off in range(size):
        for bit in range(8):
            a, b = len(presses(rows1, off, 1 << bit, var)), len(presses(rows2, off, 1 << bit, var))
            if a and a == b and (best is None or abs(a - want) < abs(best[2] - want)):
                best = (off, 1 << bit, a)
    return (best[0], best[1]) if best else (0, 0)


def find_bit(rows, var="pad", want=None):
    """(offset, mask) of the bit of var that rises once per B press (Die Hard's pad is the game's key config, the
    hook's handed pads sit in its state)."""
    entered = want if want is not None else \
        sum(1 for i in range(1, len(rows)) if rows[i][2] & B_MASK and not rows[i - 1][2] & B_MASK)
    best = None
    size = max((len(m.get(var, b"")) for _, _, _, m in rows[:50]), default=2)
    for off in range(size):
        for bit in range(8):
            n = len(presses(rows, off, 1 << bit, var))
            if best is None or abs(n - entered) < abs(best[2] - entered):
                best = (off, 1 << bit, n)
    return best[0], best[1]


def analyze(out):
    out = Path(out)
    tl = json.loads((out / "timeline.json").read_text())
    g = GAMES[tl["game"]]
    host = hlog(out, 1)
    seat = hlog(out, 2)
    res = dict(game=tl["game"], mode=tl["mode"], line=tl["line"], spell="%s,%d for %.0f s" % (
        tl["line"].split(",")[0], tl["spell_ms"], tl.get("spell_end", 0) - tl.get("spell_start", 0)))
    d = delays(host, tl["mode"])
    ss, se, end = tl.get("spell_start"), tl.get("spell_end"), tl.get("end")
    before = [x for x in d if x[0] <= ss]
    res["settled"] = before[-1][1] if before else None
    m = re.search(r"input delay fixed at (\d+) frames from frame (\d+) \(measured ([\d.]+) s\)", host)
    res["fixed_at"] = (int(m.group(1)), float(m.group(3))) if m else None
    during = [x[1] for x in d if ss <= x[0] <= se + 2]
    res["spell_delay"] = (min(during + [res["settled"]]), max(during + [res["settled"]])) if res["settled"] else None
    afterd = [x for x in d if se < x[0] <= end]
    res["end_delay"] = afterd[-1][1] if afterd else res["settled"]
    back = next((x[0] - se for x in afterd if x[1] == res["settled"] and x[0] > se + 2), None)
    res["back_after_s"] = None if back is None else round(back, 1)
    res["changes"] = [(round(x[0] - tl["go"], 1), x[1]) for x in d if x[2] == "change"]
    res["desyncs"] = [int(x) for x in re.findall(r"desyncs (\d+)", host)][-1:] or None
    dig = {}
    for n, text in ((1, host), (2, seat)):
        for a, b in re.findall(r"bundles 0-(\d+) digest ([0-9a-f]+)", text):
            dig.setdefault(int(a), {})[n] = b
    both = [k for k in dig if len(dig[k]) == 2]
    res["digests"] = dict(compared=len(both), equal=sum(1 for k in both if dig[k][1] == dig[k][2]),
                          last="0-%d %s" % (max(both), dig[max(both)][1]) if both else None)
    an = {}
    for n in (1, 2):
        p = out / ("SAT%d" % n) / "mac" / "watch.log"
        an[n] = watch_rows(p) if p.exists() else []
    if an[1] and an[2]:
        off, mask = (g["pad"][2], g["pad"][3]) if g["pad"][2] is not None else find_bit(an[1])
        rows1 = an[1]
        run_of = lambda i: int.from_bytes(rows1[i][3].get("runs", b"\0"), "big")
        entered = []                            # (time, frame, run at the press, run at its release)
        for i in range(1, len(rows1)):
            if rows1[i][2] & B_MASK and not rows1[i - 1][2] & B_MASK:
                j = next((k for k in range(i, len(rows1)) if not rows1[k][2] & B_MASK), len(rows1) - 1)
                entered.append((rows1[i][0], rows1[i][1], run_of(i), run_of(j)))
        read1, read2 = presses(an[1], off, mask), presses(an[2], off, mask)
        stepped = [e for e in entered if e[3] > e[2]]      # a step of the game came while it was held
        if g.get("handed") and any("hook" in m for _, _, _, m in an[1][:50]):
            ho, hm = find_bit_both(an[1], an[2], "hook", len(stepped))
            h1, h2 = presses(an[1], ho, hm, "hook"), presses(an[2], ho, hm, "hook")
            res["handed_to_the_game"] = dict(console1=len(h1), console2=len(h2), bit="hook+%d & %02X" % (ho, hm),
                                             same_runs_both=[x[2] for x in h1] == [x[2] for x in h2])
        res["presses"] = dict(entered=len(entered), held_through_a_step=len(stepped), read_console1=len(read1),
                              read_console2=len(read2), bit="pad+%d & %02X" % (off, mask),
                              same_runs_both=[x[2] for x in read1] == [x[2] for x in read2])

        def med(v):
            v = sorted(v)
            return v[len(v) // 2] if v else None
        phases = dict(before=(tl["play"] + 20, ss), spell=(ss + 2, se), after=(se + 30, end))
        res["runs_per_s"] = {k: [None if runs_rate(an[n], a, b) is None else round(runs_rate(an[n], a, b), 1)
                                 for n in (1, 2)] for k, (a, b) in phases.items()}
        res["runs_per_60_fields"] = {k: [None if runs_rate(an[n], a, b, True) is None else
                                         round(runs_rate(an[n], a, b, True), 1) for n in (1, 2)]
                                     for k, (a, b) in phases.items()}
        res["game_speed"] = {k: [None if speed(an[n], a, b) is None else round(speed(an[n], a, b), 2) for n in (1, 2)]
                             for k, (a, b) in phases.items()}
        res["emulator_fps"] = {k: [None if emu_fps(an[n], a, b) is None else round(emu_fps(an[n], a, b), 1)
                                   for n in (1, 2)] for k, (a, b) in phases.items()}
        res["press_to_read_runs_by_phase"] = {}
        for k, (a, b) in phases.items():
            v = []
            for t, fr, rr in read1:
                if not a <= t <= b or rr is None:
                    continue
                p = [e for e in entered if e[3] > e[2] and e[2] + 1 <= rr]
                if p:
                    v.append(rr - (p[-1][2] + 1))     # the first step that sampled the press
            res["press_to_read_runs_by_phase"][k] = (med(v), min(v) if v else None, max(v) if v else None, len(v))
        res["press_to_pad_by_phase"] = {}
        for k, (a, b) in phases.items():
            v = []
            j = 0
            for t, fr, _, _ in entered:
                if not a <= t <= b:
                    continue
                r = next((x for x in read1 if x[1] >= fr), None)
                if r and r[1] - fr <= 150:      # else the game took no input then (a load, a cut scene)
                    v.append(r[1] - fr)
            res["press_to_pad_by_phase"][k] = (med(v), min(v) if v else None, max(v) if v else None, len(v))
    st = []                                     # (time, stalls console 1, console 2): the hooks' own counts
    for ln in host.splitlines():
        m = re.search(r"seats 1:(\d+)/\d+/\d+ 2:(\d+)/\d+/\d+", ln)
        if m and ts_of(ln):
            st.append((ts_of(ln), int(m.group(1)), int(m.group(2))))

    def at(t):
        x = [v for v in st if v[0] <= t]
        return x[-1] if x else (t, 0, 0)
    if "play" in tl:
        res["stalls_by_phase"] = {k: [at(b)[1] - at(a)[1], at(b)[2] - at(a)[2]] for k, (a, b) in dict(
            before=(tl["play"] + 20, ss), spell=(ss, se + 10), after=(se + 30, end)).items()}
    (out / "result.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return res


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 2

    def opt(name, default=None):
        return a[a.index(name) + 1] if name in a else default
    if a[0] == "run":
        run(a[1], opt("--game"), opt("--mode", "adaptive"), opt("--line", "14400,15"), int(opt("--spell-ms", "150")),
            opt("--menu", MENU), opt("--media", MEDIA), float(opt("--settle", "100")), float(opt("--spell", "20")),
            float(opt("--after", "100")))
    elif a[0] == "analyze":
        analyze(a[1])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
