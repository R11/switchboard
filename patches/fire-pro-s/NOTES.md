# Fire Pro Wrestling S (Aether): six players online, in English, from the vanilla Japanese disc

Six consoles, one player each, in the game's own six-player multitap modes. Made from the **vanilla Redump image** of
*Fire Prowrestling S - 6Men Scramble (Japan) (2M)* (T-4308G V1.005; Track 1 488,802,048 bytes, CRC32 `18b025ae`,
md5 `737e83c03bb52f42a2d1e734cda1117b`) and nothing else: no pre-patched image, no "(1M)" pressing. The disc is built
in English: kactusken's v0.1 translation, "(English) (Real Names) (Unlocked)", is applied on the build side, so a
player needs only the vanilla image (the feed's BPS goes from vanilla Track 1 to the built one). Disc code SBFPS
(internal); the name players see is "Fire Pro Wrestling S (Aether)" (the in-game logo stays Human's "Fire Prowrestling").

## Build

```sh
python3 mkfps.py "Fire Prowrestling S - 6Men Scramble (Japan) (2M).cue" OUT --lib LIB
FPS_CUE="Fire Prowrestling S - 6Men Scramble (Japan) (2M).cue" SB_XBAND_LIB=LIB python3 -m unittest -v test_mkfps
cd ../common/tests && FPS_T1=".../(Track 1).bin" python3 -m unittest -v test_vcdiff
```

1. **English.** `mkfps.py` refuses any Track 1 but the vanilla one (size, then md5), then decodes
   `kactusken-v0.1-real-names-unlocked.xdelta` (sha256 pinned) against it with `patches/common/vcdiff.py`, a
   pure-Python VCDIFF decoder (no xdelta3 in the build image). The result must be kactusken's release: CRC32
   `99059042`, md5 `bc7fe293ff37a072a1a4074ac614c472` (measured: 59 windows, 1.8 s). The translation changes only
   1ST.BIN, 2ND.BIN and FPS.SBL, in place: every LBA and size stays.
2. **Layout** (mkdh.py's and mkgh.py's, Sega's H2H `XBAND.SCR`): root `0` = XBAND LOADER.BIN (the system IP's first
   read and its AIP's jsr literal 0xE28 now 0x00280000), FLD_KNL.BIN, FPSIP.BIN (the game's IP: its header and code end
   at 0xFFF, the header's 0x8000 becomes 0x2000; the tail 0x06003000-0x06003FFF is zero), XBMAP.BIN,
   FPSINFO/{GAMEINFO.BIN (id 0x00465036, title `FIRE PRO WRESTLING S 6P`), XBLIBNET.BIN}, XBAND/{XBAND.BIN,
   DRAMDB.BIN, XBAND.DAT}, and FPS/ with the game's 17 files in stock order (1ST.BIN first: FLD_KNL loads the game
   directory's first file; FPS/ takes the stock root's sector). The game opens its files by name (1ST.BIN holds
   "2ND.BIN", "FPS.STR", ...) and its library says "GFS_SBL Version 2.10 1996-02-01": Guardian Heroes' GFS read the
   root, Die Hard's the boot directory, so every game file is in both, sharing its extent. The root stays one sector
   (26 records), where the LOADER looks for XBAND/. No game file moves (FPS.STR, the streamed music, stays at LBA
   74502); 1,107 new sectors go after the last file, then a fresh 150-sector postgap. Track 2 is the player's own.
   mkdisc.py then puts the switchboard in XBAND.BIN (`test_mkfps` runs it with `--zero-unread`).
3. `--plain`: kactusken's English Track 1 as it is, the stock boot, for single-console probes.

The hook is not here yet: where it lives waits for R11 (switchboard #20), so `--hook` is refused and `HOOK_LITS` is
empty. Until then mkonline's SBFPS entry stops at `--hook` and the disc is not in a release.

## Evidence (2026-12-13)

- `test_vcdiff.py` (26 tests; 1 needs `FPS_T1`) and `test_mkfps.py` (11; 7 need `FPS_CUE`, 5 of those Sega's
  library): all pass with the user's image (a one-.bin dump, cut by `mkdisc.split_cue` into Redump's two files:
  Track 1 `18b025ae`, Track 2 `fcd26cdc`). Two builds give the same Track 1; every game file is at its retail LBA
  and size, by name in the root and in FPS/; game data sectors are the English track's byte for byte.
- Not yet seen: the game started from this layout. Mednafen (no modem, before mkdisc) boots the LOADER into the stock
  XBAND OS, as expected; the game's start is a lockstep launch, which needs the hook.

## Credits

- **kactusken**: the English translation v0.1 (github.com/kactusken/Fire-Pro-Wrestling-S-Six-Men-Scramble-English),
  MIT; his licence is `LICENSE-kactusken.txt`, his xdelta is shipped unchanged.
- **Malenko**: the first English patch (v0.91, 2022), which pioneered translating the game.
- **32bits**: the research into the game's hidden content that the Unlocked patch builds on.
- **The user** (LikeAGFeld): the port's choices: every six-player mode online, no saves online, the English
  Real Names (Unlocked) build, the name "Fire Pro Wrestling S (Aether)".
- **R11**: the switchboard and the lockstep transport this disc runs on.
