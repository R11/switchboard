# Virtua Fighter 2 (USA): two-player versus online, with the host's online save

Disc: Virtua Fighter 2 (USA) MK-81014 V1.005 (19951113), NAS `roms/sega/saturn/1_FIGHTING/Virtua Fighter 2 (USA) (RE)/`
(Redump "(RE)", Track 01 md5 59931fdb3d121315268ca2a6348ad8d6, 34 tracks); AAAVF2.BIN (the first-read file, 671548
bytes at 0x06004000) md5 1acdfa12fb33c818bfcd2f0a6a587323. Display name "Virtua Fighter 2 (Aether)", disc SBVF2, title
VIRTUA FIGHTER 2, match id 6D6A0788. Not in Aether's feed (mkaether.py) yet.

Verdict: feasible, built, not yet run. Everything below is from the disassembly and host tests; no bench run.

## Build

```sh
./build.sh                                                            # build/hook.bin
HARNESS=1 ./build.sh && VF2_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py vf2
VF2_CUE="SRC.cue" SB_XBAND_LIB=DIR /usr/bin/python3 -m unittest -v test_mkvf2         # host; prove_fail.py likewise
/usr/bin/python3 -I mkvf2.py "SRC.cue" OUT --name SBVF2 --lib DIR     # Sega's H2H layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBVF2.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save VFIGHTER_ON:002FC000:2CA8 --zero-unread --game-id 6D6A0788
```

mkonline.py SBVF2 does the last two. mkvf2.py --plain boots the stock IP with the hook in its tail (no modem; the hook
plays as the stock game). Rooms give VIRTUA FIGHTER 2 two lockstep seats, 2-byte pads, delay 6, and its title waits for
START (helper TITLE_START).

## The disc

mkfv.py's layout. The stock root (188 files, 4 sectors) becomes VF/; the new root (5 sectors) lists `0`, FLD_KNL.BIN,
VF/, VF2IP.BIN, VFINFO/, XBAND/, XBMAP.BIN, then the 188 game files again; VF/ is fid 4. The game's directory table
holds 200 records (0x06031C88: 0xC8 at 0x060A9CB0); the new root needs 197 with "." and "..". mkvf2.py refuses a root
past 200.

## The hook (VF2IP.BIN tail 0x06002E40-0x06003C14, 3540 of 4536 bytes; bss 0x06002270-0x06002360; mailbox 0x06003FF8)

