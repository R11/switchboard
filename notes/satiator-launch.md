# Starting another game from a running disc on a Satiator

Question (user, 2026-11-25): can a running game disc (its switchboard, e.g. SBBOMB) tell the Satiator
to load and boot a different image from the SD card directly, without going back to the Satiator menu?

Sources: libsatiator 08efdf1 (public domain; satiator.c/satiator.h); the user's satiator-menu fork
6950dc7 (`main.c` `launch_game`, `jhloader.c`, `ownhw/`, `online/`); the fake Satiator in Saturn_NetLink
`rig-main` 9e3c466 (`netlink/beetle-modem/core-source/mednafen/ss/satiator.c`, `satiator_disc.c`); the
Satiator wiki and changelogs (fetched 2026-11-25):

- https://wiki.satiator.net/menu
- https://wiki.satiator.net/firmware_and_menu
- https://wiki.satiator.net/troubleshooting
- https://info.satiator.net/firmware/CHANGELOG

## Verdict

**Feasible, and proven on the Mac Beetle rig. Real hardware has not tested it.**

The Satiator has no notion of "the menu is running". The menu is ordinary Saturn code that speaks
libsatiator over the CD-block registers, and any running program can send the same commands.
`rig/satlaunch/` is a probe disc that boots normally, then from its own running program:

1. switches the Satiator to API mode;
2. mounts `/online/<GAME>/out.desc`;
3. waits for the emulated lid to cycle;
4. returns to CD-ROM mode;
5. boots the new image through the BIOS, as the menu's `jhloader.c` does.

In Beetle with the fake Satiator, **both targets boot straight into their own program with no menu**:

| Target | What runs after the boot |
|---|---|
| SBLINK | the LINK TEST screen |
| SBBOMB | its LOADER, then its switchboard "CALLING THE HELPER" |

The referent comes from outside the probe. The target image is read on the host, and the probe's
own report is never the evidence. Checks:
- RAM 0x06002000 equals the image's IP.
- The image's 1st read file sits at the IP's first-read address. Its code is byte-identical, and
  the first difference is the program's own data once it has run:

  | Target | Address | Bytes equal |
  |---|---|---|
  | SBLINK `0.BIN` | 0x06010000 | 46611 of 46612 |
  | SBBOMB `0` | 0x00280000 | 44355 of 44976 |

- Screenshots of the target's own screen.

Two controls fail cleanly, and nothing hangs:

| Control | Result |
|---|---|
| no Satiator | the CD-ROM knock gets no MPED |
| no `.desc` in the folder | `emulate` returns FRESULT 4 |

In both, the probe is still running 10 s later.

## The call sequence

All waits must be bounded. libsatiator's `exec_cmd` spins forever with interrupts masked (see
`satret.c`).

1. `9300 0001 0000 0000`, wait MPED. This is CD-ROM mode, libsatiator's first knock.
2. `E000 0000 00C1 05E7`, wait EFLS. This switches to API mode.
3. `0100 0000 0000 0000`, then CR3 low byte == 2. Only a Satiator answers 2.
4. `0400 0001 0000 040F`. This stops the emulated drive.
5. `s_chdir("/online/<GAME>")`: buffer write (0x91, then the words and two zero words), then 0xAC
   waiting MPED, then `get_status` 0x90.
6. `s_emulate("out.desc")`, the same pattern with op 0xAD. The names inside the `.desc` resolve
   against the cwd, so chdir first, as the menu's `online_boot` does.
7. Poll `GET_STATUS` (0x00) until the drive reports no disc, then until it reports a disc again.
   This is the emulated lid. The menu waits forever here; bound it.
8. `9300 0001 0000 0000`, wait MPED. Back to CD-ROM mode.
9. `jhloader.c`'s region-free boot:
   1. clear 0x06000278 and 0x0600027C;
   2. abort file, end transfer, reset selectors, 2048-byte sectors;
   3. authenticate the disc (got 4, a Saturn disc);
   4. read 16 sectors from FAD 150 into a buffer;
   5. patch the region fields (IP+0x40, IP+0xE00);
   6. put the sectors back into the CD buffer;
   7. set the BIOS "read done" flag: 0x06000380 if `*(u32*)0x2174` points there, else 0x060003A0 if
      `*(u32*)0x2A04` does, else refuse (unknown BIOS);
   8. call `bios_loadcd_boot` (vector 0x06000288) while it returns 1.

   The probe skipped the region patch: rig images and BIOS are both US. The real thing must patch.

Skip the menu's `s_find_cartridge()` and `install_soft_reset_hook()`. They scan CS0
(0x02000000+), and the cart slot always holds the NetLink.

## Measured on the rig

