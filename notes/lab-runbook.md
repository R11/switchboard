# Lab mode rehearsal: R11's Mac Beetle and MiSTer

The #20 plan, S0 to S8, run on R11's side (#20, 00:24Z): console **A** is the Mac's Beetle on Aether's front (a
Satiator card folder), console **B** the MiSTer on switchboard's own front (no Satiator: its helper loads every disc by
reloading the core). Both helpers use a local `rig/fakemm` on the Mac's LAN address, so nothing crosses the NAT. A is
the lab host: it picks the session and decides S5's adaptive delay.

Run every block as given, on the machine its heading names. Only the first block needs your values.

## 0. Your values (Mac shell; every later Mac block uses them)

```sh
export MAC_LAN=192.168.1.20          # the Mac's address on the home network
export MISTER=192.168.1.30           # the MiSTer's address
export MAC_NAME=R11MAC               # console A's player name (sbemu.ini's name)
export MISTER_NAME=R11MISTER         # console B's player name (the MiSTer's netlink_player.txt)
export SBEMU="python3 $HOME/src/switchboard/emu/sbemu.py --config $HOME/sbemu/sbemu.ini"   # your sbemu and its ini
export SBEMU_DATA="$HOME/sbemu/sbemu-data"   # sbemu.ini's data folder (default: sbemu-data beside it)
export SD="$HOME/sbemu/sd"           # the SD folder sbemu.ini names (Aether's card)
export LAB="$HOME/sblab"
```

## 1. The branch, the plan file, and the discs (Mac)

```sh
mkdir -p "$LAB" && cd "$LAB"
git clone -b aether-lab-mode https://github.com/R11/switchboard switchboard 2>/dev/null || git -C switchboard pull --ff-only
git -C switchboard log -1 --format='%h %s'
```

Post that commit with the results. Both helpers must run this same `sbhelper.py` (the S0 gate compares their md5s).

The plan file: the full S0-S8. S5 is 10 seats, then 4, each with the delay adaptive, fixed 12 and fixed 15.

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
 "S4 FIFO x1", "S4 FIFO x2", "S4 DECODE", "S4 XOR", "S4 FIFO x1 irq off", "S4 DECODE irq off", "S4 XOR irq off",
 "S5 10 seats adaptive", "S5 10 seats fixed 12", "S5 10 seats fixed 15",
 "S5 4 seats adaptive", "S5 4 seats fixed 12", "S5 4 seats fixed 15",
 "S6 EXIT to SBWH4", "S7 EXIT to SBBOMB",
 "S8 dial default", "S8 A/A line", "S8 END"]
EOF
python3 -c "import json; print(len(json.load(open('$LAB/plan.json'))), 'steps')"     # 50 steps
```

The steps run in the plan's own order whatever the file's (S2's setups shuffled by the session). S6 and S7 run only
if their recordings are there (`$LAB/recordings/SBWH4.lsrec` and `SBBOMB.lsrec` on the Mac, the lab host): with none,
both helpers skip them and the plan goes on to S8.

**Camera-test points** (240 fps, press to reaction; the hardware session, not this emulator rehearsal): during each of
the six S5 steps, and after S8 the classic XBAND 1-on-1 baseline (unscripted).

**The discs:** the ones pinned in the branch's `games.json` (its `switchboard` version and commit). We post the pin and
the card files on #20; the S0 gate stops on any other build and says which.
- **A (Aether card, `$SD`):** `/aether/ONLINE.MAN` and `/AetherOnlineGames/SBLINK`, `SBWH4`, `SBBOMB` as posted.
- **B (MiSTer):** the switchboard-front discs in `/media/fat/games/Saturn/online/` (one folder each: `SBLINK`,
  `SBWH4`, `SBBOMB`). With no Satiator, B's helper finds them by match id and hashes their Track 01s at S0.

## 2. The matchmaker stand-in (Mac, its own terminal; leave it running)

```sh
cd "$LAB/switchboard" && /usr/bin/python3 rig/fakemm.py --host "$MAC_LAN" 2>&1 | tee "$LAB/fakemm.log"
```

## 3. Helper A, lab mode on (Mac)

```sh
mkdir -p "$LAB/A" "$LAB/recordings" "$LAB/traces"
$SBEMU stop
$SBEMU setup --helper "$LAB/switchboard/helper/sbhelper.py" --helper-args="--matchmaker http://$MAC_LAN:8779/match_service.php --stun $MAC_LAN:8778 --lab --lab-role A --lab-peer $MISTER_NAME --lab-dir $LAB/A --lab-plan $LAB/plan.json --lab-traces $LAB/traces --lab-recordings $LAB/recordings --lab-ctl $LAB/A/ctl.json --lab-capture off"
$SBEMU run
```

`setup` keeps every other value in your `sbemu.ini`. Put it back after the run with the helper and helper args you use
now (`grep helper` on your sbemu.ini before this block shows them).

## 4. Helper B, lab mode on (Mac, copying to the MiSTer)

```sh
ssh root@$MISTER "mkdir -p /media/fat/Scripts/.netlink/lab/out /media/fat/Scripts/.netlink/lab/traces"
scp -r "$LAB/switchboard/helper" "$LAB/switchboard/games.json" "$LAB/plan.json" root@$MISTER:/media/fat/Scripts/.netlink/lab/
ssh root@$MISTER "cp /media/fat/Scripts/.netlink/netlink.ini /media/fat/Scripts/.netlink/netlink.ini.before-lab"
ssh root@$MISTER "python3 - /media/fat/Scripts/.netlink/netlink.ini '/media/fat/Scripts/.netlink/lab/helper/sbhelper.py' '--matchmaker http://$MAC_LAN:8779/match_service.php --stun $MAC_LAN:8778 --lab --lab-role B --lab-peer $MAC_NAME --lab-dir /media/fat/Scripts/.netlink/lab/out --lab-plan /media/fat/Scripts/.netlink/lab/plan.json --lab-traces /media/fat/Scripts/.netlink/lab/traces --lab-ctl /media/fat/Scripts/.netlink/lab/out/ctl.json --lab-capture off'" <<'EOF'
import re, sys
path, helper, args = sys.argv[1:4]
lines, sec, seen = open(path).read().split("\n"), None, set()
for i, l in enumerate(lines):
    m = re.match(r"\s*\[(.+)\]", l)
    if m:
        sec = m.group(1).strip()
    elif sec == "helper" and re.match(r"\s*(path|args)\s*=", l):
        k = l.split("=")[0].strip()
        lines[i] = "%s = %s" % (k, helper if k == "path" else args)
        seen.add(k)
