# Saturn Bomberman (USA): 8 players from one multitap read

Disc: Saturn Bomberman (USA) MK-81070 V1.003 (19970512), the Redump "(1S)" set on the NAS. The `6_NETLINK` copy
has a modified XBAND/XBAND.BIN; its 0KRNL.BIN is the same file.

## Build

```sh
./build.sh                                       # build/hook.bin (lobby-saturn-build image)
/usr/bin/python3 -I mkbomb.py "SRC.cue" OUTDIR   # OUTDIR/BM8.cue, untouched audio tracks linked
$RIG/.venv/bin/python run8.py OUTDIR/BM8.cue OUT # Beetle: cold boot -> 8-player battle, screenshots
```

## What the patch does

- Hook code is appended to `XBAND/H2HLIBUS.BIN` (loaded at 0x06002F00, 8850 bytes, ends 0x06005192) at
  0x060051A0, inside the file's existing 5-sector extent (room for 1390 bytes in all).
- 0KRNL.BIN (loaded at 0x06006000): the vblank pad read 0x06007454 calls SBL's per-get 0x06098EA4 through the
  literal at 0x06007514; the literal now points at the hook.
- The hook calls the real per-get, keeps record 0 (the real pad), fills records 1-7 from the bots and reports a
  six-player tap on each port (port 1: 6 pads, port 2: 2).

## Game facts (stock disc)

- Per-get output: 12 records of `[id, size, data16]` (data active low; id 0x00 size 2 = digital pad) packed in
  port order, plus 4 port bytes `[port1 type<<4 | ..., count, port2 ..., count]` (0x10 = 6-player tap,
  0xF0 = direct). The game adds the two counts into 0x0600606E.
- Game tables: 0x0600604A 12 words active high (0xFFFF = absent), 0x06006062 12 type bytes, 0x0600606E count;
  copied to the logical set 0x06006070 / 0x06006088 / 0x06006094 (count) / 0x06006096, OR of all at 0x060060AE.
- Players in the setup screen: MAN for every connected pad, OFF for the rest. Stage Normal allows 8, Wide 10.
- Title and setup menus answer pad 1 only; in character select each player picks with their own pad.
- Pad bits used: D-pad, A/C confirm, B cancel, Start pause, C drops a bomb (A did not, in the first battle
  test). The game keeps a full 16-bit word per pad; the buttons it reads in play fit in a byte.
- RNG: 55-entry subtractive generator, state 0x060BF4F8, index 0x060BF4F4, reset with the constant 1234 at
  0x0600A018 (entry 0x0600A0B4, referenced from 0x0600AE04, 0x0600BAC0 and the netplay code at 0x060296E4);
  draws via 0x0600A08C/0x0600A0B8/0x0600A0EC/0x0600A10E. No timer or RTC seed found.

## Open

- Whether the offline reset runs at boot only or per round, and how many draws the menus make per field.
- Frame rate with 8: not measured (no game-tick counter identified yet).
- Real hardware: not run.
