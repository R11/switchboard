# Switchboard: in-band design

Goal (user, 2026-11-01): never redial a player you have already reached. A group can swap
freely between online games, see what each other is playing, and rejoin quickly. Several links
at once are fine. It must work on a real Saturn through a DreamPi, and the same way on the MiSTer.
Stock XBAND OS and unmodified games keep working exactly as now.

This replaces the AT*NL contract v2 (`Saturn_NetLink/netlink/notes/front-door-contract.md`). On
a real Saturn the AT commands reach the Saturn's own modem, so an AT contract cannot work there.

## 1. The core choice

The Saturn makes a **local call to its own helper** and keeps it. The helper holds the links to
peers, so peer links outlive the Saturn's call. A disc swap, reset or game exit can cost at most a
local redial to the helper. The peer is never redialled.

The local call reaches the helper through a mechanism upstream netlink.py already has.
A `[server:<code>]` section in `netlink_config.ini` with `handler = transparent` makes a dial of
`<code>` answer the modem and pipe the call, byte for byte, to a TCP socket
(`Netlink.netlink_transparent_server`). Sega Rally 2's server uses this path on real Saturns
today. `read_config` keeps local-only `server:` sections when it merges upstream's config. Point
that socket at `127.0.0.1:<port>` and the helper is reachable in-band, with **no change to
netlink.py** on either platform. The MiSTer daemon already dispatches `netlink_server` calls to
the same upstream code (`MisterNetlink._run`).

```
 real Saturn                         DreamPi                                  internet
 +-------------+  phone line   +--------------------------------------+
 | switchboard |==modem call==>| USB modem -> netlink.py (unmodified) |
 |  or game    |  ATDT<code>   |   [server:<code>] transparent        |
 +-------------+               |        | TCP 127.0.0.1:<port>        |
                               |        v                             |    UDP, one per peer
                               |   sbhelper  (name, peers, relay) ----+--> peer helper B
                               +--------------------------------------+--> peer helper C

 MiSTer Saturn core            MiSTer HPS
 +-------------+  cart UART    +--------------------------------------+
 | switchboard |==emulated ===>| daemon (SaturnPort = the modem)      |
 |  or game    |  call         |   -> netlink.py -> transparent       |
 +-------------+               |        | TCP 127.0.0.1:<port>        |
                               |   sbhelper  (same program) ----------+--> peers
                               +--------------------------------------+
```

| Piece | Runs on | Job |
|---|---|---|
| switchboard | Saturn (replaces `XBAND/XBAND.BIN`) | UI; dials the helper code; speaks the control channel; launches the game the way XBAND OS does (`notes/h7-handover.md`) |
| sbhelper | DreamPi or MiSTer HPS, next to netlink.py | stores the name; first contact through the matchmaker; holds peer links; decides matches; relays one game at a time |
| peer helper | each other player's DreamPi or MiSTer | same program |
| matchmaker | saturn.dreampipe.net, unchanged | first contact only (wait/match/status/timeout on a room number) |

An unconfigured code fails cleanly. Upstream treats an unknown plain-digit number as PPP. The
DreamPi then starts pppd, and the switchboard already recognises an LCP opening
(`7E FF 7D 23`). The MiSTer answers NO CARRIER. Either way the switchboard shows "no helper on
this DreamPi/MiSTer" and offers today's Dial/Wait menu. So the code must be plain digits,
**never `#..#`**: an unconfigured `#NNNN#` is a matchmaking call on room `NN` and would pair the
Saturn with a stranger's game.

## 2. The local call: control mode and relay mode

One local call, two modes, switched by the helper:

```
           HELLO (after dial, or after re-attach)
   +------------------------------------------------+
   v                                                |
 CONTROL  -- START / GO / GO_ACK -->  RELAY to peer P
 framed messages,                    raw bytes both ways, no framing;
 helper speaks only when polled      re-attach = 1 s Saturn silence + SYNC run + valid HELLO
```

- **Control mode.** Framed messages (section 4). The helper only ever answers a poll, so it never
  sends while the Saturn is not listening. Unsolicited bytes overrun the 16-byte UART FIFO in
  about 5 ms at line rate, and a rebooting Saturn drains nothing. This pacing is the one the
  AT*NLS? polling already proved.
- **Relay mode.** After START is acknowledged, every Saturn byte goes to peer P, and every byte
  from P comes to the Saturn. The game's driver re-initialises the UART and needs only the call
  online (`h7-handover.md`), which it has.