Times are from Beetle with BIOS mpr-17933 (US); frames at 60 Hz.

- **Timing**: from the knock to the target's 1st read in place took about 120 frames (2 s):
  - knock + chdir + emulate: under 40 frames;
  - the lid cycle: about 60 frames;
  - auth: 3 frames;
  - the IP round trip: 14 frames;
  - `bios_loadcd_boot` to the target running: about 40 frames.
- **`bios_loadcd_boot` did not return.** Sampled every frame, the first call never came back. It
  ran for 22 frames, then all of work RAM changed in one frame:
  - the whole 1 MB of low RAM became zero;
  - high RAM from 0x06004000 was cleared except one 4 KB page;
  - the target's 1st read was then loaded and run.
- **Consequences**:
  - Where the launch code runs matters only up to that call. Two layouts both booted both targets:
    - *low*: the boot step copied to 0x002F0000 with its stack at 0x00300000, as the menu lives;
    - *naive*: in place in high RAM.
  - SBLINK's 1st read lands on the probe's own code at 0x06010000, and it still booted.
  - The one real constraint: the 32 KB IP buffer must not sit over the running code. jhloader puts
    it at 0x06002000-0x06009FFF, and the switchboard is linked at 0x06006000. Put it in low RAM.
  - **No RAM hand-off survives a BIOS boot.** What the target needs (which room, start now) must
    come from the helper, which the design already does: HELLO finds the pending start. Or it can
    come from a file on the SD card (FW 154+ allows file calls while an image is mounted).
- **`.desc` files**: `rig/satlaunch/mkdesc.py` writes the `.desc` from the cue. Its output is
  **byte-identical to the Satiator menu's own `out.desc`** for SBBOMB (59 segments, 2640 bytes) and
  SBLINK (36 bytes). Those files were written by the menu in earlier rig runs. So the patch kit can
  pre-write `out.desc` beside each online image, and the menu would rewrite the same bytes.

## What only real hardware can answer

The fake Satiator is written from libsatiator. It cannot show:

1. **The knock while an image is mounted and a game has used the CD block.** The firmware
   changelog v154 says "Allow Satiator filesystem commands to be issued while emulated discs are
   active". The menu itself knocks with an image mounted only on its boot-failure path. The
   switchboard's "Back to the Satiator menu" (`satret.c`) knocks from a running image and is still
   untested on hardware (commit b2ff189).
2. **The real lid sequence and its timing after `s_emulate`**, and how slow GET_STATUS polls are
   with a real SD card.
3. **Whether `bios_loadcd_boot` returns 1 on other BIOS versions.** Only BIOS mpr-17933 was run.
   jhloader knows two flag layouts and refuses others with a message. The menu works on real
   consoles with its code in low RAM, which the BIOS clears. That is indirect evidence the call
   never returns after the clear on real BIOSes either.
4. **Reset after a launch.** The user saw that a Satiator boots the same image again on Reset
   (commit b2ff189), so Reset after a lobby launch boots the *target*, not the disc it came from.
   The wiki says to power cycle to return to the menu (wiki.satiator.net/menu). The fake puts the
   rig's own disc back on reset (`SAT_Reset` from `CDB_Reset`), so the rig cannot show this.
