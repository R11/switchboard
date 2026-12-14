# Street Fighter Alpha (USA): two-player versus online

Disc: Street Fighter Alpha - Warriors' Dreams (USA) T-1206H V1.000 (Redump, 50 tracks, Track 01 26,535,264 bytes, md5
bdc3ac318f0b249b07399d7a7c4eeea4). 1STREAD.PRG (the first read, 321,499 bytes at 0x06008000, entry 0x0600D000; Capcom's
own task system over SBL) md5 9c2314abf1266f6143fd9ca5e82b160c; BACKUP.Z (the save overlay, at 0x06070000) md5
a0d267536f3079b2e471e7917aaa34a8. Display name "Street Fighter Alpha (Aether)", disc SBSFA, title STREET FIGHTER
ALPHA, two lockstep seats, 2-byte pads, match id E074E35A. In games.json and Aether's feed (v0.1, untested).

Verdict: built; host tests, the Beetle rig (one console against the helper's relay, the two-timing A/B, the save
cases) and the release disc's layout. No MiSTer or Saturn session has run.

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_sfa && /usr/bin/python3 prove_fail.py            # host cc
SFA_CUE="SRC.cue" SFA_DISC="OUT/AetherOnlineGames/Street Fighter Alpha (Aether)/Street Fighter Alpha (Aether).cue" \
    /usr/bin/python3 -m unittest -v test_sfa
