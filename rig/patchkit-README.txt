MAKE THE ONLINE DISCS FROM YOUR OWN DISC IMAGES
===============================================

The online folder in this package holds ready-made discs. This folder lets someone make the
same discs from their own images instead. One command makes them all.

What you need
-------------
  - Python 3 (tested with 3.9 and 3.11). Mac and Linux usually have it ("python3 --version" in a
    Terminal). Windows: install it from python.org and use "py" where this says "python3".
    Nothing else: no compiler, no Docker. The switchboard and the game hooks come prebuilt in
    bin/.
  - Free disk space: up to about 350 MB per game if your images and the output are on the same drive
    (the music tracks are hard-linked, not copied), or a full copy of each game if not.
  - Your disc images as .cue + .bin (one .bin per track, the usual Redump layout).

Which image each disc needs
---------------------------
The script checks the first track (Track 01) of every image by md5 and refuses any other
version, because a different version would make a disc that does not work online.

  Disc      Source image                                      Track 01 md5
  SBBOMB    Saturn Bomberman (USA) (1S)   [Redump]            b0911243c1b96bdab6ecb5a641e81b4b
  SBGH      Guardian Heroes (USA)         [Redump]            bfd0671f56d4580627f3a607cf1044a8
  SBMEGA    Fighters Megamix (USA) (RE)   [Redump]            ce4bfcd83a6efdba045d0ced146b9fa4
  SBDHL     Die Hard Arcade (USA), retail                     cf92e7e4283e4b00a74855d5ec98a35f
  SBTANK    Duke Nukem 3D (USA) (Death Tank Zwei)             653f4d65c053e2f5b44ab1bd09ceb69a
  SBWH4     Winter Heat (USA), retail                         3a10f37b8fec880a0981868242809b28
  SBKER4    Keriotosse! (Japan)           [Redump]            dbad4a2f0025e096b9b1033c0fe44d8e
  SBFV      Fighting Vipers (USA) (6S)    [Redump]            34aa336b0a11b0b29c54ef4e9573c814
  SBVF2     Virtua Fighter 2 (USA) (RE)   [Redump]            59931fdb3d121315268ca2a6348ad8d6
  SBRSG     Radiant Silvergun (Japan), retail                 86a11ab20e5f78ee4244cadda558cc25
  SBBATS    Batsugun (Japan)              [Redump]            f926cebcc89bc05f85133987c2dde2da
  SBGAREG   Battle Garegga (Japan)        [Redump]            b0c6d96fe425ac8468f9ea0eff44143d
  SBGFORCE  Guardian Force (Japan)        [Redump]            bcfc800d2697f324f4092d0f3c0b1286
  SBDDP     DoDonPachi (Japan)            [Redump]            52a1db1f0a2f60b8dc19e96a0ef39203

  These four need the XBAND build of the game, not the plain retail disc: an image that already
  has the XBAND online patch from the XBAND game patch releases. The plain retail images will
  not match and are refused.

  SBLB      Last Bronx (USA), XBAND build H9 IP1               9deca82a8b8fefdbeb17194be2aab93d
  SBHERC    Herc's Adventures (USA), XBAND build H6            9b35764647e96c9978ccc3da715d112a
  SBTOUGE   Touge King The Spirits (Japan), XBAND build H11    b837cfc1e395c3e536f2bf5f8fed6e15
  SBKERIO   Keriotosse! (Japan), XBAND build val6 rc r2        b64aef883ceef277aa764575357b142b

  These are the Japanese SegaNet editions (sold for SegaNet, with XBAND on the disc):

  SBVON     Virtual-On for SegaNet (Japan)                     9a7754533f9ff9fe8715b0e57655a04e
  SBDAY     Daytona USA Circuit Edition (Japan)                e6809cf3f2feb49d7ca59a2a5ee651e4
  SBPB3     Puzzle Bobble 3 for SegaNet (Japan)                bcb5eaa2fa33c83582e711bb05f67b14
  SBWWS     Sega Worldwide Soccer 98 (Japan)                   764ac185df0074cf9e38235f1a0d7505
  SBTUSK    Shadows of the Tusk (Japan)                        f474b0c3418a7516a77ad05ab7ee6ba2
  SBRALJ    Sega Rally Championship Plus (Japan)               18ef32c494da9957aea796ce04e2abf5
  SBVFR     Virtua Fighter Remix for SegaNet (Japan)           f205e50169703a8a00adc8d54717f73c
  SBDEC     Decathlete for SegaNet (Japan)                     1a0b6e9a5e8214b6b3b390fda106e06a
  SBPUYO    Puyo Puyo Sun for SegaNet (Japan)                  9e6bf1712a802ead8d2d1d87cbe37a5d

  SBRALJ, SBVFR, SBDEC and SBPUYO are for Japanese consoles only (the others above boot
  anywhere); a Satiator boots them on any console from the menu or a room, and a MiSTer boots
  them with the Saturn core's Region option on Auto (or Japan). SBRALJ's image needs a .cue: one
  FILE per track, Track 1 MODE1/2352, the rest AUDIO with INDEX 00 00:00:00 and INDEX 01 00:02:00.

  SBLOBBY (SATURN ONLINE, the lobby disc) has no game in it. Copy it from the online folder.

