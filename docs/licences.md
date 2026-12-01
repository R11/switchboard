# Licences and where files came from

## This repository

**There is no LICENSE file.** Until the owner adds one, the code is all rights reserved: you may read it, but
not redistribute it. Ask the owner before you ship anything built from it.

## Dependencies

| Part | Licence | Notes |
|---|---|---|
| saturn-libs (saturn-io, saturn-base, saturn-app, saturn-vdp1, saturn-vdp2) | MIT | compiled from a checkout; `mkcue.py` here is a copy of `saturn-io/examples/netlink-dialtest/mkcue.py` |
| satiator-menu (upstream satiator/satiator-menu, our fork R11/satiator-menu) | MPL-2.0 | file-level copyleft: a copied or modified MPL file stays MPL, and its source goes with the binary |
| libsatiator (inside satiator-menu) | public domain | the Satiator's command set |
| iapetus (inside satiator-menu) | GPL-2.0-or-later | the stock menu links it, so a menu binary built with it is GPL as a whole |
| DreamPi's netlink.py (eaudunord/Netlink) | none published | `helper/dreampi_answer.py` runs DreamPi's own files unchanged and copies nothing from them |

## Files here with outside origins

| File | Origin |
|---|---|
| `satret.c`, `satlaunch.c` | libsatiator's commands (public domain, James Laird-Wah), rewritten with bounded waits |
| `satboot.c` | marked MIT; its CD block steps follow `ownhw/cdb.c` in R11/satiator-menu |
| `mkdesc.py` | the `.desc` format from libsatiator's `satiator.h` (public domain), not from the menu's MPL `cue2desc.c` |
| `panel/`, `lobby/screen.c` | the layout, wording and window box follow our Online panel in satiator-menu |
| `xos_launch.c` | rebuilds the state that XBAND OS leaves behind, worked out from the XBAND.BIN of the H7 disc |
| `patches/*/hook.c`, `patches/*/mk*.py` | ours; they patch each game's code at fixed addresses in your image |

## Never in this repository

- Game images, BIOS files, and the discs the patcher makes, which contain the game.
- Sega's XBAND/H2H library files (`lib/`, gitignored).
- The PATCH-YOUR-OWN kit as packed by `rig/patchkit.sh`, because its `lib/` holds Sega's files. Share the
  scripts and the built `bin/` only.