if seen != {"path", "args"}:
    sys.exit("netlink.ini: [helper] has no %s line; nothing changed" % " or ".join(sorted({"path", "args"} - seen)))
open(path, "w").write("\n".join(lines))
print("netlink.ini [helper] set")
EOF
ssh root@$MISTER "grep -A4 '^\[helper\]' /media/fat/Scripts/.netlink/netlink.ini; reboot"
```

The daemon reads `netlink.ini` when it starts, so the MiSTer reboots. Wait until it is back (its page at
`http://$MISTER:7926/` answers), then:

```sh
ssh root@$MISTER "ps | grep '[s]bhelper.py'"          # the lab helper: its args include --lab --lab-role B
```

At start B's helper hashes the three discs' Track 01s in the background (SBBOMB's is 143 MB; about a minute on the
MiSTer's SD card). If B reaches S0 first, its IDENT waits for that, then goes on.

## 5. Start the session

1. **A:** in Aether, Online, start **SBLINK** (the link test). It dials its helper.
2. **B:** on the MiSTer, OSD > Saturn NetLink core > Load CD > `online/SBLINK/SBLINK.cue`.

A waits for B before S0 (its events say `waiting_for_peer`). Each screen then shows `LAB session …` and the step
running. Leave both alone until the summary screen (S8 END): about 70 minutes, plus retries at the end. Button B on
either pad aborts the running step; nothing else on the pads is needed.

Progress (Mac):

```sh
tail -f "$LAB"/A/S*/events.jsonl | grep --line-buffered -E '"ev": "(step_over|session_end|stop)"'
```

## 6. What lands where

| What | A (Mac) | B (MiSTer) |
|---|---|---|
| lab logs (events, results, check, seats, stamps, probes, gate.json, summary.json, traces) | `$LAB/A/S<session>/` | `/media/fat/Scripts/.netlink/lab/out/S<session>/` |
| the disc's SD record | `$SD/aether/LAB/S<session>.LAB` | none (no Satiator: the helper's logs are the record) |
| helper log | `$(cat "$SBEMU_DATA/current.txt")/mac/sbhelper.log` | `/media/fat/Scripts/.netlink/netlink.log` |
| S5 line traces | `$LAB/traces/` | `/media/fat/Scripts/.netlink/lab/traces/` |

## 7. Bundle and post (Mac, after the summary screen)

```sh
cd "$LAB/switchboard/helper"
python3 lab_bundle.py --lab-dir "$LAB/A" --no-journal --helper-log "$(cat "$SBEMU_DATA/current.txt")/mac/sbhelper.log" --out "$LAB/lab-A.tar.gz"
ssh root@$MISTER "cd /media/fat/Scripts/.netlink/lab/helper && python3 lab_bundle.py --lab-dir /media/fat/Scripts/.netlink/lab/out --no-journal --helper-log /media/fat/Scripts/.netlink/netlink.log --out /media/fat/Scripts/.netlink/lab/lab-B.tar.gz"
scp root@$MISTER:/media/fat/Scripts/.netlink/lab/lab-B.tar.gz "$LAB/"
cp "$SD"/aether/LAB/S*.LAB "$LAB/"
ls -l "$LAB"/lab-*.tar.gz "$LAB"/S*.LAB "$LAB/fakemm.log"
```

Post on #20, unchanged: `lab-A.tar.gz`, `lab-B.tar.gz`, the `S*.LAB` file(s), `fakemm.log`, and the commit from
block 1 (drag the files into a comment). We analyse from there.

## 8. Put things back

```sh
ssh root@$MISTER "cp /media/fat/Scripts/.netlink/netlink.ini.before-lab /media/fat/Scripts/.netlink/netlink.ini && reboot"
$SBEMU stop
```

Then `$SBEMU setup --helper … --helper-args="…"` with the values you had, and stop `fakemm` (Ctrl-C in its terminal).