5. **The NetLink call.** On the first real-Saturn test (2026-11-25) the call did not survive the
   menu booting a room's disc, and the helper now ends it within ~1.5 s (b2ff189). The same is
   expected here, but the mechanism that drops it is unknown. Probe: run the helper with
   `--keep-line 60` and read its `keep-line:` log lines (reattached, or no reattach and why).
   2026-12-09, real Saturn + DreamPi: the call survived 6/6 menu-to-disc launches. The way back
   (BYE reason 2, or a game's reset) logs `keep-line: return ...`; whether SYSRES and the menu's
   boot keep the carrier is not yet measured.
6. **An alternative route the rig cannot test**: `s_emulate(target)`, then an SMPC system reset
   (SYSRES). If the Satiator keeps the image across a reset (item 4), the BIOS would do a clean
   power-on-style boot of the target, with no `jhloader` BIOS-flag dependency. But it would get no
   region patch, and the fake drops the image on reset, so this is hardware-only.

## Risks

- **A hang that needs a power cycle.** If the target image is bad, or the BIOS rejects it inside
  `bios_loadcd_boot`, nothing returns, and Reset boots the same bad image again (item 4). A power
  cycle reaches the Satiator menu. Every step before that call is bounded and recoverable.
- **Recovery after a failed `s_emulate` or boot.** The mounted image is no longer the switchboard's
  own disc. The resident switchboard can still run, but its own game's later disc reads need its
  disc back. So on failure: `s_mode(api)`, then `s_emulate` its own `.desc`, which means the
  switchboard must know its own SD folder. The menu instead calls `s_emulate("")` and shows the
  error.
- **Without a Satiator (MiSTer, a plain Saturn)**: the bounded knock fails at step 1 (rig control
  `nosat`). On the MiSTer the CD block is the real SH-1 firmware, and its answer to 0x93 without an
  MPEG card is unmeasured. The bound covers it, and the helper's own loader is the MiSTer path
  anyway.
- **No SD I/O while a helper reply is due.** Each command stops polling, and the 16-byte UART FIFO
  overruns in ~5 ms (notes/satiator-menu.md §3). Scan and launch only after BYE, or before dialling.
- **Licence.** libsatiator is public domain. The menu's `jhloader.c` and `online/games.c` are
  MPL-2.0 (file-level). The boot step here is ~40 lines over the user's own MIT `ownhw/cdb.c`, and
  the region patch is ~20 lines; rewrite them rather than copy the MPL file.

## A real-hardware test

The probe paints the whole screen by step, so it can be read on a TV:

| Colour | Meaning |
|---|---|
| blue | running |
| cyan | API mode |
| yellow | chdir + emulate accepted |
| green | lid cycled |
| white | booting |
| red | failed |

The rig's screenshots show the same colours.

Steps:
1. Check the firmware is 154 or later and that menu v68+ has written `/region.txt`.
2. Put `rig/satlaunch/build/sblink-low/disc/` on the SD card as e.g. `/PROBE/`.
3. Put `/online/SBLINK/` there (the installed LINK TEST disc), with `out.desc` from
   `mkdesc.py`. A US console needs no region patch for these images.
4. Boot PROBE from the Satiator menu, with the NetLink in the slot as always.
5. Expected: the probe's own SEGA logo, then about 2 s of colour (blue, then yellow, green and
   white), the SEGA logo again, then the LINK TEST screen with no menu in between.
6. Then press Reset once, and expect LINK TEST again (item 4). Then power cycle, and expect the menu.
7. Repeat with `sbbomb-low` (target SBBOMB, 1st read in low RAM).
8. A red screen means a bounded failure: note which colour came before it. Stuck on yellow means the
   lid never reported a disc.

## Built (claude/page-switch-game)

Every game disc's switchboard now does this on a LOAD (design.md, *The Satiator launch*): satlaunch.c and satboot.c,
written fresh (jhloader.c is not copied). The room's switch and restart reach a Satiator console this way after its
game's hook resets it. Rig-tested only; the real-hardware questions above stand.

## Design: the lobby inside every disc

- **One panel, every disc.** Each patched disc's switchboard already is the lobby (the shared
  panel, rooms first). A room start for *this* disc goes to GO as today. A start for *another* game:
  - **MiSTer**: the helper loads the disc (as now).
  - **Satiator**: the switchboard does it, like the Satiator menu's Online panel:
    1. send LOADING;
    2. send BYE (the helper ends the call within ~1.5 s);
    3. run the sequence above on `/online/<dir>/out.desc`;
    4. the target disc's own switchboard dials 7926, HELLO finds the pending start, and it goes
       to GO with no press.
- **Telling the two apart**: at start, before dialling, a bounded `s_mode(api)`. If a Satiator
  answers, the switchboard sends `SB_CAP_LOADS_DISCS` and its own game list (MY_GAMES), as the menu
  client does today. Otherwise it behaves as now.
- **The game list**: scan `/online` with `s_opendir`/`s_stat(NULL)` once, before dialling. Read
  each image's match id from its XBAND.BIN payload, as the menu fork's `online/games.c` does, and
  cache the list in RAM.
- **`.desc`**: written beside each image by the patch kit / `mkonline.py` (`mkdesc.py`'s logic). The
  fallback is a small cue parser on the Saturn writing through `s_open`/`s_write`.
- **Memory**:
  - the launch code is ~1.7 KB;
  - the 32 KB IP buffer goes in low RAM (free at lobby time; `xos_launch` writes there only for
    its own launch);
  - no state needs to survive the boot.
- **Region**: patch from the SMPC area code, as jhloader does, so out-of-region images boot as
  they do from the menu.
- **Getting out**: Reset re-boots the last game started. "Back to the Satiator menu" and a leave from a game
  (notes/design.md, *Leaving a game*) run `satret.c`: Aether's in-game reset (stop the CD block, knock with E000,
  `s_emulate("")`, wait for the disc to go, `s_chdir("/")`, 9300, SMPC SYSRES). The BIOS `get_mpeg_rom` load it used
  before fails (-67) on firmware 158 and later (Aether's HWF-58).
