# The online discs

Each disc is made from a retail game image you own (see [patch-your-own.md](patch-your-own.md)). The code in the
first column is the name `mkonline.py` and `games.json` use; `mkonline.py` writes each release disc to a folder
named for the game, its title plus ` (Aether)` (for example `Saturn Bomberman (Aether)`).

## Relay: retail online releases (Japan), two consoles

| Disc | Game | Image it needs |
|---|---|---|
| SBVON | Virtual-On | for SegaNet (Japan) |
| SBDAY | Daytona USA Circuit Edition | Japan |
| SBPB3 | Puzzle Bobble 3 | for SegaNet (Japan) |
| SBWWS | Sega Worldwide Soccer 98 | Japan |
| SBTUSK | Shadows of the Tusk | Japan |
| SBRALJ | Sega Rally Championship Plus | Japan, Japanese consoles only |
| SBVFR | Virtua Fighter Remix | for SegaNet (Japan), Japanese consoles only |
| SBDEC | Decathlete | for SegaNet (Japan), Japanese consoles only |
| SBPUYO | Puyo Puyo Sun | for SegaNet (Japan), Japanese consoles only |

A Satiator boots the Japanese-only discs on any console. On a MiSTer, set the Saturn core's Region option to Auto
or Japan.

## Lockstep: retail discs with our hook

| Disc | Game | Players | Image it needs |
|---|---|---|---|
| SBBOMB | Saturn Bomberman | 2-10 | Saturn Bomberman (USA) (1S), Redump |
| SBGH | Guardian Heroes | 2-6 | Guardian Heroes (USA), Redump |
| SBMEGA | Fighters Megamix | 2 | Fighters Megamix (USA) (RE), Redump |
| SBDHL | Die Hard Arcade (co-op) | 2 | Die Hard Arcade (USA), retail |
| SBTANK | Death Tank Zwei | 2-7 | Duke Nukem 3D (USA) |
| SBWH4 | Winter Heat | 2-4 | Winter Heat (USA), retail |
| SBKER4 | Keriotosse! | 2-4 | Keriotosse! (Japan), Redump |
| SBWC2 | WarCraft II | 2 | WarCraft II - The Dark Saga (USA), Redump |
| SBFV | Fighting Vipers | 2 | Fighting Vipers (USA) (6S), Redump |
| SBVF2 | Virtua Fighter 2 | 2 | Virtua Fighter 2 (USA) (RE), Redump |
| SBRSG | Radiant Silvergun | 2 | Radiant Silvergun (Japan), retail |
| SBBATS | Batsugun | 2 | Batsugun (Japan), Redump |
| SBGAREG | Battle Garegga | 2 | Battle Garegga (Japan), Redump |
| SBGFORCE | Guardian Force | 2 | Guardian Force (Japan), Redump |
| SBDDP | DoDonPachi | 2 | DoDonPachi (Japan), Redump |
| SBTDD3 | Three Dirty Dwarves | 2-3 | Three Dirty Dwarves (USA), Redump |
| SBFPS | Fire Pro Wrestling S | 2-6 | Fire Prowrestling S - 6Men Scramble (Japan) (2M), Redump |
| SBOASIS | The Legend of Oasis | 2 | Legend of Oasis, The (USA), Redump |
| SBCOTTON | Cotton Boomerang | 2 | Magical Night Dreams - Cotton Boomerang (Japan), Redump |
| SBSFA | Street Fighter Alpha | 2 | Street Fighter Alpha - Warriors' Dreams (USA), Redump |

These also need Sega's XBAND library files (see [patch-your-own.md](patch-your-own.md)); SBWC2 instead needs
LikeAGFeld's XBAND build RC2 of its Redump image (`--rc2`, [NOTES](../patches/warcraft-ii/NOTES.md)). SBBATS
is not built yet (mkonline.py UNBUILT says why) and so not in `games.json`.

## Not in a release: made from XBAND builds

A release's discs are made from retail images only, so these are not built or listed in `games.json`. Their
`mkonline.py` entries and patches stay, to be ported to a retail image: relay SBLB (Last Bronx, H9 IP1), SBTOUGE
(Touge King The Spirits, H11), SBHERC (Herc's Adventures, H6), SBKERIO (Keriotosse!, val6 rc r2); lockstep SBGG2
(Gungriffon II, G5), whose `patches/<game>/NOTES.md` say what they patch.

## No game

| Disc | What | Made by |
|---|---|---|
| SBLOBBY | Switchboard Lobby (Aether): the lobby on its own, full screen | `./build.sh` (`build/SBLOBBY/`); `mkonline.py all` copies it to `online/Switchboard Lobby (Aether)/` |
| SBLINK | Link Test (Aether): measures the call to the helper and the other players | `./build.sh` (`build/SBLINK/`); `mkonline.py all` copies it to `online/Link Test (Aether)/` |

## What has run on real hardware

"Real hardware" means a real Saturn with a NetLink modem, a Satiator and a DreamPi. The other test tiers are
the Mac Beetle rig, which models a modem line, and the MiSTer.

| Disc or part | Real Saturn | Notes |
|---|---|---|
| Satiator menu Online play, lobby, rooms | yes | room game switches on 2026-12-01; 2 of 4 lost the call, fixed in the helper (`364d389`) but not yet run again |
| SBLINK | yes | 2026-11-25; its numbers led to the AT/ATZ dial fix |
| SBBOMB | yes | a 5-player battle on 2026-11-25 with one real Saturn; the lockstep pacing changes made after it, and the reset on a lost call, have not been run on hardware |
| Satiator: a disc loading the next disc itself | **being fixed** | real-Satiator probes are pending; see [troubleshooting.md](troubleshooting.md) |
| Every other disc | not yet | rig and/or MiSTer only; each `patches/*/NOTES.md` and its commit say what ran where |

The original XBAND Die Hard Arcade and Last Bronx discs have been played online on real Saturns. That evidence
covers the games' own netcode, not our discs.
