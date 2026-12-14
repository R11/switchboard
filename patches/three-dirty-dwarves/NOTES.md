# Three Dirty Dwarves (USA): three players online, from the retail disc

Three consoles, one player each: console k's pad is P*k*. Made from the **retail Redump image** of Three Dirty Dwarves
(USA) (T-30401H V1.011, Track 01 md5 `14aad12cee42a5d1119cf3c8560e7d3a`) and Sega's XBAND files in `lib/`, as
Keriotosse and Guardian Heroes are. The game logic is **LikeAGFeld's Three Dirty Dwarves XBAND port** (val10-val12:
its hook sites, game addresses, pad logic `tdd_logic.h` and online rules), on this repository's lockstep transport
(`patches/common/lsnet.h`, `hook.mk`). Disc: SBTDD3 ("Three Dirty Dwarves (Aether)"); val12 itself stays an XBAND
build, not an input.

## Build

```sh
./build.sh                                        # build/hook.bin (TEXT2: hook_boot in .text2)
/usr/bin/python3 -m unittest -v test_tdd3         # logic, mk3dd.py, the user's rules (host cc)
/usr/bin/python3 prove_fail.py                    # every mutation fails its case or test class
python3 ../../mkonline.py SBTDD3 "Three Dirty Dwarves (USA) (RE).cue" OUT --lib LIB   # mk3dd.py, then mkdisc.py
TDD3_CUE="Three Dirty Dwarves (USA) (RE).cue" TDD3_DISC="OUT/AetherOnlineGames/SBTDD3/SBTDD3.cue" \
    /usr/bin/python3 -m unittest -v test_tdd3     # + the retail and built discs
```

