# Satiator menu as an online front end: research note

Source read: `satiator/satiator-menu` at 75bf6e5 (menu v71), submodules `iapetus` a684b0c and
`libsatiator` 08efdf1, plus wiki.satiator.net and info.satiator.net (fetched 2026-11-16).
Paths below are relative to that repo unless they name the switchboard. Nothing here was run on a
Saturn, a Satiator or an emulator.

## Summary

**Feasible: yes, and the cheapest route does not fork the menu.** The menu's Satiator API
(`libsatiator`) is **public domain**, about 420 lines, and talks only to CD-block registers. The
switchboard can vendor it and become a Satiator app itself: list a games folder on the SD card,
point the Satiator's drive emulation at another image (`s_emulate`), and launch it. It can launch
either through the BIOS (the patched image boots its own switchboard, which re-attaches to the
helper), or directly with `xos_launch` from high RAM. Ship it as `autoboot.elf`, which the stock
menu (v65+) launches at power-on into high RAM, the same place the switchboard already links. Its
"Satiator menu" item then returns to the stock menu with `s_reset_to_satiator()`. A real menu fork
is possible too (it builds with our toolchain, see 1), but it adds only power-on integration and
costs two things: the menu occupies all of low RAM, where the XBAND hand-off writes, and it links
GPL-2.0+ iapetus.

Today, without writing any code, a mkdisc-patched XBAND image picked in the stock menu boots
BIOS → LOADER → switchboard exactly as from a CD.

Top 3 risks:
1. **Direct launch after an image swap is unproven.** `xos_launch` skips the BIOS boot. After
   `s_emulate` the CD block has not read the new image's file system, and FLD_KNL loads the game
   directory by FID. Nobody knows whether FLD_KNL initialises the CD block itself. The BIOS-boot
   route avoids the question but adds a SEGA logo and a second switchboard screen.
2. **Getting back to the menu, and hardware coexistence.** The documented return is a power
   cycle, which drops the NetLink call (a local redial; the design tolerates it).
   The A+B+C+Start return needs a patched Action Replay in the cart slot, and the NetLink is
   there. Whether a soft reset reboots the emulated image or the menu is not documented. NetLink
   and Satiator together have not been tried. On hardware without a Satiator (the MiSTer, or a
   plain Saturn), `libsatiator` can hang: it has no timeouts, and `s_mode(s_api)` issues a
   vendor command before it checks for the card.
3. **A menu fork carries cost.** iapetus is GPL-2.0-or-later, so a distributed fork binary is
   GPL as a whole, including linked saturn-io and switchboard code. The menu lives in all of low
   work RAM, which collides with FLD_KNL at 0x00200000 and XBAND OS's strings at 0x002E2E00.
   The firmware is closed, and its API is known only through libsatiator.

## 1. Build

- Toolchain: `CROSS_COMPILE ?= sh-none-elf-` (Makefile:13), flags `-O2 -m2 -ffunction-sections
  -fdata-sections -fno-stack-protector` (Makefile:22). Release toolchain: `docker/Dockerfile` with
  crosstool-ng 1.24.0 building gcc 8.3.0, binutils 2.32 and newlib 3.1.0 (`docker/sh-config`).
  `build-newlib.sh` builds a nano/reent-small newlib, but the Makefile does not call it. The
  Makefile takes `<gcc search dir>/m2/libc.a` (`find-libc`) and strips `lib_a-syscalls.o` from
  it; `syscall.c` supplies the syscalls on top of the Satiator file API.
- iapetus is built through cmake (Makefile:76-81, iapetus/src/CMakeLists.txt). CI is
  `.gitlab-ci.yml` on a private `c2-maker` runner. It zips `out/menu.bin` and rsyncs it to
  info.satiator.net/menu/. There is no public CI log; the GitHub repo is a mirror (the
  submodule URLs are relative, `../iapetus.git`).
