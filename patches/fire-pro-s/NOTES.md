# Fire Pro Wrestling S (Aether): six players online, in English, from the vanilla Japanese disc

Six consoles, one player each, in the game's own six-player multitap modes. Made from the **vanilla Redump image** of
*Fire Prowrestling S - 6Men Scramble (Japan) (2M)* (T-4308G V1.005; Track 1 488,802,048 bytes, CRC32 `18b025ae`,
md5 `737e83c03bb52f42a2d1e734cda1117b`) and nothing else: no pre-patched image, no "(1M)" pressing. The disc is built
in English: kactusken's v0.1 translation, "(English) (Real Names) (Unlocked)", is applied on the build side, so a
player needs only the vanilla image (the feed's BPS goes from vanilla Track 1 to the built one). Disc code SBFPS
(internal); the name players see is "Fire Pro Wrestling S (Aether)" (the in-game logo stays Human's "Fire Prowrestling").
The disc is online only.

## Build

```sh
./build.sh                                        # build/hook.bin (hook.c over ../common/lsnet.h)
python3 -m unittest -v test_fps                   # the hook's logic and source rules (host cc)
python3 prove_fail.py                             # every mutation fails its case
python3 ../../mkonline.py SBFPS "Fire Prowrestling S - 6Men Scramble (Japan) (2M).cue" OUT --lib LIB
FPS_CUE="...(Japan) (2M).cue" SB_XBAND_LIB=LIB python3 -m unittest -v test_mkfps
cd ../common/tests && FPS_T1=".../(Track 1).bin" python3 -m unittest -v test_vcdiff
```

1. **English.** `mkfps.py` refuses any Track 1 but the vanilla one (size, then md5), then decodes
   `kactusken-v0.1-real-names-unlocked.xdelta` (sha256 pinned) against it with `patches/common/vcdiff.py`, a
   pure-Python VCDIFF decoder (no xdelta3 in the build image). The result must be kactusken's release: CRC32
   `99059042`, md5 `bc7fe293ff37a072a1a4074ac614c472` (measured: 59 windows, 1.8 s). The translation changes only
   1ST.BIN, 2ND.BIN and FPS.SBL, in place: every LBA and size stays.
2. **Layout** (mkdh.py's and mkgh.py's, Sega's H2H `XBAND.SCR`): root `0` = XBAND LOADER.BIN (the system IP's first
   read and its jmp literal 0xE28 now 0x00280000), FLD_KNL.BIN, FPSIP.BIN (the game's IP: its header and code end at
   0xFFF, the header's 0x8000 becomes 0x2000; the hook in its tail), XBMAP.BIN, FPSINFO/{GAMEINFO.BIN (id 0x00465036,
   title `FIRE PRO WRESTLING S 6P`), XBLIBNET.BIN}, XBAND/{XBAND.BIN, DRAMDB.BIN, XBAND.DAT}, and FPS/ with the game's
   17 files in stock order (1ST.BIN first: FLD_KNL loads the game directory's first file; FPS/ takes the stock root's
   sector). The game opens its files by name (1ST.BIN holds "2ND.BIN", "FPS.STR", ...) and its library says
   "GFS_SBL Version 2.10 1996-02-01": Guardian Heroes' GFS read the root, Die Hard's the boot directory, so every game
   file is in both, sharing its extent. The root stays one sector (26 records), where the LOADER looks for XBAND/. No
   game file moves (FPS.STR, the streamed music, stays at LBA 74502); 1,107 new sectors go after the last file, then a
   fresh 150-sector postgap. Track 2 is the player's own. mkonline runs mkdisc with `--mailbox 06003FFC`, no save.
3. `--plain`: the stock layout and boot with the hook in the system IP, for single-console probes.

## The hook

`hook.c` over `lsnet.h`: `LS_SEATS 6`, `LS_PADW 2` (the game keeps the full 16-bit SMPC word; its X/Y/Z/L/R readers were
not audited, so the whole word goes: a choice, not a measurement), `LS_TX_MASKED`, `LS_KEEPALIVE`, `LS_DROP_RESETS`,
`LS_READ2` (ls_vbl.h needs it; the hook's vblank-in reads the FIFO and sends keepalives itself, as one masked step,
so it claims no READ2 capability), `-mhitachi`. `HARNESS=1` builds with the rig's mailbox in the monitor's bss.
Pure logic in `fps_logic.h`, tested on the host.

- **Home** (R11 agreed, #20 2026-12-13): code and data in FPSIP.BIN's tail 0x06002E40-0x06003FF7 (3,076 of 4,536 bytes;
  the IP's own bytes end at 0x06002E2F, its 0x20 padding there is not data), mailbox 0x06003FF8/0x06003FFC; bss in
  1ST.BIN's unused match monitor 0x06016398-0x06016E7F (560 of 2,792 bytes; 0 references in 1ST/2ND/3RD, canary clean
  in two Mednafen runs, ledger). Aether's guard 0x060003C0 and IGR stub 0x06002800-0x06002D47 are untouched.
- **Boot** (`hook_boot`, the IP's jmp literal 0xE28): zeroes the match monitor, 0x06056254-0x06100000 and LWRAM (around
  the stack), takes START's seed and the session seed from the mailbox and clears it, enters 0x06004000.
- **Arm** (`hook_bup_boot`, 1ST literal 0x06024EB8 in place of 0x0601A9B8, after 1ST's init and before the first
  frame): frame counter 0x0605E538 = seed >> 16, 2ND's reseed word 0x060CB1F8 and the rand state 0x06056250 = seed
  (2ND 0x06088240 seeds rand from the first two); the game's own A+B+C+START restart off (0x06004558 `tst r2,r2` ->
  `sett`: the bt/s skips the whole block); the vblank-in chained (the FIFO read and keepalives while the game loads);
  the game's own no-save device, 0x060682E4 = 16, in place of BUP_Init: no backup RAM online (its writers return 16,
  its loader only clears the RAM images). Without a seed: the stock BUP call, nothing else changes. Denominator: the
  BUP boot 0x0601A9B8 has one loader (0x06024DE0), the device choice 0x0601AAAC (the writer of 0x060682E4) one
  (0x0601A9C2, inside it) and its create path 0x0601AD38 one (0x0601AB0C, inside 0x0601AAAC), in 1ST/2ND/3RD; 2ND/3RD's
  17 loads of 0x060682E4 have no store within the four instructions after them (not traced further). The per-get
  arms too if a pad step ever runs first, so the first per-get the game sees in a session is the tap.