`DIAG=1 ./build.sh` is the bench build (op log, reason word, lsnet's dump after ~2 s held at one run); it builds into
`build/` like the release, so run `./build.sh` again before mkonline (`test_tdd3` fails on a bench `build/hook.sym`).

The input is the retail disc only: `mk3dd.py` refuses any other Track 01 (val12, a region-patched copy such as one
with sectors 0-1 set to Japan, md5 `80cea1ac...`, and every other build); every track after 01 is the player's own.
All 80,823 Track 01 sectors rebuild from their 2,048-byte user data to the Redump md5, so a TOSEC image of the same disc
normalises to it. The 1,230 new sectors go after the last retail file (80,673) with a fresh postgap. The layout is
Sega's H2H one, built from the retail files:

- root: `0` = XBAND LOADER.BIN, FLD_KNL.BIN, TDDIP.BIN, XBMAP.BIN, GAMEINFO/{GAMEINFO.BIN, XBLIBNET.BIN},
  XBAND/{DRAMDB.BIN, XBAND.BIN, XBAND.DAT}, TDD/;
- TDD/ (the game directory, in the retail root's own two sectors, LBA 20): the 19 retail directories and every
  retail file at its retail LBA (259 files) but `0BOOT.DAT`, which moves past the last file and carries the hook image
  (.text and .data) after it. The directories keep their LBAs, so their `..` records (LBA 20) name TDD/. Seven files
  are patched in place (same LBA, same size): LOGO.OVL, DUKSEGA.BIN, STAGE2/7/10/13/14.OVL;
- TDDIP.BIN: the retail IP (0x2000 bytes) with `hook_boot` (.text2) at 0x06003400 in its zero tail and the AIP's jmp
  literal IP+0xE48 (the AIP at +0xE40, `mov.l; nop; jmp @r1; nop`) on it. 0x06010000 is in the IP only there and at
  the header's first read (+0xF0); mk3dd refuses another;
- the boot IP (sectors 0-15), as the user's XBAND ports have it: the retail header with area JTUBKAEL, IP size
  0x1000, first read 0x00280000, the retail security code, Sega's eight area blocks (U and T equal the retail ones)
  and a jump to the LOADER: every region boots;
- GAMEINFO: game id 00010004 (val12's), title `THREE DIRTY DWARVES 3P` (the helper's `ROOM_GAMES` has
  `("THREE DIRTY DWARVES 3P", 3, K_LOCKSTEP, 2, 6)`), the XBAND description cleared, IP TDDIP.BIN.

mkonline runs mkdisc with `--mailbox 060FC0FC --save 3DWARVES_ON:060FC000:10 --zero-unread`. This hook (hook.bin md5
`7a507dcf0b5f6a4ffb27e373a781836e`, code+data+bss 7,268 of 16,128 bytes at 0x060FC100, the image 6,876 bytes, .text2
208 of 3,072 at 0x06003400) gives match id **5DCA2C16** and Track 01 md5 `ee9f59ec6f991ff356a4bd96296b3b88` with
switchboard.bin f217972c (built at 6c3b669; another switchboard build gives another Track 01, the same match id). Two
builds gave the same Track 01.

## What it hooks, and why

val12 changed 45 words of the original game (measured: a byte diff of all 18 code images, retail vs val12); every one
reads its retail word on this disc. mk3dd checks all 46 sites (`SITES`: val12's 45 and the sync read loop's
0x06037818) against the retail word before it writes any, and writes 39: 36 to this hook's entries, the three heap-end
words to the carve. Seven stay retail (val12's name barriers and video keepalives: no barriers or foreground keepalives
in lockstep). LOGO.OVL's save name `THREE_DIRTY` (0x060632D4, its one string for Stat, Read and Write) becomes
`3DWARVES_ON`.

| site(s) | here |
|---|---|
| frame sync 0x0602E8F4, VBL-IN 0x0602904C, SMPC parser 0x0602EC0C, FS init 0x06028E54 | bring-up at the first frame, one `ls_step` per frame, the VBL reads the UART and sends lsnet's keepalive, the parser puts the exchanged block back |
| 11 load-by-name words, LOGO load 0x06028E7C, DUKSEGA load/post-video | one old-run STALL before each load; the ending quit; the INTRO skip |
| 0x06037818, GFS_NwExecOne in the sync read loop 0x060377B4 (every GFS_Load/Fread, all with SR.I = 15) | the masked-field clock: the FIFO read and lsnet's keepalive however long the load |
| pause loops, CONTINUE, exit request, LOGO soft reset, pad resets, cdgate (0BOOT + STAGE14), R1 fade (0x0602E950/54) | the user's rules, unchanged |
| LOGO's 5 BUP words | the host's save online (below) |
| DUKSEGA VBL 0x060605EC | the VBL's UART work during videos |
| DUKSEGA MEM_Malloc words 0x06061858, 0x060618A0 | the user's allocation guard (below) |
| 3 heap-end words: 0BOOT 0x06029F24, LOGO 0x06061648 0x060FFFFC -> 0x060FBFFC; DUKSEGA 0x060600C8 0x06100000 -> 0x060FC000 | the user's 16 KB carve: the save, the mailbox and the hook live above it |

**Boot (`hook_boot`, replacing val12's stub loader).** The switchboard copies TDDIP.BIN to 0x06002000, writes the
mailbox and the session's save, and enters the IP; FLD_KNL loads TDD/0BOOT.DAT (+ image) to 0x06010000; the game's own
AIP then jumps to `hook_boot` in place of 0BOOT. It copies the image from 0x0604B708 (cache-through: the CD load wrote
it) to 0x060FC100 before 0BOOT's bss clear (from 0x0604B708) takes it, zeroes LWRAM (TDDLO's reload is checksum-gated
on LWRAM: every console starts it zero), 0x06004000-0x06010000, 0x0604B708-0x060FC000, 0x060FC040-0x060FC0F0 and the
hook's bss to 0x06100000 (what val12's stub zeroed, plus the image's transit; a range holding the stack pointer stops
1 KB below it: `t3_zero_range`, case boot), and jumps to 0x06010000. It keeps the save (0x060FC000-0x060FC03F) and the
mailbox (0x060FC0F0-0x060FC0FF) and writes nothing below 0x06004000: Aether's guard home 0x06000034, SYS_EXECDMP
0x0600026C, guard 0x060003C0-0x060003FF and stub 0x06002800-0x06002D47 are outside every range (`test_tdd3` case
boot; `test_igr_ranges` covers this hook and its save). It calls nothing before the jump; no cache purge is added
(the retail AIP's jump has none either).

**The return.** Unchanged: the ending (the LOGO load at 0x06028DAC) and CONTINUE's No or countdown end the game for
everyone at one run (`ls_sysres`, through Aether's guard); a player's A+B+C+Start is R11's leave (LEAD 0x80; the host's
ends it for all, anyone else's takes only that console out); the helper's RESET and a carrier lost in `ls_wait` reset
the console. The game's own soft reset and in-game exit request stay off online. val12's stub copied 0x8000 bytes to
0x06002000 after the switchboard had put Aether's in-game-reset stub back at 0x06002800 (inferred from mk3dd's old
copy table, not measured); on this disc nothing writes there after the IP copy. Over the 18 code images the only pool
literals in Aether's windows are 29 of 0x0600026C, each read by the next instruction (`test_tdd3` Guard, with the
retail cue).

| val12 (XBAND, 2 consoles) | here (lockstep, 1-3 consoles) |
|---|---|
| XBLIBNET exchange per frame, DIAL port 1 = P1, WAIT ports 1/2 = P2/P3 | `ls_step()` per frame: this console's pad (port 1, else port 2) up, the run's bundle in (lsnet.h, 2-byte pads); seat k is P*k*; a seat absent at run 0 or past the session is an unplugged pad |
| DIAL's RNG, counter, BUP record adopted at bring-up | RNG = the helper's session seed, VBL counter = 0, pads reset, on every console; the BUP record is the host's from the first read (below) |
| load / name / CD-outcome barriers, video long ops | none: a slower load only makes the others wait at the next step; the CD poll still completes inside the step (cdgate) |
| quit to XBAND (ending, CONTINUE No) | the same exits (every console does SMPC SYSRES at that run); a player's A+B+C+Start is R11's leave |

- **lsnet.h:** `LS_SEATS 3`, `LS_PADW 2`, `LS_TX_MASKED`, `LS_KEEPALIVE` (info 0; `load_note()` sends STALLs),
  `LS_DROP_RESETS`, `LS_READ2`. `fatal()` (a CD read stuck 30 s, an unreachable BUP entry, the allocation guard)
  stops masked and silent; its helper hears nothing and the host plays the seat as an idle pad.
- **Concurrency:** the main context's lsnet calls run masked, except `ls_wait`, during which `t_in_wait` keeps the VBL
  off the UART. The SMPC parser touches no lsnet state.
- **Pads on the wire:** the game's word (b0 Down .. b7 Start .. b12 L) maps one to one to the two bytes
  (R L D U St A C B | R X Y Z L), so A+B+C+Start is 0x0F00. No pad the hook sends is 0xFFFF or 0xFFFE.
- **A step's pad:** the presses since the last step and the pad now, only the pad now after more than 8 fields
  without a step. St, A, C and B go up all four only when one parse held them together.
- **Keepalive:** lsnet's, every 30 fields while nothing else went up; each load-by-name first sends one old-run STALL.
  The game reads files with SR.I = 15, so the sync read loop's GFS_NwExecOne polls the SH-2 FRC (0xFFFFFE12/13, TCR
  0xFFFFFE16's clock, 55,983 ticks a field at phi/8) and does the VBL's work for each whole field that went by.
- **Hash:** the step's check word (the RNG; once the counter is lockstepped also the counter, both fade counters, the
  pause flag and the exit timer), folded into lsnet's 6 bits.
