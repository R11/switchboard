# The online discs

Each disc is made from a game image you own (see [patch-your-own.md](patch-your-own.md)). The name in the first
column is the disc's folder name and the name `mkonline.py` uses.

## Relay: XBAND and SegaNet builds, two consoles

| Disc | Game | Image it needs |
|---|---|---|
| SBLB | Last Bronx | XBAND build H9 IP1 |
| SBTOUGE | Touge King The Spirits | XBAND build H11 (Japan) |
| SBHERC | Herc's Adventures | XBAND build H6 |
| SBKERIO | Keriotosse! | XBAND build val6 rc r2 (Japan) |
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
| SBGG2 | Gungriffon II | 2 | Gungriffon II XBAND build G5 (Japan), eaudunord's |
| SBTDD3 | Three Dirty Dwarves | 2-3 | Three Dirty Dwarves XBAND build val12 (USA) |
| SBKER4 | Keriotosse! | 2-4 | Keriotosse XBAND build K10a (Japan) |
| SBWC2 | WarCraft II | 2 | WarCraft II XBAND build RC2 (USA) |

The six made from a retail image also need Sega's XBAND library files (see [patch-your-own.md](patch-your-own.md)).
The ones made from an XBAND build are Aether's ports of that build (BSD-3-Clause); each NOTES.md says what it patches.

## No game

| Disc | What | Made by |
|---|---|---|
| SBLOBBY | SATURN ONLINE: the lobby on its own, full screen | `./build.sh` (`build/SBLOBBY/`) |
| SBLINK | LINK TEST: measures the call to the helper and the other players | `./build.sh` (`build/SBLINK/`) |

## What has run on real hardware

"Real hardware" means a real Saturn with a NetLink modem, a Satiator and a DreamPi. The other test tiers are
the Mac Beetle rig, which models a modem line, and the MiSTer.

| Disc or part | Real Saturn | Notes |
|---|---|---|
| Satiator menu Online play, lobby, rooms | yes | room game switches on 2026-12-01; 2 of 4 lost the call, fixed in the helper (`364d389`) but not yet run again |
| SBLINK | yes | 2026-11-25; its numbers led to the AT/ATZ dial fix |
| SBBOMB | yes | a 5-player battle on 2026-11-25 with one real Saturn; the lockstep pacing changes made after it, and the reset on a lost call, have not been run on hardware |
| Satiator: a disc loading the next disc itself | **being fixed** | real-Satiator probes are pending; see [troubleshooting.md](troubleshooting.md) |
| SBGG2 | not yet | Aether's two-console Beetle rig, before the move onto lsnet.h (`patches/gungriffon-ii/NOTES.md`) |
| SBTDD3 | not yet | Aether's three-console Beetle rig, before the move onto lsnet.h (`patches/three-dirty-dwarves/NOTES.md`) |
| SBKER4 | not yet | Aether's four-console Beetle rig, before the move onto lsnet.h (`patches/keriotosse/NOTES.md`) |
| SBWC2 | not yet | Aether's two-console Beetle rig, before the move onto lsnet.h (`patches/warcraft-ii/NOTES.md`) |
| Every other disc | not yet | rig and/or MiSTer only; each `patches/*/NOTES.md` and its commit say what ran where |

The original XBAND Die Hard Arcade and Last Bronx discs have been played online on real Saturns. That evidence
covers the games' own netcode, not our discs.
