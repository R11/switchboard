# switchboard

Saturn online switchboard: connect once, see who you are connected to and what they are playing, and swap between XBAND/NetLink games without redialing. Runs on real Saturn (DreamPi) and MiSTer.

It replaces `XBAND/XBAND.BIN` on a copy of an XBAND game disc. It brings up the NetLink modem through saturn-io, dials or waits, agrees role, seed and player names with the peer, then hands the live call to the game and boots it the way XBAND OS does. On a MiSTer NetLink daemon that speaks AT*NL (`nlc.h`) the call is kept across disc changes. Without one, it falls back to the original Dial/Wait menu.

## Build

Needs Docker and the `lobby-saturn-build:latest` image (sh-elf gcc, no SGL, no Jo Engine), plus a saturn-libs checkout (`main` since f05e893 has everything it uses; see `notes/saturn-io-dependencies.md`).

```sh
./build.sh                                   # -> build/switchboard.bin
SATURN_LIBS=/path/to/saturn-libs ./build.sh  # use a different checkout
```

`build.sh` mounts the checkout read-only at `/libs` and compiles `saturn-io/src/net.c`, `saturn-base/font_8x8.c`, `saturn-app/core/saturn_app_core.c`, `saturn-app/widgets/keyboard.c` and `saturn-vdp2/core/saturn_vdp2_core.c` from it (`--gc-sections` keeps only the scene helpers and the keyboard widget of saturn-app).

The screens are built as saturn-app `lobby_scene_t` scenes with saturn-app's keyboard widget for names; `ui.c` lowers them onto VDP2 NBG0 through saturn-vdp2 with its own register-level PAL (no SGL, so nothing is left installed when the game starts). With a helper the menu shows the players (with what each is on, or the disc they just picked), then GAMES, then FIND PLAYERS / CALL / RENAME / HANG UP on one row. Picking a game, or a player on another game, picks that disc: on a MiSTer the helper loads it, elsewhere the screen says which disc to put in, and peers see the pick; the AT*NL and role menus keep the older text layout. The default checkout is `retro/saturn/libs`.

`build/switchboard.bin` is the image without its payload. It shows "NO PAYLOAD" if booted as is.

## The lobby disc and the shared panel