- **Saves (notes/design.md, Online saves; as SBBOMB and SBKER4):** the disc's own save is `3DWARVES_ON` (9 bytes),
  offline too. LOGO's Stat, Write and Read go through `ls_bup` (`patches/common/lssave.h`): offline the console's own;
  in a session (`t_seats`, from the mailbox at the first FS init, before LOGO) every console plays the host's record,
  which the switchboard leaves at 0x060FC000 (`LS_SAVE_MAX` 0x10), and only the host's console writes it back. A host
  with no save: every Read says not found and LOGO writes the game's own defaults (0x06062FA8) on every console; no
  `--save-default`. LOGO(1) reads and decodes the record before the first frame hook, and the decode's PLAYERS item
  clamps against this console's own pad count (0x0605872E): the user's val6 hardware desync H3. So an online Read gives
  PLAYERS (rec[2] bits 7-6) as the defaults' 1 on every console (`t3_rec_online`, case recfix); `players_auto` sets the
  players from the exchanged count at every step, as before.
- **Allocation guard (the user's fix round 2, restored; offline and online):** DUKSEGA's malloc wrapper 0x06061830
  (kind in r5) and calloc wrapper 0x06061860 (kind in r6) call MEM_Malloc through 0x06061858 / 0x060618A0, which point
  at `tdd_duk_malloc` / `tdd_duk_calloc`: a NULL stops the console with `D6013DD5` (DETAIL = size) or, for kind 2
  (the wrapper's fixed LWRAM fallback 0x00200000), `D6013DD6` (DETAIL = size << 8 | kind) (case alloc).
- **Mailbox 0x060FC0F8/0x060FC0FC** (session seed, START seed `4C53 <seats> 02`): above the carve, below the hook;
  the hook reads and clears it at the first FS init.
- **Hook memory:** 0x060FC100-0x06100000 (`hook.ld` asserts the end); the retail heaps ended at the top of HWRAM.
- **SHC:** every game routine is called through a volatile pointer; every entry the game calls goes through a thunk
  that saves MACH/MACL/PR, or is register-only asm (R1); built with `-mhitachi`.

## Evidence

- `test_tdd3` (host cc; 42 tests, none skipped with `TDD3_CUE` and `TDD3_DISC`): 11 logic cases against
  `helper/sbhelper.py`'s encoders (seats, wire, local, padmap, apply, clock, uppad, leave, boot, recfix, alloc), 10
  source rules on hook.c; Retail (only the Redump Track 01; every site and the save name and nothing else; a file that
  is not retail refused; 0BOOT.DAT + image; TDDIP.BIN; the boot IP; the split; the retail cue); Boot (order, cache-through
  read, one jump out, its link); Save; Customisations (every site reads its retail word on the retail files); Guard;
  Online (mkonline's entry, out of the release until merge); Layout (the built disc: the 278 entries under TDD/ at
  their retail LBAs, the 8 patched files, untouched files, TDDIP.BIN, the boot IP, GAMEINFO, LOADER first, the audio
  tracks untouched). The wire itself is `patches/common/tests/test_lsnet.py`'s.
- `prove_fail.py`: 81 mutations (39 of the logic, 12 of hook.c's source rules, 30 of mk3dd.py, hook.c, the Makefile,
  mkonline.py and test_igr_ranges.py against test classes on a copy that passes unchanged), each caught.
- Mednafen 1.32.1 (`ss.cart none`, offline, a probe of the built disc with TDDIP.BIN as the system IP and the root on
  TDD/; emulator tier): `hook_boot` copied the hook and entered 0BOOT; title, START GAME, the Streets of Bronx map,
  STAGE1 play, CONTINUE's countdown to the title, the INTRO video. 320 mode (TVMD 0x8000, HRes 0, Clock28M 0) at the
  title, in STAGE1 and at CONTINUE. In every state after boot: the hook's .text equals build/tail.bin, 0x06010000 equals
  0BOOT.DAT, 0x06002800-0x06002D47 still holds the IP's bytes (nothing wrote the stub's window), and 0x06000034-0x0600007F,
  0x0600026C and 0x060003C0-0x060003FF never changed. Offline it saved as `3DWARVES_ON` (scratch backup RAM).
- Heap with the carve (Mednafen, walking the game heap's free list, head cell 0x0604AC34, and SBL MEM's, 0x0605B280):
  STAGE1 3,584 bytes free (largest block 2,448); the retail disc at the same point 1,432 free: STAGE1 fills HWRAM
  either way, and with the carve about 18 KB of its allocations take the game's own fallback (STAGE1 played). Title
  563,168 free, CONTINUE 571,112; the INTRO video's MEM heap 62,912 free. Other stages and videos: not measured.
- The rig runs (Aether's bench, three modem-kit Beetle consoles: 12,000 frames with pauses, all 15 stages by the bench
  op, CONTINUE Yes and countdown, the ending, two consoles, the leave as host and as guest) were of the val12-based
  build before lsnet.h; the game logic is the same, the boot, the save and the allocation guard are not. Not re-run.

## Open

- This disc: not run on the rig, MiSTer or hardware. Measure there: the switchboard launch to the first run on every
  console, the host's save written and read back on every console, every return through Aether's guard as host and as
  guest, a US and a Japanese console (the JTUBKAEL boot IP), CDDA per stage (Track 01 grew by 1,230 sectors; no code
  image names a track's LBA).
- The heap in every other stage and video with the carve; the bosses, a natural win and STAGE14's boss race.
- Inherited, not re-measured: the counter's +1 per step, the fade's spins without a step.
- A TOSEC image through the Card Manager: not run (the user-data rebuild says it normalises).
- The Satiator's behaviour after SYSRES (back to the switchboard image, or to the menu) is not measured.

## Credits

LikeAGFeld: the Three Dirty Dwarves XBAND port (val10-val12: its hook sites, pad logic `tdd_logic.h`, the cdgate and
STAGE9 fade fixes, the heap carve, the allocation guard, the all-region boot IP, and its online rules: INTRO skip,
CONTINUE and ending exits, inert exit request and soft reset), which this disc carries. R11: the switchboard, lsnet.h,
lssave.h, hook.mk, mkdisc, mkonline and the lockstep hook pattern.
