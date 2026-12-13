# Winter Heat (USA): two to four players online from the multitap mode

Disc: Winter Heat (USA) MK-81129 V1.001 (19980105), NAS `mister/Saturn/Winter Heat (USA)/` (Track 01 md5
3a10f37b8fec880a0981868242809b28, 30 CD-DA tracks); 00EXEC.EXE md5 402ec3902a283e084ac6f04398f57fb5. The XBAND build
(`7_XBAND/Winter Heat XBAND W16 rate2`, two consoles through the relay) was the retired disc SBWHEAT.

## Build

```sh
./build.sh                                                            # build/hook.bin (DIAG=1: the bench dump)
HARNESS=1 ./build.sh && WH_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook    # rig/lsharness.py
$RIG/.venv/bin/python ../../rig/whphase.py LSH.cue OUT [--spin 300000]          # the phase test (HARNESS=1)
../../rig/whphase-8257e3d.sh "SRC.cue" OUT                            # its failing half: 8257e3d's hook
../../rig/whwipe.sh "SRC.cue" OUT [--runs 12000]                      # the frame work in FRT ticks, wipes
/usr/bin/python3 -I mkwh.py "SRC.cue" OUT --name SBWH4                # XBAND layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBWH4.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save WINTERHT_ON:002FC000:8C8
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

Text in WHIP.BIN's tail 0x06003640-; more in 00EXEC.EXE's "SEGA" fill 0x06018000-0x06018D74 (no literal points into it
and no run so far wrote it); bss 0x06002100-0x06002800, in the IP's security code, dead once hook_boot runs; mailbox
0x06003FF8/0x06003FFC; the shared save 0x06002D48-0x0600363C (staged by the switchboard at 0x002FC000). Nothing of the
hook's is in 0x06002800-0x06002D47: Aether's in-game-reset stub, which the switchboard puts back during the boot.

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
  frame work (0x06027948 colour offsets, 0x06026AA4 the line window wipe, 0x0602DB24 a VRAM table fill, 0x06042C42 the
  pad tables) runs when the main loop's flag 0x06056D13 is set; a session runs it at the end of the step instead (at
  slSynch's entry, before its wait), and
  the callback's flag literal 0x06027884 points at a byte that stays 0. In the vblank-in callback it depended on when
  the step ended against vblank-in and vblank-out (slSynch waits on vblank-out), so one console could skip a frame's
  pad work or run it mid-frame. These are runtime literal patches (`patch`), put back when the call drops.
- Pads: SGL-style digital bits active high, `R L D U St A C B | R X Y Z L`. The step sends SGL's record as it reads
  it there: SGL refreshes it once a frame, after the frame's last vblank-in, so it is the pad both fields of the next
  frame would sample (one run sooner than sampling at vblank-in); A C B seen only at a vblank-in since the last step
  are added. The three low bits (A C B XORed between a frame's two fields: fill's first field) stay on the wire and
  the hook sends them 0, as the stock history holds one pad for both fields. A pad with U and D together drops D, so
  no pad reads as the helper's FFFF or FFFE. The wire is Bomberman's v3.
- A player with no pad reads record -1: the hook keeps a no-buttons record in front of the table (the stock table has
  SGL's "SEGA" fill there). Without it, whatever the hook kept there was read as a pad, and in Beetle the session
  left for the BIOS CD player 16 fields after arming.
- Records' dates: in a session the game's reads of SGL's status (six literals of 0x0600FA64; the RTC goes into every
  record and the save's checksum) go through `hook_stat`, a fixed 1998-01-05 12:00, from boot: two consoles that
  formatted their records at different times otherwise differ from run 0.
- The title's countdown to the attract demo (0x06061DC8 against the literal 0x06028BEC, 0x100000) never ends in a
  session: the title waits for START. The soft reset (A+B+C held and a START edge on any player's pad, back to the
  title) is off in a session (its mask, the word literal 0x06025342, 0x0700 -> U+D): the room's restart does that.
- The online save (notes/design.md, Online saves): mkwh.py renames the save's name string (0x0605242C) from
  WINTER_HEAT to WINTERHT_ON, so the disc never reads or writes the retail save, in a session or not. The game's backup
  RAM calls (SBL BUP 1.25's wrappers; literals 0x0601AA80 BUP_Init, 0x0601AA98 and 0x0601AC40 the BIOS table) go
  through the hook: in a session the BIOS's BUP_Init still runs (this console's devices reported to the hook only)
  and the wrappers reach a table of entries into patches/common/lssave.h's `ls_bup`: one internal device holding
  exactly the host's WINTERHT_ON, writes landing in RAM, the date stamp the save's own; on the host's console (own 1)
  a write also goes to its backup RAM through the BIOS's own table. A host with no WINTERHT_ON shares none, and every
  console's game makes the same fresh save (below), which the host's console then writes. Winter Heat has nothing to
  unlock that the save holds (its fresh save sets only options, the records' default names and times, and the RTC
  date in each record), so it has no unlocked default.
- The UART is read only in main-loop context: at the step, while waiting for a bundle, and through SGL's idle
  callback (gbr+972, which slSynch calls while it waits for the vblank), so the 16-byte FIFO is read through an event's
  two-field frame. No interrupt touches the cart.
- The check (lsnet LS_PARTS) comes in four parts by run: slRandom ^ the main loop's frame clock, SGL's fields per
  frame, the field count 0x06061DC4, and the drive's status code with HIRQ's PEND (CR1 and HIRQ read at the step).
- While the step waits for a bundle (lsnet LS_FREEZE) hook_vbl samples port 1 and does not call the game's callback.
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
- The save (0x0602613C at boot): read into 0x06060D0C, copied to the image 0x06060230 (0x8C8 bytes: CRC-16 at +0, the
  size at +2, "W_HT0.3" at +4, flags at +0xC, options from +0x10, five 64-byte tables at +0x50, eleven events' five
  records of 24 bytes at +0x2D0, more tables at +0x7F8, four 8-byte names at +0x8A8). The CRC (0x0602637A) is CRC-16
  0x8408 reflected, from 0xFFFF, complemented, over +0x10-0x8A7. A missing or bad save is rebuilt fresh (0x06025C08:
  zeros, the magic, options 29/1/2/1/4, the records from tables at 0x06056D14 and 0x06052104, dated by SGL's RTC).
  Either way the boot then writes the save (0x060260C2 -> 0x0602659C), as do options and new records (four more
  callers). Flag +0xC bit 1 is SGL's status word bit 0x200 at +16 (0x0600FFCC).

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
| held A/B, 4 seats, 72000 runs (B 9274 stalls) | 1996 differing runs: 33316 as above, and spans in 46090-53015 (bobsled), each 2-8 bytes in low RAM 0x0026D5A8-0x0026D75B: fields malloc'd effect objects never initialise, holding leftovers (one a return address into SGL's peripheral code, 0x0600F540); every other byte of WH_LOGIC equal in every dumped run; equal again from 53016 to 71999 |
| held A/B, 4 seats, 6000 runs, each fix taken out (a scratch build) | per-field pad history in the vblank: 8 differing runs; field counts per field: from run 8; frame flag not taken at the step: run 861; all fixes: 0 |
| held A/B, 4 seats, 6000 runs, the final hook (idle-callback UART) | 0 differing runs (B 699 stalls) |

## On a modem line (2026-11-28)

Mac rig, rig/whbench.py: rig/realsat.py Satiator-menu players in Beetle (pad-back-to-room kit, no cart), every call
through `dlink.py --line` and `--drop-on-boot 22`, the room from SAT1's page, rig/whplay.py on every console. Referents:
desyncs the host helper's (6-bit fold of slRandom ^ 0x06061DC8, every 4th run); digests SHA-1 over the bundles on each
helper; delays and frames/s the host helper's 10 s lines (frames/s counts runs: 30 is full speed in an event). The hook
before the UART change (the rig's Beetle consoles count 0 rx errors either way).

| Room, line model | Measured |
|---|---|
| 4 seats, 14400,15 (10 min) then 14400,60 (8 min) | 0 desyncs over 28906 frames; bundles 0-28799 digest eb257fb1747179d3 on all four; delay 6-13 (median 7) then 9-18 (median 9); 29-30 frames/s; stalls 33 / 49, 0 drops, 0 rx errors; speed skiing, ski jumping, downhill, short track, skeleton |
| 3 seats, 14400,15 (7 min) then 14400,60 (5 min) | 0 desyncs over 21270 frames; digest 0-20999 cc1024fc042a0ccd on all three; delay 6-12 then 8-9; 30 frames/s |
| 2 seats, the same | 0 desyncs over 19780 frames; digest 0-19199 0d32653466f46b0f on both; delay 6-12 then 8-16; 29-30 frames/s |

After GO the game sends SMPC 07 06, 03 0E 00 03 02 (SNDOFF/ON, SSHOFF, CKCHG352, MSHON, SSHOFF, SSHON) and 07 06: no
NetLink power cycle, no UART access by the game. CKCHG352 with the call up: as Megamix (its Open item).

## Four seats with the MiSTer (2026-11-28)

R11 = the MiSTer (Saturn_NetLink core, LAN, the NAS disc, rig/padd.py, room host), SATEMU = rig/macemu.py --satiator
(14400,15, drop 22), MACEMU = rig/macemu.py (lobby disc, real LAN), BOT4/BOT5 = rig/botround.py heat mode (BOT5
watching); real matchmaker, room -1. Referents as above (the host is R11).

| Session | Measured |
|---|---|
| B69D279F (match id 9E90BB37: UART read at steps only) | 4 live moves (BOT5 for SATEMU at P2 and back, for R11 at P1 and back): each a swap, 0 desyncs. R11's hook counted 20430 rx errors over 46114 frames (0 in the menus, growing in the events) and from frame 41936 its hash differed (6 against 15) with every digest equal (0-46199 e04a03f2b451c421 on all five): a bundle the MiSTer took wrong. A bot's START had paused the event from ~12500 |
| 71E2D9AF (21D578F8: FIFO drained in hook_vbl) | the MiSTer's game stopped at run 7623 on a black screen (ski jumping, between jumps), sending nothing; the others played on once R11 was moved out |
| D947DAEB (1242C543, installed) | 13454 frames, no moves: 0 desyncs, rx errors 18 at 3550 and 85 by 13055, 15-20 frames/s (SATEMU's helper had gone to rare sending: a stray process of this bench held a Mac core) |
| page switches, rig/switchbench.py | DEATH TANK ZWEI and back: restart DEATH TANK ZWEI all in 1.2 s, switch to WINTER HEAT 4P 16.9 s, restart it 17.9 s, 60 s of play after each, 0 desyncs. The first switch, to Death Tank, took over 240 s: whplay was pressing A on MACEMU's switchboard panel, which kept asking the host for P1 |
| 374A1D77 (1242C543) | 4 live moves at 3-min steps from frame 6443, each a swap, 0 desyncs, rx errors 75 by 16627; 16 frames/s in events. 22 runs after R11 came back to P1 (frame 16596) the MiSTer's game stopped at run 16618 on a black screen (downhill, between skiers), sending nothing |

Backup RAM: the MiSTer's Saturn saves folder before and after: one file, Sega Rally's, md5 ad35a2c5... both times, and
no new file: the game's writes went to the shared save in RAM. R11 had no WINTER_HEAT save, so every session shared
"none".

## Installed (2026-11-28)

- NAS `Saturn/online/SBWH4/` and `device-sdcards/satiator/real-hw-test-20261124/online/SBWH4/`, new: Track 01
  a26a1f757988adc0390744990379535d (match id 1242C543), SBWH4.cue 4760b8b7..., out.desc 34df9c7a...; the 30 audio
  tracks hard links of `Saturn/Winter Heat (USA)/`. The two earlier Track 01s of tonight are in
  `/volume1/games/sb-backup-wh4/SBWH4-*`. real-hw-test PATCH-YOUR-OWN (SBWH4, hook-wh, mkwh.py, README) and both
  MD5SUMS.txt updated; its DREAMPI/sbhelper.py is this helper. The old kit files, MD5SUMS.txt and DREAMPI helper are in
  `/volume1/games/sb-backup-wh4/real-hw-test/`.
- MiSTer: this helper in `.netlink/sbhelper/` (the previous one, 9780a12d..., and the state files in
  `.netlink/backup-wh4-20261128/`; sbhelper_state.json restored md5-identical after the bench),
  `/media/fat/netlink-mgl/sb-wh4.mgl`.
- DreamPi: this helper (`/home/pi/sbhelper/sbhelper.py.bak-wh4-20261128` is the one before), service restarted.
- MACEMU (/tmp/macemu): this helper (/tmp/macemu/sbhelper-wh4.py), SBWH4 in its online folder (/tmp/sbonline-wh4),
  left in the lobby.

## Open

- The MiSTer's game stopped on a black screen twice in a load between heats (ski jumping, downhill), both a few runs
  after a live move, both with SATEMU on a modem line; the Beetle consoles never did (rig: 0 in 70000 frames of three
  rooms; held A/B: 0 in 72000 runs). The hook does nothing during a load (no step, no UART access in the final build),
  so the suspect is the core: bytes arriving at the cart UART while the CD block reads (the helper sends bundles to a
  console that stopped reading). Megamix saw a MiSTer stall in a stage load too (its Open item). Not chased: core repo.
- The MiSTer sessions ran at 13-20 frames/s in events (full speed 30); the rig ran 29-30.
- Real Saturn: not run.
- The online save (host-only write, the rename) is not yet run on the bench: test_hook's save tests. The user saw
  scores lost between resets on hardware: every session's writes went to RAM only before this.
- The status word the game reads at +16 for the fresh save's flag is past hook_stat's 16 bytes in a session (G.idle,
  the same on every console): harmless, not the console's own value.
- The bobsled heap words (above) are leftovers of uninitialised fields; nothing seen reads them for game state.
