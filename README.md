# switchboard has moved

This repository is archived. Switchboard, the game patches and the helper now live in **[likeagfeld/Aether](https://github.com/likeagfeld/Aether)** under `online/` (imported at 74e937f with history and every game's NOTES.md).

Open issues, design notes and parked experiment branches stay here for reference.

---

# switchboard

Online play for the Sega Saturn: a lobby, rooms and a game list that every online disc shares. A player calls in
once, sees who else is online and what they are playing, and moves between games without dialling again. It runs
on a real Saturn (NetLink modem + DreamPi) and on a MiSTer (the SaturnNetLink core).

Every disc dials `7926`. The helper answers that number (`helper/sbhelper.py`, on the DreamPi or the MiSTer). It
holds the lobby and links to the other players' helpers over the internet.

Games go online in one of two ways:

- **Relay.** XBAND and SegaNet builds already have their own netcode. The switchboard replaces `XBAND/XBAND.BIN`
  on a copy of the disc and relays the game's own call to one other console. Two players.
- **Lockstep.** Retail discs whose offline multiplayer we hook (`patches/`). Every console runs the game, and the
  helpers deliver every pad to every console on the same frame. Two to ten players, depending on the game.

[docs/games.md](docs/games.md) lists the 19 online discs: player counts, the images they need, and what has run on
real hardware.

## Start here

| You want to | Read |
|---|---|
| Play: set up a DreamPi, MiSTer, Satiator or CD | [docs/player-setup.md](docs/player-setup.md) |
| Play in an emulator (Beetle) | [docs/emulator.md](docs/emulator.md) |
| Install the helper on your own DreamPi | [docs/dreampi.md](docs/dreampi.md) |
| Make the online discs from your own images | [docs/patch-your-own.md](docs/patch-your-own.md) |
| Do any of this on Windows | [docs/windows.md](docs/windows.md) |
| Build from source | [docs/building.md](docs/building.md) |
| Make a release (add a game, naming, saves, the build pipeline) | [docs/release.md](docs/release.md) |
| Add online play to your own Satiator menu | [docs/integrating-a-menu.md](docs/integrating-a-menu.md) |
| Fix a problem | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Check licences and where files came from | [docs/licences.md](docs/licences.md) |
| Run the tests and the test rig | [docs/testing.md](docs/testing.md) |

Never commit or share game images, BIOS files or Sega's XBAND files. The patcher reads your own images and writes
new ones beside them. Nothing commercial is in this repository.

## Layout

| Path | What |
|---|---|
| `main.c`, `sbc.c`, `nlc.c`, `sbframe.c`, `xos_launch.c`, `sat*.c` | the switchboard on each disc (`build/switchboard.bin`) |
| `panel/` | the shared lobby/rooms panel: portable C, drawn through callbacks |
| `lobby/`, `linktest/` | the SATURN ONLINE lobby disc (SBLOBBY) and the LINK TEST disc (SBLINK) |
| `helper/` | the helper (Python 3, stdlib only) and its DreamPi installer |
| `patches/<game>/` | lockstep hooks and the scripts that lay out each retail disc |
| `mkonline.py`, `mkdisc.py`, `mkdesc.py`, `mkcue.py` | the patcher |
| `games.json`, `mkmanifest.py` | the release's list of online discs, for card menus ([patch-your-own.md](docs/patch-your-own.md#gamesjson)) |
| `docker/Dockerfile` | the SH-2 toolchain the build runs in |
| `rig/` | the test bench (Mac Beetle, MiSTer, bots) |
| `tools/` | FLIRT signature scanner and the per-VBL-root and async-poll census scripts ([tools/README.md](tools/README.md)) |
| `notes/` | design notes; `notes/design.md` is the long form |
