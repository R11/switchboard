# switchboard

Saturn online switchboard: connect once, see who you are connected to and what they are playing, and swap between XBAND/NetLink games without redialing. Runs on real Saturn (DreamPi) and MiSTer.

It replaces `XBAND/XBAND.BIN` on a copy of an XBAND game disc. It brings up the NetLink modem through saturn-io, dials or waits, agrees role, seed and player names with the peer, then hands the live call to the game and boots it the way XBAND OS does. On a MiSTer NetLink daemon that speaks AT*NL (`nlc.h`) the call is kept across disc changes. Without one, it falls back to the original Dial/Wait menu.

## Build

Needs Docker and the `lobby-saturn-build:latest` image (sh-elf gcc, no SGL, no Jo Engine), plus a saturn-libs checkout that has the XBAND-profile saturn-io. That code isn't on saturn-libs `main` yet; see `notes/saturn-io-dependencies.md`.

```sh
./build.sh                                   # -> build/switchboard.bin
SATURN_LIBS=/path/to/saturn-libs ./build.sh  # use a different checkout
```

`build.sh` mounts the checkout read-only at `/libs` and compiles `saturn-io/src/net.c` and `saturn-base/font_8x8.c` from it. The default is the saturn-libs worktree on `claude/front-door-menu`.

`build/switchboard.bin` is the image without its payload. It shows "NO PAYLOAD" if booted as is.

## Make a disc

```sh
python3 -I mkdisc.py "SRC.cue" OUTDIR --dial '#123#' --wait '#023#' [--direct '#127*0*0*1#' ...] \
        [--name SATURN-IO] [--game-id HEX] [--image build/switchboard.bin]
```

It reads XBMAP.BIN and the game's GAMEINFO.BIN from the source disc and appends the payload to the image. The result goes over XBAND.BIN's extent in a new Track 01 (fresh EDC/ECC), and a new cue (`<stem> SWITCHBOARD.cue`) points at the untouched audio tracks. It never writes to the source disc.

`rig/nasdisc.sh` rebuilds, runs mkdisc and uploads Track 01 + cue to the NAS (`netlink-tests/<NAME>/`). The other `rig/` scripts drive the MiSTer and Mac Beetle test bench.

## Helper

`helper/sbhelper.py` (Python 3, stdlib only) runs beside the daemon or netlink.py and answers the switchboard's local call to `7926` (notes/design.md). At boot the switchboard re-attaches to a helper call left up, or dials one; with no helper it falls back to the AT*NL menu, then the role menu. Phase 1: name and game only, no peers yet.

```sh
cd helper/tests && /usr/bin/python3 -m unittest test_sbhelper   # framing, fault injection, sbframe.c cross-check
/usr/bin/python3 prove_fail.py                                   # every mutation must be caught
```

On the Mac rig, `rig/mac.sh start DISC OUT --ini netlink.ini` launches the helper from the ini's `[helper] path`, as the MiSTer daemon does.

`notes/` holds design notes. `evidence/`, `out/` and `build/` are gitignored.
