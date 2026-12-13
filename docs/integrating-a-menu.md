# Adding online play to your own Satiator menu

A menu with online play keeps a call to the helper open while the player browses. It shows the shared panel
(lobby, rooms, players, games). When the helper sends LOAD, the menu mounts that disc and boots it **with the call
still up**. The disc's own switchboard then re-attaches to the same call. Nothing here depends on SGL, iapetus or
interrupts: it all polls.

The reference is our menu, R11/satiator-menu (a fork of satiator/satiator-menu): `online/online.c` (the call),
`online/games.c` (the game list), `online/panel.c` (the panel screen), and the `pd_*` functions in `gui/gmenu.c`
(drawing). This page follows them.

## Source files

From this repo:

| File | What |
|---|---|
| `sbc.c`, `sbc.h` | the helper protocol: HELLO, POLL, rooms, LOAD, BYE |
| `sbframe.c`, `sbframe.h` | its framing and CRC |
| `nlc.c`, `nlc.h` | modem commands on the open line: `nlc_modem_reset` (AT, ATZ), escape, `ATH0` |
| `panel/panel.c`, `panel/panel.h` | the panel: state, input, layout. It draws only through your callbacks |

From saturn-libs (https://github.com/R11/saturn-libs, MIT):

| File | What |
|---|---|
| `saturn-io/src/net.c` | the NetLink UART and modem (it `#include`s `at.c`) |
| `saturn-io/src/connect_async.c` | the non-blocking dial |
| `saturn-io/include/saturn_io/*.h` | headers |

You do not need `main.c`, `xos_launch.c`, `bupraw.c` or `smpcpad.c`: they are the switchboard on a game
disc. Nor do you need `satlaunch.c`, `satret.c` or `satboot.c`, with which a running game disc mounts another SD
image or returns to the Satiator menu. That disc-to-disc path is **being fixed: real-Satiator probes are pending**.
The fix (knock with E000 alone) is on the unmerged branch `claude/probe-colours`.

## Build flags

These are the flags our menu uses (satiator-menu `Makefile`, lines 48-111):

```make
CFLAGS += -O2 -m2 -ffunction-sections -fdata-sections -fno-stack-protector
ONLINE_INC := -I$(SWITCHBOARD) -I$(SWITCHBOARD)/panel -I$(SATURN_LIBS)/saturn-io/include -D__SATURN__ -DSATURN
# net.c and connect_async.c also need: -I$(SATURN_LIBS)/saturn-io/src
LDFLAGS += -Wl,--gc-sections
```

Any sh-elf gcc works: ours is `docker/Dockerfile`, and the upstream menu uses gcc 8.3. From libc you need only
`memcpy`, `memset`, `memcmp`, `strlen`, `strcmp`, `strncmp` and `strncpy`.

## What your menu provides

- **A frame clock**, declared in `nlc.h`: `uint32_t g_frames, g_fps;`, `void tick(void);`,
  `void tick_quiet(void);` and `bool before(uint32_t deadline);`. `sbc.c` calls `tick_quiet()` while it waits
  for the helper, so it must never block. The UART FIFO is 16 bytes and overruns in about 5 ms.
- **A millisecond clock for saturn-io** (`cfg.advanced.clock_ms`). Ours is `g_frames * 1000 / g_fps`.
- **Pad input** as `PANEL_UP | ... | PANEL_START` press edges for `panel_input()`.
- **Drawing**: a `panel_draw_t` with `begin`, `window`, `text`, `list` and `end` on a 320x224 screen.
- **A `panel_host_t`**: your title for a game, why a game cannot load here, a rescan hook, a few strings, and the
  flags. Ours: `loads_discs = 1`, `can_leave = 1`, `can_rename = 2`.
- **The game list**: scan `/online` on the SD card. For each image, read the switchboard payload in
  `XBAND/XBAND.BIN` (match id and title; `online/games.c`) and give the list to
  `sbc_my_games(gen, n, game_at)`.
- **Mount and boot**: the menu's own disc launch (`s_emulate` of the image, then the BIOS boot).
- **No SD access while a reply is due.** A Satiator command masks interrupts and blocks, and the FIFO overruns.

## Call sequence

`MENU_CAPS = SB_CAPS | SB_CAP_LOADS_DISCS | PANEL_CAPS`.

1. **Detect the modem** at power-on, before anything else drives the SMPC:
   `saturn_io_detect_begin(&d, 0, NULL, 0); saturn_io_detect_power_on(&d, 0);`. Then call
   `saturn_io_detect_step(&d, ms)` once a frame until it returns PRESENT or ABSENT. Call `panel_init(&panel, &host)`.
2. **Open the library** on the detected UART. Set up `saturn_io_config_t cfg = SATURN_IO_DEFAULTS` with
   `profile = SATURN_IO_PROFILE_XBAND`, `mode = SATURN_IO_MODE_DIAL`, `dial_number = SB_HELPER_CODE` ("7926"),
   `dial_timeout_secs = 30`, `advanced.use_irq = false` and `advanced.clock_ms = your clock`. Then call
   `saturn_io_init(&cfg)` and `saturn_io_open_at(&d.addr)`.
3. **Attach**:
   - If `saturn_io_modem_dcd() == 1`, a disc left the call up. Stay quiet for 1.2 s, send eight `0xA5` bytes with
     `saturn_io_write_raw`, then call `sbc_hello_as(MENU_CAPS, 2, 0, "YOUR MENU", name)`.
   - Otherwise dial: `nlc_modem_reset(NULL)` (AT then ATZ, which real hardware needs; see
     [troubleshooting.md](troubleshooting.md)), then `saturn_io_connect_start()`. Call `saturn_io_connect_tick()`
     once a frame until it is no longer IN_PROGRESS. On OK, call `sbc_hello_as(MENU_CAPS, 4, 0, "YOUR MENU", name)`.
   - If there was no carrier after 10 s or more, the helper's line may still be closing the last call. Wait 3 s
     and dial again, up to 4 times.
4. **On the call**: require `sbc_helper_caps & SB_CAP_MENU`. Send `sbc_my_games(...)`, then
   `panel_set_online(&panel, 1, NULL, name)`.
5. **Every 0.5 s while the panel shows, and every 1 s otherwise**: call `panel_poll(&panel)`.
   - A program that calls `sbc_poll_menu` itself passes the same `sb_state_t` every time (zeroed at first): it holds
     the roster gen (`SB_CAP_ROSTER`, in `SB_CAPS`), and an unchanged lobby then sends no rows.
   - 0 means it failed. Four misses in a row, `SB_E_CALL_ENDED` or DCD low mean the call is down.
   - 3 means a LOAD arrived for `panel.load.game`. This is how a room starts a game.
   - When `panel_asking(&panel)` is true, show the panel: someone is asking or inviting.
6. **Panel screen loop**:
   - Call `panel_draw(&panel, &draw)` whenever `panel.dirty` is set.
   - Pass the press edges to `ev = panel_input(&panel, pad)` and act on the event:
     - `PANEL_EV_CALL`: dial again.
     - `PANEL_EV_NAMED`: `sbc_set_name(panel_name(&panel))`.
     - `PANEL_EV_POLL` or `PANEL_EV_ACCEPTED`: poll now.
     - `PANEL_EV_LEAVE`: close the panel.
7. **LOAD**:
   - If the image is on the card: `sbc_loading(id, 0)`, then `saturn_io_release()` **without hanging up**, then
     mount and boot it.
   - If it is not: `sbc_loading(id, 1)`, and tell the player.
8. **Hang up** before booting anything that is not a pick, and when the player goes offline: `sbc_bye(0)`,
   `nlc_escape()`, `nlc_cmd("ATH0", 0, 0)`, wait up to 3 s for DCD to drop, then `saturn_io_release()`.

## Remote pad (unattended testing)

A helper run with `--debug-remote` can press buttons on the console (`sbhelper.py ctl pad A`). It does this only for a
client whose HELLO caps include `SB_CAP_DEBUG` (10000; it is in `SB_CAPS`), and says the same bit in its WELCOME.
The press arrives as a PAD frame (type 60, frame seq 0) just before the helper's reply to any request: seq u8, pad u16
(big-endian, `smpcpad.h` PAD_* bits, 1 = held), fields u8 (0: release). `sbc.c` takes it while it waits for a reply
(`sbc_pad_in`) and holds it for that many fields: OR `sbc_remote_pad(g_frames)` into every pad read (our discs do it
in `smpcpad.c`'s `pad_collect()`). `ctl menu` holds A+B+C+Start for 20
fields; `ctl load DISC` sends the menu a LOAD (why 1) on its next POLL.

In a lockstep game the helper ORs `ctl pad` into our own seat's pad itself, for that many of the console's runs from
its next one, before the pad leaves the helper, so every console's bundles carry it. There `ctl menu` (or a pad holding
A+B+C+Start) is our player's leave, as the hook's own. `ctl load` and a relay game still refuse.

Before a change to the panel, run its host tests: `panel/tests/run.sh`, and `panel/tests/prove_fail.py` to check
that the tests catch a broken panel.

## Licences

`panel/`, `sbc`, `nlc` and `sbframe` are this repo's. This repo has no licence file yet, so ask before you ship
them. saturn-io is MIT. The files in satiator-menu's `online/` are MPL-2.0, like the rest of that menu: you may
read them as a reference, but if you copy them, the MPL applies to those files. See [licences.md](licences.md).
