# Lab mode rehearsal: R11's Mac Beetle and MiSTer

The #20 plan, S0 to S8, run on R11's side (#20, 00:24Z): console **A** is the Mac's Beetle on Aether's front (a
Satiator card folder), console **B** the MiSTer on switchboard's own front (no Satiator: its helper loads every disc by
reloading the core). Both helpers use a local `rig/fakemm` on the Mac's LAN address, so nothing crosses the NAT. A is
the lab host: it picks the session and decides S5's adaptive delay.

Run every block as given, on the machine its heading names. Only the first block needs your values. S6 and S7 need
recordings made first (block 9).

## 0. Your values (Mac shell; every later Mac block uses them)

```sh
export MAC_LAN=192.168.1.20          # the Mac's address on the home network
export MISTER=192.168.1.30           # the MiSTer's address
export MAC_NAME=R11MAC               # console A's player name (sbemu.ini's name)
export MISTER_NAME=R11MISTER         # console B's player name (the MiSTer's netlink_player.txt)
export LAB="$HOME/sblab"
export SBEMU="python3 $LAB/switchboard-main/emu/sbemu.py --config $HOME/sbemu/sbemu.ini"   # sbemu (block 1) and your ini
export SBEMU_DATA="$HOME/sbemu/sbemu-data"   # sbemu.ini's data folder (default: sbemu-data beside it)
export SD="$HOME/sbemu/sd"           # the SD folder sbemu.ini names (Aether's card)
```

## 1. The branch, sbemu, the plan file, and the discs (Mac)

```sh
mkdir -p "$LAB" && cd "$LAB"
git clone -b aether-lab-mode https://github.com/R11/switchboard switchboard 2>/dev/null || git -C switchboard pull --ff-only
git -C switchboard log -1 --format='%h %s'
# emu/sbemu.py is on switchboard's main (since #15), not on this branch: a second checkout of main for it
git clone -b main https://github.com/R11/switchboard switchboard-main 2>/dev/null || git -C switchboard-main pull --ff-only
$SBEMU --help >/dev/null && echo "sbemu ok"
```

Post the `aether-lab-mode` commit with the results. Both helpers must run this same `sbhelper.py` (the S0 gate compares
their md5s).

The plan file: the full S0-S8. S4 has the long pause (S4 HOLD x1 and x2: 16 to 60 B a field, 3 s with nothing read,
then 8 s draining). S5 is 10 seats, then 4, each with the delay adaptive, fixed 12 and fixed 15, then the input stress
(both consoles, 2 seats, lockstep at fixed delay 8, 80 s; each level judged alone). The END screen shows the measurements on both TVs.

```sh
cat > "$LAB/plan.json" <<'EOF'
["S0 IDENT", "S0 modem probe",
 "S1 dial default", "S1 A/A line",
 "S2 dial default #1", "S2 line default #1", "S2 dial default #2", "S2 line default #2",
 "S2 dial ec_off #1", "S2 line ec_off #1", "S2 dial ec_off #2", "S2 line ec_off #2",
 "S2 dial comp_off #1", "S2 line comp_off #1", "S2 dial comp_off #2", "S2 line comp_off #2",
 "S2 dial ec_comp_off #1", "S2 line ec_comp_off #1", "S2 dial ec_comp_off #2", "S2 line ec_comp_off #2",
 "S2 dial v14 #1", "S2 line v14 #1", "S2 dial v14 #2", "S2 line v14 #2",
 "S2 dial v32b #1", "S2 line v32b #1", "S2 dial v32b #2", "S2 line v32b #2",
 "S2 dial default_raw #1", "S2 line default_raw #1",
 "S3 dial default", "S3 A/A line",
 "S4 FIFO x1", "S4 FIFO x2", "S4 HOLD x1", "S4 HOLD x2", "S4 DECODE", "S4 XOR",
 "S4 FIFO x1 irq off", "S4 DECODE irq off", "S4 XOR irq off",
 "S5 10 seats adaptive", "S5 10 seats fixed 12", "S5 10 seats fixed 15",
 "S5 4 seats adaptive", "S5 4 seats fixed 12", "S5 4 seats fixed 15", "S5 input stress",
 "S6 EXIT to SBWH4", "S7 EXIT to SBBOMB",
 "S8 dial default", "S8 A/A line", "S8 END"]
EOF
python3 -c "import json; print(len(json.load(open('$LAB/plan.json'))), 'steps')"     # 53 steps
```

