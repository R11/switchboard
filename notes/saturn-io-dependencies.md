# saturn-io dependencies

The switchboard builds against saturn-io and saturn-base from a saturn-libs checkout, by path, read-only. It compiles `saturn-io/src/net.c` (which `#include`s `at.c`) and `saturn-base/font_8x8.c`. Nothing from either library is copied into this repo.

saturn-base: only `font_8x8.c` / `font_8x8.h`. These are identical on `main` and on the branches below.

saturn-io: these APIs are **not on saturn-libs `main`** (8c31ea4 at import). The branches are stacked: `claude/xband-parity` (2e61e57) < `claude/xband-handover` (6c4fd25) < `claude/front-door-menu` (ba45645).

| What the switchboard uses | Introduced in | First branch with it |
|---|---|---|
| `saturn_io_read_raw()`, `saturn_io_write_raw()`, `saturn_io_modem_dcd()` (net.h) | a40f8c9 | `claude/xband-parity` |
| `saturn_io/at.h`: `SATURN_IO_AT_DIAL_INIT`, `SATURN_IO_AT_DIAL_PREFIX`, `SATURN_IO_AT_WAIT_INIT`, `SATURN_IO_AT_CMD_MAX`, and the AT engine in `src/at.c` behind the XBAND profile | a40f8c9 | `claude/xband-parity` |
| `saturn_io_config_t.profile` / `SATURN_IO_PROFILE_XBAND`: retail UART init at 14400, retail Dial/Wait, Wait role with `#0xx#` | 2e61e57 | `claude/xband-parity` |
| `saturn_io_handover()`: give the live call to the game | e2a5b83 | `claude/xband-handover` |
| `saturn_io_open()`, `saturn_io_online()`, `saturn_io_release()`: find the modem without power-cycling it, mark a held call up, uninit without hanging up | 0e8778a | `claude/front-door-menu` only |

Everything else it uses (`saturn_io_init/connect/disconnect/shutdown`, `saturn_io_get_state`, `saturn_io_status_name`, `SATURN_IO_DEFAULTS`, `advanced.use_irq`, `SATURN_IO_MODE_*`) is on `main`.

So the build needs `claude/front-door-menu`. The default `SATURN_LIBS` is the existing worktree `retro/saturn/libs/.claude/worktrees/front-door-menu`.

## Flags for saturn-libs

- 0e8778a mixes library and app work under a `front-door:` subject. It adds `saturn_io_open/online/release` to `net.h`/`net.c` alongside the app change. The functions are library-shaped (they're not switchboard-specific), so they belong in saturn-io. When that stack lands, split them out of 0e8778a as their own saturn-io commit.
- Once the switchboard lives here, `saturn-io/front-door/` on `claude/front-door-menu` is a duplicate. Remove it from the libs branch before merging that stack.
- No piece of saturn-io was found to be switchboard-only by accident. `examples/modem-roles`, `examples/netlink-dialtest` and `tools/netlink_peer.py` on those branches are library test tools and stay there.

## Other outside dependencies (rig only, not the build)

The `rig/` scripts use the Beetle paired-modem kit and the daemon bridge copy from `retro/mister/cores/Saturn_NetLink` (`RIG`, `NLB`). `rig/dlink.py` imports that daemon's own `front_door` module, whose name is unchanged.
