# Testing

## Quick checks (any system with Python 3 and a C compiler)

```sh
panel/tests/run.sh                                   # the panel's host tests
python3 panel/tests/prove_fail.py                    # the panel tests catch broken panels
cd helper/tests
python3 -m unittest test_sbhelper test_games test_links test_lobby test_rooms test_lockstep test_switch test_leave test_notes test_agent_notes test_lite
python3 -m unittest test_e2e test_web test_dial      # several helpers and a local matchmaker
python3 prove_fail.py                                # every helper mutation must be caught (about 40 min)
./py37.sh                                            # the suites under Python 3.7 in Docker (the DreamPi's python3)
cd ../../tools/tests && python3 -m unittest test_sigtools   # the signature and census tools
```

Each hook's `patches/<game>/test_hook.py` runs the game in Beetle. It needs the rig below, a `HARNESS=1` build of
the hook, and your image of the game (its header says how).

On macOS, run anything that talks to the LAN with `/usr/bin/python3`, which has the Local Network permission.

## Live joint testing

Two people (or agents), each with their own helper, can talk over the helpers' own link while they test: a note goes
to your room, or to the lobby when you are not in one (notes/design.md, *Notes*). ADDRESS is your helper's companion
page address (its log says `companion page on http://...`); run these from your home network.

```sh
# send (at most 80 printable ASCII characters; 5 at once, then one a second)
curl -s http://ADDRESS:7926/api/do -H 'Content-Type: application/json' -H 'X-Switchboard: 1' \
     -d '{"op": "note", "text": "B: seated P2, ready"}'
# -> {"ok": true, "arg": 1}      arg: how many helpers it went to

# read the last 20 notes (yours too: "me": true); "n" counts up, so keep the highest one you have seen
curl -s http://ADDRESS:7926/api/state | /usr/bin/python3 -c \
  'import json,sys; s=json.load(sys.stdin)["state"]; [print(n["n"], n["from"], n["text"]) for n in s["notes"]]'

# wait for a change instead of polling: pass back the "v" of the last answer (returns within 20 s)
curl -s "http://ADDRESS:7926/api/state?v=V"
```

