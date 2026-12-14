# Licences and where files came from

## This repository

BSD-3-Clause: see [`LICENSE`](../LICENSE), Copyright (c) 2026 R11. Files that came from elsewhere keep their own
notice and licence (below); `satboot.c` is the owner's own code and is marked MIT.

## Dependencies

| Part | Licence | Notes |
|---|---|---|
| saturn-libs (saturn-io, saturn-base, saturn-vdp1) | MIT | compiled from a checkout; `mkcue.py` here is a copy of `saturn-io/examples/netlink-dialtest/mkcue.py` |
| satiator-menu (upstream satiator/satiator-menu, our fork R11/satiator-menu) | MPL-2.0 | file-level copyleft: a copied or modified MPL file stays MPL, and its source goes with the binary |
| libsatiator (inside satiator-menu) | public domain | the Satiator's command set |
| iapetus (inside satiator-menu) | GPL-2.0-or-later | the stock menu links it, so a menu binary built with it is GPL as a whole |
| Aether `menu/` (likeagfeld/Aether) | BSD-3-Clause | adapted code keeps Aether's notice (below) |
| DreamPi's netlink.py (eaudunord/Netlink) | none published | `helper/dreampi_answer.py` runs DreamPi's own files unchanged and copies nothing from them |

## Files here with outside origins

| File | Origin |
|---|---|
| `satcmd.c`, `satlaunch.c` | libsatiator's commands (public domain, James Laird-Wah), rewritten with bounded waits |
| `satret.c` | the steps of Aether's in-game reset, `menu/launcher/igrstub.c` (BSD-3-Clause, notice below), on `satcmd.c` |
| `satboot.c` | marked MIT; its CD block steps follow `ownhw/cdb.c` in R11/satiator-menu |
| `mkdesc.py` | the `.desc` format from libsatiator's `satiator.h` (public domain), not from the menu's MPL `cue2desc.c` |
| `panel/`, `lobby/screen.c` | the layout, wording and window box follow our Online panel in satiator-menu |
| `xos_launch.c` | rebuilds the state that XBAND OS leaves behind, worked out from the XBAND.BIN of the H7 disc |
| `aether/` | Aether's front end (the switchboard's screens), from Aether's `online/front`: BSD-3-Clause, Aether's notice |
| `aether/aether_mark.c` | generated; its glyphs are drawn from Montserrat and Noto Sans JP, SIL Open Font License 1.1, see [`aether/OFL.txt`](../aether/OFL.txt) |
| `patches/*/hook.c`, `patches/*/mk*.py` | ours; they patch each game's code at fixed addresses in your image |
| `patches/warcraft-ii/` | Aether's XBAND library for LikeAGFeld's WarCraft II XBAND port RC2 (BSD-3-Clause, Aether's notice); the disc's input is the retail Redump image, RC2 (built from it) an md5-checked build-side input, never in this repository |
| `patches/keriotosse/ker_logic.h`, `ker_cdda.h`, `ker_abi.h` | xbandpatcher's Keriotosse port (`glue/ports/keriotosse/`, the same names); BSD-3-Clause, Aether's notice |
| `patches/keriotosse/keriotosse.h` | xbandpatcher's `glue/ports/keriotosse/keriotosse.h`, trimmed; BSD-3-Clause, Aether's notice |
| `patches/keriotosse/ker_patches.h`, `ker_asm.S` | xbandpatcher's `glue/ports/keriotosse/` files of those names with K10a's atan2 fix and K11's GAME5 fix; BSD-3-Clause, Aether's notice |
| `patches/keriotosse/` (the rest) | Aether's lockstep port to the retail disc of LikeAGFeld's Keriotosse XBAND port K10a (BSD-3-Clause, Aether's notice); the boot IP's area codes as K10a's; the input is the retail Redump image, never an XBAND build |
| `patches/three-dirty-dwarves/tdd_logic.h` | LikeAGFeld's Three Dirty Dwarves XBAND port (xbandpatcher `glue/ports/three_dirty_dwarves/tdd_logic.h`), the functions the hook calls, trimmed, function bodies unchanged; BSD-3-Clause, Aether's notice |
| `patches/three-dirty-dwarves/hook.c`, `mk3dd.py` | Aether's lockstep port to the retail disc of LikeAGFeld's Three Dirty Dwarves XBAND port val12 (BSD-3-Clause, Aether's notice); its hook sites, thunks, game addresses, online rules, heap carve, allocation guard and the boot IP's area codes as LikeAGFeld's port has them; the input is the retail Redump image, never an XBAND build |
| `patches/three-dirty-dwarves/` (the rest) | Aether's, BSD-3-Clause, Aether's notice |
| `tools/flirt_parse.py` | the FLIRT `.sig` parser from NWMonster's ApplySig (LGPL-3.0), which comes from thebabush's nampa and radare2, ported to Python 3; stays LGPL-3.0 (texts in `tools/LICENSE-LGPL-3.0` and `tools/LICENSE-GPL-3.0`, which the LGPL builds on). FLIRT is Hex-Rays' format |
| `tools/flirt_scan.py` | Aether's scanner; LGPL-3.0, as its matcher follows ApplySig's `match_node_pattern` / `match_module` / `match_node` |
| `tools/` (the rest) | Aether's signature scanner and census scripts (BSD-3-Clause, Aether's notice) |
| `patches/gungriffon-ii/` | Aether's Online patch (BSD-3-Clause, Aether's notice) of eaudunord's Gungriffon II XBAND build G5; G5 itself is an md5-checked input (`mkg5.py`), never in this repository |

## Never in this repository

- Game images, BIOS files, and the discs the patcher makes, which contain the game.
- Sega's XBAND/H2H library files (`lib/`, gitignored).
- FLIRT signature packs such as the CWX Saturn pack that `tools/flirt_scan.py` reads; bring your own.
- The PATCH-YOUR-OWN kit as packed by `rig/patchkit.sh`, because its `lib/` holds Sega's files. Share the
  scripts and the built `bin/` only.

## Aether's notice

Aether's files carry no copyright line of their own; its credits name its authors as Farkus
(https://github.com/likeagfeld/Aether).

Copyright (c) 2026 Farkus.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following
   disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following
   disclaimer in the documentation and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote
   products derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
