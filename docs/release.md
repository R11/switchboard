# How a release is made

For an agent picking this up cold. Every fact here was read from the code named beside it.

## 1. A game joins the release

A disc is in the release when all of these exist. `python3 mkonline.py` (no args, lists games) and the tests in
`helper/tests/test_manifest.py` fail when they disagree.

1. `mkonline.py` `GAMES["SBxxx"]`: a `Game(name, source, md5, patch, args, ref, retail)`. `name` is `DISPLAY_NAMES[...]`.
2. `retail=True` on that entry. `retail=False` is a disc made from an XBAND build and is kept out of a release.
3. A pinned match id in `MATCH_IDS` (passed to mkdisc as `--game-id`).
4. A `TITLES` entry: the on-screen title (mkdisc `--title`).
5. The helper: `ROOM_GAMES` and `ROOM_GAME_IDS` in `helper/sbhelper.py` (the id maps to the same title as `TITLES`).
6. `DISPLAY_NAMES` in `mkaether.py`.
7. The `games.json` entry, made with `mkmanifest.py OUTDIR/AetherOnlineGames --commit SHA`: one `track01_md5` per disc.
8. The feed entry: `python3 mkaether.py make DISC RETAIL.cue BUILT.cue --hardware untested --version vN.N --changes "..."`
   (a new entry is v0.1 "Initial Release"; a changed disc needs a higher version and `--changes`). `mkaether.py check` verifies the feed.

`UNBUILT` in `mkonline.py` holds games that are in the tables but do not boot yet (with the reason); `mkonline.py all` reports them as not built.

## 2. Naming

- Every player-visible name is `<plain retail title> (Aether)` (`mkaether.NAME_RE`).
- On-screen titles (`TITLES`) are plain uppercase ASCII, 1-24 characters (`mkdisc.py --title` enforces the 24).
- No codes, no "2P"/"4P" player-count tag (`mkaether.TAG_RE` rejects it), no region tags.
- The SBxxx codes are internal keys only.

## 2a. One build per disc

- One switchboard image (`./build.sh`; no FRONT): it draws Aether's status card and works under Aether or alone.
- `mkonline.py` writes every disc once, to `OUTDIR/AetherOnlineGames/<Title> (Aether)/`. The card holds that folder only.
- A disc launching another (`satlaunch.c`) scans `/AetherOnlineGames`, then `/online` if the card has one.
- The feed's target md5 is the disc's `track01_md5`.

## 3. Saves (notes/design.md, "Online saves")

- The online disc has its own save name (`patches/common/onlinesave.py` renames the game's BUP name), so it never touches the retail save.
- In a session every console plays the host's save, held in RAM; only the host's console writes it back to backup RAM.
- A host with no save starts from an unlocked default: preferably the game's own fresh-save data patched by the game's `mk*.py`; else `mkdisc.py --save-default`.
- Unlocks ship with every patch.

## 4. Builds come from saturn-autobuild

Agents do not rebuild discs by hand. `saturn-autobuild` is a launchd job on the Mac (every 10 minutes), script at
`~/.local/share/saturn-autobuild/saturn-autobuild`. It builds switchboard `origin/main` (one image, every disc once, as `AetherOnlineGames/`) plus Aether `upstream/AO` and publishes to the NAS at
`/volume1/games/device-sdcards/satiator/autobuild/<UTC>-ao<sha>-sb<sha>/`, with `autobuild/latest` pointing at the newest.
Commands: `run [--force]`, `status`, `notes [BUILD]`, `install [BUILD] [--dry-run]` (to the Satiator card on the NAS; never automatic), `undo`
(puts back the files the last install replaced). Read the script's docstring for the rest.

## 5. Where inputs live

- Retail sources, read-only: NAS `/volume1/games/device-sdcards/satiator/.autobuild-private/sources` (hardlinks of the ROM library), and `roms/sega/saturn`.
- Sega library files (SGL, XBAND): `retro/saturn/reference/docs/SATURN_DOCUMENTATION/NETLINK/H2H/library`; the pipeline keeps its copy in `private/`.
- Never commit retail bytes. Rsync to the NAS is broken: use `tar c ... | ssh nas tar x -C ...`.

## 6. Working with likeagfeld

They build game ports on branches in this repo. Merge a finished game branch, add the release entries from section 1, and let the
pipeline rebuild from `main`. Coordination is on GitHub issue #20.

## 7. Before launch

No backward compatibility with older helpers or discs is kept: helper, discs and feed update together.