The Bomberman, Guardian Heroes, Megamix, Die Hard (SBDHL), Death Tank (SBTANK), Winter Heat (SBWH4),
Keriotosse (SBKER4), Fighting Vipers (SBFV) and Virtua Fighter 2 (SBVF2) steps also check the game's main program
file inside the image, so a wrong image stops there too. SBTANK is Death Tank Zwei, the bonus game on Duke Nukem 3D:
its disc holds only Death Tank's files and Duke's music tracks. SBWH4 is Winter Heat for up to four consoles, SBKER4
Keriotosse! for up to four.

Make them
---------
Open a Terminal (Windows: PowerShell) in this PATCH-YOUR-OWN folder.

All at once (it searches the folder you give it, and its subfolders, for the images above):

    python3 mkonline.py all "/path/to/my images" "/path/to/output"

One game:

    python3 mkonline.py SBGH "/path/to/Guardian Heroes (USA).cue" "/path/to/output"

List the games and the images they need:

    python3 mkonline.py list

The result is one folder per game in /path/to/output/AetherOnlineGames/, named for the game (for
example "Saturn Bomberman (Aether)"), ready to copy into the AetherOnlineGames folder on the SD
card. Your own images are never changed. Each folder also gets out.desc, the Satiator's own
description of the image (the Satiator menu writes the same bytes when it boots it): a disc's
switchboard needs it to start another game from the SD card by itself.

Each line it prints ends with "matches this kit's reference build" when the new Track 01 is
byte for byte the one made in testing. Anything else means something is different: keep the
output and report it.

How the result compares with the discs in the online folder
-----------------------------------------------------------
Made with this kit from the images above (the six XBAND discs tested 2026-11-26 in an empty
folder, Python 3.11 on Linux; the other three on a Mac with Python 3.9): all nine discs are byte
for byte the online folder's: Track 01, the music tracks, the cue and out.desc.

The game's online identity (its match id, worked out from the game's own files) is the same
either way, so these discs play with the ones in the online folder.

The cue file is named <DISC>.cue. The new Track 01 is named after your source .cue, so if your
.cue has a different name the file names differ but the contents do not.

What is in this folder
----------------------
  mkonline.py               the one command above
  mkdisc.py, mkcue.py       put the switchboard into a disc image (switchboard repo, saturn-libs)
  mkdesc.py                 writes out.desc
  patches/*/mk*.py          lay out Bomberman, Guardian Heroes, Megamix, Die Hard, Death Tank,
                            Winter Heat and Fighting Vipers as XBAND discs with the network hook
  bin/switchboard.bin       the switchboard program (switchboard, 2026-11-26: a game disc on a
                            Satiator starts another online game itself)
  bin/hook-*.bin, *.sym     the network hooks for the seven games above (they reset the console when
                            the room's host switches or restarts the game)
  lib/                      Sega's XBAND files (LOADER.BIN and the rest) that the XBAND disc
                            layout needs; they are on every XBAND disc
  MD5SUMS.txt               md5 of every file here