- Boot (the IP's jmp literal 0xE28 -> hook_boot): zeroes S and G, takes START's seed and the session seed from the
  mailbox, zeroes 0x060A3F3C-0x060A7F40 and 0x060B1D28-0x060FFC00 (the game clears only 0x060A7F40-0x060B1D28), takes
  the staged save (header to bss, data to 0x060C8000, stage marker cleared), and in a session sets the play-time
  vblank callback (0x06037830) to rts. Zeroes low RAM and enters 0x06004000.
- Lockstep starts at the title's init (state table entry 1, 0x0605D370 -> 0x0602EEF0). There the hook patches the
  session words and literals, sets slRandom's state (0x060FFF34) to the session seed and the table RNG's indexes
  (0x06091D94/95) from it, zeroes the pad block's words (0x060AE9B2-B6, CA-CE) and drops the save data.
- Session words: the title's countdown to the attract movie (0x0602F18A bf -> bra; hook_pad also holds the countdown
  at 1 in mode 2, since START is taken only while it is 1..0x100), the soft reset (ABC+Start, 0x06004344: bra to its
  "no reset" return 0x060043CA), slSynch's bsr to slRandom (0x0604D2C8: the loaders call slSynch until a read
  finishes; hook_pad draws once a run instead), the play-time callback and the draw's FRT time of each task
  (0x06004898 sts mach,r0 -> mov #0,r0; the hair/spark update 0x0602E052 skips when two tasks' times pass 0xF00).
- One run per main-loop pass (0x0600406E): in place of its pad update 0x0603385C (literal 0x0600410C) the hook sends
  this console's port-1 pad, waits for the run's bundle and writes both ports into fake SGL records (port 1 at
  0x06002100, port 2 at +0x168; bytes 0-5 each), then calls the game's own update.
- Session literals: the 12 game literal pools of SGL's record pointer variable 0x060F9C5C point at `fake_per`; the 16
  of slSynch's call count 0x060FFC22 and the one of its low byte (0x0603DF48) at the hook's count, one a run; state
  33's two reads of SGL's per-port device counts (0x060F9C62/63) at a 1.
- Not needed (FV had them): VDP1 end status (no reader), a character-select overlay (none).
- Pause: Start on either pad (0x0600412A, from the pad block's edges), so it pauses both consoles alike.
- Built with -mhitachi. The entries run from the main loop, the save module and the state table; no hook code runs in
  an interrupt.

## The online save

One file: VFIGHTER2_X (name at 0x0609F898), comment "VF2 data", 0x2CA8 bytes from 0x0023C000 (options, records, play
statistics). BACKUP.BIN, loaded to 0x0023C000 at boot, is the fresh image (its first 0x2CA8 bytes; text after). Read
once, at boot (state 0): BUP_Init 0x06036F18 (lib 0x060C2000, work 0x060C6000), Stat per device, a probe Read into
0x060C8000 per device, then the Read into 0x0023C000. With none, it loads BACKUP.BIN, writes it and reads it back.

- Its own save: mkvf2.py renames VFIGHTER2_X to VFIGHTER_ON.
- The host's save in a session: staged at 0x002FC000; hook_boot keeps the header in bss and the data at 0x060C8000,
  the boot's own probe buffer (after BUP's 8 KB work area; the fight loader's work at 0x060CA000 is not used before
  the title). The data goes when the Read into 0x0023C000 succeeds, and in any case at the title init; later writes
  keep the header and reach only the host's backup RAM (patches/common/lssave.h LS_SAVE_DATA).
- The backup RAM calls: *0x06000354 through 10 literals (ops 1-10, SetDate from the RTC on every write) and BUP_Init's
  literal 0x06036F44, as FV. A write of any other file (the debug menu's) answers "full" alike.
- Unlocks: none. Dural is a select-screen button code (CHEATS.PAK MK-81014 "Play As Dural" pokes 0x0609836E and
  0x060A9BD6); the save holds no unlock flag. BACKUP.BIN is left as it is.

## Game facts (stock disc)

- Main loop 0x0600406E: CD status 0x0603375C, pad update 0x0603385C, soft-reset check 0x0600432E, pause 0x0600412A,
  the state's run (table 0x0605D360, 16 bytes a state; mode 0x060A7F40), draw 0x06004842, slSynch 0x0604D2C2.
  0x060E0034 counts down each pass unless paused (bit 5 of 0x060E002C).
- States: 0 boot, 1/2 title (countdown 0x140 - x; START -> 19, 0 -> 5/3), 5/6 interlude (-> 25 movie only from the
  title's attract path, else -> 1), 19/20 mode select, 25/26 the movie (MOVIE.BIN at 0x060B2000), 31/32 the save
  message, 35/36 device choice (internal and cartridge both hold the save).
- Pads: game block 0x060AE9B0, 0x18 a player: type, cur, edge, prev (active high). Soft reset: either cur == 0x0F00
  with a START edge.
- slRandom 0x0604D3A0 (x * 0x41C64E6D + 0x3039); slSynch increments gbr+34 itself; the table RNG 0x06024CD0 reads
  0x06091D98 by the indexes at 0x06091D94/95, drawn at boot.
- Overlays with code: MOVIE.BIN only (the attract path loads it; it reads the record pointer once).

## Bench checklist (not run)

1. `HARNESS=1 ./build.sh`, then test_hook.py on the Mac rig (VF2_CUE): fast, slow and jittered lines, the shared
   save, no save, offline.
2. Single console, plain disc: boot to the title, START, VS mode, character select, a fight; Options and records;
   the title sits at START (no attract) only in a session, so check the stock attract still runs offline.
3. Mac + MiSTer session, delay 6: 0 desyncs over a long VS run with K.O.s, ring-outs and rematches; equal bundle
   digests; both screens held at one run.
4. The session save: an option changed in the host's VFIGHTER_ON shows on both consoles; the guest's backup RAM is
   unchanged after; the host's written. 0x060C8000-0x060CACA8 not written between game entry and the boot read.
5. No save anywhere: both boots show the save message (mode 31) and reach the title; the host's console then has
   VFIGHTER_ON.
6. Pause from either pad.
7. Real Saturn and the MiSTer: FLD_KNL with a 5-sector, 197-record root (VF/ at fid 4) boots the game.

## Open

- 0x060C8000 as the data's home is static reasoning (BUP's documented 8 KB work area ends there; no literal writes it
  before the title but the probe Read); bench item 4 checks.
- Arcade mode in a session: game over goes to state 6 then the title, not the movie; the ending sequence after a
  clear is untraced.