- **With our toolchain**: it builds in `lobby-saturn-build:latest` (sh-elf gcc 9.3.0, newlib
  4.1.0, has `m2/libc.a`), run `--network none` on a copy of the clone. Two workarounds, both
  outside the repo's files:
  - The image has no cmake. I compiled the iapetus source list from `iapetus/src/CMakeLists.txt`
    by hand into `libiapetus.a`, and ran make with `-o` on the cmake targets.
  - newlib 4.1's `abort`/`_kill_r` need `_exit` and `_kill`. `syscall.c:48` defines `__exit`
    (a different symbol), so I linked a two-function shim.
  Result: `out/menu.bin` is 109,892 B (4 KB `ip.bin` plus 105,796 B code), bss 525,436 B. The
  official v71 `menu.bin` is 64,136 B. The likely cause is the full newlib against their smaller
  one; I did not investigate. My build was never booted.

## 2. Install and boot

- The menu is **`/menu.bin` in the SD card root**. The Satiator reads it fresh on every boot,
  and updating it means replacing the file (wiki `firmware_and_menu`, `getting_started`). The
  firmware (`satiator.fw`) is separate and closed; it auto-flashes when the file differs.
- Boot mechanism (from code): `menu.bin` = `ip.bin` + code (Makefile:44-45). `ip.bin` is an IP
  header whose first-read address is 0x00200000 (offset 0xF0). The BIOS boots it through the
  MPEG-card ROM path and reads only 0x1000 bytes. `start()` then loads the rest with
  `bios_get_mpeg_rom(2, nsec, 0x200000)` (init.c:56-60; BIOS vector 0x06000298,
  iapetus/src/bios.h:27). `s_reset_to_satiator()` re-enters the menu the same way
  (libsatiator/satiator.c:390-402).
- Preconditions (wiki): a working backup battery, otherwise the Saturn lands in the CD player.
  The drive must be empty or the lid open; with a disc inserted, FW 161+ boots it in modchip
  mode (firmware CHANGELOG v161/v163). Cart-slot devices that boot their own code (an AR) stop
  the Satiator booting (troubleshooting, "Orange LED").
- Autoboot (menu v65+): `autoboot.elf`, `.iso` or `.cue` in the root launch automatically
  (main.c:215-232), unless the menu was entered with `S_BOOT_NO_AUTOLOAD` (main.c:392,
  satiator.h:136).
- Fallback and recovery: there is no built-in menu. A missing `menu.bin` gives an on-screen
  error from the firmware (troubleshooting, "Error messages"). A bad menu is recovered by
  putting the card in a PC and replacing `/menu.bin`. All official versions are kept at
  info.satiator.net/menu/ (v50 to v71). Third-party menus already ship this way: Satiator Menu
  Kai (part of Pseudo Saturn Kai) and the unmaintained Rings menu.

## 3. Runtime

**Memory map while the menu runs** (menu.ld; addresses from my build):

| Region | Use |
|---|---|
| 0x00200000-0x00219D44 | code + rodata + data (`.ram`, menu.ld:19-30) |
| 0x00219E04 + 512 KB | `vdp1_stash`, a full copy of VDP1 RAM taken at boot and written back before a launch (init.c:41-45,72; main.c:173) |
| 0x0029A1C0-0x00300000 | heap (`_sbrk`, syscall.c:205-216) growing up, stack from 0x00300000 down (init.c:63-67): about 417 KB between them |
| 0x06000000-0x060FFFFF | not used by the menu, except the IP read to 0x06002000 during a disc boot (jhloader.c:76) and ELF loads |

**Interrupts**: `sysinit` clears every SH-2 vector (0-0x7F) and SCU vector (0x40-0x5F) through
the BIOS and masks the SCU (init.c:15-25). `per_init` then installs VBlank-OUT (0x41) and SMPC
(0x47) handlers in low RAM (iapetus/src/peripherals/smpc.c:201-222). The menu runs at SR level 7
(init.c:37-38) and stops the FRT (init.c:35).

**Disc launch** (main.c:144-201):
1. `image2desc` turns the cue/iso into `out.desc` on the SD card. The format is a u16 LE segment
   count, `seg_desc_t` records (satiator.h:16-30), then length-prefixed file names
   (disc_format/cdparse.c:41-75).
2. If a `SatiatorCart` header is found by scanning 0x02000000-0x020FFFFF, it installs the cart's
   soft-reset hook (satiator.c:407-419).
