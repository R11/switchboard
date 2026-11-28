# Winter Heat (USA): two to four players online from the multitap mode

Disc: Winter Heat (USA) MK-81129 V1.001 (19980105), NAS `mister/Saturn/Winter Heat (USA)/` (Track 01 md5
3a10f37b8fec880a0981868242809b28, 30 CD-DA tracks); 00EXEC.EXE md5 402ec3902a283e084ac6f04398f57fb5. The XBAND build
(`7_XBAND/Winter Heat XBAND W16 rate2`, SBWHEAT, two consoles through the relay) is a different disc and stays.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && WH_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
/usr/bin/python3 -I mkwh.py "SRC.cue" OUT --name SBWH4                # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBWH4.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save WINTER_HEAT:002FC000:8C8
```

The disc's title is WINTER HEAT 4P: rooms give it four lockstep seats, 2-byte pads, delay 6 (helper/sbhelper.py
ROOM_GAMES), and its title waits for START (TITLE_START). mkwh.py --plain boots the game from the system IP with the
hook (no modem: the hook plays as the stock game), for one-console probes.

hook.bin is two pieces: WHIP.BIN's tail (to `_hook_end`), then `.text2` for 00EXEC.EXE's fill at 0x06018000.

## The disc

Every stock sector of Track 01 stays where it was. The stock root (1215 records, 29 sectors) becomes the game
directory WH/; after the last data sector come a one-sector root (`0` = XBAND LOADER.BIN, FLD_KNL.BIN, WHIP.BIN,
XBMAP.BIN, WH/, WHINFO/, XBAND/), the path tables (STAFF/ under WH/), WHINFO/ and XBAND/. Track 01 grows by 1109
sectors, so the audio tracks move by as many, and the 30 WH/ records that point past Track 01 (BGM*, the event themes
`aerial` ... `speedski`, CONT, END, NAME, Over) move with them. The game's GFS (SBL 2.14) reads the boot directory, so
it finds its files in WH/ by name; its GFS_Init directory table holds 1400 records. 00EXEC.EXE (WH/'s first file:
FLD_KNL loads it) is patched in place. WHIP.BIN is the game's IP (0x1400 bytes) at 0x2000 with the hook in its tail and
the AIP's last jump (through *0x060020F0, the first-read field) going through `hook_boot_ptr` instead.

## The hook

Text in WHIP.BIN's tail 0x06003400-; more in 00EXEC.EXE's "SEGA" fill 0x06018000-0x06018D74 (no literal points into it
and no run so far wrote it); bss 0x06002A00-, in the IP's security code and AIP, dead once hook_boot runs; mailbox
0x06003FF8/0x06003FFC; the shared save 0x06002100-0x060029F4 (staged by the switchboard at 0x002FC000).

- Boot (the AIP's jump): zeroes the hook's bss, takes START's seed (`4C53 <seats> 02`, 1-4 seats) and the session seed,
  moves the shared save from low RAM into the IP's security code, zeroes 0x06059800-0x06100000 (above 00EXEC.EXE; the
  game clears none of it) and low RAM, enters 0x06004000.
- Lockstep starts at the first slSynch after the title's fade-in (the literal 0x06028990 of its first call after the
  30-frame wait goes through `hook_title`). There the hook sets slRandom's state (0x060FFF3C) to the session seed and
  zeroes the field counts and the pad history.
- The step is slSynch (0x06010796, every frame of every loop in 00EXEC.EXE and the six event overlays; its first 10
  bytes jump to `hook_synch`): this console's port 1 goes up, the hook waits for the run's bundle and fills SGL's pad
  records from it: seats 1-4 on a six-player tap's first four connectors, the other 26 records empty. Every game read of
  SGL's records (five literals of 0x0600FA6C, Smpc_Peripheral) goes through `hook_per`, which is SGL's own table outside
  a session.
- The game's SGL vblank callback (0x060277EC, registered through the literal 0x0602559C, now `hook_vbl`) does per-field
  work that a session moves to the step, once per field of the frame (SGL's fields per frame, gbr+18): the 3-deep pad
  history the events read (0x0604C774 -> 0x0606D4B4), the sound sequencer (0x0603D6A6) and the palette requests
  (0x06031F74); the field counts 0x06061DC4 (+1, the events' clock) and 0x06061DD0 (+109) count by steps too. Its
  frame work (0x06042C42, the pad tables, and three more) runs when the main loop's flag 0x06056D13 is set; a session
  takes that flag at the step and hands it to the callback, so a vblank between the main loop setting it and the step
  cannot run the frame's pad work early. These are runtime literal patches (`patch`), put back when the call drops.
- Pads: SGL-style digital bits active high, `R L D U St A C B | R X Y Z L` and three low bits: A C B as the frame's
  first field read them, XORed with the second field (so a pad from a console without them reads as steady). The
  history gets the first field's pad, then the second's: a tap inside one frame still makes its two edges, as it does
  on the stock game at 30 frames a second. A pad with U and D together drops D, so no pad reads as the helper's FFFF or
  FFFE. The wire is Bomberman's v3.
- A player with no pad reads record -1: the hook keeps a no-buttons record in front of the table (the stock table has
  SGL's "SEGA" fill there). Without it, whatever the hook kept there was read as a pad, and in Beetle the session
  left for the BIOS CD player 16 fields after arming.
- Records' dates: in a session the game's reads of SGL's status (six literals of 0x0600FA64; the RTC goes into every
  record and the save's checksum) go through `hook_stat`, a fixed 1998-01-05 12:00, from boot: two consoles that
  formatted their records at different times otherwise differ from run 0.
- The title's countdown to the attract demo (0x06061DC8 against the literal 0x06028BEC, 0x100000) never ends in a
  session: the title waits for START. The soft reset (A+B+C held and a START edge on any player's pad, back to the
  title) is off in a session (its mask, the word literal 0x06025342, 0x0700 -> U+D): the room's restart does that.
- The shared save: the game's backup RAM calls (SBL BUP 1.25's wrappers; literals 0x0601AA80 BUP_Init, 0x0601AA98 and
  0x0601AC40 the BIOS table) go through the hook: in a session one internal device holding exactly the host's
  WINTER_HEAT (0x8C8 bytes: options and records), writes in RAM only, the date stamp the shared one. The game calls
  Stat, Dir, Read, Write and SetDate.
- Built with `-mhitachi` (hook_vbl runs in the vblank-in interrupt).

## Game facts (stock disc)

- SGL game (GCC) with SBL GFS 2.14 / CDC 1.22 / BUP 1.25 / SND. 00EXEC.EXE loads at 0x06004000 (350192 bytes); main
  0x060250CC; gbr 0x060FFC00, stack below it. The six event overlays PRG_*.BIN load at 0x06070000.
- slSynch 0x06010796 (its entry from slInitSystem falls through from 0x0601077C) calls slRandom 0x0601088C (C rand,
  0x41C64E6D / 0x3039, state gbr+0x33C) every call, then waits for gbr+19 with the idle callback.
- The main loop 0x060251BC: flag 0x06056D13 = 0x80, 0x0604375E, slSynch, the state's function. Other loops (the
  events, fades) call slSynch directly or through 0x06027864.
- Loads block: GFS_Fread (0x06047D64 -> 0x0601B2B2) and the NwFread loop 0x06024C56 poll the drive without a frame
  wait, so a load takes no step on any console.
- Pads: SGL's Smpc_Peripheral (30 records of 0x18 at 0x0600FCA8). The game maps players to records through
  0x060631A8 (-1: none) and keeps its pad tables at 0x06062D5C-0x06062D94 (0x06042C42, frame work) and the 3-deep
  per-field history 0x0606D4B4 (6 bytes a player, 0x0604C774) the events' mash speed (0x0604C8FE) counts edges in.
- Main menu: 11 EVENT HEAT, ARCADE MODE, INDIVIDUAL MATCH, CUSTOM HEAT, OPTIONS. Character select: players join with
  START on their pad. Events seen with four players: speed skiing (two at a time, 1P/2P then 3P/4P heats), ski jumping,
  downhill and skeleton (one at a time), short track (all four at once), slalom (two at a time), aerial.
- A+B+C held with a START edge on any player's pad (0x06025228, every main loop frame) goes back to the title.
- Fields per frame (gbr+18): 1 in menus, 2 in the events.

## Beetle (no cartridge), one console, rig/lsharness.py

Referent: the helper's own relay and feed (helper/sbhelper.py) in place of the call; seats past 1 bots; `--scripted`
plays seat 1 by run too, so two runs get the same bundles. `--logic` holds each step (HARNESS build) and hashes the
game's state (lsharness.py WH_LOGIC: 0x06052000-0x060C0000, low RAM, slRandom; WH_NOISE zeroed). Run B: CPU cache
emulation data-only, 40% of fields sent nothing, a queue of 2. The script (lsharness.py wh_bits): seat 1 takes the title
and 11 EVENT HEAT, the others join with START, then everyone mashes A at their own pace with a still 60 runs in every
600 and B now and then.

| Run | Measured |
|---|---|
| step 1, 4 seats, 6000 runs | title, 11 EVENT HEAT, four joins at character select, speed skiing (1P/2P, then 3P/4P), ski jumping |
| 4 seats, 40000 runs | the same, then downhill, short track (four at once), skeleton, slalom, aerial's intro |
| held A/B, 4 seats, 70000 runs (B 9020 stalls), the build before the soft-reset mask | 1 differing run (33316: 0x060634B0, a camera angle, equal again the next run); from run 39704 one byte, the sound driver's count of busy retries 0x06062CF4 (masked since) |
| held A/B, 4 seats, 72000 runs (B 9274 stalls) | 1996 differing runs: 33316 as above, and short spans in 46090-53015 (being localised); equal from 53016 to 71999 |