- **Re-attach.** Used when the game exits to the switchboard, or after a disc swap or reset with
  the call still up. The switchboard sends nothing for 1.2 s, then 8 x `A5`, then HELLO. In relay
  mode, the helper holds back the first bytes that follow at least 1.0 s of Saturn silence, for up
  to 150 ms. If they hold a CRC-valid HELLO, it leaves relay mode, tells P's helper, and answers.
  Otherwise it releases them to P, late by at most 150 ms after a 1 s silence. This is the Hayes
  guard-time idea with a marker the real modem does not eat (`+++` would never leave the Saturn).
- **Call dropped.** On boot with DCD low, the switchboard dials the helper code. The helper treats
  the new TCP connection as the same Saturn and resumes: name, peers and state are all still
  there.
- **DCD high but no helper answers** (for example a stock game's call left up). Try re-attach
  twice. If neither works, do a local `+++`/`ATH0` (with guard times; the real modem and SaturnPort
  both act on it locally), then dial the helper.
- **Game redial.** The record's redial pointers (+0x1C master, +0x2C slave) get
  `ATS91=15S92=15DT<code>` / the wait init plus `DT<code>`. A driver that loses carrier mid-game
  then redials the helper. A local call that drops mid-game holds the patch (150 s) and the peer's
  helper drops its own call (`HANGUP` datagram), so both games see one carrier loss, as on a phone
  line; peer loss (15 s) does the same. A new local call while a patch is held resumes the relay;
  a HELLO on it re-attaches instead. The XBAND library's slave then waits up to 60 s for the
  modem's RI line before going on (XBLIBNET 0x060036B8); nothing in-band can raise it.

## 3. The helper's link layer

Upstream's tunnel is one call to one peer, bound to the serial port, and it ends with the call.
The helper's is per peer and independent of the Saturn. Upstream's tunnel stays untouched for
stock games: they never dial the helper code. The helper uses its own UDP port (proposed 20011),
so it never collides with upstream's 20001/20002 or TCP 65432.

```
 sbhelper
 +-------------------+     +------------------------------------------+
 | local side        |     | peers (one entry per peer address)       |
 |  TCP from         |     |  B: name, state, game, ready-for, last_rx|
 |  netlink.py       |<--->|  C: ...                                  |
 |  mode: CONTROL or |     |  keepalive INFO 1/s, loss at 15 s, BYE x3|
 |  RELAY(peer)      |     +------------------------------------------+
 +-------------------+        patch: at most one peer joined to the Saturn
```

- **First contact.** `FIND(room, join|wait)` from the switchboard. The helper STUNs its own UDP
  port and calls the matchmaker's `wait`+`status` or `match` with that room, as
  `Netlink.register/get_status/get_match` do, in room `-1` by default (`--room` overrides). It
  imports those from the installed netlink.py rather than copying them. Then it punches through to the returned ip:port and exchanges HELLO
  datagrams. A peer that does not answer the helper HELLO within 10 s is not a switchboard; it is
  dropped and the room is deregistered (`timeout`). A typed direct address skips the matchmaker.
- **Keepalive and loss.** An INFO datagram goes to every peer once a second and on every change.
  It is the keepalive and also keeps the NAT mapping open. A peer silent for 15 s is lost, matching
  today's `peer_link.LOSS_S`. On an explicit hang-up, BYE is sent three times.
- **Introductions (user, 2026-11-01).** A helper marks a peer *played* once a game has run between
  them: both chose, both Saturns said GO, and the peer's INFO says it is playing with us. The mark
  is kept in the state file. When a newcomer links through a find (matchmaker or typed address),
  the helper it reached introduces it to every linked peer it has played with, and each of those
  to it. Nobody else is ever passed on: not a peer we only linked to, not a peer we were
  introduced to, and not the newcomer itself once that moment has passed. The two introduced
  helpers punch through to each other's address as the introducer sees it. One matchmaker call
  per newcomer; the played-with players make none.
- **Tokens.** Every link is keyed by a per-pair secret token. First contact agrees it by
  Diffie-Hellman (RFC 3526 group 14) inside the HELLOs, accepted only from the address our own
  find is reaching, while it runs. An introduction carries a fresh token from the introducer,
  encrypted under its session with each side. A HELLO is accepted only if it proves a token we
  hold for that helper id (agreed at first contact, kept with the recent peers) or one vouched
  for in an introduction; anything else is ignored and not answered. Each link's session key
  comes from the token and one fresh nonce per side (three-message handshake, a nonce is never
  reused), and every other datagram carries a counter and a 64-bit HMAC-SHA256 tag under it.
- **Threats.** An attacker on the internet who can send to UDP 20011 but not see our traffic
  cannot link, cannot replay a captured HELLO or datagram, and cannot hang up, rename, move or
  inject into a link; without having played with us it cannot introduce anyone. What it *can* do:
  - Wait in the matchmaker room. If our find matches it, it gets a first contact like anyone,
    shows on the list and can be hung up on. For 30 s after that it may introduce helpers of its
    own, up to the cap of 6.
  - Sit in the middle of a first contact if it is on the path at that moment (the DH is
    unauthenticated and the matchmaker has no identities), and stay there for that link.
  - When matched with us, claim the id of a player we know but are not linked to now. That
    replaces the old token and clears the played mark, so it gains nothing, but that player's
    automatic relink stops until we meet again.
  - An introducer knows the token it made, so it could act as either introduced player to the
    other. It is trusted because we played with it.
  - Someone on the path sees who talks to whom, sizes and timing; INFO and game bytes are
    authenticated, not encrypted.
  - Flood the port: a bogus HELLO costs one HMAC; a first-contact HELLO from the matched address
    costs one modular exponentiation (about 135 ms on the MiSTer), only during a find.

  Out of scope: the local call on 127.0.0.1, the DreamPi/MiSTer itself, and the state file,
  which holds the tokens in plain text.
- **Switching game traffic.** DATA datagrams use upstream's scheme: sequence number, last 5
  payloads resent, each send twice. Games are already tested against its loss behaviour. DATA from
  the patched peer goes to the Saturn. DATA from any other peer, and DATA arriving while the Saturn
  is in control mode, is dropped. A patch starts at the local GO and ends at re-attach, local call
  loss, or peer loss.

## 4. Messages

### Saturn <-> helper framing

```
 A5 | LEN | TYPE | SEQ | BODY ... | CRC16-CCITT (hi, lo)
      \__________ stuffed: A5, 7D, 2B -> 7D (b ^ 0x20) ____/
```

LEN covers TYPE..BODY (2..128 bytes, the saturn-io cap). The CRC covers LEN..BODY, unstuffed.
`A5` never appears inside a frame, so a receiver resyncs on the next `A5`. `2B` is stuffed so the
stream never contains `+++`: upstream's transparent relay hangs up on `+++` followed by `ATH0`
within 6 s, and a name may be `ATH0`. SEQ echoes in the reply, which pairs every answer with its
request. The frame layer fits saturn-app's `sapp_net_backend_t` shape (send_frame/poll/set_recv).
The message set is the switchboard's own: lobby's is a server-authoritative room protocol.

**Versioning.** HELLO carries `ver` and a `caps` bitmask, and WELCOME answers with the helper's.
A switchboard newer than its helper uses only the helper's caps. Too old on either side gives
`ERROR(VERSION, helper_ver)` and the screen says which side to update. Unknown TYPEs are ignored.
Type numbers are never reused, following lobby's `05-protocol.md` discipline.

| Type | Dir | Name | Body |
|---|---|---|---|
| 01 | S->H | HELLO | ver u8, caps u32, game u32, title len+bytes (<=24) |
| 02 | H->S | WELCOME | ver u8, caps u32, name len+bytes (0 = none stored), patch_was u32 (game left on re-attach, 0 if none) |
| 03 | S->H | BYE | reason u8 (local call ending) |
| 10 | S->H | SET_NAME | name len+bytes (1-12 of `A-Z 0-9 space . ! ? _ -`) -> OK/ERROR |
| 11 | S->H | MY_GAME | game u32, title len+bytes; clears my readies |
| 12 | S->H | POLL | (empty); sent every 0.5 s and after each input |
| 13 | H->S | STATE | flags u8 (finding, room busy), n u8, n x {peer u8, where u8, game u32, i_ready u8, they_ready u8, name 12} (20 B each, 6 peers fit) |
| 14 | S->H | TITLE? | game u32 |
| 15 | H->S | TITLE | game u32, title len+bytes (a peer's disc you may not own) |
| 16 | S->H | GAMES? | start u8 |
| 17 | H->S | GAMES | gen u8, flags u8 (0x40 still reading the folder), total u8, start u8, n u8, n x {game u32, flags u8, title len+bytes} |
| 18 | S->H | PICK | game u32 -> OK arg 1 (the helper is loading it: MiSTer) or arg 0 (peers told; put the disc in), ERROR 12 (MGL not written) |
| 20 | S->H | FIND | room u8 x2 (matchmaker id), role u8 (join/wait) or address len+bytes |
| 21 | S->H | CANCEL_FIND | |
| 22 | S->H | DROP | peer u8 (hang up one peer; 0xFF = all) |
| 30 | S->H | READY | peer u8, game u32 (I choose to start this game with this player) |
| 31 | S->H | UNREADY | peer u8 |
| 32 | H->S | START | peer u8, game u32, master u8, seed u32, peer name 12; answers a POLL |
| 33 | S->H | GO | peer u8, game u32: switch me to relay now |
| 34 | H->S | GO_ACK | the last control frame; relay begins after it |
| 7E | H->S | OK / 7F ERROR | code u8, arg u8 (9 other game, 10 busy, 11 no such start) |

`where` takes these values: 0 connecting, 1 in the switchboard on `game`, 2 playing `game` with
me, 3 playing `game` with someone else, 4 away (no local call to its helper), 7 picked `game` and
changing discs (only to a switchboard of version 4 or later). The helper knows
each of these directly, unlike AT*NL state 1, which could not tell agreeing, playing and rebooting
apart.

### Helper <-> helper datagrams

The prefix is `SBL2` plus a type byte and the sender's helper id, so stock peers and version 3 helpers
drop them. Every datagram but HELLO then carries a counter u32 and ends with an 8-byte tag
(HMAC-SHA256 under the link's session key); a bad tag or a repeated counter is dropped.

| Datagram | Body |
|---|---|
| HELLO | ver, flags (reply, first contact), LAN target port, my external port, my nonce, your nonce (echo), DH share if first contact, 16-byte HMAC under the token |
| INFO | seq, where, game, epoch, name, title, ready_for (helper ids, at most one), partner helper id, pick u32 (0: none; older helpers ignore it) |
| INTRO | salt, token (encrypted), ip, port, name of a helper to link to; only between played-with peers, or from the helper a find just reached |
| GO | game, my epoch, your epoch, nonce u32, reply u8 (a reply is never answered) |
| BYE | reason u8: 0 hang-up (final), 1 helper stopping (relinked when it returns) |
| DATA | seq u32, payloads (upstream layout) |
| HANGUP | relay id u32, drop count u16, cause u8 (1: the link went silent): our game's call dropped, drop yours |

### The match rule (decision 4)

A match needs both sides: A is READY for B in game G, and B is READY for A in G, in the same
round. The epoch bumps on every READY or MY_GAME. Each side's GO must name the other side's
current epoch, the same latch the MiSTer `front_door.Session` uses today. Nothing else starts a
game. The higher nonce is master, and its nonce is the seed. Both helpers then queue START for
their Saturn's next POLL.

## 5. Flows

**Start a game.** Both players are in the same disc's switchboard.

```
 Saturn A        helper A               helper B         Saturn B
  READY(B,G) ->   INFO ready_for=B  -->
                                   <--  INFO ready_for=A  <- READY(A,G)
                  GO(G,eA,eB,nA)   <->  GO(G,eB,eA,nB)
  POLL       ->   START(B,G,master,seed)        START(...) <- POLL
  GO         ->   GO_ACK, patch A<->B           GO_ACK      <- GO
  ==== raw: today's SIOF agreement, fixed roles, end to end (proves the relay) ====
  launch G                                                    launch G
```

SIOF is kept because it fails in under 25 s on a broken path, before a game hangs. If it fails,
re-attach and return to the menu, with ready cleared.

**Disc swap / reset / game exit.**

```
 Saturn boots switchboard (new disc or same)
   DCD high? --yes--> 1.2 s quiet, A5 x8, HELLO --WELCOME?--yes--> MY_GAME, POLL loop
       |                         | no (x2)
       no                        +--> +++ / ATH0 locally --+
       v                                                    v
   ATDT<code> (local only: seconds on a DreamPi, instant on MiSTer) --> HELLO --> MY_GAME
```

- Peer links are untouched throughout. Peers see `where` go playing -> away -> in the switchboard
  on G'.
- A partner still in the old game keeps getting nothing new from this side. Its game hits its own
  partner-lost path (H7 about 32 s, Last Bronx about 65 s, per the persistent-link probe) and exits
  to its switchboard, which re-attaches.
- The helper drops peer DATA once its Saturn re-attaches, so a booting Saturn is not fed a stream
  of game bytes.

## 6. What changes where

**Switchboard (this repo).**
- Replace `nlc.c` with `sbc.c`: framing, POLL loop, the message set.
- `probe()` becomes re-attach-or-dial.
- `connect_to()` becomes FIND.
- `start_game()` becomes START, GO, then the SIOF agree with fixed roles.
- Point the record's redial strings at the helper code (phase 5).
- The UI moves onto saturn-app's scene, font and keyboard widget as its own app (decision 6).
- The legacy Dial/Wait menu stays as the no-helper fallback.
- `mkdisc.py` adds the helper code to the payload, keeping per-disc `dial`/`wait` for the fallback.

**sbhelper (new, Python 3, `/usr/bin/python3`-safe, one package for both platforms).**
- The local TCP server.
- The peer link layer, introductions and match latch.
- Name storage: `netlink_player.txt` on the MiSTer, a file beside the helper on the DreamPi
  (decision 3).
- It imports matchmaker/STUN helpers from the installed netlink.py.
- Suggested home: this repo's `helper/`, installed by each platform. Where it lives is a question
  for the coordinator.

**MiSTer daemon (Saturn_NetLink, report only; not edited here).**
- Add the `[server:<code>]` transparent section to its netlink_config.ini.
- Launch sbhelper beside netlink.py.
- Exempt helper-code calls from `SaturnPort.IDLE_HANGUP_S`: the helper owns liveness, and a
  Saturn at the BIOS is silent for longer than 30 s.
- Keep DCD held through a Saturn reset, as now.
- Once the switchboard has moved over, retire AT*NL v2, `front_door.Session`'s match logic and
  `peer_link`'s held-call path. The Mac Beetle rig's bridge (`rig/fdbridge.py`, `dlink.py`) takes
  the same route, because it runs the daemon's bridge code.

**DreamPi.**
- Upstream netlink.py stays unmodified.
- Install sbhelper as a service.
- Add the same `[server:<code>]` section to `~/dreampi/netlink_config.ini` or
  `/boot/netlink_config.ini`.
- Hazard: with `/boot/noautoupdates.txt` present, `read_config` returns before parsing any
  config, so local server sections are ignored.

**Optional PR to eaudunord/Netlink, not required by this design:**
1. Parse local `server:` sections even when auto-updates are disabled.
2. Reserve and document the switchboard code in upstream's `netlink_config.ini` so no future game
   route takes it.
3. A per-server flag to skip the in-band `+++`/`ATH0` hang-up check (stuffing makes it
   unnecessary here).

A later `name` on `wait` plus a `list` action belong to the dreampipe.net matchmaker, not
netlink.py. The design works without them (decision 5).

## 7. Build order

Every phase re-runs the stock regression: a stock XBAND OS H7 pair through the same daemon and
DreamPi (`rig/stockpair.sh`), unchanged from today.

| Phase | Builds | Bench test | External evidence |
|---|---|---|---|
| 0 | nothing | Real Saturn + DreamPi: does the NetLink modem keep carrier through a lid-open disc swap, the reset button, and a game Quit? Time a local redial to a `[server:]` code. | DreamPi netlink log timestamps (`Modem Linked`, `Session Closed`) against screenshots; `nc -l` on the Pi receiving the Saturn's bytes |
| 1 | sbhelper local side; switchboard HELLO/WELCOME/SET_NAME/MY_GAME/POLL | MiSTer, then real Saturn + DreamPi: dial the code, set a name, power-cycle, name comes back | name file contents on the helper host; helper log of HELLO with the disc's game id; screenshot |
| 2 | peer link: FIND via matchmaker, INFO, loss, BYE | two helpers (MiSTer + Mac rig): each lists the other's name and game; kill one helper | matchmaker request log per helper; tcpdump of 1/s INFO on UDP 20011; loss shown within 15 s (+/-1) on the survivor's screen |
| 3 | READY/START/GO, relay, re-attach | Die Hard H7 MiSTer vs Mac rig, then Quit to the switchboard on both | synchronised in-game screenshots; relay byte counts A->B on helper A equal B's received count on helper B; both back in the menu without a dial in the daemon log |
| 4 | disc swap across games | H7 -> Quit -> swap to Last Bronx H9 -> both ready -> fight -> swap back | one matchmaker `match`/`wait` per helper for the whole session (count from the log); in-game screenshots per game |
| 5 | introductions (played-with only), tokens; game redial into helper | third player (real Saturn + DreamPi, or a scripted helper with a fake Saturn): C matches A, B sees C | B's helper log shows zero matchmaker requests and a direct link to C; B's screen lists C |
| 6 | retire AT*NL v2 | the switchboard never sends AT*NL; old discs fall back cleanly | daemon log has no `*NL` lines across a phase-4 session; stock regression unchanged |

## 8. Open questions for the user

1. (Answered 2026-11-17: room `-1`. Games only reach 00-99; the server takes any two-character
   number, and `-1` is outside what a dial string can give.)
2. (Answered 2026-11-01: a newcomer meets only the players its helper has played with.)
3. Is claiming one fixed helper dial number (for example `7926`) fine, and should it be proposed
   upstream?
4. Is the DreamPi at `ssh pi` with the real Saturn available for phase 0 and phase 1?
5. Should AT*NL v2 leave the MiSTer daemon once in-band works, or stay alongside it?
