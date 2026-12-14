# Player setup

Every player needs one of these:

- a real Saturn with a NetLink modem, a DreamPi on the phone line, and a Satiator or CDs;
- a MiSTer with the SaturnNetLink core;
- a computer running the emulator kit ([emulator.md](emulator.md)).

The Saturn's cartridge slot always holds the NetLink modem. Never use a memory, RAM or backup cartridge. Saves live
in the Saturn's own memory.

## DreamPi (real Saturn)

From Linux, macOS or WSL, with the DreamPi's address:

```sh
helper/install-dreampi.sh pi@192.168.1.50
```

The last line must say `sbhelper-install: installed`. [dreampi.md](dreampi.md) covers the rest step by step:
the versions it works on, what it changes and how to check each change, installing from Windows, the network
ports, uninstalling, and troubleshooting.

## MiSTer

The MiSTer needs the SaturnNetLink core with its modem daemon. Its installer bundles this repo's helper. The core
lives in R11/Saturn_NetLink (`netlink/README.md`, "Install"):

1. Copy `saturn_netlink_install.sh` to `/media/fat/Scripts/`.
2. Run it once from the MiSTer Scripts menu.

The installer adds `_Console/SaturnNetLink_<date>.rbf`, puts the daemon and helper in `/media/fat/Scripts/.netlink/`,
and adds one marked line to `linux/user-startup.sh`. `netlink.ini` there sets the helper (`[helper]`: code 7926,
`path`, `args`).

Put the discs in an `AetherOnlineGames` folder (or `online`) under the Saturn games folder, one folder per disc. The
helper looks under `/media/fat/games/Saturn` and `/media/fat/Saturn`. Example:
`/media/fat/games/Saturn/AetherOnlineGames/Saturn Bomberman (Aether)/Saturn Bomberman (Aether).cue`. Copy the folders as
`mkonline.py` named them. When a room picks a game, the helper loads that disc. The helper's page is `http://<MiSTer address>:7926/`.

## Satiator (real Saturn)

SD card layout:

```
/menu.bin                 a menu with "Online play" (ours: R11/satiator-menu), or keep your own
/AetherOnlineGames/Switchboard Lobby (Aether)/
                          the lobby disc (mkonline.py all copies it there from build/SBLOBBY/)
/AetherOnlineGames/Saturn Bomberman (Aether)/
                          "Saturn Bomberman (Aether).cue", its "(Track NN).bin" files, out.desc
/AetherOnlineGames/<NAME>/
                          one folder per disc, exactly as mkonline.py wrote it
```

The folder is `AetherOnlineGames`, at the root of the card, the one Aether reads; a running disc also looks in
`/online` when that folder is there. Keep `out.desc` with each disc: a running disc
uses it to start the next one. With our menu, "Online play" appears once the modem has answered and the menu has
called the helper.

If you keep your own menu, pick any disc in `/AetherOnlineGames` from it. That disc's switchboard calls the helper itself.
This has not been tried with the stock menu.

## Plain CD (real Saturn)

Burn each disc's `.cue` to a CD-R. The console must be able to boot CD-Rs. When a room switches games, the screen
says which disc to put in. If the room restarts the disc you already have in, it starts again by itself.
