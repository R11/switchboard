# Cotton Boomerang (Japan): the game's own two-player co-op, online

Disc: Magical Night Dreams - Cotton Boomerang (Japan) T-9906G V1.001 (Redump, Track 01 34,948,368 bytes, md5
b84b0a35d3e4dec786862cb12e7a36bd; Track 02 the CD player warning). A00.BIN (the first read, 309,072 bytes at
0x06004000, SGL 3.0, GFS_SBL 2.14, BUP 1.25) md5 b6a730d87a8aa516704f275189890154. Display name "Cotton Boomerang
(Aether)", disc SBCOTTON, title COTTON BOOMERANG, two lockstep seats, 2-byte pads, match id 1CD04323. In games.json and
Aether's feed (v0.1, untested, not AETHER_READY).

Verdict: built; host tests, the Beetle rig (one console against the helper's relay, the two-timing A/B) and the release
disc's layout. No MiSTer or Saturn session has run.

## The mode

GAME START picks three characters for P1; seat 2 joins in play with Start (the arcade's "PRESS START BUTTON") and picks
its three. Seat 1 is pad 1 (the host works the menus), seat 2 pad 2. Credits come from the save (+0x767).

## Build

```sh
./build.sh                                                            # build/hook.bin (HARNESS=1: build-harness/)
/usr/bin/python3 -m unittest -v test_cb && /usr/bin/python3 prove_fail.py              # host cc
CB_CUE="SRC.cue" CB_DISC="OUT/AetherOnlineGames/Cotton Boomerang (Aether)/Cotton Boomerang (Aether).cue" \
    /usr/bin/python3 -m unittest -v test_cb
HARNESS=1 ./build.sh && CB_CUE="SRC.cue" /usr/bin/python3 -m unittest -v test_hook     # rig/lsharness.py cb (Beetle)
/usr/bin/python3 -I ../../mkonline.py SBCOTTON "SRC.cue" OUTDIR --lib DIR     # mkcb.py, then mkdisc.py
```

`mkcb.py --plain` keeps the stock boot and layout with CBIP.BIN as the system IP and the grown A00.BIN: an offline
probe disc.

## The disc

Root: `0` (LOADER.BIN), COTTON/ (the retail root's own sectors, A00.BIN first for FLD_KNL), CBINFO/, CBIP.BIN,
FLD_KNL.BIN, XBAND/, XBMAP.BIN, then the 224 retail files in stock order: 233 records, inside the game's GFS table of
240 (0x06007204). The game opens files by name (0x06007B98 through GFS's name lookup). The XBAND entries sit in the
root's first sector: listed after the retail files (its seventh), the LOADER never found XBAND/ and the disc stayed on
the license screen in Beetle. A00.BIN moves to new sectors after the last file: the retail file with the
save name COTTONBMDAT -> COTTONBM_ON, init's call of the fresh save (pool word 0x06004300) on hook_fresh, and the
hook appended (it loads with A00.BIN). Every other retail file is byte for byte stock. Track 01 grows; the audio
track and SEGA_WRN.DA (its record, read by no game code) move with it. CBIP.BIN is the retail IP grown from 0x1800 to
0x2000 (a zero tail holding the mailbox 0x06003FF8) with its jsr literal IP+0xFAC on hook_boot.

## The hook

Code 0x0604F750- (A00.BIN's bss ends 0x0604F74C), bss after it, the shared save 0x06059000-0x06059683; the overlays
load at 0x0605A000. The IP tail could not take it: the IP's own code keeps a VDP1 command and an interrupt table to
0x0600369F, leaving 2,392 bytes against ~3,300.

- **Boot** (IP+0xFAC): zeroes its bss, takes START's seed. In a session it checks, then patches A00.BIN in RAM: the
  frame sync's pad cook (0x06004A70, three mov.l) becomes `mov.l; jsr; nop` through its own pool word 0x06004B0C on
  hook_step_entry; the game's three reads of SGL's records (pool words 0x060080A0/E4, 0x06008110) point at the
  session's 30 records (P1 record 0, P2 record 1, both connected); BUP_Init's pool word and the ten BIOS-table words
  go to the hook (lssave.h). Any word not stock: no patch, the stock game. The staged save moves to 0x06059000, then
  HWRAM from 0x0605A000 and LWRAM are zeroed. Offline nothing is patched in RAM.
- **The step** is the frame sync 0x06004994, which every overlay's loop calls once per game frame: after slSynch,
  before it cooks the pads. This console's pad is SGL's record 0 (else 15); each seat's bundle pad goes to its session
  record and to the cook's raw / AND / OR words (0x06049E9C, 0x060472A8, 0x0604B134), so the cooked word
  0x060473A8 is exactly the step's pad; the vblank's own pad read keeps reading the session records between steps.
  An absent seat (FFFE) and the helper's sync (FFFF) read as a connected idle pad, so P2 is never "unplugged"
  (the game pauses an active player whose pad is gone, 0x06006066).
- **Stage parity**: each stage overlay reads the vblank count's low bit at 0x06073F5A for an object's speed; the first
  step after a stage loads points that pool word (0x06073FA4) at the hook's step count instead.
- **A+B+C+Start**: the game's own reset (0x060089D0) never sees all four (Start is cleared); the leave is lsnet's and
  returns through Aether's guard (no LS_NO_GUARD). A lost call resets the console the same way (LS_DROP_RESETS).
- **Check word**: the scene byte 0x0604E772, the step, a sum over 0x0604E770-0x0604E87F (both player blocks) and
  both cooked pads.

## Saves and unlocks

- BUP name `COTTONBMDAT`, comment ｺｯﾄﾝﾌﾞｰﾒﾗﾝ, 0x658 bytes at 0x0604E884 (the game block +0x114): a 32-bit
  byte sum of +4..+0x657 at +0, options +4..+0xF, 20 score rows of 0x50 from +0x10, then +0x650 the clear mark (1
  after the first clear, 2 after), +0x651 the first-clear flag, +0x652 a stage counter, +0x653 the credits (at least 10;
  more with play time), +0x654 the gallery's 32 picture bits. The game Reads once at boot (0x06018DF0) and writes a
  fresh save when it finds none; TTL, OPT, RNK and STT write on changes.
- The unlocks are the clear marks (more OPTION rows, 0x0606C248 OPT.BIN), the credits and the gallery. hook_fresh
  runs after the game's own fresh save (0x06018A50) and writes the game's own unlock-everything values, which the
  title code sets from a button code (TTL.BIN 0x0606BB5E): 2, 1, 0x7F credits, every gallery bit. It is A00.BIN's,
  so offline and online fresh saves alike start unlocked.
- Under the online rule: the disc's save is COTTONBM_ON (never the retail one); in a session every console plays the
  host's save from RAM (mkonline `--save COTTONBM_ON:002FC000:658`), device 1 answers BUP_NON, and only the host's
  console writes back.

## Gates (emulator tier, Beetle with no cartridge)

- The overlays' base: no pool word in A00.BIN or any overlay points into 0x0604F750-0x06059FFF; it is zero at the
  title and in stage 1 on the stock disc.
- Determinism: rig/lsharness.py's A/B (one console on time, one with cache data_only, 40% of fields stalled) over
  CB_LOGIC (A00.BIN's data and bss, the overlay and its bss) with CB_NOISE (the vblank's late-frame flag, the sound
  driver's tables, the CD and GFS libraries' work, the vblank and late-frame counts, the VDP2 scroll parameters the
  vblank computes when a frame runs late): equal at all 8,999 runs, through stage 1, its boss, a death and a
  continue (test_hook, which also checks the pads, the lines, the hook's bytes after play and the save cases).

## Open risks

- The vblank handler (0x0600479C) runs display work when the game frame is late (0x060048DC, 0x0601697C); what it
  writes is in CB_NOISE as display state. If any of it reaches game logic on a stage the rig has not played, the A/B
  on that stage is the check.
- The vblank count is also spun on in load and fade waits (no step runs there): each console waits its own time.
- The release disc boots through the LOADER into the switchboard ("No helper answered", Beetle with no modem). Not
  exercised: the hop FLD_KNL -> CBIP.BIN -> A00.BIN and the game's GFS over the 233-record root; stages 2-7, the
  ending, the gallery and ranking screens in a session; returns on every console as host and guest; the Card Manager
  on Redump and TOSEC images.