`panel/` is the online panel (rooms first, then players, games and asks) as a portable module on `sbc.c`, drawn through a
small interface; the Satiator menu's Online panel is its origin and is meant to adopt it. `lobby/` builds
SATURN ONLINE, a disc with no game that runs the panel full screen (VDP1 text from saturn-libs, the Satiator
menu's window and cursor). `./build.sh` also writes `build/SBLOBBY/SBLOBBY.cue` + `.bin`; put that folder in
an `online` folder (NAS `Saturn/online/SBLOBBY`). On a MiSTer the helper then loads it again when a game ends
(`--lobby-return off` to stop that). `panel/tests/run.sh` runs the panel's host tests, `panel/tests/prove_fail.py`
checks that they catch broken panels. `rig/lobbydisc.py` drives the bench: the lobby disc on the MiSTer against
the Satiator menu in the Mac rig. See notes/design.md, *The online panel and the lobby disc*.

## The link test disc

`linktest/` builds LINK TEST (`build/SBLINK`, NAS `Saturn/online/SBLINK`): the helper call as a measured link. It
dials 7926 like the lobby disc, then sends packets of a chosen size (6-1024 B) and rate, up, down or both, free running
or lockstep, to the helper and to the players picked on its screen, and shows the round trip, the round trip to each
player, drift, throughput, loss, UART errors, the CONNECT line and its own cost. Modem settings (error correction,
compression, modulation, the CONNECT report) apply by redialling; the default is the switchboard's own dial. A sweep
steps the size, then the players, and records where the link breaks. The helper logs the same numbers from its side
(`sbhelper_linktest.csv` beside its state file) and its companion page shows them and drives the knobs.
`rig/linktest.py` runs it in the Mac rig behind modelled lines. notes/design.md, *Link test*.

Rooms (a host, a game picked in the room, seats, invites, watchers; notes/design.md, *Rooms*) live in the helper and
show in the panel when the helper has cap 0x200. `rig/roombots.py` runs headless room players (they join, watch, and
play a lockstep start like `rig/lsbots.py`); `rig/roombench.py` steps the MiSTer and Mac panels by screenshot.

Players for a bench run beside a real console: `rig/botround.py start --host R11` runs headless bots that each load
discs through their own fake MiSTer_cmd (`rig/fakemister.py`), so they follow the room exactly as a MiSTer does, and
follow R11 into its rooms (`ctl status`, `ctl [BOT3] idle|select|walk|play|leave|join|lobby|pause RUN|resume`;
`selftest` runs a Mac-only round). `rig/macemu.py start` is a player in Beetle on the Mac: the lobby disc from an online
folder (`--online`, default /tmp/macemu/online: SBLOBBY plus the game discs), no cartridge (`rig/beetle_probe.py`), paced
at 59.94 frames/s, its helper's loads followed by a disc swap and reset, and a live pad (`ctl tap A`, `ctl play`, `ctl shot`,
`ctl peek ADDR N`); its companion page is on the Mac's LAN address, port 7927 (http://10.0.0.22:7927/ on the bench; the page never listens on 127.0.0.1); `--helper rig/sbdiag.py` runs it with the lockstep instruments
(state hashes logged, a hold at the first desync, RAM dumps from a `DIAG=1` Bomberman hook build). `rig/kit.py` prints the Beetle kit the rig uses (RIG, else
Saturn_NetLink main's netlink/beetle-modem once it has a built core, local/bios and a .venv, else the receive-calls worktree).

Modem lines: `rig/dlink.py --line BPS,MS` (and macemu.py's) models the call and the Saturn's own modem, which hands the
UART a byte per character at the UART's rate (14400: 1440 B/s) with no flow control, so a game that reads its FIFO too
seldom overruns it (rig/modemline.py). `rig/botround.py --line BPS,MS` makes each bot a console behind such a call
(rig/hookbot.py: paced fields, the Bomberman hook's v3 wire, its FIFO read once a field); `ctl busy` is a busy player.
`rig/bomb10.py run OUT` sets up a ten-seat Bomberman room (Satiator and MiSTer-style consoles in Beetle, bots, the real
MiSTer) on those lines and reports each console's link, hook counts, delays and digests. `rig/realsat.py` (Satiator-menu players in Beetle; lsroom, dtbench, whbench and modebench build on it) boots the menu
test disc at `$SB_MENU_CUE`, else `out/satmenu/menutest.cue`, which `rig/satmenu.sh` builds from the satiator-menu
checkout. More than two Beetle consoles
in one battle fall below real time on the bench Mac (a hook waiting for a bundle polls the UART, one Python call each).

## Make a disc

```sh
python3 -I mkdisc.py "SRC.cue" OUTDIR [--dial '#123#' --wait '#023#'] [--direct '#127*0*0*1#' ...] \
        [--name SATURN-IO] [--game-id HEX] [--image build/switchboard.bin]
```

It reads XBMAP.BIN and the game's GAMEINFO.BIN from the source disc and appends the payload to the image. The matchmaking numbers default to the route in the disc's XBAND.BIN (`#1nn#` to dial, `#0nn#` to wait). The result goes over XBAND.BIN's extent in a new Track 01 (fresh EDC/ECC), and a new cue (`<stem> SWITCHBOARD.cue`) points at the untouched audio tracks. It never writes to the source disc.

`mkonline.py GAME SRC.cue OUT` (or `all SRC_DIR OUT`) makes the installed online discs (SBDH ... SBMEGA) from their source images with the recorded arguments, checking each source's Track 01 md5 and the result against a reference; `rig/patchkit.sh DIR` packs it with the built images, hooks and the H2H files into a kit that needs only Python 3.

`rig/nasdisc.sh` rebuilds, runs mkdisc and uploads Track 01 + cue to the NAS (`netlink-tests/<NAME>/<NAME>.cue`). The other `rig/` scripts drive the MiSTer and Mac Beetle test bench.

## Helper

`helper/sbhelper.py` (Python 3, stdlib only) runs beside the daemon or netlink.py and answers the switchboard's local call to `7926` (notes/design.md). At boot the switchboard re-attaches to a helper call left up, or dials one; with no helper it falls back to the AT*NL menu, then the role menu. Phase 2: the helper holds UDP links to other players' helpers (port 20011). FIND PLAYERS meets one through saturn.dreampipe.net in room -1, which the server accepts and no game's dial string can reach, using the installed netlink.py's own requests; links then stay up on a 1/s keepalive across disc swaps, are shown lost after 15 s of silence, and end with a BYE on hang-up. The helper keeps its identity and recent peers in `sbhelper_state.json` beside the player file, so a restarted helper relinks to them without the matchmaker. Phase 3: select a player in the same game and choose to play; when both have chosen, the helpers agree roles and seed, the call is relayed raw to that one peer, today's agreement runs end to end, and the game launches. Quit, a reset or a disc swap re-attaches to the helper on the same call, with the links still held. Phase 5: a launched game's own redial (after carrier loss) dials `7926`, not the disc's matchmaking number; the helper holds the relay while the call is down, drops the partner's call too, and joins the redialled call back to the same peer. When a newcomer links through a find, the helper it reached introduces it to the players that helper has played a game with (and them to it), and nobody else; every link needs a secret token agreed at first contact or vouched for in an introduction, and every datagram is authenticated (notes/design.md 3).

```sh
cd helper/tests && /usr/bin/python3 -m unittest test_sbhelper test_games test_links test_e2e test_web   # e2e: several helpers, local matchmaker
/usr/bin/python3 prove_fail.py                                                    # every mutation must be caught (about 40 min)
```

`rig/peer.py` runs a headless player (its own helper and a scripted Saturn) for bench runs with more than two players. `rig/fakemm.py` stands in for the matchmaker and STUN for bench rehearsals (`[helper] args = --matchmaker ... --stun ...`). Helpers started by `rig/peer.py`, `rig/dlink.py` and the e2e tests bind their peer links to 127.0.0.1 and announce there (`SBHELPER_UDP_HOST`, `SBHELPER_LAN_ADDR`), so a Mac-only run puts nothing on the LAN; give `--real-lan` (and `fakemm.py --host 10.0.0.22`) on a bench with a real MiSTer or DreamPi.

Games: the helper lists the switchboard discs (a cue whose XBAND/XBAND.BIN carries mkdisc's payload) under the Saturn games folders it finds (`/media/fat/Saturn`, `/media/fat/games/Saturn`, the USB ones), or under `--games DIR` / `SBHELPER_GAMES`, and keeps the last list in `sbhelper_games.json`. With `/dev/MiSTer_cmd` present (`--mister-cmd`), a pick writes `/media/fat/_Console/.sbhelper.mgl` (a dot-file the core picker does not list; `--mgl-dir`, core `--rbf _Console/SaturnNetLink`) and sends `load_core`; the new disc's switchboard re-attaches on the same call. MiSTer Main makes a new `/dev/MiSTer_cmd` each time it restarts for a core, so the helper sends nothing more until that FIFO has changed, and anything else that writes it (a screenshot script) should open it non-blocking and retry: a blocking open during a core load waits on the old FIFO forever.

Browser companion: every helper serves a page at `http://<its LAN address>:7926/` (MiSTer: its address, e.g. http://10.0.0.60:7926/; DreamPi: the Pi's). Open it on a phone or laptop on the same home network to see the lobby, the rooms and your room, and to run the room: the host picks the game, moves, swaps or benches players, answers requests and starts; anyone else can watch, take an open port or ask the host for one. It acts as that console's player. **Anyone on your home network can open it**; it only listens on a home-network address (never 0.0.0.0 or a public one), so it is not reachable from the internet. `--web-port 0` (or `args = --web-port 0` in the MiSTer's netlink.ini `[helper]`) turns it off. notes/design.md "The browser companion".

On a DreamPi (real Saturn + NetLink), `helper/install-dreampi.sh pi@DREAMPI` installs the helper in `/home/pi/sbhelper/` as the `sbhelper` systemd service and adds a transparent `[server:7926]` section to `netlink_config.ini` (dated backup beside it; upstream's config update keeps local server sections), and a dreampi.service drop-in that starts dreampi.py through `helper/dreampi_answer.py`, so a call to 7926 that does not connect frees the line at the modem's NO CARRIER or after 25 s (DreamPi's own answer waits 60 s and ignores NO CARRIER; its updater replaces netlink.py, never the drop-in), then restarts dreampi only if no call is up. `helper/uninstall-dreampi.sh pi@DREAMPI [--purge]` undoes it. The DreamPi's python3 cannot import its netlink.py (that runs under Python 2), so the helper calls saturn.dreampipe.net directly with the same requests. `rig/dreampi_probe.py NAME --via netlink` plays the Saturn on the DreamPi, dialling 7926 through netlink.py's own routing and relay. `helper/tests/py37.sh` runs the suites under Python 3.7 in Docker; `helper/tests/py27_dreampi.sh NETLINK_PY` runs the drop-in's patch under Python 2.7 against a copy of the DreamPi's netlink.py.

On the Mac rig, `rig/mac.sh start DISC OUT --ini netlink.ini` launches the helper from the ini's `[helper] path`, as the MiSTer daemon does. Give it an absolute disc path (the kit resolves relative ones in its own directory).

`notes/` holds design notes. `evidence/`, `out/` and `build/` are gitignored.