The steps run in the plan's own order whatever the file's (S2's setups shuffled by the session). S6 and S7 run only
if their recordings are there (`$LAB/recordings/SBWH4.lsrec` and `SBBOMB.lsrec` on the Mac, the lab host): with none,
both helpers skip them and the plan goes on to S8. A recording too long for its step's budget is refused before the
EXIT, on both consoles, and says so (block 9 makes ones that fit).

**Camera-test points** (240 fps, press to reaction; the hardware session, not this emulator rehearsal): during each of
the six S5 steps, and after S8 the classic XBAND 1-on-1 baseline (unscripted).

**The discs:** the ones pinned in the branch's `games.json` (its `switchboard` version and commit): main 2212266's game
discs as they are (SBWH4 `32EDF8AD`, SBBOMB `20EB4DDD`, every other disc main's own), and SBLINK rebuilt with lab mode
at the pinned commit (version `261204`; the same bytes on both fronts). The game discs are main's build, not this
branch's: lab mode's `nlc.c` and `satcmd.c` changes make this branch's `build/switchboard.bin` differ from main's
(`c007e779` against `0899ab95`), so game discs rebuilt from the pin's commit do not give the pin's md5s; take them
from main 2212266's build (Aether's sbdiscs tooling reproduces it). We post the pin and the card files on #20. The S0 gate checks the discs the plan uses (SBLINK, SBWH4, SBBOMB) and stops on any other
build of those; any other disc in the card's manifest or B's online folders that differs from the pin is only noted
in `gate.json`.
- **A (Aether card, `$SD`):** `/aether/ONLINE.MAN` and `/AetherOnlineGames/SBLINK`, `SBWH4`, `SBBOMB` as posted.
- **B (MiSTer):** the switchboard-front discs in its online folder (one folder each: `SBLINK`, `SBWH4`, `SBBOMB`).
  With no Satiator, B's helper finds them by match id and hashes those three Track 01s (no others) at start.

## 2. The matchmaker stand-in (Mac, its own terminal; leave it running)

```sh
cd "$LAB/switchboard" && /usr/bin/python3 rig/fakemm.py --host "$MAC_LAN" 2>&1 | tee "$LAB/fakemm.log"
```

## 3. Helper A, lab mode on (Mac)

```sh
mkdir -p "$LAB/A" "$LAB/recordings" "$LAB/traces"
$SBEMU stop
$SBEMU setup --helper "$LAB/switchboard/helper/sbhelper.py" --helper-args="--matchmaker http://$MAC_LAN:8779/match_service.php --stun $MAC_LAN:8778 --lab --lab-role A --lab-peer $MISTER_NAME --lab-dir $LAB/A --lab-keep $LAB/A --lab-plan $LAB/plan.json --lab-traces $LAB/traces --lab-recordings $LAB/recordings --lab-ctl $LAB/A/ctl.json --lab-capture off"
$SBEMU run
```

`setup` changes only `helper` and `helper_args` in your `sbemu.ini`. Put them back after the run with the values you
use now (`grep helper` on your sbemu.ini before this block shows them). `$LAB` must have no spaces (block 4 says why).

## 4. Helper B, lab mode on (Mac, copying to the MiSTer)

The MiSTer mounts its SD card `sync`: B writes its lab files on `/tmp` (tmpfs) as it runs, and END copies them to the
SD card (`--lab-keep`). The NetLink daemon splits `[helper] args` with Python's `str.split()`, not like a shell: no
quotes, and no spaces in any path. A `netlink.ini` with no `args` (or `path`) line under `[helper]` gets one.

```sh
ssh root@$MISTER "mkdir -p /media/fat/Scripts/.netlink/lab/out"
scp -r "$LAB/switchboard/helper" "$LAB/switchboard/games.json" "$LAB/plan.json" root@$MISTER:/media/fat/Scripts/.netlink/lab/
ssh root@$MISTER "python3 -m compileall -q /media/fat/Scripts/.netlink/lab/helper"   # a shorter helper start (below)
ssh root@$MISTER "cp /media/fat/Scripts/.netlink/netlink.ini /media/fat/Scripts/.netlink/netlink.ini.before-lab"
ssh root@$MISTER "python3 - /media/fat/Scripts/.netlink/netlink.ini '/media/fat/Scripts/.netlink/lab/helper/sbhelper.py' '--matchmaker http://$MAC_LAN:8779/match_service.php --stun $MAC_LAN:8778 --lab --lab-role B --lab-peer $MAC_NAME --lab-dir /tmp/sblab/out --lab-keep /media/fat/Scripts/.netlink/lab/out --lab-plan /media/fat/Scripts/.netlink/lab/plan.json --lab-traces /tmp/sblab/traces --lab-ctl /tmp/sblab/ctl.json --lab-capture off'" <<'EOF'
import re, sys
path, helper, args = sys.argv[1:4]
want = {"path": helper, "args": args}
lines, sec, seen, head = open(path).read().split("\n"), None, set(), None
for i, l in enumerate(lines):
    m = re.match(r"\s*\[(.+)\]", l)
    if m:
        sec = m.group(1).strip()
        if sec == "helper":
            head = i
    elif sec == "helper" and re.match(r"\s*(path|args)\s*=", l):
        k = l.split("=")[0].strip()
        lines[i] = "%s = %s" % (k, want[k])
        seen.add(k)
if head is None:
    lines += ["[helper]"]
    head = len(lines) - 1
lines[head + 1:head + 1] = ["%s = %s" % (k, want[k]) for k in ("path", "args") if k not in seen]
open(path, "w").write("\n".join(lines))
print("netlink.ini [helper] set")
EOF
ssh root@$MISTER "grep -A4 '^\[helper\]' /media/fat/Scripts/.netlink/netlink.ini"
```

The daemon reads `netlink.ini` when it starts the helper: reload the Saturn NetLink core from the OSD (or reboot the
MiSTer), then wait for the lab helper to listen before any disc dials:

```sh
ssh root@$MISTER 'for i in $(seq 90); do p=$(ps | grep "[s]bhelper.py.*--lab-role B" | awk "{print \$1}" | head -1); [ -n "$p" ] && grep -q "listening on .* pid $p;" /media/fat/Scripts/.netlink/sbhelper.log && echo "B listening, pid $p" && break; sleep 1; done'
```

**Do not load a disc until that prints.** The helper takes a while to start on the MiSTer (R11's rerun, #20 11:32Z: 7
to 22 s from the old helper's last line to the new one's first in `sbhelper.log`), and until it listens the daemon
refuses the disc's dial (`Connection refused` in `netlink.log`); linktest then sits at its dial error. The
`compileall` above saves the helper compiling itself at each start. If a dial was refused, load SBLINK again once the
line above has printed.

At start B's helper hashes the three discs' Track 01s in the background (SBBOMB's is 143 MB; about a minute on the
MiSTer's SD card). If B reaches S0 first, its IDENT waits for that, then goes on.

## 5. Start the session

1. **A:** in Aether, Online, start **SBLINK** (the link test). It dials its helper.
2. **B:** once block 4's wait printed "B listening", on the MiSTer, OSD > Saturn NetLink core > Load CD >
   `online/SBLINK/SBLINK.cue`.

A waits for B before S0 (its events say `waiting_for_peer`). Each screen then shows `LAB session …` and the step
running. Leave both alone until the summary screen (S8 END): about 75 minutes, plus retries at the end. Button B on
either pad aborts the running step; nothing else on the pads is needed.

Progress (Mac; the lab log is written at each step's end, so a running step shows when it is over):

```sh
tail -f "$LAB"/A/S*/events.jsonl | grep --line-buffered -E '"ev": "(step_over|session_end|stop)"'
```

## 6. What lands where

| What | A (Mac) | B (MiSTer) |
|---|---|---|
| lab logs (events, results, check, seats, stamps, probes, gate.json, summary.json) | `$LAB/A/S<session>/` | `/tmp/sblab/out/S<session>/` while it runs; END copies it to `/media/fat/Scripts/.netlink/lab/out/S<session>/` |
| the disc's SD record | `$SD/aether/LAB/S<session>.LAB` | none (no Satiator: the helper's logs are the record) |
| helper log | `$(cat "$SBEMU_DATA/current.txt")/mac/sbhelper.log` | `/media/fat/Scripts/.netlink/sbhelper.log` (the daemon's own is `netlink.log` beside it) |
| S5 line traces | `$LAB/traces/` | `/tmp/sblab/traces/` |

## 7. Bundle and post (Mac, after the summary screen)

```sh
cd "$LAB/switchboard/helper"
python3 lab_bundle.py --lab-dir "$LAB/A" --no-journal --helper-log "$(cat "$SBEMU_DATA/current.txt")/mac/sbhelper.log" --out "$LAB/lab-A.tar.gz"
ssh root@$MISTER "cd /media/fat/Scripts/.netlink/lab/helper && python3 lab_bundle.py --lab-dir /tmp/sblab/out --no-journal --helper-log /media/fat/Scripts/.netlink/sbhelper.log --netlink-log /media/fat/Scripts/.netlink/netlink.log --out /tmp/sblab/lab-B.tar.gz && cp /tmp/sblab/lab-B.tar.gz /media/fat/Scripts/.netlink/lab/"
scp root@$MISTER:/media/fat/Scripts/.netlink/lab/lab-B.tar.gz "$LAB/"
cp "$SD"/aether/LAB/S*.LAB "$LAB/"
ls -l "$LAB"/lab-*.tar.gz "$LAB"/S*.LAB "$LAB/fakemm.log"
```

If the MiSTer rebooted since the run, `/tmp` is gone: bundle the copy END made instead
(`--lab-dir /media/fat/Scripts/.netlink/lab/out`).

Post on #20, unchanged: `lab-A.tar.gz`, `lab-B.tar.gz`, the `S*.LAB` file(s), `fakemm.log`, and the commit from
block 1 (drag the files into a comment). We analyse from there.

## 8. Put things back

```sh
ssh root@$MISTER "cp /media/fat/Scripts/.netlink/netlink.ini.before-lab /media/fat/Scripts/.netlink/netlink.ini"
$SBEMU stop
```

Reload the NetLink core (or reboot) on the MiSTer. Then `$SBEMU setup --helper … --helper-args="…"` with the values you
had, and stop `fakemm` (Ctrl-C in its terminal).

## 9. Recordings for S6 and S7 (before the run; Mac and MiSTer, lab mode off)

S6 replays `SBWH4.lsrec` to frame 5,960 within 480 s; S7 replays all of `SBBOMB.lsrec` within 360 s. The lab host
refuses a recording that cannot play within its step's budget at 36 fps plus 60 s for the loads, so S7 takes a short
one: **one round of 1:00**, about 6,000 frames with the menus (at most 10,800). A full match (34,506 or 50,213 frames)
does not fit.

**This pin's recordings are R11's** (#20, 2026-12-07 23:22Z), made on main 2212266's discs, each replayed twice
identically with its seed: gist `0aa4309098d9734f8404701d6b00d181`, SBWH4 `32EDF8AD` (session 2C0E884B, seed
D36A68CB, 7,950 bundles) and SBBOMB `20EB4DDD` (session 01212FB9, seed 00D6A7EB, 9,127 bundles). On the lab host:

```sh
for f in SBWH4 SBBOMB; do
  gh api gists/0aa4309098d9734f8404701d6b00d181 --jq ".files[\"$f.lsrec\"].content" > "$LAB/recordings/$f.lsrec"
done
head -2 "$LAB/recordings/SBWH4.lsrec" "$LAB/recordings/SBBOMB.lsrec"   # lsrec 1 seats 2 width 2/1, # seed D36A68CB/00D6A7EB
```

S6 and S7 are judged on the replay as well as the stop frame: the host relay's checks (state, fpf and fields at every
run; cd only counted, as main's LS_HINTS) and both helpers' bundle digests. Each helper publishes its game session
file only after the game disc's HELLO (one there at HELLO sends the disc back to its menu), as `rig/lsreplay.py` does.
The blocks below are how to make new ones.

Recordings made for the earlier pin (1142fd4: SBBOMB `885D2558`, SBWH4 `AF77040D`) are of other discs: make them
again. Recordings are made the way R11 made them for rehearsal 3: the two consoles of the lab (A the host, B the other seat),
each helper outside lab mode with a session file naming both players, A's session file also writing the lsrec. The
game's pads are yours or scripted presses (sbemu's pad on the Mac, `pad.py` on the MiSTer, as `rig/bomb10.py` does).

1. **Session files.** On the Mac (A, the host, seat 1) for SBBOMB (match id `20EB4DDD`, 1-byte pads); for SBWH4 use
   `32EDF8AD` and `"pad": 2`:

   ```sh
   cat > "$LAB/rec-session.json" <<EOF
   {"game": "20EB4DDD", "seats": ["$MAC_NAME", "$MISTER_NAME"], "delay": 4, "pad": 1, "mode": "fixed",
    "record": "$LAB/recordings/rec-SBBOMB-%08X.lsrec", "hashes": "$LAB/recordings/hash-A-SBBOMB-%08X.txt"}
   EOF
   python3 -c "import json; d = json.load(open('$LAB/rec-session.json')); d.pop('record'); d.pop('hashes'); print(json.dumps(d))" > "$LAB/rec-session-B.json"
   scp "$LAB/rec-session-B.json" root@$MISTER:/tmp/rec-session.json
   ```

2. **Helpers** (lab mode off): A with `--session $LAB/rec-session.json`, B with `--session /tmp/rec-session.json`, each
   beside the matchmaker arguments of blocks 3 and 4 and nothing else (B: the same `netlink.ini` edit with these args).
3. **Play.** Boot the game on both consoles (A: Aether, Online; B: Load CD `online/SBBOMB/SBBOMB.cue`). A's helper
   starts the session once both are in the game's switchboard. For S7: Battle, rules **1 battle, time 1:00**, and let
   one player win the round (a draw repeats it). For S6: play into the first speed-skiing event and past frame 5,960
   (100 s from the session's start).
4. **Stop** at the results screen: quit the game on both consoles (or stop A's helper). The lsrec in
   `$LAB/recordings/` is named by its session id; its first lines are `lsrec 1 seats 2 width W` and `# seed XXXXXXXX`,
   the game seed it played with (S6 and S7 replay with it: Winter Heat seeds its RNG with it).
5. **Install** it as the step's recording: `cp "$LAB/recordings/rec-SBBOMB-<session>.lsrec" "$LAB/recordings/SBBOMB.lsrec"`.

A recording made before `# seed` was written (rehearsal 3's) replays with another seed: Winter Heat is then another
game and its state hashes do not compare. Cut and seed one from its session id (the `%08X` in its name), here the
5-round SBBOMB match cut to its first 6,000 frames; `FRAMES` 0 keeps every frame:

```sh
python3 - "$LAB/switchboard/helper" "$LAB/recordings/rec-SBBOMB-F85DB34F.lsrec" "$LAB/recordings/SBBOMB.lsrec" F85DB34F 6000 <<'EOF'
import sys
sys.path.insert(0, sys.argv[1])
import sbhelper as sb
src, dst, sid, n = sys.argv[2], sys.argv[3], int(sys.argv[4], 16), int(sys.argv[5])
seats, width, rows = sb.ls_rec_load(src)
seed = sb.ls_rec_seed(src) or sb.ls_session_seed(sid)
w = sb.LsRecorder(dst, seats, width, seed=seed)
for f, r in enumerate(rows[:n] if n else rows):
    w.add(f, r)
w.close()
print("%s: %d frames, seed %08X" % (dst, len(rows[:n] if n else rows), seed))
EOF
```

**Replays are identical** when the bundle digests (the helper log's `bundles 0-N digest …`) and the state hashes at
every run both sent (the `hashes` files) equal the recording's. Both need the recording's seed; a replay with another
seed matches only on the digests.
