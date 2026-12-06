# saturn-io dependencies

The switchboard builds against saturn-io and saturn-base from a saturn-libs checkout, by path, read-only. It compiles `saturn-io/src/net.c` (which `#include`s `at.c`) and `saturn-base/font_8x8.c`. Nothing from either library is copied into this repo.

saturn-base: only `font_8x8.c` / `font_8x8.h`. These are identical on `main` and on the branches below.

saturn-io: everything the switchboard uses is on saturn-libs `main` since the audited XBAND series (f05e893):

| What the switchboard uses | On `main` as |
|---|---|
| `saturn_io_read_raw()`, `saturn_io_write_raw()`, `saturn_io_modem_dcd()` (net.h) | 7d4111d |
| `saturn_io/at.h` and the AT engine in `src/at.c` behind the XBAND profile | f025ead |
| `saturn_io_config_t.profile` / `SATURN_IO_PROFILE_XBAND` | dbd3cfc |
| `saturn_io_handover()` | 09a8361 |
| `saturn_io_open()`, `saturn_io_online()`, `saturn_io_release()` | 521050b |

The default `SATURN_LIBS` is the main checkout, `retro/saturn/libs`.

## Other outside dependencies (rig only, not the build)

The `rig/` and `emu/` scripts use the Beetle paired-modem kit and the daemon bridge copy from `retro/mister/cores/Saturn_NetLink` (`RIG`, `NLB`). `emu/dlink.py` imports that daemon's own `front_door` module, whose name is unchanged.
