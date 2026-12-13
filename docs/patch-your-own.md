# Make the online discs from your own images

`mkonline.py` is the one command. It reads your images, checks each one by md5, and writes new discs beside them.
It never changes your images. The patcher is pure Python 3 (3.7 or newer) and needs nothing else.

## What you supply

- **Your game images** as `.cue` + one `.bin` per track (the Redump layout), or one `.bin` for the whole disc, which
  `mkonline.py` first cuts into Redump's files. Each disc needs one exact retail image, checked by the md5 of
  Track 01 (`mkonline.py all` skips the discs made from XBAND builds: they are not in a
  release). Run `python3 mkonline.py list` for the names and md5s. A different version is
  refused, because it would make a disc that does not work online. `--force` tries it anyway.
- **The switchboard and the hooks**, which you build (see [building.md](building.md)):
  - `./build.sh` makes `build/switchboard.bin`;
  - `patches/<game>/build.sh` makes each `patches/<game>/build/hook.bin`.

  A prebuilt kit has these in `bin/` instead. The patcher uses `bin/` when that folder exists.
- **For the lockstep discs made from retail images (SBBOMB, SBGH, SBMEGA, SBDHL, SBTANK, SBWH4, SBKER4, SBFV, SBVF2,
  SBRSG, SBBATS, SBGAREG, SBGFORCE, SBDDP)**: Sega's XBAND library files,
  from Sega's NetLink/XBAND "H2H" developer library. They are Sega's, so they are not in this repo. Put them in
  `lib/`, which git ignores, or pass `--lib DIR` or set `SB_XBAND_LIB`. Copying them off an XBAND game disc does
  not work: most of them differ from disc to disc. The tested files are:

  | File | md5 |
  |---|---|
  | LOADER.BIN | 24302e3f9f63a0dcf94ac76704d980e5 (checked) |
  | FLD_KNL.BIN | ea30d5124580b1aeab7d9abcf06594b0 |
  | XBLIBUS.BIN | 615109cf44f78174534d1fbb2c47e452 |
  | XBAND.BIN | e6f84631914ed48be644df0b5c5b4f93 |
  | DRAMDB.BIN | bd7b7a2362885c8980209dbf1d850511 |
  | XBAND.DAT | c2adf6705c06172b2b40ccdf09f376d6 |
  | GAMEINFO.BIN | c94f2500ef2685719026e77f19abd1a6 |
  | XBMAP.BIN | 373e0df8378953b574697ff9a33c72c6 |

The 13 relay discs need only your image.

## Run it

From the repository folder (on Windows, use `py` in place of `python3`; see [windows.md](windows.md)):

```sh
python3 mkonline.py list                                         # the discs and the images they need
python3 mkonline.py all "/path/to/my images" "/path/to/output"   # every image found under that folder
python3 mkonline.py SBGH "/path/to/Guardian Heroes (USA).cue" "/path/to/output"   # one disc
```

The output for each disc is a folder named for the game, `/path/to/output/online/<NAME>/`, where NAME is the
game's title plus ` (Aether)`, for example `Saturn Bomberman (Aether)`:

- `<NAME>.cue`;
- a new Track 01, `<NAME> (Track 01).bin`;
- the untouched audio tracks, renamed `<NAME> (Track NN).bin`. These are hard links when the output is on the same
  drive as your images, and copies otherwise;
- `out.desc`, the Satiator's description of the image.

For each disc, `mkonline.py` prints one line: the disc, its folder, the new Track 01's md5, and how that md5
compares with the reference:

- `matches this kit's reference build`: byte for byte the disc made in testing;
- `no reference: ...`: you built a different switchboard or hook, which is expected from a newer checkout;
- `DIFFERS ...`: same build, different result. Keep the output and report it.

The exit status is 0 when every disc was made and nothing differs.

Each disc's online identity, its match id, comes from the game's own files. A relay disc made here plays against
the same disc made anywhere else, whichever switchboard build made it. A lockstep disc's files carry its hook, so
its match id changes with the hook: it plays against discs made with the same hook (see games.json below).

To make exactly the reference discs, build at switchboard `a3bd4e5` with `LOBBY_VERSION=261127` and saturn-libs
`060f2d3`, using `docker/Dockerfile`. That gives `switchboard.bin` md5 `281cba7c1f5ab89228aaf2fced65f100`. The
hooks too: build them at `a3bd4e5`; later hooks share one transport (`patches/common/lsnet.h`) and make other bytes.

## Where the output goes

- Satiator: copy each folder in `online/` to `/online/` on the SD card.
- MiSTer: copy them to `games/Saturn/online/` (see [player-setup.md](player-setup.md)).
- CD: burn `<NAME>.cue`.

Never share the output. It contains the game.

## games.json

`games.json`, at the top of the repository, lists the discs a release makes: for each, its code (`disc`), match id,
display name, method (lockstep or relay), seats, the source image it needs (with that image's Track 01 md5) and the
made disc's Track 01 md5, for the default front (`track01_md5`) and for `FRONT=aether` (`track01_md5_aether`; null
when that front was not built). Both fronts of a disc have one match id and play each other. SBLOBBY and SBLINK
are listed with method `none`. `switchboard` gives the version and commit the discs were built from. A game
that always plays at one input delay, whatever the room's delay mode, also has `fixed_delay` (frames); no other
disc has the key, and a reader of schema 2 ignores keys it does not know.

A disc's match id moves when its hook changes, so the file holds for one release only. Each release:

1. builds the switchboard and hooks, and makes every disc with `mkonline.py all` into one folder, with
   `build/SBLOBBY/` and `build/SBLINK/` copied beside them (mkonline.py does it) as `online/Switchboard Lobby
   (Aether)/` and `online/Link Test (Aether)/`;
   It does the same with `FRONT=aether ./build.sh` into a second folder;
2. runs `python3 mkmanifest.py OUTDIR/online --aether AETHEROUT/online --commit <switchboard commit>`, which reads
   the ids and version off the discs, refuses a disc whose two fronts have different match ids, and rewrites
   `games.json`;
3. checks it with `SB_ONLINE_DISCS=OUTDIR/online SB_ONLINE_DISCS_AETHER=AETHEROUT/online python3 -m unittest
   test_manifest` in `helper/tests`, then commits it with the release.

`python3 mkmanifest.py --check DIR/online` says which front each disc in a folder is, or that it is not the
release's.

A card menu such as Aether pins `games.json` at a release's tag or commit, and takes names, seats and methods from
it by match id. A disc whose id is not in the pinned file came from a different build and does not play against
that release's discs. The Track 01 md5s tell a player which image to supply and whether the disc they made is
the release's.

## One disc by hand

`mkonline.py` runs `mkdisc.py` with arguments recorded for each game. To put the switchboard on any other XBAND
disc, run it directly:

```sh
python3 mkdisc.py "SRC.cue" OUTDIR [--dial '#123#' --wait '#023#'] [--name NAME] [--image build/switchboard.bin]
```

It reads `XBMAP.BIN` and the game's `GAMEINFO.BIN` from the source disc and adds the payload to the image. It
then writes the result over `XBAND.BIN`'s extent in a new Track 01. The new cue (`<stem> SWITCHBOARD.cue`) points
at the untouched audio tracks.