3. VDP1 RAM is restored.
4. `s_emulate(desc)`, then a wait for the emulated lid to cycle, then `s_mode(s_cdrom)`.
5. `boot_disc()` (jhloader.c:117-136) clears 0x06000278 and 0x0600027C, aborts and resets the
   CD-block file and selector state, sets 2048-byte sectors and authenticates. It reads 16
   sectors from FAD 150 to 0x06002000 and patches the region fields (IP+0x40, IP+0xE00). It
   pushes them back into the CD buffer and sets the BIOS "read done" flag, which sits at
   0x06000380 or 0x060003A0 depending on the BIOS (jhloader.c:99-111). Then it loops
   `bios_loadcd_boot()` (0x06000288): SEGA logo, header, security and region checks, first
   read, jump.

If the boot fails, the menu returns to API mode and shows the error.

**ELF launch** (elfloader.c:52-115): PT_LOAD segments must lie in 0x06000000-0x060FFFFF. It jumps
to `e_entry(0)` with the Satiator still in API mode (CHANGELOG v65), the menu's stack in low RAM,
SR level 7 and the 0x41/0x47 handlers still installed.

**What stays resident**: the menu resets nothing at launch beyond the steps above. The BIOS
boot's own resets are not documented here. There is no general "free across every game" region;
games own all RAM. For XBAND images the only contract is the hand-off's own:
0x06002F00..0x06002F7F plus the two strings at 0x002E2E00/0x002E2F80, which survive FLD_KNL and
the H7 load (`notes/h7-handover.md`). Since FW 154 the Satiator's file API also works while an
image is emulated (firmware CHANGELOG v154). State that must outlive a power cycle could therefore
go to a file on the SD card instead of RAM.

## 4. Fit with the switchboard

**Size**: the switchboard is 60,282 B text and 18,164 B bss (measured on this branch's build),
plus the payload (library, IP, FLD_KNL). That fits the menu's ~417 KB free low RAM or high RAM
many times over.

**Interrupts and SCU**: the switchboard polls (`use_irq = false`, main.c:507, 637 and 723) and runs at
SR 0xF0 (crt0.S), so it needs no vector. saturn-io's IRQ mode (SCU ExtInt12, vector 0x5C) would
need SR level 0. Two hazards come from libsatiator:
- `exec_cmd` masks all interrupts and busy-waits with no timeout (satiator.c:74-93).
- A file read is 2 KB per command (`S_MAXBUF`). Polling stops for the length of each SD
  command, so no SD I/O may run while a helper reply is due: the 16-byte FIFO overruns in about
  5 ms (design.md 2).

**Cart slot**: the NetLink UART is on A-bus CS2 at 0x25895001 (saturn-io net.c:41). The Satiator
is reached only through the CD-block registers 0x25890008-0x25890024 and data port 0x25818000
(satiator.c:45-51), behind the CD block's MPEG connector. Retail NetLink and XBAND games already
drive the CD block and the modem together. The menu reads CS0 (0x02000000+) at every disc launch
to look for a cart header; with a NetLink there this should be harmless, but nobody has tested it.

**XBAND hand-off from the Satiator** (patched XBAND images):
- *BIOS route*: `s_emulate` + `s_cdrom` + `boot_disc` on the mkdisc-patched image. Its LOADER
  loads its switchboard to 0x06006000, which finds DCD high and re-attaches (A5 x8, HELLO). The
  call survives because the console never loses power. The helper can carry the agreed game, so
  the second switchboard goes straight to START/GO. No new hand-off code is needed.
- *Direct route*: read the target's payload, then `s_emulate`, `s_cdrom` and the CD-block init
  of jhloader.c:11-20, then `xos_launch`. The payload can be a file mkdisc.py writes beside the
  image, or the payload inside the image's XBAND.BIN extent. Constraints:
  - `xos_launch` must run from high RAM and never return. It writes FLD_KNL to 0x00200000 and
    the init/redial strings to 0x002E2E00 and 0x002E2F80 (xos_launch.c:15,22-23,91-92,113), which
    are the menu's code, bss and stack. Its sources must not be in low RAM either.
  - It clears SCU vectors 0x40/0x41/0x42/0x4D (xos_launch.c:103-104) but not 0x47, which iapetus
    left pointing into low RAM. Clear 0x40-0x5F as `sysinit` does.
  - The CD-block file-system state after an image swap without a BIOS boot is the open
    question (risk 1).
- *Packaging*: the switchboard as `autoboot.elf` fits the ELF loader's window (it links at
  0x06006000 with bss at 0x06080000 and stack top 0x06100000). As an ELF it would:
  - switch the Satiator to CD mode itself;
  - take its per-game payloads and the game list from the SD card (`s_opendir`/`s_stat`);
  - drop the menu's handlers;
  - offer the stock menu through `s_reset_to_satiator()`.
  mkdisc.py could write the `.desc` beside each image. The format is in public-domain
  satiator.h, so the MPL `cue2desc.c` does not need copying.
