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

`notes/` holds design notes. `evidence/`, `out/` and `build/` are gitignored.