HARNESS=1 ./build.sh && SFA_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py sfa (Beetle)
/usr/bin/python3 -I ../../mkonline.py SBSFA "SRC.cue" OUTDIR --lib DIR    # mksfa.py, then mkdisc.py
```

`mksfa.py --plain` keeps the stock boot and layout with SFAIP.BIN as the system IP, the grown 1STREAD.PRG and the
patched BACKUP.Z: an offline probe disc.

## The disc

Root: `0` (LOADER.BIN), SFA/ (the retail root's own sectors, 1STREAD.PRG first for FLD_KNL), FLD_KNL.BIN, SFAINFO/,
SFAIP.BIN, XBAND/, XBMAP.BIN, then the 231 retail records in stock order (ENDING/ among them, its sectors and its
parent SFA/ unchanged): 240 records, inside the game's GFS table of 255 (0x06053EBC). The game opens files by name.
1STREAD.PRG moves to new sectors after the last file with the hook appended at 0x060567E0; BACKUP.Z keeps its sectors
(same size). Track 01 grows; the audio tracks follow. SFAIP.BIN is the retail IP grown from 0x1800 to 0x2000 (a zero
tail holding the mailbox 0x06003FF8) with its jmp literal IP+0xF64 on hook_boot. The boot IP carries the eight area
codes (the retail one is USA only).

## The hook

Code 0x060567E0- (1STREAD.PRG ends 0x060567DB), bss after it, the rig's mailbox 0x06057600 (HARNESS), the shared save
0x06057800-0x06057FFF; GMAIN.Z loads at 0x06058000. 0x06002000-0x06008000 is the game's (BUP_Init's library and work
area, and buffers), so the IP tail cannot hold a hook.

- **Boot** (IP+0xF64): zeroes its bss, takes START's and the session's seeds. In a session it checks, then patches
  1STREAD.PRG in RAM: the main loop's literal of its frame wait (0x0600F2CC) points at hook_step and its bsr to the pad
  cook (0x0600F15E) becomes a nop. The staged save moves to 0x06057800, then HWRAM from 0x06058000 and LWRAM are zeroed.
- **Arming**: until the boot task's scene (0x06056630) reaches 8 (the intro, title, menus and play), each console runs
  its own boot (hook_step calls the frame wait and the stock cook). The logo scene runs from the vblank-in and its end,
  and the load that follows, land on different passes on different consoles. At the first scene-8 pass the hook
  zeroes the pass count (0x06036120), seeds the game's random word (0x0603613C) with the session seed and arms.
- **The step**, once a main-loop pass after the frame wait: waits while the music's command flag (0x06055E6C) is set
  (the vblank-out runs the CD-DA and sound queue; the intro and the menus wait on that flag, so without the wait a
  scene ends on whichever pass the drive finished), takes this console's pad (the first port holding a pad in SBL's
  peripheral data), steps, and writes both players' blocks (0x06039498, 0x060394A4: type 0, size 2, port = seat,
  held / before / pressed / released) as the cook writes them.
- An absent seat (FFFE) and the helper's sync (FFFF) read as a connected idle pad. The game never sees A+B+C+Start
  (its own reset, 0x0600F164, would jump to *0x0600026C on one console); the leave is lsnet's and returns through
  Aether's guard (no LS_NO_GUARD). A lost call resets the console (LS_DROP_RESETS).
- **Check word**: the steps, a sum over 0x06036100-0x060361FF (the random word, the pass count, the round state) and
  the blocks, and both held pads.

## Saves and unlocks

- BUP name `SF_ALPHA_00` (BACKUP.Z 0x060720C8), comment "ALPHA data", 0x7D4 bytes from 0x06072DF8: the header "Street
  Fighter ZERO", options, button configs, rankings and versus records; +0x7D0/+0x7D1 a byte sum and its complement,
  +0x7D3/+0x7D2 a weighted sum (odd bytes twice) and its complement, the only checks the read makes. The game reads it
  once at boot and writes it from the BACKUP menu.
- Unlocks the save keeps: +76 M. Bison (0x0600CC3C), +77 Akuma (0x0600CC3D), +78 Dan (0x0600CC3E), which SELECT.Z adds
  to the select screen's list (0x002F0CF4), and +79 (0x0600CC35), the mode select's TEAM MODE row (DEMO.Z 0x002F06DE).
  GMAIN.Z sets them in play. BACKUP.Z's no-save defaults (0x0607026A) end in a tail call through 0x060702CC,
  which mksfa.py points at hook_fresh: it sets all four, then makes the call. Offline and online fresh saves alike start
  unlocked; an existing save keeps its own flags.
- Under the online rule: the disc's save is SF_ALPHA_ON (never the retail one); BACKUP.Z's five literals of the BIOS
  BUP table and three of BUP_Init name the hook's (lssave.h), so in a session every console plays the host's save from
  RAM (mkonline `--save SF_ALPHA_ON:002FC000:7D4`), device 1 answers BUP_NON, and only the host's console writes back.

## Gates (emulator tier, Beetle with no cartridge)

- The hook's window: 0x060567DC-0x06057FFF was never written over 24,000 fields of stock play (logos, intro, title,
  menus, fights, pause and config screens, a BACKUP save), and no literal in 1STREAD.PRG or any overlay names it.
- Determinism: rig/lsharness.py's A/B (one console on time, one with cache data_only, 40% of fields stalled) over
  SFA_LOGIC (0x0600B880-0x060567DF, 0x06058000-0x060FFFFF, LWRAM) less SFA_NOISE (vblank flags and counts, the CD
  status, the music and CD-DA state, SMPC results, the sound queue, two bytes of the logo's leftovers): equal at all
  9,000 runs through the intro, the menus, VERSUS MODE, a match's K.O.s and the next match (test_hook).

## Open risks

- The music flag wait: if a CD-DA command never completes (a drive fault) the step never ends; the stock game spins
  on the same flag in places (0x06014A18). A long music fade holds the step for its length.
- The vblank-out can pick up a sound command mid-pass, so a task that reads 0x06055E6C in the pass that queued the
  command may see either value; the A/B has not shown it.
- Before arming (about 13 s from boot) the hook reads no FIFO: a RESET or a call drop then is not seen until the intro.
- Not exercised: the hop FLD_KNL -> SFAIP.BIN -> 1STREAD.PRG and the game's GFS over the 240-record root on the
  release disc; arcade mode, training and team mode in a session; the ending (ENDING/); returns on every console as
  host and guest; the Card Manager on Redump and TOSEC images; whether the hidden characters appear on the grid (the
  flags are set and TEAM MODE shows; the grid was not driven to them).