The rest of the state (lobby, rooms, seats, pings, the game's health) is in the same answer, so one poll loop
follows both the notes and what the other side's helper is doing.

## The rig

`rig/` is the bench this project is developed on. It is built around macOS and needs:

- the Beetle paired-modem kit from R11/Saturn_NetLink (`rig/kit.py` prints what it found);
- the MiSTer at `ssh mister`;
- the NAS, for disc uploads.

Scripts outside the reference below:

- `rig/nasdisc.sh` rebuilds, runs mkdisc and uploads Track 01 + cue to the NAS.
- `rig/patchkit.sh DIR` packs the PATCH-YOUR-OWN kit. It needs `H2H_LIB`, Sega's files.
- `rig/README-simtime.md` covers the simulated-time bench.

The rest of this page is the rig and helper reference from the old README.

### The lobby disc and the shared panel

`panel/` is the online panel (rooms first, then players, games and asks) as a portable module on `sbc.c`, drawn through a
small interface; the Satiator menu's Online panel is its origin and is meant to adopt it. `lobby/` builds
SATURN ONLINE, a disc with no game that runs the panel full screen (VDP1 text from saturn-libs, the Satiator
menu's window and cursor). `./build.sh` also writes `build/SBLOBBY/SBLOBBY.cue` + `.bin`; put that folder in
an `online` folder (NAS `Saturn/online/SBLOBBY`). On a MiSTer the helper then loads it again when a game ends
(`--lobby-return off` to stop that). `panel/tests/run.sh` runs the panel's host tests, `panel/tests/prove_fail.py`
checks that they catch broken panels. `rig/lobbydisc.py` drives the bench: the lobby disc on the MiSTer against
the Satiator menu in the Mac rig. See notes/design.md, *The online panel and the lobby disc*.

### The link test disc

`linktest/` builds LINK TEST (`build/SBLINK`, NAS `Saturn/online/SBLINK`): the helper call as a measured link. It
dials 7926 like the lobby disc, then sends packets of a chosen size (6-1024 B) and rate, up, down or both, free running
or lockstep, to the helper and to the players picked on its screen, and shows the round trip, the round trip to each
player, drift, throughput, loss, UART errors, the CONNECT line and its own cost. Modem settings (error correction,
compression, modulation, the CONNECT report) apply by redialling; the default is the switchboard's own dial. A sweep
steps the size, then the players, and records where the link breaks. The helper logs the same numbers from its side
(`sbhelper_linktest.csv` beside its state file) and its companion page shows them and drives the knobs.
`rig/linktest.py` runs it in the Mac rig behind modelled lines. notes/design.md, *Link test*.

The disc also has lab mode's probes (notes/lab-interface.md: IDENT, LINE, DIAL, FIFO, DECODE, XOR, SEAT, EXIT, END,
the SD record), idle until a helper's IDENT. `helper/labwire.py` is the helper's codec for them; `test_lab` builds the
disc's lab code for the host against a fake clock, UART and Satiator. `rig/labdrive.py run OUT` runs them end to end
in Beetle behind a modelled line with a stand-in helper and the kit's fake Satiator on a copy of an SD folder, then
reads the record back (OUT/report.json).

`rig/lsreplay.py run OUT` records a lockstep game (default SBBOMB) on one Beetle console and replays the recording
twice (notes/design.md, *Recorded inputs*), comparing bundle and state-hash digests, a screenshot and work RAM at the
same held run (OUT/report.json).

The lag benchmark (#20): `rig/lagbench.py` measures press-to-reaction offline in one Beetle (stock, idle hook, a
one-seat session). Online, a `PROBE=1 patches/<game>/build.sh` hook (`mkonline.py --probe` makes its disc; never a
release disc) reports when its game's watched value changed, and every helper in the session runs
`sbhelper.py --lag-probe wh` (or `bomb`): the same presses at the same runs, each put in its seat's pad by that seat's
helper, and per press R-F in runs on its own console ("own" if its seat pressed, else "peer"), with median, p90, p99 and
pauses per minute logged as `lag probe summary` when the scenario ends. `rig/lagonline.py run OUT` runs it on the Mac
(a Beetle console and an `rig/lsbots.py` seat, the delay pinned by the session file's `"pin": true`).

Rooms (a host, a game picked in the room, seats, invites, watchers; notes/design.md, *Rooms*) live in the helper and
show in the panel when the helper has cap 0x200. `rig/roombots.py` runs headless room players (they join, watch, and
play a lockstep start like `rig/lsbots.py`); `rig/roombench.py` steps the MiSTer and Mac panels by screenshot.

Players for a bench run beside a real console: `rig/botround.py start --host R11` runs headless bots that each load
discs through their own fake MiSTer_cmd (`rig/fakemister.py`), so they follow the room exactly as a MiSTer does, and
follow R11 into its rooms (`ctl status`, `ctl [BOT3] idle|select|walk|play|leave|join|lobby|pause RUN|resume`;
`selftest` runs a Mac-only round). `rig/macemu.py start` is a player in Beetle on the Mac: the lobby disc from an online
folder (`--online`, default /tmp/macemu/online: SBLOBBY plus the game discs), no cartridge (`emu/beetle_probe.py`), paced
at 59.94 frames/s, its helper's loads followed by a disc swap and reset, and a live pad (`ctl tap A`, `ctl play`, `ctl shot`,
`ctl peek ADDR N`); its companion page is on the Mac's LAN address, port 7927 (http://10.0.0.22:7927/ on the bench; the page never listens on 127.0.0.1); `--helper rig/sbdiag.py` runs it with the lockstep instruments
(state hashes logged, a hold at the first desync, RAM dumps from a `DIAG=1` Bomberman hook build). `rig/kit.py` prints the Beetle kit the rig uses (RIG, else
Saturn_NetLink main's netlink/beetle-modem once it has a built core, local/bios and a .venv, else the receive-calls worktree).

Modem lines: `emu/dlink.py --line BPS,MS` (and macemu.py's) models the call and the Saturn's own modem, which hands the
UART a byte per character at the UART's rate (14400: 1440 B/s) with no flow control, so a game that reads its FIFO too
seldom overruns it (emu/modemline.py). `rig/botround.py --line BPS,MS` makes each bot a console behind such a call
(rig/hookbot.py: paced fields, the Bomberman hook's v3 wire, its FIFO read once a field); `ctl busy` is a busy player.
`rig/bomb10.py run OUT` sets up a ten-seat Bomberman room (Satiator and MiSTer-style consoles in Beetle, bots, the real
MiSTer) on those lines and reports each console's link, hook counts, delays and digests. `rig/aetherroom.py run OUT` runs two Aether consoles in Beetle on a card whose discs are only in `AetherOnlineGames/`: a room start that Aether launches, then a switch that the first game's switchboard launches itself. `rig/realsat.py` (Satiator-menu players in Beetle; lsroom, dtbench, whbench and modebench build on it) boots the menu
test disc at `$SB_MENU_CUE`, else `out/satmenu/menutest.cue`, which `rig/satmenu.sh` builds from the satiator-menu
checkout. More than two Beetle consoles
in one battle fall below real time on the bench Mac (a hook waiting for a bundle polls the UART, one Python call each).


### Helper

`helper/sbhelper.py` (Python 3, stdlib only) runs beside the daemon or netlink.py and answers the switchboard's local call to `7926` (notes/design.md). At boot the switchboard re-attaches to a helper call left up, or dials one; with no helper the panel offers the disc's own calls (join a waiting player, wait for one, an address on the disc) and the way back to the Satiator menu. Phase 2: the helper holds UDP links to other players' helpers (port 20011). FIND PLAYERS meets one through saturn.dreampipe.net in room -1, which the server accepts and no game's dial string can reach, using the installed netlink.py's own requests; links then stay up on a 1/s keepalive across disc swaps, are shown lost after 15 s of silence, and end with a BYE on hang-up. The helper keeps its identity and recent peers in `sbhelper_state.json` beside the player file, so a restarted helper relinks to them without the matchmaker. Phase 3: select a player in the same game and choose to play; when both have chosen, the helpers agree roles and seed, the call is relayed raw to that one peer, today's agreement runs end to end, and the game launches. Quit, a reset or a disc swap re-attaches to the helper on the same call, with the links still held. Phase 5: a launched game's own redial (after carrier loss) dials `7926`, not the disc's matchmaking number; the helper holds the relay while the call is down, drops the partner's call too, and joins the redialled call back to the same peer. When a newcomer links through a find, the helper it reached introduces it to the players that helper has played a game with (and them to it), and nobody else; every link needs a secret token agreed at first contact or vouched for in an introduction, and every datagram is authenticated (notes/design.md 3).


`emu/tests` checks the emulator launcher `emu/sbemu.py` against fakes (`python3 -m unittest test_sbemu test_dlink`
there; `SBEMU_TEST_NLB=<Saturn_NetLink netlink/bridge>` also runs emu/dlink.py with the real daemon), and
`emu/tests/prove_fail.py` breaks the launcher one way at a time to show each test can fail.

`rig/peer.py` runs a headless player (its own helper and a scripted Saturn) for bench runs with more than two players. `rig/fakemm.py` stands in for the matchmaker and STUN for bench rehearsals (`[helper] args = --matchmaker ... --stun ...`). Helpers started by `rig/peer.py`, `emu/dlink.py` and the e2e tests bind their peer links to 127.0.0.1 and announce there (`SBHELPER_UDP_HOST`, `SBHELPER_LAN_ADDR`), so a Mac-only run puts nothing on the LAN; give `--real-lan` (and `fakemm.py --host 10.0.0.22`) on a bench with a real MiSTer or DreamPi.

Games: the helper lists the switchboard discs (a cue whose XBAND/XBAND.BIN carries mkdisc's payload) under the Saturn games folders it finds (`/media/fat/Saturn`, `/media/fat/games/Saturn`, the USB ones), or under `--games DIR` / `SBHELPER_GAMES`, and keeps the last list in `sbhelper_games.json`. With `/dev/MiSTer_cmd` present (`--mister-cmd`), a pick writes `/media/fat/_Console/.sbhelper.mgl` (a dot-file the core picker does not list; `--mgl-dir`, core `--rbf _Console/SaturnNetLink`) and sends `load_core`; the new disc's switchboard re-attaches on the same call. MiSTer Main makes a new `/dev/MiSTer_cmd` each time it restarts for a core, so the helper sends nothing more until that FIFO has changed, and anything else that writes it (a screenshot script) should open it non-blocking and retry: a blocking open during a core load waits on the old FIFO forever.

Browser companion: every helper serves a page at `http://<its LAN address>:7926/` (MiSTer: its address, e.g. http://10.0.0.60:7926/; DreamPi: the Pi's). Open it on a phone or laptop on the same home network to see the lobby, the rooms and your room, and to run the room: the host picks the game, moves, swaps or benches players, answers requests and starts; anyone else can watch, take an open port or ask the host for one. It acts as that console's player. **Anyone on your home network can open it**; it only listens on a home-network address (never 0.0.0.0 or a public one), so it is not reachable from the internet. `--web-port 0` (or `args = --web-port 0` in the MiSTer's netlink.ini `[helper]`) turns it off. notes/design.md "The browser companion".

On a DreamPi (real Saturn + NetLink), `helper/install-dreampi.sh pi@DREAMPI` installs the helper in `/home/pi/sbhelper/` as the `sbhelper` systemd service and adds a transparent `[server:7926]` section to `netlink_config.ini` (dated backup beside it; upstream's config update keeps local server sections), and a dreampi.service drop-in that starts dreampi.py through `helper/dreampi_answer.py`, so a call to 7926 that does not connect frees the line at the modem's NO CARRIER or after 25 s (DreamPi's own answer waits 60 s and ignores NO CARRIER; its updater replaces netlink.py, never the drop-in), and answers 7926 with `AT+MS=V32B` first (`SB_ANSWER_MS`, empty for the modem's default), then restarts dreampi only if no call is up. `helper/uninstall-dreampi.sh pi@DREAMPI [--purge]` undoes it. The DreamPi's python3 cannot import its netlink.py (that runs under Python 2), so the helper calls saturn.dreampipe.net directly with the same requests. `rig/dreampi_probe.py NAME --via netlink` plays the Saturn on the DreamPi, dialling 7926 through netlink.py's own routing and relay. `helper/tests/py37.sh` runs the suites under Python 3.7 in Docker; `helper/tests/py27_dreampi.sh NETLINK_PY` runs the drop-in's patch under Python 2.7 against a copy of the DreamPi's netlink.py.

On the Mac rig, `rig/mac.sh start DISC OUT --ini netlink.ini` launches the helper from the ini's `[helper] path`, as the MiSTer daemon does. Give it an absolute disc path (the kit resolves relative ones in its own directory).

`notes/` holds design notes. `evidence/`, `out/` and `build/` are gitignored.