- **Native NetLink games** (they dial through the DreamPi themselves): there is no record to hand
  over. The launcher hangs up the helper call (`+++`/`ATH0`) and boots the image through the
  BIOS route. Nothing of ours stays resident; the helper shows the player as away.
- **MiSTer**: there is no Satiator there. Satiator support must be optional, and detection must
  not use the hanging path (risk 2).

**What the Satiator API offers** (satiator.h:107-132): open, close, seek, read and write in
2 KB chunks; truncate, stat, readdir (`s_stat(NULL)`), opendir, chdir, getcwd, rename, mkdir,
unlink; settime; `s_emulate(desc)` to mount an image; `s_mode(cdrom|api)`; firmware, bootloader
and serial info; SD latency; format; `s_reset_to_satiator`; and `s_find_cartridge`. Image mount
takes only a `.desc`, never a cue or iso directly.

## 5. Licensing

| Part | License | Effect |
|---|---|---|
| `libsatiator/satiator.[ch]` | public domain (headers) | vendor it freely; no obligations |
| menu sources (main.c, init.c, gui/, disc_format/ ...) | MPL-2.0, no Exhibit B | file-level copyleft: modified MPL files stay MPL and their source must be offered with any binary (MPL 3.2). Your own new files may use any license in the Larger Work (3.3). GPL-compatible as a secondary license |
| iapetus | GPL-2.0-or-later (COPYING, file headers; a few files have no header) | any distributed binary that links it, the stock menu included, is a GPL combination. A fork that links saturn-io/switchboard must offer that code under GPL-compatible terms with source |

saturn-io and the switchboard belong to the user, so this is a licensing choice, not a blocker.
The route in the summary uses only public-domain libsatiator and avoids both licences. A fork
that wants to escape the GPL has to remove iapetus, which the README already lists as a goal.

## 6. Other ODEs (only what was cheap to find)

- **Rhea/Phoebe**: the menu is an ordinary disc image in SD folder `01` (RMENU, or the
  replacement RmenuKai), built by PC tools from a `LIST.INI`. RMENU "has no direct way of
  reading the filesystem of the SD card" (megatron-uk/PyRMenuGen README). So it is replaceable,
  but image selection uses a device protocol I did not find documented.
- **Fenrir, MODE**: GitHub search found no menu source. I believe both menus are closed;
  unverified.
- All of these replace the CD drive and leave the cart slot free for the NetLink.

## Unverified

- That my container build of the menu runs at all.
- NetLink and Satiator in the same console, including the menu's CS0 scan with a NetLink in the
  slot.
- What a soft reset (a game's Quit) boots under the Satiator: the emulated image or the menu.
- Whether `s_mode(s_api)` or `exec_cmd` hangs on a Saturn without a Satiator, or on the MiSTer
  core.
- Whether FLD_KNL initialises the CD-block file system, which a direct `xos_launch` after
  `s_emulate` needs.
- Whether the CD block needs `cd_auth` before FLD_KNL's reads on the Satiator.
- What `bios_loadcd_boot` resets, beyond iapetus/src/bios.h:41-74.
- Any size limit the firmware puts on `menu.bin`.
- The Satiator firmware's internals and API stability; the only API description is libsatiator.
- Fenrir and MODE menu replaceability.