- **Step** (`hook_getper`, 1ST literal 0x06005844 in place of SBL's per-get 0x0602DB24, its only loader): the pad step
  0x060055F8 runs once per game frame in the vblank-out. SBL's per-get still runs (it drives the next INTBACK); this
  console's first pad (port 1's connectors, then port 2's) goes up; the run's bundle comes back as a six-player tap on
  port 1 (`10 06`), port 2 with no connector (`F0 00`), 11-byte records `00 02 ~hi ~lo`. The game gives an unassigned
  pad the next connected record (0x0600569A), so with all six there from the first frame P1-P6 = seats 1-6 (Mednafen
  showed the same with a real tap, ledger 1g). Seats past the room's and seats absent at run 0 are empty connectors
  (`F0 0F`), so the game plays them as CP. Waits are masked, in the interrupt (Bomberman's way); a lost call resets.
- **Leave**: lsnet's leave (St A C B on this console's own pad: LEAD 0x80); the game's restart is off online.
- **2ND.BIN** (on the disc): the title's countdown to the attract demo never runs out (0x0608A642 `dt r9` -> `clrt`)
  and starts at 0x510 (0x0608A506, 0x0608A6B0) so PRESS START shows steadily. The boot intros stay: they run by
  frame counts (43 resolved calls in 0x06089CE0-0x0608A3E4, none to the stream module or a CD status; 1 unresolved,
  0x0608A2B0), so they end on the same run on every console. Skipping them (0x060C9774 nonzero) left the title black:
  its graphics load only in the intros or after a demo (Mednafen, dropped).

## Port plan (saturn-xband-patcher slots; evidence in the investigation ledger, 2026-12-13)

| Slot | Status |
|---|---|
| 1 Baseline | vanilla Redump Track 1 measured; English = kactusken's release (CRC32/md5 measured) |
| 2 Hooks | per-get 0x06005844 and BUP boot 0x06024EB8: each the only PC-relative load of its value in 1ST/2ND/3RD |
| 3 Desync | D6/D7 seeded at arm; D1/D15 removed (no BUP online); D13 attract demo off; D20 restart off; open: D14 (frames counted around loads), D16-D17, D23, D28, D29, the slave SH-2's jobs |
| 4 VBL per frame | divisor 0x0605E55C = 1 in every Mednafen state; the step is per game frame, not per VBL |
| 5 Memory | static ledger + canary (two Mednafen runs); stages not reached are listed in the ledger |
| 6-7 | xbp yaml/build: do not apply (lockstep, R11's switchboard) |
| 8 Smoke | Mednafen, offline, no seed: below |
| 9 Paired | not run: rig (`rig/lsharness.py`, needs a HARNESS build), MiSTer, real Saturns |
| 10 Hand-off | Mednafen tier only; hardware untested |

Gates: clock 320 non-interlaced in every state seen (no `SYS_CHGSYSCK(0)`); the hook runs from frame 1, far under
`LS_NO_SHOW_S`; Aether's guard has room; a return from a match leaves FPS.STR playing (RESET_SEL before AUTH,
return-to-frontend §5a); region and delay not measured (the room's default delay, 6, in `ROOM_GAMES`).

## Evidence (2026-12-13)

- `test_vcdiff.py` 26 tests (1 needs `FPS_T1`), `test_fps.py` 8, `prove_fail.py` 28 mutations / 0 survived,
  `test_mkfps.py` 12 (7 need `FPS_CUE`): all pass with the user's image.
- `mkonline.py SBFPS` from the user's one-.bin image and from the Redump split of it: the same Track 01, md5
  `1145594120b7566bb8cdf5369c0e58b9` with switchboard.bin `0fae1a11` (another switchboard build gives another Track 01);
  hook.bin md5 `0002c6dc7cb29476d067249534304d78`, match id **FBFD2242** (read off the disc; it moves with any hook
  build until it is pinned in `MATCH_IDS`). The helper's `game_seats` gives 6 seats, lockstep, 2-byte pads.
- Mednafen 1.32.1 (`ss.cart none`, per-run override config, scratch saves), offline, no seed, `--plain` with the hook:
  boots through `hook_boot` and the hooked per-get and BUP call, plays the intros to the title, the title stays 150 s
  with PRESS START (no attract demo), START opens the English Mode Select. Not seen: a session (no modem in Mednafen).
- Not in a release yet: `retail=False` in mkonline.py, as SBKER4 was until its merge, because games.json, the Aether
  feed (`aether/patches/SBFPS.bps`), `MATCH_IDS`, `ROOM_GAME_IDS` and `DISPLAY_NAMES` go in together from the release
  builds (test_manifest and test_aether_feed hold them equal).

## Credits

- **kactusken**: the English translation v0.1 (github.com/kactusken/Fire-Pro-Wrestling-S-Six-Men-Scramble-English),
  MIT; his licence is `LICENSE-kactusken.txt`, his xdelta is shipped unchanged.
- **Malenko**: the first English patch (v0.91, 2022), which pioneered translating the game.
- **32bits**: the research into the game's hidden content that the Unlocked patch builds on.
- **The user** (LikeAGFeld): the port's choices: every six-player mode online, no saves online, the English
  Real Names (Unlocked) build, the name "Fire Pro Wrestling S (Aether)".
- **R11**: the switchboard and the lockstep transport this disc runs on, and the hook's home.
