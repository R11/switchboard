# Guardian Force (Japan): can it get a two-player co-op lockstep hook?

Disc: Guardian Force (Japan) T-9905G V1.002 (19980518), NAS `roms/sega/saturn/2_SHMUP/Guardian Force (Japan)/` (Track 01
data md5 bcfc800d2697f324f4092d0f3c0b1286, 8961 sectors; Track 02 is the data-disc warning, d97dfba2...). First read
`0.BIN` (57,248 B, md5 f453e223e7014ebfb3c56dc66db95fd9, at 0x06005000); the game kernel is `KERNEL.BIN` (273,904 B,
md5 86247608642fc284b45d8140386500d6, at 0x06016000). The hook, the disc builder and the tests are built (Build,
below); nothing has run on a bench yet.

## Verdict

**Feasible, and built.** The game is an ST-V port on SGL with its own "HGL" kernel. One kernel function, the frame
function 0x06016950, is called once per game frame by every scene's loop (title, stages, ranking, ending), and its
slSynch call is one literal: that is the step. The game's generator is seeded with 0 at every scene change. Disc reads
during play either block or are consumed by blocking reads. The caveats:

1. **Pads are read in the vblank interrupt**, every field, into three words the frame function latches. A session
   turns that call off and writes all three words at the step (with three equal words the latch gives that pad
   whatever the last frame's was), and the kernel's record reads go to a session table of two pads.
2. **Two more vblank jobs**: the credit/coin bookkeeping (0x0602F1C4, which counts pending coin pulses one per field)
   runs once per step in a session instead, and the A+B+C+Start soft reset (0x0601E884) answers 0.
3. **The character stream** (`MCV_ST?.BIN`, sprite groups read into a 64 KB ring as a stage runs) fills at each
   console's CD speed, but its consumer blocks until its bytes are in (slSynch in a loop, no step), so the game sees
   the same bytes at the same step. The BGM loader (TON/SEQ) also runs at CD speed; nothing but the ending's
   end-of-music wait reads its state.
4. **KERNEL.BIN is reloaded at every return to the title**, so its literals are patched on the disc.

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_gf && /usr/bin/python3 prove_fail.py            # host cc only
GF_CUE="SRC.cue" GF_LIB=<Sega's XBAND files> /usr/bin/python3 -m unittest -v test_gf  # + the executables, both discs
HARNESS=1 ./build.sh && GF_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook   # rig/lsharness.py (Beetle)
/usr/bin/python3 -I mkgf.py "SRC.cue" OUT --name SBGFORCE --lib DIR   # lockstep layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBGFORCE.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save GUARDF_ON:002FC000:1D0 --game-id 0630E1E1
/usr/bin/python3 ../../mkonline.py SBGFORCE "SRC.cue" OUTDIR --lib DIR    # both steps, as a release disc
```

mkgf.py --plain boots the stock layout with the grown IP as the system IP (no modem; the hook plays as the stock game).
Rooms give GUARDIAN FORCE 2P two lockstep seats, 2-byte pads, delay 6 (helper ROOM_GAMES, match id 0630E1E1, crc32 of
"GUARDIAN FORCE 2P lockstep"). Not yet in the Aether feed (mkaether.py DISPLAY_NAMES gets "Guardian Force (Aether)"
when it goes in).

### The disc

Every stock sector of Track 01 stays; the stock root becomes GF/; after the last data sector come the path tables, a
one-sector root (`0` = LOADER.BIN, FLD_KNL.BIN, GFIP.BIN, XBMAP.BIN, GF/, GFINFO/, XBAND/), GFINFO/ and XBAND/. No
record points past Track 01, so only the warning track moves (8961 -> 10070 sectors). 0.BIN's GFS_SBL 2.12 reads the
boot-directory field 0x06000CCC (0x06006540), so the game finds its files under GF/ as Winter Heat's do under WH/.
GFIP.BIN is the IP grown to 0x2000 bytes (size field 0x1800 -> 0x2000) with the hook at +0x12C0 and the jsr literal
IP+0xFB4 -> hook_boot. 0.BIN is stock. KERNEL.BIN is patched in place:

| KERNEL.BIN literal | stock | hook |
|---|---|---|
| 0x06016B68 | 0x060108E6 (the frame function's slSynch) | hook_step |
| 0x06016930 | 0x0601E0A8 (the vblank's pad read) | hook_vbl_pad |
| 0x06016934 | 0x0602F1C4 (the vblank's bookkeeping) | hook_vbl_book |
| 0x06016944 | 0x0601E884 (the vblank's A+B+C+Start check) | hook_vbl_reset |
| 0x0601E14C, 0x0601E194, 0x0601E1C0 | 0x0600E6F0 (SBL's record pointer) | hook_per |
| 0x0601C594 | 0x06000358 (BUP_Init) | hook_bup_init_ptr |
| 0x0601C650, 0x0601C77C, 0x0601C854, 0x0601CA34, 0x0601CADC | 0x06000354 (BIOS BUP table) | hook_bup_tbl |
| 0x060489F0 | `GUARD_FORCE` | `GUARDF_ON` |

### The hook (GFIP.BIN tail 0x06003310-0x06003ED3; bss 0x06002100-0x0600249B; save 0x060025FC; mailbox 0x06003FF8)

- Boot (IP+0xFB4): zeroes its bss, takes START's seed, copies the staged save (header and data, 500 bytes) from
  0x002FC000 and clears its marker, zeroes 0x06012FA0-0x06100000 and low RAM (the kernel's heaps, 0x00200000- and
  0x060B8000-, are never cleared, and after a launch they held the switchboard), sets hook_per to SBL's records
  0x0600E92C, enters 0.BIN.
- The step (hook_step, in place of the frame function's slSynch, before its latch): slSynch; arming at the first
  frame of a session (hook_per to the session's 30 records, P1 record 0 and P2 record 1 as digital pads, nothing else
  connected; SGL's slSynch idle callback 0x060FFFCC reads the FIFO, LS_READ2); the bookkeeping 0x0602F1C4 once; this
  console's pad (its first connected pad record, digital or 3D pad buttons) goes up, the bundle comes, and each
  player's pad goes into its record and the three words 0x0605426C / 0x06051698 / 0x06055484. A lost call disarms:
  the idle callback and SBL's records come back, and the vblank's calls run as stock.
- The vblank handler's three calls run only outside a session.
- Check: a sum over the generator's 55 longs and both players' state (0x0600400C-0x0600406B), its index, the frame
  count 0x060517C0.
- Saves: lssave.h behind the BIOS table (entries 0-10, Verify with its own entry); in a session BUP_Init reports this
  console's devices to the hook only and gives the kernel one internal device, so its scan (0x0601C5D0) picks device 0.
- Sizes: code 3088 of 3384 bytes (HARNESS 3092), bss 924 of 1276.

### Tests

- test_gf.py Logic (host cc): padmap (3,005 records over 8 ids: none goes up as FFFF/FFFE or with bits 0-2; each
  reaches the pad word as 0x0601E0A8 writes a digital record's data; a 3D pad's buttons go up, where the stock read
  gives FFFF), latch (2,000 triples against 0x06016A2A-0x06016A46 written out instruction by instruction; three equal
  words give that pad), wire, bundle (200 runs of the helper's encoder), recs (0x18 bytes; ids 02 02 then FF), cfg,
  check, save (the host's served, only the host's Write reaches the real BUP, Stat answers device 0 only, an oversize
  Write refused).
- test_gf.py Source: hook_step's order and its three words, the lost call, arming once, disarm, the idle callback, the
  vblank calls, the BUP config, hook_boot's order, mkgf.py's literals and addresses against hook.c, the save layout
  across hook.c, hook.ld, mkgf.py and mkonline.py, the hook's origin past the IP's work RAM.
- test_gf.py Disc (retail image, run here): the latch, the pad read, the save sum and the default copy are the bytes the
  models came from; the save's parts table; every kernel pool word of SBL's record pointer and of the BIOS BUP table is
  a patched one, none in an overlay; the kernel's literals of 0x0601E0A8 and slSynch are the known ones; no
  executable points into the hook homes (bar the stage data word 0x060038E3); KERNEL.BIN differs only at the literals
  and the save name, every other executable is stock; both IPs carry the hook and the jsr; GF/ is the stock tree and
  the path table lists it; the audio track is the source's.
- prove_fail.py: 53 mutations (gf_logic.h, lssave.h, hook.c, hook.ld, mkgf.py), 0 survived.
- A release-style disc (mkonline.py SBGFORCE with saturn/reference's XBAND files) carries match id 0630E1E1 and title
  GUARDIAN FORCE 2P (test_manifest.Built OK).
- test_hook.py (Beetle, rig/lsharness.py game `gf`) and rig/lsroom.py `--game gf`: written, not run.

## Game facts (stock disc)

- **Boot.** IP size 0x1800, first read 0x06005000. After the AIP the IP's own code (work RAM 0x06003290-0x060032AB)
  `jsr`s through IP+0xFB4. 0.BIN: GBR and stack 0x060FFC00, clears its bss 0x06012FA0-0x06014AF3, SGL, GFS_SBL 2.12
  (GFS_Init, 2 files, a 128-record directory), loads CHR_COM.MF / CHR_TST.MF / CHR_GAM.MF to 0x002A3000 / 0x002A3500
  / 0x002A9000 and SDDRVS.TSK to 0x060F0000, zeroes the shared block 0x06004000-0x06004FFF (it lives across scenes:
  players, options, scores, credits), then loops: the scene byte 0x06004002 picks KERNEL.BIN (0x06016000, always for
  the title, else once) and an overlay at 0x06064000 (TTL, STP, STA-STG by `"ST" + letter`, RNK, END, BAD; STV.BIN,
  the arcade's, is not on the disc), then calls the kernel's entry.
- **Libraries.** SGL in 0.BIN (slSynch 0x060108E6; slRandom 0x060109DC, called only by slSynch) and partly in each
  overlay and the kernel (slIntFunction 0x06042D1C); SBL SMPC (records via 0x0600E6F0 -> 0x0600E92C, 30 of 0x18
  bytes); BUP through the BIOS.
- **Memory.** Kernel heaps: pool 0 0x00200000-0x002A2FFF, pool 1 0x060B8000-0x060EFFFF (0x06016300 allocates). Low RAM
  above 0x002A3000 holds the CHR files; 0x002D0000-0x002DFFFF words in the stages are data.
- **Frame structure.** Each overlay's loop (TTL 0x0606476C, the stages' 0x0606476C and 0x06067B82, and in their inits)
  calls the frame function 0x06016950: unless 0x0605429E (written 0 only, a debug gate), it sets the frame-ready flag
  0x060498E8, copies colour and VDP1 buffers (0x06016BB4), calls slSynch (0x06016B68's literal), latches both pads
  (0x06016A20), applies autofire (0x06048A14 tables, the frame count 0x060517C0), maps the keys (0x0601E3FC) and runs
  the demo record/playback (0x0601E330), then the BGM loader's step (0x0601EB58). The overlay loop counts frames in
  0x060517C0 (main context; 0 at each overlay's start).
- **Interrupts.** SGL's user vblank function 0x06016834 (installed by 0x0601681C): the vblank count 0x0604AEB0, the
  flip when the frame is ready (else a dropped frame, 0x0604AEB4), the pad read 0x0601E0A8, the bookkeeping 0x0602F1C4,
  the soft reset check 0x0601E884 (ORed into 0x06058380), tray open -> the BIOS CD player. The slave SH-2 is SGL's.

### Pad read

- 0x0601E0A8 (vblank, and once from the scene init 0x0601DF76): 0x0601E198 scans the 30 records for digital ones
  (id 0x02) into the mask 0x0604C34C; for each player the record 0x06048A0C[i] gives its data word if digital, else
  0xFFFF; then 0x0605426C[i] = pad, 0x06051698[i] &= pad, 0x06055484[i] |= pad. A 3D pad (id 0x16) reads as no pad.
- The latch (0x06016A20, once per frame): `new = last ^ ((and ^ last) | (or ^ last))` into 0x06051798, then both
  accumulators restart from 0x0605426C. Readers then use 0x06051798, the autofired and key-mapped 0x06051630 /
  0x06051D10.
- Players: 0x0601E1C8 gives P1 and P2 the first two connected digital records from the mask, at each scene init
  (0x0601DDDC, after the first frame) and from the title; 0x0601E160 asks whether a player's record is digital.
- Pad layout: SBL's data word, active low (`R L D U St A C B | R X Y Z L 1 1 1`).

### RNGs and time

- **The game's generator** 0x060281A0 (638 literal sites): a subtractive (Knuth) generator, 55 longs at 0x06051390,
  index 0x06051470. Seeded by 0x060280D8 with 0 at every scene change (0x0601619E, from 0x0601617C when 0x060497F4 is
  0), with 0 for the demo (0x0601E2D0) and with 0x444 in the ending (END 0x06074AC2). No time or hardware seed.
- slRandom advances only in slSynch and has no other caller.
- No HCNT/VCNT/FRT read in the kernel or the overlays (0.BIN's HCNT reads are SMPC gun code). The vblank count and the
  dropped-frame count have no reader but a debug benchmark (0x0602DFE0).
- **Vblank-run state**: the bookkeeping 0x0602F1C4 keeps credits and coin counters in 0x0600424C- (a coin request
  0x060496B8 is turned into credits one per field) and plays the coin sound; in a session it runs once per step. The
  overlays' frame count and autofire are main-context.

### Disc reads

- Blocking: the kernel's loaders (0x0601D104, 0x0601D290 the demo, 0x0601D3A4) and ResMan; 0.BIN's scene loads.
- The character stream (0x0601D5C4-0x0601D988, state 0x06058580, a 64 KB ring from pool 1): opened per stage
  (`chr_grp_data[].mcv_file`, MCV_ST?.BIN), filled by 0x0601D814 from each overlay's loop and 0x060061B8 (GFS's
  server) at CD speed. Its only reader 0x0601D988 is called from 0x0602A9BC after 0x0602A964 has waited for enough
  bytes: slSynch, the stream step and GFS's server in a loop, up to 180 tries, then the BIOS CD player. A polled
  loader 0x0601D480 / 0x0601D53C has no caller.
- The BGM loader (0x0601F580, from the frame function's tail): a polled background read of TON/SEQ, then the sound
  driver; requests (0x0601EB98) are fire and forget, play starts when loaded. The ending waits for the music's end
  through the driver's status (END 0x06076278).
- Music is sequenced; no CD-DA.

### Saves and unlocks

- BUP name `GUARD_FORCE`, comment `ｶﾞｰﾃﾞｨﾌｫｰｽ`, **0x1D0 bytes**: the kernel's table 0x060489D8 lists three parts,
  copied out and back in order: 0x0604C300 (4 B: the image's byte sum of +8.., 0x0601C878), 0x0604C334 (4 B: 1),
  0x0600406C (0x1C8 B: five score tables of 10 x 8 bytes in 88-byte slots, then 16 option bytes at 0x06004224:
  +0 and +1 options (defaults 2 and 3), +2 the sound mode, +3/+4 each player's button type, +5-+12 their custom keys, +13-+15
  unidentified). With no save 0x0602FB3C fills the block from 0x06049718 (scores) and 0x06049768 (options
  02 03 00 00 00 07 0A 08 09 07 0A 08 09 00 00 00).
- Calls: the kernel's backup code only (BUP_Init 0x0601C4F0, device scan 0x0601C5D0 over devices 2, 1, 0, Dir
  0x0601C694, save 0x0601C8A4 with SetDate, load 0x0601CA54); TTL and RNK only name the file.
- **Unlocks: none found.** The block is scores and options; no option is hidden behind a flag in the code read, and
  Aether's CHEATS.PAK (T-9905G) has only Infinite Bombs (0x06004019), Infinite Lives (0x06004018) and Max Level
  (0x0600401D, 0x06004016), all P1 state in the shared block; its T-19905G record (another product number) uses
  addresses this disc's executables do not have.
- **Sound mode**: each overlay's init (0x06064AA2) copies the console's own SMPC memory bit 0x200 into option +2 and
  back, so that byte is each console's in a session too. It only reaches the sound driver (0x06058DE0+3) in the code
  read; it is outside the desync check (bench item).
- **Under the online rule:** mkgf.py renames `GUARD_FORCE` to `GUARDF_ON`; in a session every console sees one
  internal device holding the host's GUARDF_ON (others answer BUP_NON), kept whole at 0x060025FC all session, and only
  the host's console writes back. A host with no online save shares "none" and every console builds the kernel's
  default alike. No unlocked default is needed.

### Two players

- Arcade co-op with credits (the title's Insert/Credit screens, the bookkeeping in 0x0600424C-); a player joins with
  Start on their own pad. With one pad per console, stock gives P2 no record (0x06048A0C[1] = -1); the session's
  records give both seats a digital pad on every console, assigned at the first scene init after arming.

### Tate

- None: the game is horizontal, one executable per scene, no rotated mode or second executable.

## Hook space and entry

- The IP grows: IP+0xE0 0x1800 -> 0x2000; disc bytes 0x1800-0x1FFF of the system area are zero; first read stays
  0x06005000. The only executable words in 0x06002000-0x06003FFF are the IP's own and 0x060038E3 (stage data, odd).
  0x06004000-0x06004FFF is 0.BIN's shared block.
- 0.BIN writes the IP tail to 0x06003307 after boot (rig). Image 0x06003310-0x06003FF7 (3,304 B), mailbox 0x06003FF8 / 0x06003FFC; bss and the save in the IP's security code
  0x06002100-0x060027F7; Aether's stub 0x06002800-0x06002D47 left alone.

## Determinism risks, ranked

1. **The vblank's pad, bookkeeping and reset calls**: moved to the step or off. Anything else the vblank does is
   display, the flip and the CD player (bench A/B).
2. **The character stream and its 180-try wait**: blocking from the game's side; a console that waits long stalls the
   room (the helper's no-show and keepalive limits; bench check across a stage with a slow line).
3. **The BGM loader**: fire and forget; the ending's wait for the music's end follows each console's sound CPU (the
   ending in a session is a bench item).
4. **Sound-driver answers**: SE play 0x0601F234 and the status 0x0601ECDC read the 68K's state; nothing in a stage was
   seen to read them back.
5. **The sound-mode byte** (option +2) is each console's.
6. Tray open, as stock.

## Bench checklist (in order; none run yet)

Mac Beetle rig (no cart, `beetle_saturn_cart` none), then the MiSTer. Each step names its referent.

1. **Plain boot.** `HARNESS=1 ./build.sh`; `rig/lsharness.py gf PLAIN.cue OUT --offline 3600 --peek 06003310:16` on
   a `mkgf.py --plain` disc: logos, warning and title as on the stock disc (screenshots against a stock run); the
   image's first 16 bytes the build's.
2. **Hook homes.** Write watches over 0x06003310-0x06003FFF and 0x06002100-0x060027F7 from hook_boot through the
   title, a stage (with its character stream and boss BGM), a continue, RANK and the demo: no write but the hook's.
3. **The shim, no session.** The plain disc's attract demo and a scripted stage: screenshots equal to the stock disc's
   at the same fields; pads work from the vblank as stock (the vblank calls are the stock ones outside a session).
4. **test_hook.py** (`HARNESS=1 ./build.sh && ./build.sh && GF_CUE=... /usr/bin/python3 -m unittest -v test_hook`):
   fast line, slow line, waits, the two-console A/B (GF_LOGIC equal at every run, one console with cache data_only and
   40% jitter), hook_per and P1/P2 = records 0/1, the image intact after a stage, A+B+C+Start (0x06058380 stays 0),
   and the save cases. A difference: `--dump-at` the first differing run, name the writer before adding a range to
   GF_NOISE; extend GF_LOGIC over the heaps once their noise (the stream ring, the BGM loader's buffers) is named.
5. **P2 and credits**: seat 2 joins mid-stage with Start; credits and continues alike on both consoles (the
   bookkeeping block 0x0600424C- equal in the A/B).
6. **Longer A/B** across every stage (STP, STA-STG, their bosses), game over with name entry (RNK, a save), the
   ending (END: the music wait) and the demo from the title while a seat waits.
7. **The lockstep layout** (`mkonline.py SBGFORCE`) through the switchboard (rig/macemu.py): FLD_KNL loads GF/0.BIN,
   0.BIN finds KERNEL.BIN and its files under GF/, no CD-player exit, the host's save reaches the guest.
8. **Room**: `rig/lsroom.py run OUT --game gf --players 2 --line 14400,15 --mixed SAT2 --line2 14400,60`, across a
   stage change on a modeled line (no rx_bad after the blocking loads).
9. **Saves on a room**: the host's GUARDF_ON (a score, the options) shows on the guest; the guest's backup RAM
   unchanged; GUARD_FORCE untouched on both; one console set to mono: only option +2 differs.
10. **MiSTer + Mac** session (the NAS disc), then real Saturns.
