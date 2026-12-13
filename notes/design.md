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
| sbhelper | DreamPi or MiSTer HPS, next to netlink.py | stores the name; keeps its Saturn in the lobby; holds peer links; asks, picks and starts games; loads the disc on a MiSTer; relays one game at a time |
| peer helper | each other player's DreamPi or MiSTer | same program |
| matchmaker | saturn.dreampipe.net, unchanged | the lobby's entry in room -1 (wait/match/status/timeout); members meet the rest in-band |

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
  there. On a real Saturn this is the normal case: the call does not survive a Satiator image boot
  or Reset (2026-11-25), and the DreamPi notices the dead call only ~22 s later. So on a line a
  reset drops (no MiSTer launcher) the helper ends the call itself when that is known to come:
  BYE, 3 s of silence after LOADING, and a reset (silence) while the game waits in a lockstep call.
  The DreamPi then listens again within ~1.5 s. A dial that nobody answers (S7 ran out) is tried
  again, up to four times (B stops it), and "Call the helper again" on the panel calls it.
- **DCD high but no helper answers** (for example a stock game's call left up). Try re-attach
  twice. If neither works, do a local `+++`/`ATH0` (with guard times;
  the real modem and SaturnPort both act on it locally), then dial the helper.
- **Back to the Satiator menu.** A Satiator boots the same image again on Reset, so a game disc's
  panel has "Back to the Satiator menu" (not on a MiSTer): BYE (the helper ends the call), then
  libsatiator's `s_reset_to_satiator` with bounded waits (`satret.c`). The menu dials the helper.
  A helper run with `--keep-line` says so in WELCOME; the disc then sends BYE reason 2 and no `ATH0`,
  and the menu re-attaches on the same call.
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

- **The lobby (user plan, 2026-11-18).** A Saturn on the helper call is online, and its helper joins
  the lobby in matchmaker room `-1` (two characters, so the server takes it; no dial string reaches
  it). It STUNs its own UDP port, then *looks*: one `match`, and one more 4.5 s later if nobody was
  waiting (a member paired a moment ago is invisible until its next `status` poll). Then it
  *listens*: `wait`, and `status` every 3 s, never faster. A `matched` answer gives it a newcomer to
  link with; it re-waits at once, which also puts it at the back of the queue. Otherwise it renews
  every 300-420 s (a waiter expires after about 15 minutes). A look that found nobody is followed by
  one more look 6-12 s after the first wait, which merges two lobbies started at the same instant;
  the renewal looks too. A member that is waiting looks without a `timeout` first, because a timeout
  is per address and would erase a household member's entry; if its own entry is the oldest, `match`
  returns itself and it looks again. A helper with 20 links is full and holds no entry. A candidate
  that does not answer HELLO in 10 s was a dead helper's entry, and the newcomer looks again (up to 3
  tries). The rules the server follows are in `matchmaker-behaviour.md`.
- **Stock games keep working.** One waiting entry per client IP spans every room, so a lobby `wait`
  from the same address would move a stock `#0NN#` waiter out of its room. The helper holds an entry
  only while its Saturn is *present*: on the helper call and sending frames within 4 s, or in a
  relayed game. A stock session needs the Saturn off the switchboard first, so absence sends
  `timeout` at once and nothing waits until the switchboard is back. Renewals are rare, as above.
- **Households.** Helpers behind one public address (a MiSTer and a DreamPi at home) cannot both be in
  the queue. INFO carries each helper's STUN address and port, whether its Saturn is present, and how long it
  has been away. Among the members with our address, only the lowest present helper id holds the
  entry, and none does while any member's Saturn left in the last 150 s (a stock wait lasts 120 s).
  Household members find each other with a LAN announce: a lobby member broadcasts a first-contact
  HELLO (flag LAN) to UDP 20011-20019 every 5 s for its first minute, then every minute, and a lobby
  member accepts first contact from a private address. A helper on the LAN is introduced to the
  outside at our public address and its own external port, as its INFO gives it (its first HELLO may
  precede its STUN answer); a pair is introduced only when both halves can be addressed. A helper
  introduced to one at our own public address also says HELLO on the LAN (routers seldom hairpin).
  Two players with one name are shown with their helper id's first byte (`R11-5C`). Residual risk: a
  device on our address that runs no helper (a stock DreamPi) cannot be seen; rare renewals bound it.
- **Introductions: a mesh.** INFO lists the helper ids each peer is linked to (plus any it hung up on
  in the last hour). For any two of our peers that are not linked, the lowest helper id linked to
  both introduces them, once the lists have been stable for 2 s, at most every 30 s per pair. The
  matchmaker's longest waiter therefore acts as hub for a newcomer, the newcomer meets every member
  within seconds, and links are direct, so the hub leaving changes nothing. An introduction is
  accepted from any linked lobby helper. A version 5 helper sends no list: it is introduced, and
  introduces, by the played-with rule it has always had.
- **Game lists.** Online-ready discs live in a folder named `online` (any case) at the top of each
  place MiSTer Main looks for Saturn games (`games/Saturn` and `Saturn` on the SD card, on `cifs`, on
  `usb0-5`); only those folders are read, four levels deep, newest build of each game id winning. A
  helper with none is a plain Saturn (a DreamPi): its player may own any disc. Each list travels to
  peers when INFO shows a new generation. The pick list for a pair puts the games both can play
  first; a plain side can play anything the other lists.
- **Leaving.** A helper leaves the lobby (BYE to every lobby link, `timeout`) when its player goes
  offline (ONLINE 0), after 10 minutes untouched, or when its Saturn has been away 2 minutes outside
  a game (a DreamPi left on); 4 minutes after it said LOADING, which also holds its pick, seat and room
  start that long while it calls back in (the room's host is told it is still loading). Household links stay, and its INFO says it left (lobby flag 80): peers list it
  nowhere, never invite it, and an offline helper shows no invite. A touch, ONLINE 1, or the Saturn coming back
  rejoins. Stopping the helper says BYE (stopping: peers keep it to relink) and sends `timeout`. A dead
  helper's entry lasts about 15 minutes on the server; each newcomer that draws it pops it.
- **Keepalive and loss.** An INFO datagram goes to every peer once a second and on every change.
  It is the keepalive and also keeps the NAT mapping open. A peer silent for 15 s is lost, matching
  today's `peer_link.LOSS_S`. On an explicit hang-up, BYE is sent three times.
- **FIND** (older switchboards) starts a look while in the lobby. With `--lobby off` the helper only
  links on FIND, as before: `wait`+`status` or `match` in the room, punch through, HELLO. A typed
  direct address skips the matchmaker in either mode.
- **Tokens.** Every link is keyed by a per-pair secret token. First contact agrees it by
  Diffie-Hellman (RFC 3526 group 14) inside the HELLOs, accepted only from an address the
  matchmaker or a find gave us, or (in the lobby) from a private address on our LAN. An
  introduction carries a fresh token from the introducer, encrypted under its session with each
  side. A HELLO is accepted only if it proves a token we hold for that helper id (agreed at first
  contact, kept with the recent peers) or one vouched for in an introduction, and never from a
  helper we hung up on in the last hour; anything else is ignored and not answered. Each link's
  session key comes from the token and one fresh nonce per side (three-message handshake, a nonce
  is never reused), and every other datagram carries a counter and a 64-bit HMAC-SHA256 tag under it.
- **Threats.** An attacker on the internet who can send to UDP 20011 but not see our traffic
  cannot link without the matchmaker, cannot replay a captured HELLO or datagram, and cannot hang
  up, rename, move or inject into a link. What it *can* do:
  - Join the lobby like anyone: `match` or `wait` in room -1. It is then a member, is introduced to
    every member, can introduce helpers of its own (up to the cap of 20), can ask to play, and can
    be hung up on (which also stops it being introduced to us again for an hour).
  - Anyone on our LAN can link while we are in the lobby.
  - Sit in the middle of a first contact if it is on the path at that moment (the DH is
    unauthenticated and the matchmaker has no identities), and stay there for that link.
  - When matched with us, claim the id of a player we know but are not linked to now. That
    replaces the old token, so it gains nothing, but that player's automatic relink stops until
    we meet again.
  - An introducer knows the token it made, so it could act as either introduced player to the other.
  - Someone on the path sees who talks to whom, sizes and timing; INFO and game bytes are
    authenticated, not encrypted.
  - Flood the port: a bogus HELLO costs one HMAC; a first-contact HELLO from a candidate address
    costs one modular exponentiation (about 135 ms on the MiSTer).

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
| 01 | S->H | HELLO | ver u8, caps u32, game u32, title len+bytes (<=24); then a game disc's switchboard adds its disc ids: files u32 (CRC-32 of XBAND.BIN from the payload on), whole u32 (all of XBAND.BIN), 0 read as 1 |
| 02 | H->S | WELCOME | ver u8, caps u32, name len+bytes (0 = none stored), patch_was u32 (game left on re-attach, 0 if none); to version 5, then pending game u32 and partner name len+bytes if a start is agreed and waiting for a disc |
| 03 | S->H | BYE | reason u8 (local call ending); 2: back to the menu on this call (only to a helper whose WELCOME has caps 0x20000, `--keep-line`: it keeps the call for the menu's HELLO) |
| 10 | S->H | SET_NAME | name len+bytes (1-12 of `A-Z 0-9 space . ! ? _ -`) -> OK/ERROR |
| 11 | S->H | MY_GAME | game u32, title len+bytes; a different game ends a pending start (the same game, sent after HELLO, does not) |
| 12 | S->H | POLL | empty (before version 5), or page start u8, touched u8 (bit 0: a button since the last POLL); sent every 0.5 s and after each input. Caps 80000 on both sides: then roster gen u8, the gen of the rows the client holds (0: none; only on page 0, and only from a pass that saw one gen on every page, on this call) |
| 13 | H->S | STATE | flags u8 (finding, room busy), n u8, n x {peer u8, where u8, game u32, i_ready u8, they_ready u8, name 12} (20 B each). Before version 5: the first 6 peers. Version 5: 5 rows from the page start, then total u8, start u8, lobby u8, partner peer u8 (0: none), pending game u32, loading u8 (1: this helper is loading it), games gen u8, rooms gen u8, room gen u8, start secs u8, then for caps 4000 a count u8 and a ping u16 a row. Caps 80000 on both sides: after start secs the roster gen u8 (the rows and pings of every page; never 0), then for caps 4000 a ping u16 a row with no count, in steps (50, 120, 250, 500, 1000, 2000, FFFE ms: the step's top, kept until the ping leaves it by 30%, 15 ms at least). A POLL for page 0 holding the current gen gets n 0 and start 0: the rows it holds stand |
| 14 | S->H | TITLE? | game u32 |
| 15 | H->S | TITLE | game u32, title len+bytes (a peer's disc you may not own) |
| 16 | S->H | GAMES? | start u8 |
| 17 | H->S | GAMES | gen u8, flags u8 (0x40 still reading the folder), total u8, start u8, n u8, n x {game u32, flags u8, title len+bytes}. Entry flags: 01 ours, 02 the partner's, 04 playable by both, 08 other version (same title, another game id). To version 5 with a partner: the pair's list, playable first |
| 18 | S->H | PICK | game u32 (FFFFFFFF: the lobby disc, helper caps 400) -> OK arg 1 (the helper is loading it: MiSTer), arg 0 (put the disc in), arg 2 (this disc: the start follows), arg 3 (a client with caps 100: load it yourself, LOAD follows); ERROR 12 (MGL not written), 14 (not playable by both: arg is the entry's flags). With a partner it is the pair's pick and the partner's system loads it too |
| 19 | S->H | MY_GAMES | the client's own game list, paged: see *Menu clients* |
| 1A | S->H | LOADING | game u32, status u8: this client is mounting a game (0), or cannot (1) |
| 20 | S->H | FIND | room u8 x2 (matchmaker id), role u8 (join/wait) or address len+bytes |
| 21 | S->H | CANCEL_FIND | |
| 22 | S->H | DROP | peer u8 (hang up one peer; 0xFF = all) |
| 30 | S->H | READY | peer u8, game u32: before version 5, ask this player and pick this game in one step |
| 31 | S->H | UNREADY | peer u8: cancel our ask (and the partnership and pick) |
| 32 | H->S | START | peer u8, game u32, master u8, seed u32, peer name 12; answers a POLL |
| 33 | S->H | GO | peer u8, game u32: switch me to relay now |
| 34 | H->S | GO_ACK | the last control frame; relay begins after it |
| 35 | S->H | ASK | peer u8: ask to play; if they asked us, this accepts |
| 36 | S->H | ANSWER | peer u8, yes u8: accept (as ASK) or decline their ask |
| 37 | S->H | ONLINE | on u8: leave the lobby (0) or rejoin it (1) |
| 38 | H->S | LOAD | game u32, why u8, title len+bytes, partner name len+bytes: mount this game now; answers a POLL |
| 40 | S->H | ROOMS? | start u8: see *Rooms* |
| 41 | H->S | ROOMS | gen u8, total u8, start u8, n u8, n x room entry |
| 42 | S->H | ROOM? | start u8 |
| 43 | H->S | ROOM | gen u8, head (10 bytes), total u8, start u8, n u8, n x member row (6 a frame) |
| 44 | S->H | ROOM_DO | op u8, a u8, b u32 -> OK arg or ERROR |
| 45 | S->H | SAVE_PUT | total u16, off u16, piece (at most 100): this disc's save from our backup RAM, BupDir (36) then data, in order after WELCOME (total 0: none) -> OK |
| 46 | S->H | SAVE? | off u16 -> SAVE |
| 47 | H->S | SAVE | has u8 (0: this session shares no save; 1: the host's; 2: the host's, and this Saturn is the host), total u16, off u16, piece (at most 100): the session's shared save |
| 50 | S->H | LT_GO | the link test disc: see *Link test* |
| 60 | H->S | PAD | unasked, frame seq 0, just before the reply to a request: seq u8, pad u16 (smpcpad.h PAD_* bits, 1 = held), fields u8 (0: release). Only from a helper run with `--debug-remote` to a client that said caps 10000 |
| 7E | H->S | OK / 7F ERROR | code u8, arg u8 (9 other game, 10 busy, 11 no such start, 13 no partner, 14 not playable; rooms: 15 not the host, 16 no room, 17 private, 18 playing, 19 no game, 20 nobody can play it, 21 seat taken or out of range) |

Caps: 01 name, 02 game, 04 peers, 08 play, 10 games, 20 launch (MiSTer), 40 lobby, 80 menu clients
(helper only: takes MY_GAMES and LOADING, sends LOAD), 100 loads discs itself (client only: a Satiator
menu), 200 rooms (helper: ROOMS?, ROOM?, ROOM_DO and two more STATE trailer bytes; client: its screen shows
rooms, so an invite reaches it, and it is the lobby panel), 400 lobby disc (helper only: PICK FFFFFFFF loads the
lobby disc here), 800 shared save (helper: SAVE_PUT and SAVE?; client: it sends a SAVE_PUT after WELCOME), 1000 link test (helper:
takes LT_GO; client: the link test disc), 2000 menu return (client only: a game disc's switchboard that takes LOAD
of FFFFFFFF, *Leaving a game* below), 4000 pings (client only: it reads each row's ping in STATE and ROOM, and
ROOM's Ready mask; Aether's menu, title AETHER, is taken as one without it), 10000 remote pad (helper: run with
`--debug-remote`, PAD may come; client: it ORs PAD into its pad reads for the fields given), 80000 roster gen
(both sides, in `SB_CAPS`: POLL says the gen held and STATE carries it; an unchanged lobby is one POLL with no rows,
and pings come in steps). Row flags for a
version 5 Saturn: i_ready = 01 we asked them, 02 partner, 04 we are ready to start; they_ready =
01 they asked us (hidden after we decline until they ask again), 02 they declined us (10 s), 04
they are ready. The lobby byte: 0 not in it, 1 looking, 2 in it, 3 left for idleness, 4 offline
by choice, 5 full (20 links), 6 left because the Saturn was away.

`where` takes these values: 0 connecting, 1 in the switchboard on `game`, 2 playing `game` with
me, 3 playing `game` with someone else, 4 away, shown OFF (no local call, or a switchboard silent
for 4 s: reset, disc swap), 7 picked `game` and changing discs (version 4 or later), 8 loading
`game` (its helper sent load_core), 9 idle (no button for 2 minutes) and 10 returning (it left a game for the room;
an older panel shows it as joining), version 5 only. The helper knows
each of these directly, unlike AT*NL state 1, which could not tell agreeing, playing and rebooting
apart.

### Menu clients (a Satiator menu)

A menu client is a Saturn program that is not on a switchboard disc but stays on the helper call: the
Satiator menu's Online panel. It sees its own games (the SD card's `online` folder) where the helper
cannot, and it mounts images itself. Everything below is additive; a helper without cap 80 has none of
it, and a switchboard that never sends caps 100 or types 19/1A is answered exactly as before.

**Handshake.** HELLO with ver 5 (the lobby STATE), caps `0000015F` (01 02 04 08 10 40 and 100 loads
discs), game 0 and a title such as `SATIATOR MENU`. Peers list game 0 as IN MENU. Send MY_GAMES, LOADING
or rely on LOAD only if the WELCOME caps include 80: an older helper ignores unknown types and never
answers, so the request would time out.

**MY_GAMES (19, S->H).** Paged like GAMES, without entry flags:

```
 gen u8 | flags u8 | total u8 | start u8 | n u8 | n x { game u32 BE | len u8 | title (len <= 24) }
 flags: 01 clear (forget the client's list; the helper's own folders, or "has every game", again)
 reply: OK, arg = entries the helper holds for this gen (total once the list is complete)
        ERROR 4: short body, an entry past the frame, a title over 24, or start + n > total
```

- A body is at most 126 bytes, so a frame holds four 24-character titles; pack as many as fit. Send
  pages for one gen in any order (start = index of the first entry); resending a page is harmless. A
  page with a new gen discards the pages held for the old one.
- The list takes effect when every entry for the gen is in; until then the previous list stands.
  `total` 0 (with n 0) is an empty list: the client has no online games. Game 0 entries are ignored.
- `game` is the disc's match id, the id its switchboard sends in HELLO. In the image it is in the mkdisc
  payload inside `XBAND/XBAND.BIN` (format `>4sIIHBB32s24s24s96s12sIII`, magic `FDP2`): the big-endian
  u32 at payload offset 8. The title is the payload's 32-byte field at offset 16 (NUL-terminated), cut
  to 24; the helper upper-cases it and otherwise keeps it as sent.
- The helper then uses this list instead of its folders or "has every game": the pick list, GAMES?,
  PICK's playable check, and the list peers fetch (INFO's games gen changes, so they ask again).
- The list outlives re-attaches and new calls (the disc booted from it does not resend it) and lapses
  when the Saturn has been away 2 minutes (not on the helper call, or silent 4 s, for 120 s). Send it
  after every HELLO; an unchanged list costs peers nothing.

**LOAD (38, H->S).** The helper's "load game X now", part of the pending start:

```
 game u32 BE | why u8 (1 our own PICK, 2 the partner's pick, 3 back to the menu) | len u8 | title | len u8 | partner name (0: none)
```

- Why 3, game FFFFFFFF: the console left a game for the room and the menu that launched it is a Satiator's; only to a
  client with caps 2000, once per leave (*Leaving a game*). LOADING FFFFFFFF answers it.

- It answers POLL in place of STATE, on every POLL, until the client sends LOADING for that game, a
  HELLO, or the pick it came from ends (it expires, the partner cancels, or another pick replaces it).
  A START due at the same POLL goes first. GAMES? and the other requests are answered as usual.
- It is sent only to a client whose HELLO carried caps 100. Our own PICK answers OK arg 3 and the
  LOAD follows on the next POLL; the partner's pick (the pair's pending start) makes it appear with
  no key press, if the game is in the client's MY_GAMES list (or no list was sent).
- The title is the client's own for that id, else the best the helper knows.

**LOADING (1A, S->H).** `game u32 BE | status u8` -> OK, ERROR 4 if short.

- Status 0: the client is mounting and booting `game` now; send it before the boot goes silent, also
  for a game the player chose in the menu without a pick (game 0 for an image with no switchboard).
  Peers see LOADING `game` (INFO loading flag, our pick = game) through the silence and OFF; our
  STATE trailer's loading byte is 1 when it is the pending start's game. It ends at the next HELLO
  (the booted disc's switchboard re-attaches and finds the pending start in WELCOME), or after 120 s.
- Status 1: the client cannot load it (no such image, mount failed). The pending start for that game
  ends on this side and is not taken up again; the partner's stays until it expires (5 minutes) or
  either picks again. Our pick of it is cleared.

**Keepalive.** A menu client must send POLL at least every 2 s whenever it is on the helper call, with
its online panel open or closed. A switchboard silent for 4 s is shown OFF and leaves the matchmaker
queue (stock-game guard, section 3), and one gone 2 minutes leaves the lobby and loses its MY_GAMES
list. Set POLL's touched bit for any button press anywhere in the menu, or the player reads IDLE after
2 minutes and leaves the lobby after 10. No SD-card command may run between sending a request and
reading its reply: the UART FIFO overruns in about 5 ms (`satiator-menu.md` 4).

**One pick from a Satiator.**

```
 Satiator menu A      helper A (DreamPi)              helper B (MiSTer)          Saturn B
  HELLO caps 15F  ->  WELCOME caps ..80
  MY_GAMES pages  ->  OK n ... OK total               INFO gen -> GAMES? / GAMES (A's list)
                                                      <- PICK(G) from B: want=G; load_core here
  POLL            ->  LOAD(G, 2, title, "B")   <----  INFO want=G
  LOADING(G, 0)   ->  OK; INFO loading, pick=G  ---->  row A: LOADING G
  (mounts G, boots it; silent, then the disc's switchboard re-attaches)
  HELLO game G    ->  WELCOME + pending(G, B)          boots G: WELCOME + pending(G, A)
  ... START / GO on both, as in section 5
```

### The online panel and the lobby disc

`panel/` is the lobby screen every Saturn client shares: the Satiator menu's Online panel lifted out of its
picklist loops (satiator-menu f2035d5, `online/panel.c`), so the lobby disc and the menu look and behave the
same. It is a state machine on top of `sbc.c`:

- `panel_poll()` is one POLL over every STATE page (touched bit once), GAMES when the gen changes, TITLE? for
  peers' unknown games. Its return is the program's to act on: 0 the call failed, 2 a START, 3 a LOAD.
- `panel_input()` takes pressed edges and runs the requests (ASK, ANSWER, UNREADY, ONLINE, PICK); it answers
  with what the program does next: close, call again, poll now, loading (the console is about to be reset), or
  "accepted" (a menu opens the panel if it was closed).
- `panel_draw()` lays the screen out in pixels through `panel_draw_t` (window, text with a colour, a list with
  the cursor and greyed rows) at the satiator own-libs build's coordinates. `panel_host_t` carries what only the
  program knows: its own titles, why it cannot load a game, a rescan, the footer, and whether it mounts picks
  itself (a LOAD client) or not.
- An ask pops up over any screen once, until it is withdrawn or asked again. A greyed game is refused with its
  reason and never sent as PICK. PICK 1 shows "Loading", 0 "Put in", 3 waits for the LOAD.

With a rooms helper the first screen is the rooms: Create a room (out of a room), each room's host, seats,
public or private and game (ours first), then a row each for Players, Games and, when this console has the link
test disc, Link test (a plain PICK: it needs no room or other players); the counts sit in a right-hand column and
follow every poll. Players and Games are screens of their own; a game picked out of a room opens a room for it, and
in a room the host's pick is the room's game. Change your name, Look for games again and Go offline are under More.
A room has its own screen, and invites and seat requests pop up like an ask (*Rooms*). Without rooms (an older
helper) the first screen is the players and the games, as before.

The lobby disc (`lobby/`, NAS `Saturn/online/SBLOBBY`) is that panel on a disc of its own: HELLO version 5, caps
`5F` (no 100), game 0, title `SATURN ONLINE`, so peers list it IN MENU and its helper uses its own game folders.
It has no game: on a MiSTer the helper loads the pick (and the partner's pick) and the console is reset into
it; elsewhere the panel says "Put in <game>" and the disc's own switchboard picks up the pending start. Its
IP.BIN product number `SB-LOBBY` is how a helper recognises it in an online folder.

**Back to the lobby (MiSTer).** When a game this Saturn was playing ends, the helper loads the lobby disc from
the online folders, 3 s later (`LOBBY_RETURN_S`), if it has a launcher and found the disc. A game ends when the
relay or lockstep session ends (the switchboard came back with a HELLO from that disc, the partner's helper
left, or the partner's INFO stops saying it plays with us), but only while this Saturn is on the call in that
game: a held relay that times out, another disc, or another core is never replaced. A pick replaces a pending
return, and the same disc's switchboard coming back within the 3 s keeps it, unless that switchboard is the
lobby panel (HELLO caps 200: a game disc's switchboard is, since the panel look): then nothing reloads, so a reset
during a game is one restart, into the panel. `Back to lobby` on a game disc's panel is PICK FFFFFFFF. The MGL is
`/media/fat/_Console/.sbhelper.mgl` (`--mgl-dir`): MiSTer Main 260325 opens its core picker in the last MGL's
folder, and a dot-file is not listed there. `--lobby-return off` (or
`SBHELPER_LOBBY_RETURN=off`) turns it off; on the MiSTer that is `args = --lobby-return off` in netlink.ini's
`[helper]` section.

### Rooms (plan step B)

A room has a host, a game picked in the room, and seats. It lives in the host's helper, which sends it to every
linked peer (D_ROOM, on each change and every 2 s); members send their own actions to the host (D_ROOM_REQ) and
the host answers a refusal with D_ROOM_NO. Every console therefore lists every room, and a room outlives any
member's disc changes.

```
 member's Saturn     member's helper            host's helper                 every linked helper
  ROOM_DO join   ->   D_ROOM_REQ JOIN    ---->   checks: private? playing?
                                                 adds it, first open seat
                      room (mine = rid)  <----   D_ROOM ver+1  ------------->  lists it (players, seats)
  ROOM? (gen)    ->   ROOM rows
                                     host: ROOM_DO start
                      want=G, load G <----   D_ROOM start {stamp, plays, watchers} ---> each included one loads G
```

- **Seats.** Every room has 12 (two six-player multitaps). The game sets how many play: a title containing
  BOMBERMAN 10 (lockstep, 1-byte pads; the game's own maximum, patches/bomberman/NOTES.md), GUARDIAN HEROES 6 (lockstep, 2-byte pads), any other game 2 (the XBAND
  relay); members in the seats past that sit out (they stay in the room). A seat is (helper id, pad on that
  console): one console is one seat for now, and the pad byte is where multitap seats go. Joining takes the first
  open seat; members past 12 wait and take a seat when one opens, unless they chose to watch (detach). In a lockstep
  game an empty seat plays as an idle pad, and the pads after the last seated player are not plugged in.
- **Who may do what** (the same rules for the browser companion, which calls the same `Rooms` methods): the host
  moves anyone (swapping with whoever is in the seat) or makes them watch, sets the game and public/private,
  invites, answers seat requests, and starts. Anyone else can watch, take an open seat, ask the host for a seat
  (shown on the host's screen and as a prompt; Give it or Ignore; an ignored request, or one unanswered for 30 s,
  is withdrawn and the guest told), and leave. A guest's own seat changes wait for the game's end; the host's do
  not in a lockstep game (*Live seating* below).
- **Public and private.** A public room takes anyone; a private one only the invited, who get Accept/Decline. The
  old one-to-one "play with me" is Invite to play: a private room with one invite. A player whose screen shows no
  rooms (a game disc's switchboard, an older menu: INFO lobby flag 40 clear) is asked to play the old way instead
  (OK arg 1).
- **The host leaving.** It hands the room to the next member in join order. A host that goes silent (no D_ROOM for
  10 s, or its link lost) is replaced the same way by the first remaining member still linked, which bumps the
  version so the rest take its copy.
- **A game someone does not have.** ROOM_DO game answers with the count of members without it (they are flagged
  NO GAME) and the panel warns the host; at the start they are left out. Members with the game who sit out (a seat
  past the game's count) are moved into the game's seats that are open or held by a member without it, when there
  are enough of those for all of them (otherwise the host's panel offers "Seat X in Pn"). A newcomer with the game
  takes the first open seat the game uses, one without it the first seat past them.
  At the start each of them is told "You don't have <game>" and the room "<name> doesn't have <game>".
- **News.** What just happened in the room, as one line the host sends with it ("R11 left - BOT6 is host now",
  "R11 ended the game - back to the room", "R11 removed BOT3 from the room", "MACEMU to P2: has the game"); each
  member's helper keeps it 30 s for its Saturn (ROOM tail) and page. A member that sees the host change with no news
  ("A is gone - B is the host now") makes its own.
- **Ending a game and removing a player.** The host's ROOM_DO 13 (the page's "End game - back to room") ends the
  room's game for everyone: the lockstep session ends from the host (LS_END) and every member that sees the room's
  ended stamp equal its start ends its own session or relay, so a MiSTer goes back to the lobby disc; while the
  start loads it cancels it. ROOM_DO 14 takes a member out of the room (not while it plays); it can join again.
- **Switching and restarting.** The host's ROOM_DO 15 (b: the next game, 0: the room's game again; the page's "Switch
  everyone to" and "Restart") takes every console from the room's game to the next one together:
  - out of a game (idle, loading, the host deciding): the room's game is set and started, as Start does;
  - a lockstep game the host's helper hosts: it bundles nothing past its next frame N and sends LS_STOP (N, next game)
    every 0.5 s. No console can run past N without bundle N, so each stops at run N; its helper reports its Saturn's run
    in LS_IN. Once every console it has heard from is at N (or LS_STOP_S, 8 s; a console whose game never sent a run is
    not waited on), LS_END reason 2 (switch, next game) ends the session and the room starts the next game;
  - a relay game, or a lockstep game another helper hosts: the game ends for everyone (ROOM_DO 13), then the start.
  Leaving the old game: a MiSTer's helper loads the next disc (load_core, also for a restart); any other console whose
  hook takes LS_RESET (LEAD bit 40) is reset by it (SMPC SYSRES) and its disc's switchboard comes back. A Satiator's
  switchboard (HELLO caps 100) is then sent LOAD and boots the next image itself (*The Satiator launch* below); a CD
  console's says "Put in X" (a restart of its own disc starts with no press). A console nothing can reset (an older
  hook, a game still at its boot prompt) stays in the old game, and its page says "Press Reset on your Saturn".
- **Start.** Only between games. The start names the seats that play (a seat whose console lacks the game, or is
  not linked, plays as an idle pad), the watchers (lockstep games only: a relay game has two ends) and the lockstep
  host (the room's host if it is in the game). Every included helper sets the pending start (want = G, 5 minutes)
  and loads G as for a partner's pick: load_core on a MiSTer (also when its Saturn is still in an earlier game of
  G), LOAD to a menu client, "Put in G" elsewhere. Then the disc's switchboard finds the pending start in WELCOME
  as before:
  - relay (2 seats): each helper's partner is the other seat while the start is pending, and the READY/GO latch
    of section 4 runs unchanged;
  - lockstep: the session comes from the room instead of the session file. The lockstep host starts it once every
    included console is in that game's switchboard, or when the room's host says to go without the rest.
- **The start's phases** (the room's host keeps them, from where each included console is): LOADING (every
  console shows who has not loaded yet and a countdown; a second Start press is the same start; seat changes are
  refused with error 22), WAITING (60 s passed with consoles missing: the host is asked Start without them / Wait /
  Cancel, ROOM_DO 12; nobody answering keeps waiting), PLAYING (the lockstep host's Saturn is in the session, or a
  relay seat plays), then IDLE again. A start that never reaches PLAYING is cancelled after 5 minutes. Cancelling,
  the host leaving, the host picking another game, or a new start ends it on every console that was in it: no
  pending START, session, pick or load is left to fire later, and a START our Saturn does not take in 20 s ends
  its session. A member leaving during the start is dropped from it. When the lockstep host's session ends (its
  Saturn reset, its call ended) the room is IDLE at once and every seat's session ends (LS_END from the host ends a
  room session instead of playing on alone), so its consoles go back to the room (a MiSTer to the lobby disc) and
  the next Start works on the first press.
- **Watchers** run the game in the session: in a lockstep game every member with the game that plays no port (watching,
  or seated past the game's ports) is one. They send their pads like the seats, but the host waits for a watcher's
  pad only once a port plays it, and at a sync point (below); otherwise a slow or stalled watcher stalls nobody.
- **Live seating** (lockstep games). While the game plays, the host moves, swaps or benches anyone and gives a
  request, as between games; the room's seats change and so do the ports. Each console in the session is a source
  (the start's plays, then its watchers, in that order); the lockstep host's map says which source each port plays
  (none: an idle pad), and a change applies from the next frame it bundles, so every console's game takes it at the
  same input step. A port that had no pad at the start stays unplugged for the session (the game made it a COM or
  OFF), so a move into it is refused (error 24), as is one that puts a member whose console is not in the session
  into a port (error 23). Nobody joins the room while it plays. The room's host, when it is not the lockstep host,
  sends LS_SEAT; the lockstep host sends LS_MAP to every console on a change and with each health report.

Room entry (ROOMS): `handle u8, flags u8, game u32, seats u8, taken u8, members u8, host idx u8, k u8, k x member
idx, host name len+bytes`. Handles are this helper's small numbers for rooms; idx 0 is us, FF a member we hold no
link to. Flags 01 private, 02 playing, 04 ours, 08 we host it, 10 it invited us.

ROOM head: `handle u8 (0: not in a room), flags u8, game u32, seats u8, my seat u8 (FF watching), host idx u8,
note u8` (a host's refusal of our last request, 10 s). Rows: seated in seat order, then watchers, then invites:
`idx u8, seat u8 (FF watching, FE invited), flags u8, request u8 (seat asked for, FF none), name len+bytes`; a
caps 4000 client (Aether's menu, which has no seats past the game's) reads a seat past them as FF, head and rows. Member
flags 01 no game, 02 host, 04 asks for a seat, 08 watching by choice, 10 link lost, 20 its screen shows no rooms,
40 in the start and not loaded yet, 80 in the start and loaded. After the first page's rows: `phase u8 (0 idle,
1 loading, 2 the host decides, 3 playing), seats the game uses u8, news seq u8 (0: none), news len+bytes, next host
idx u8 (FF none: the first member after the host in join order that is linked), delay mode u8 (0 adaptive, 1 fixed,
2 change only at breaks)`. Then, when the room has a wait line or a Ready or the client has caps 4000: `n u8, n x
place u8` (each member row's place in the wait line, 0 not waiting); then, to a caps 4000 client only: `n u8, n x
ping u16` (ms, FFFF unknown; at most 12 rows), `k u8, ready u16` (the first k member rows, row 0 the lowest bit) and
`start ms u16` (until the host's Start countdown ends: 0 none runs, 1 it is due and the load has not begun; the same
in every member's ROOM, re-anchored on every room the host sends). Later pages end after seats used, and each page
holds as many rows as fit one frame.
D_ROOM (helper to helper) carries the same after its start trailer: `news seq u8, ended stamp u32, news len+bytes,
delay mode u8` (an older helper stops reading before the mode; a room from one reads as adaptive), then, when either
is held, the wait line and the Ready list (`n u8, n x helper id`, each), then, while the host's Start counts
down, `ms left u16` (written with the two lists before it, empty or not; an older helper stops before it).

ROOM_DO ops (a, b): 1 create (a: private), 2 join (a: handle, b: 1 to watch), 3 leave, 4 invite (a: peer idx), 5
answer an invite (a: handle, b: yes), 6 game (b: id; OK arg: members without it), 7 private (a), 8 seat (a: seat or
FF to watch, b: peer idx), 9 request (a: seat, FF to withdraw), 10 grant (a: peer idx, b: yes), 11 start (OK arg:
players; it counts down START_COUNT_S, 5 s, in every room, said as the room's news "Starting in 5 s", then the load
starts, or the news says nobody is left to play; again while it counts or loads: the same start), 12 decide while
consoles are missing, or while the start counts down (a: 1 start without them, 2 wait a minute more, 3 cancel, the
one choice while it counts; OK arg: how many were missing), 13 end the game (or cancel its start or its countdown:
an older disc's cancel), 14 remove a member (a: peer idx), 15 switch everyone to game b (0: restart the room's
game), 16 the input delay mode (a: 0-2; OK arg: the mode), 17 / 18 join / leave the wait line, 19 / 20 Ready / Not
ready for the next game. Ready only shows (every member's ROOM, the page): Start never waits for it; a start or
leaving the room clears it, and it is refused while a start loads or the game plays. A resend with the same seq gets
the first answer again. STATE to a lobby Saturn gains three trailer bytes after games gen: rooms gen, our room's gen
(re-read ROOMS? / ROOM? when either changes) and the seconds our room's start has left (to the load while the host's
Start counts down, the phase still idle; to the host's question while loading, to the lapse while the host decides;
while the room plays without us, until our side of a relay game stops waiting for its redial; FF none); to a caps
4000 client, then `n u8, n x ping u16`, the page's rows' pings.

### The browser companion (plan step C)

Each helper serves one page, http://ADDRESS:7926/, on the home network. It shows what that helper knows: the lobby
(every linked player with the panel's status words: In lobby, Idle, Off, Loading, Playing, Watching, Lost), the
rooms, our room (host, game, seats, watchers, invites, requests, the room's news) and, during a game, its connection
health behind Details. The header says where this player is (the room, its game and phase). The page acts as
this helper's player: its actions call the same `Rooms` methods as ROOM_DO, so the host's helper enforces the
room rules for page and Saturn alike, and the page refuses a non-host's host actions before they reach `Rooms`.
There is no login: identity is the helper the page came from.

- **Look.** Switchboard's own, unless a theme file names another: `themes/NAME.json` beside sbhelper.py, picked by
  `--page-theme NAME` (SBHELPER_PAGE_THEME), else the one named like our Saturn's last program's HELLO title (game
  0: a menu or a switchboard disc; a game's HELLO keeps it): AETHER reads `aether.json`. A theme is only `title`,
  `header` (one or two lines), `color` (the browser's theme-color) and `vars` (the page's CSS variables: bg, card,
  line, fg, dim, acc, hi, ok, warn, bad, grad, pad-top, pad-right, pad-left, h1-spacing, h1-height); it is read on
  each page load, and a missing or bad one serves switchboard's look (a given one says why in the log once).

- **Address.** `--web-host auto` (the default) serves on `--udp-host` when that names an address, else on the
  address this host's default route leaves by, and only when that is a home-network address (10/8, 172.16/12,
  192.168/16, loopback, link-local). Never 0.0.0.0, never a public or CGNAT address: a host with none serves no
  page and looks again every 30 s. `--web-port 0` (SBHELPER_WEB_PORT=0) turns it off. Anyone on the home
  network can open the page and act as that player; it is not reachable from the internet.
- **Requests refused:** a client outside those ranges; a Host header that is not an address or a one-label or
  .local/.lan/.home name (DNS rebinding); a POST without `X-Switchboard: 1` and a JSON type (a cross-site form or
  fetch cannot send both without a preflight, which is never answered). Responses forbid framing.
- **API.** `GET /` the page (one file, inline CSS and JS, nothing fetched from elsewhere). `GET /api/state[?v=V]`
  `{v, live, state}`; with the current v it waits up to 20 s for a change (long-poll, checked every 0.5 s in the
  helper's own select loop). `POST /api/do` `{op, ...}`: create (private), join (room, watch), leave, answer
  (room, yes), invite (player), game (game), private (private), seat (player, seat 1-8 or null: watch), request
  (seat or null), grant (player, yes), start, note (text: see Notes below). 403 for a host action from a non-host, 409
  for a refused one.
- **Health.** Lockstep: delay, frames/s, and per port "waited on" (frames the host held at the head for that
  port's pad, which came in last) and "late" (mean ms after the first pad of the same frame, on the host's clock),
  over the last 2 s, with each Saturn's own stall count. The lockstep host computes it and sends LS_HEALTH; the
  others show the copy. Relay: bytes each way, payloads lost, and when the partner was last heard.
- No "up next" queue yet: it needs a field in the ROOM datagram.
- Live seating: during a lockstep game the host's seat rows keep Move; a selected player's targets are the ports
  (now) and the watchers ("In for X": the watcher takes that port, X watches), so winner-stays is two taps.

### Helper <-> helper datagrams

The prefix is `SBL2` plus a type byte and the sender's helper id, so stock peers and version 3 helpers
drop them. Every datagram but HELLO then carries a counter u32 and ends with an 8-byte tag
(HMAC-SHA256 under the link's session key); a bad tag or a repeated counter is dropped.

| Datagram | Body |
|---|---|
| HELLO | ver, flags (reply, first contact, LAN announce), LAN target port, my external port, my nonce, your nonce (echo), DH share if first contact, 16-byte HMAC under the token |
| INFO | seq, where, game, epoch, name, title, ready_for (helper ids, at most one), partner helper id, pick u32; then (version 6) lobby flags u8 (in the lobby, Saturn present, idle, loading, plain Saturn, full; version 7: 40 its screen shows rooms, 80 it left the lobby), seconds away u16 (FFFF never present), STUN ip 4, asked helper id 8, picked game u32, pick stamp u32, games gen u8, n u8, n x linked helper id 8, then its stamp u32, our echoed stamp u32, hold u16 and flags u8 (01: its Saturn left a game for the room and is returning; it says loading too). Older helpers ignore the tail |
| INTRO | salt, token (encrypted), ip, port, name of a helper to link to; from any lobby (version 6) helper, or as before from a played-with peer or the helper a find just reached |
| DECLINE | (empty): we declined your ask |
| GAMES? | gen u8: send me your online folder's list |
| GAMES | gen u8, total u16, start u16, n u8, n x {game u32, title len+bytes}; up to 40 per datagram |
| GO | game, my epoch, your epoch, nonce u32, reply u8 (a reply is never answered) |
| BYE | reason u8: 0 hang-up (final), 1 helper stopping (relinked when it returns) |
| DATA | seq u32, payloads (upstream layout) |
| HANGUP | relay id u32, drop count u16, cause u8 (1: the link went silent): our game's call dropped, drop yours |
| LS_START (11) | session u32, game u32, seats u8, delay u8, your source u8 (0-based: a seat's is its port, a watcher's past the seats), pad u8, then save length u16 (FFFF: no shared save) and its CRC-32: host to each seat and watcher, every 0.5 s until it answers (a seat expecting a save answers once it has it) |
| LS_IN (12) | session u32, source u8, have u32 (bundles held below this frame), first u32, n u8, n pads, then stalls u16, drops u16, rx errors u16, k u8, k x {run u32, hash u8}, then flags u8 (01: a v2 hook, 02: then its waits, wait run, LEAD's fewest and first run, 04: then its Saturn's latest run u32; 08: then how long ago its Saturn last showed life u16, 0.1 s) and the delay its round trip or loop asks for u8: seat to host on every new pad and every 50 ms |
| LS_BUNDLE (13) | session u32, first u32, n u8, seats u8, n x seats pads, then the host's next pad frame u32 (behind the bundles by the delay it added), then n x the seat's lead u16 (ms its pad for that row's pad frame came in before the last played one; FFFF: not known): host to each seat, the newest 8 on each new frame, up to 32 from what the seat holds every 50 ms |
| LS_END (14) | session u32, reason u8: a seat leaves (the host plays it as an idle pad), or the host ends it (seats play on alone); reason 2: a switch, then the next game u32 (a hook that can reset its console is told to; FFFFFFFF: back to the room) |
| ROOM (15) | rid u32, ver u32, host id 8, flags u8 (01 private, 02 playing, 20 closed), game u32, title len+bytes, n u8, n x {id 8, pad u8} (zero id: open), m u8, m x {id 8, flags u8, pads u8, name len+bytes}, k u8, k x invited id 8, r u8, r x {id 8, seat u8}, start stamp u32 (0: none) then sid u32, game u32, kind u8 (1 relay, 2 lockstep), delay u8, pad u8, lockstep host id 8, s u8, s x id 8 per seat (zero: idle), w u8, w x watcher id 8; then phase u8, seconds to the host's question u16, seconds to the lapse u16 (FFFF none), go u8 (01: start without the missing): the host to every linked version 7 helper |
| ROOM_REQ (16) | rid u32, op u8 (1 join, 2 leave, 3 take seat, 4 watch, 5 request seat, 6 decline invite), arg u8: a member to the host, sent three times |
| ROOM_NO (17) | rid u32, op u8, code u8: the host refused it |
| LS_MAP (19) | session u32, from frame u32, n u8, n x source u8 (FF: an idle pad): the lockstep host's ports, to every console on a change (three times) and every 2 s |
| LS_SEAT (20) | session u32, n u8, n x helper id 8 (zero: nobody): the room's host asks the lockstep host to seat these from its next frame |
| LS_STOP (23) | session u32, frame u32, next game u32 (FFFFFFFF: back to the room): the lockstep host bundles nothing from this frame; every 0.5 s until the session ends |
| LS_SAVE (21) | session u32, total u16, off u16, piece (at most 512): the lockstep host's shared save, beside each LS_START until the seat answers |
| LS_HEALTH (18) | session u32, frame u32, frames/s x10 u16, delay u8, n u8, n x {late ms u16, held u16, stalls u16, drops u16, rx errors u16, gone u8} (FFFF: unknown): the lockstep host to every seat and watcher every 2 s, for the companion page |
| NOTE (24) | seq u32, scope u8 (1: to the sender's room, 0: to the lobby), text len+bytes (at most 80, printable ASCII): sent twice; see Notes |
| DISC (26) | game u32, its Saturn's files u32 and whole u32 (HELLO's), its disc file's files u32 and whole u32 (a MiSTer's shelf); 0: unknown. On a change and beside INFO every 5 s. Each helper in a room start logs every seat's ids once and warns when two seats' files ids differ (older helpers ignore it) |

### Notes

A note is one line of text (at most 80 printable ASCII characters) from a player's companion page. It goes to the
other members of the sender's room when the sender is in one, else to every linked peer the lobby shows (not one that
left the lobby). There is no Saturn-side part: the page and the log show notes.

- **Wire.** NOTE (24) on each recipient's link, sent twice back to back because the link does not resend; the
  receiver drops a sequence number it has seen from that helper (the last 64). The first sequence number is random,
  so a restarted helper's notes are not taken for copies. An older helper's datagram switch has no case for 24 and
  ignores it like any unknown type (the counter and tag are still checked, so its link is unaffected); no
  capability gates sending, and a note to an older helper is simply not shown there.
- **Limits.** Per sender, at the page and again at each receiver: a burst of 5, then one a second. The page answers
  409 past it; a receiver drops the excess and counts it (`notes_dropped`). Anything outside 20-7E becomes `?`, on
  the page and on receipt.
- **Shown.** The receiver logs `note from NAME: text` and keeps the last 20 notes, its own included, in
  `/api/state`: `state.notes` = `[{n, t, id, from, me, room, text}]` (n counts up on this helper; t is its wall
  clock, unix seconds) and `state.notes_dropped`. A new note changes the state version, so a long-poll wakes.
- `POST /api/do {"op": "note", "text": ...}` answers `{"ok": true, "arg": recipients}`; 400 for an empty or too long
  text, 409 for nobody to send to or too many notes.

### Lockstep sessions (patches/bomberman, patches/guardian-heroes, patches/megamix)

A game patched to take every player's pad from the helper (Saturn Bomberman's offline 10-player battle, Guardian
Heroes' six-player versus and story) runs as a session of up to 10 seats instead of a two-player relay. A room's
start makes one (*Rooms*); benches can still give a session as a file (`sbhelper_session.json` beside the state file, or `--session`): `{"game": "<match id>",
"seats": [names], "delay": frames, "pad": 1|2}` (`pad`: bytes per pad, default 1). The first seat's helper is the
host. When every seat is in the switchboard on that disc, the host sends LS_START and every helper answers its
Saturn's POLL with START (master 2, seed `4C53 <seats> <pad>`, then after the name a session seed that every seat
derives from the session id). GO switches the local call to the lockstep stream; the switchboard launches the game
with no session record (the library goes in as on the disc) and leaves both words in the disc's mailbox (the seed at
0x06005FFC unless the payload names another address, the session seed in the word before) for the game's hook.

```
 Saturn -> helper, once per game frame (run n): A5 | n & FF | pad | info | chk       pad: R L D U St A C B (pad 1)
 helper -> Saturn, frame g's bundle:            A5 | g & FF | mask | changed pads | chk   (mask: seats 1-8, then 9-12)
 info: 80 a repeat while waiting for bundle n, 40 aux valid, aux (6 bits) by n % 4: state hash, stalls, drops, rx errors
   a hook in parts (Winter Heat): the state hash at n % 4 == 0 is part (n >> 2) & 3 of its check, the game's hash,
   fields per frame, its field count, the CD status (a hint: it may differ in a game that has not split); a wait's
   packets (info without 40) carry 01
 chk: c = 5A; for each byte b after A5: c = rol8(c) ^ b
 pad 2: every pad is two bytes, high first (Guardian Heroes: R L D U St A C B | R X Y Z L 0 0 0, active high)
 v2 hook (Bomberman, Guardian Heroes, Megamix): its packets start A6 instead of A5; it sends run n only when its pad
   changed, every 5th run, the first run after a wait, or when it must wait (a run it skipped had the pad of the run
   before); a wait repeats every ~0.5 s and ends with an info-0 packet for the same run. It holds 32 bundles and also
   takes
 helper -> Saturn, frames g..g+k-1 equal to the bundle before g:  A7 | g & FF | k | chk
 v3 hook (Bomberman, Guardian Heroes, Megamix): it takes
 helper -> Saturn, send a run every k runs (1, or 5 as v2):    A8 | g & FF | k | chk     (g: the next bundle's frame)
   and from then on its packets start A4 and carry LEAD before chk: A4 | n & FF | pad | info | lead | chk
   lead: bits 0-4 the fewest bundles it held at a step since its last packet (31: no step), 20 it sends every run,
   40 it takes the reset below, 80 this packet's pad is A+B+C+Start (*Leaving a game*)
 helper -> Saturn, reset the console (a switch or restart):       A9 | 52 | 53 | chk     (the hook issues SMPC SYSRES)
```

The pad sampled at run n is played at run n + delay by every console: the host bundles frame f once every seat's
pad for f is in (frames below the delay are idle pads, and bundle 0 waits until every seat has sent its run 0, so a
console that boots faster does not wait for the others inside the intro movie), and every seat's helper feeds its Saturn the same bundles
as deltas on the previous one. At a sync point (a console's pad is FF: its game waits there for the others) every
port with no console reads FF too, and the host also waits for every watching console's pad: until each is FF, port 1
reads 0, so no console leaves the wait before a watcher reaches it. A hook that holds its step on its own load
(Bomberman's, lsnet `ls_hold`) catches up if released before that anyway, so that wait can go per game (#30). A helper sends its Saturn at most 12 bytes per packet the Saturn sent (24 when
several arrive at once; with 2-byte pads, the largest bundle: 16 bytes for six seats) and never more than 7 bundles past
its run. To a v2 or v3 hook it sends never more than 16 bytes in any 1.5 fields and never more than 31 bundles past its
run: a 14400 modem hands the UART a byte every 0.69 ms whether or not the FIFO has room, 24 in a field, and these hooks
read the 16-byte FIFO once a field. A packet that does not fit what the window has left is cut there and its rest goes
first in the next window, so every window is full (a transport game's bundle, one window by design, stays whole; the
hooks' parser takes bytes one at a time; whole packets left 6-8 of a window's 16 bytes unused under 8-12-byte bundles,
which held Winter Heat's menus to one bundle a window, their own pace, so the lead never built: #38). A v3 hook quiet
for its gap (a run, or 5 runs if it sends rarely, at the game's pace) and 0.1 s more after a packet that was no wait
is loading and reads no FIFO: it is sent no more than 16 bytes after that packet until it sends again (a real NetLink
holds what the FIFO cannot take, so bundles streamed into a load all arrive late after it, ahead of what the game then
needs: #38). A packet that ends in A9 is followed by 00: the hooks take the byte after any A9 they meet outside
a packet as RESET's second byte, so a skipped packet ending in A9 would cost the next packet its sync. A repeat for a
bundle resends from there once it was sent 0.4 s ago and 2.5 measured round trips ago (a modem line holds bundles
longer than 0.4 s; a late one is not lost), or at once when the Saturn's rx error count rose. Each helper times its
Saturn's waits from the bundle's send to the wait's end: the modem's round trip, which paces the line and its
go-backs (a wait on a bundle sent before a load or a go-back measures nothing; a wait 10 s after the one before restarts
the round trip from the lower of the two, so a slow spell's does not outlive it; a wait past 1.5 x the round trip is a
spike and leaves it until waits that slow have gone on for 1 s: a spike's waits come one after another, and once the
delay covers the line they are its only waits, so smoothed in they took the round trip, the ask and its floor to the
spike for good). It also times every bundle's loop
outside the modem: its Saturn's pad reaching it to the bundle that plays that pad coming back from the host (to the
host, the host's gather, back), less its lead on that frame: how long before the last played pad in its own pad came in
at the host. LS_BUNDLE's trailer says which pad frame each bundle plays and the seat's lead (the host's own seat reads
both from its relay). A console ahead of the session waits at the host for the others, and no delay covers that. A pad
that came in before a load or a go-back gives no loop. On each wait it asks the host for (the 95th percentile of its
last 600 bundles' loops + the round trip) x frames/s + 3 frames of delay (+4 while a v2 or v3 hook sends an unchanged
pad only every 5th run). Every bundle counts, not only those it waited on: a wait happens only on a bundle later than
the delay covers, so a loop timed on waits alone is the delay or more, and the delay would climb to the limit. With an
older host (no leads) it asks for its round trip as before. The host raises the session's delay to the largest new ask
(one made since it last looked) of a console a port plays (a watcher never delays or affects the players: its asks,
waits, LEAD and hook queue move nothing), within what every console's hook holds (A5: 6, v2: 30), by bundling the last
frame again. A helper asks its v3 hook for every run once its round trip has been at most 0.3 s, and for every 5th run
for the rest of the session once it rose past 0.6 s doing so (a line that cannot carry a packet a run). Until a hook
answers with A4 the helper sends A8 every 0.5 s eight times, then every 5 s (an A8 lost to the FIFO while the game boots
must not leave a v3 hook on every 5th run; an older v2 hook ignores A8). Each helper keeps
the fewest bundles its hook held over the last 300 runs; when every console's covers only runs from 32 past the last
change, the host lowers the delay by that fewest - 2 (one bundle spare), by leaving out pad frames equal to the bundle
before them, so no press or release is lost and every console gets the same bundles. It never lowers below 2, nor below
any console's ask for 1800 runs (30 s) after the wait that measured it: LEAD's fewest over a quiet 300 runs is no
measure of a jittery line's tail, and the ask is (#20: a 106 ms line, asking 10, was lowered to 7 and stalled 8 times a
second there). An ask is remeasured only on a wait, so after 30 s with none it lapses and LEAD alone brings the delay
down after a slow spell. A console that waits on a run from a lowering on puts the lowering back at once, and the next
waits 10 s longer (doubling up to 80 s; back to 10 once a lowering is not put back). A console that stalls on more than
2% of the last 300 runs while another stalls on at most 2% is faster than the session (its clock outruns the others'):
its waits and LEAD do not move the delay, it asks for its loop without the margin, and that is its floor. Never a
console whose pad the host waited on (the last one in) on half the runs it stalled on or more: its stalls are its own
line's (a faster console's pads come in early). Its own stalls are the measure, not a fixed share of runs: a line that
stalls on 3% of runs and is last in on those is past 2% and under any such share (#34). One counted faster stays so until
the host waits on it on as many runs as it stalls on: at its floor it is late on its loop's tail, and must not flip to
setting the pace (+3 frames) and back. When no console stalls on 2% or less, every one counts. With a seat's helper older than this (no LEAD) the host never lowers.

The room's host picks how the delay moves (ROOM_DO 16, the page's Input delay); every member's copy of the room
carries it and the game's lockstep host acts on it, from the moment it changes, in the bundles alone, so seats, hooks
and the wire are as above whatever the mode (an older lockstep host plays adaptive):
- **Adaptive** (the default): as above.
- **Fixed**: as adaptive from bundle 0 until a whole LEAD window after the last change leaves nothing to lower (at
  least 10 s in), or 60 s; then the delay never moves, so on a slow spell the consoles wait for late bundles and the
  game slows. Waits while frozen ask for nothing later.
- **Change only at breaks**: adaptive's decisions, but a repeat or a left-out frame is made only once 60 bundles in a
  row equal the one before them (every pad unchanged for a second at 60 runs a second) or at a sync point. Until then
  the consoles wait as in fixed. The host's report (LS_HEALTH) gives the delay in play, not one waiting for a break.
A session file takes `"mode": "adaptive" | "fixed" | "breaks"`.

A game that sends no run, on a Saturn that sent no byte, for 30 s after its GO is loaded again, once, where the
helper can (a MiSTer's load_core; a Satiator's LOAD when its switchboard calls back), and the seat's session gives
that disc's switchboard START again. A seat's helper tells the host in LS_IN when its Saturn last showed life: the
session's start, its GO, its reload, or any byte from it. A seat (never the host's own) with no pad for its first run
whose console has shown no life for 90 s (180 s for Guardian Heroes, whose intro movie is silent on the line), while
another seat's is in, plays on as an idle pad for the rest of it ("R11 didn't load"), even if its game boots later. A
seat whose helper predates the report is judged from the session's start (the countdown is not counted).
A seat whose helper is silent 3 s, or that leaves, plays on as an idle pad; a seat that loses its host
plays on alone; a Saturn that loses its call plays on as the stock game. A switchboard HELLO in the stream (reset,
disc swap) re-attaches as in relay mode.

**Leaving a game.** Every console sees every pad, so no hook lets the game's own A+B+C+Start soft reset run in a
session (one player's press would reset everyone). Instead A+B+C+Start on this console's own pad is the leave:
- The hook sets LEAD bit 80 on a packet whose pad holds Start, A, B and C (Bomberman's sync pad FF excepted). Its
  helper takes the run's pad as idle from then on, so the press never reaches a bundle.
- The lockstep host's player (the room's host whenever it plays): the session stops every console at one frame, as a
  switch does, with next game FFFFFFFF. The room goes back to idle with no next start.
- Anyone else: its helper ends its side (LS_END, a seat leaves) and the others play on with an idle pad in its port.
- Each console that leaves then takes its last step, chosen by what its helper knows (it never probes the CD block):
  - a MiSTer whose helper has the lobby disc loads it;
  - any other console whose hook takes LS_RESET is reset and its disc's switchboard comes back on the call;
  - if a Satiator menu launched it (a HELLO with game 0 and caps 100: Aether, title AETHER, or the satiator-menu), or
    the switchboard found its Satiator (caps 100), a switchboard with caps 2000 is sent LOAD FFFFFFFF (why 3). It says
    LOADING FFFFFFFF, BYE, and runs `satret.c`: Aether's in-game reset (stop the CD block, knock, `s_emulate("")`,
    wait for the disc to go, `s_chdir("/")`, 9300, SMPC SYSRES). The Satiator then boots its menu, which autoboots Aether;
  - a CD console's switchboard shows the room: back with no more steps.
- Until its Saturn is back on the call (a POLL that is not the return to the menu) the helper holds its room, seat and
  lobby place LOAD_HOLD_S (240 s) instead of the 120 s away rule, and peers show it as returning (INFO flags 01, STATE
  where 10).

**A Saturn that drops off while in a room.** When our Saturn goes away with no BYE, no LOADING and not returning (a
power cycle, a reset, a lost line) while we are in a room, the helper holds its room, seat and lobby place LOAD_HOLD_S
(240 s) as above and says so in INFO (flags 02). The room's host tells the room "NAME is reconnecting..." and, when it
calls back, "NAME is back"; a Saturn's STATE shows it as returning (where 10), the page as Reconnecting. A Saturn that
calls back in time finds itself still in the room (Aether asks "Rejoin?"). Past the hold the away rule acts: a host's
room goes to the next member. B Leave, the host's end and a BYE are deliberate and get no hold. It is said only
after RECONNECT_SAY_S (8 s) of silence; from then a start leaves it out (its seat stays for the next game) and the
room passes it over for host unless nobody else is left.

**A disc booted for a room's start on a Satiator.** WELCOME names a pending start for this disc and a Satiator
answered: the switchboard shows one wait line ("Waiting for NAME to load", A+B+C+Start), never the room or the lobby.
When the start is cancelled, lapses or leaves the console out (ROOM: phase idle without a countdown, or no room), when
it does not start here, or when the call ends, it says LOADING FFFFFFFF, BYE and runs `satret.c` as above.
A+B+C+Start first sends ROOM_DO END (the host: the start is cancelled for everyone) or LEAVE (anyone else). The
helper keeps our player's room news from that LOADING until the menu's first ROOM?, then NEWS_S more, so the menu
can say why ("BOT cancelled the start"); news told in between (a no-show's "NAME didn't load") is kept the same way. A MiSTer or CD console keeps the full room screen.

A disc whose payload names a save (mkdisc.py --save NAME:ADDR:MAX, payload FDP4) shares the host's: its switchboard
reads NAME from the internal backup RAM block by block (bupraw.c, never writing it) and sends it with SAVE_PUT after
WELCOME; the lockstep host's helper starts only once its Saturn's has come, and sends it with LS_START and LS_SAVE;
a seat's helper holds its Saturn's START until the whole save is in and checks; the switchboard asks SAVE? after
START and before GO and leaves `"SAV1"`, data length u16, own u16 (1 on the host's console: SAVE's has 2), BupDir,
data at ADDR for the game's hook, which plays every backup RAM call of the session against that copy.

*Online saves* (user decision 2026-12-12), for every lockstep disc that keeps a save:

1. The online disc has its own save: its mk*.py renames the game's BUP name (patches/common/onlinesave.py), so the
   disc never reads or writes the retail save, offline too. NAME is the online one.
2. In a session every console plays the host's online save, held in RAM (above).
3. Only the host's console writes it back to its backup RAM (own 1); a guest's writes stay in RAM.
4. A host with no online save shares a default with the game's features unlocked: best the game's own fresh-save data
   on the disc, patched by mk*.py (Megamix's BUP_DATA.DAT), so it holds offline too and costs no hook bytes; else
   mkdisc.py --save-default FILE (a BupDir and data; payload FDP5: the save block's last u16 is its length, the
   default follows, padded to 4), which the switchboard sends in place of a missing or broken save (bupraw_share),
   also no hook bytes; else the hook's own (Bomberman's).

patches/common/lssave.h is the hook side of 2 and 3: the game routes its backup RAM calls to `ls_bup(a, b, c, d, op)`
and defines where the block is, its size, when a session holds one, and how to reach the console's own BUP call. Its
cost in a hook is about 0x1C0 bytes for the body plus the game's entries (Megamix 3096 of 3096, Winter Heat +52 in
.text2, Death Tank +44); Bomberman keeps its own (hook.c), which does the same with fixed free space. Sharing a save
with the guests' backup RAM later is the `own` word: a value the host's helper sends that also lets a guest write.

For benches, a file `<session file>.hold` holding a frame number makes the host bundle nothing from that frame on:
every console stops at the same run (each waits for that bundle) until the file goes.

*Recorded inputs.* A session file's `"record": "PATH"` makes the host write every bundle it sends to PATH (`%08X` in
it becomes the session id); `"replay": "PATH"` makes the host send that file's bundles to every seat in place of the
consoles' pads, frame for frame, still paced by every console reaching each run, and stop at the file's last frame as
`.hold` does. So a match, menus included, plays again identically, and every console stops at the same run for its
screenshot. A replay takes no input delay change: the recording carries the delay it played with. It also plays with
the recording's game seed: START's session seed is normally ls_session_seed of the session id, and a game that seeds
its RNG with it (Winter Heat's slRandom, which its ls_hash also folds in) is otherwise another game under a new
session, whatever the bundles. A session file's `"seed": "XXXXXXXX"` sets it; else a `replay` file's `# seed` line
does; else it is the session's own. The file (lsrec) is text: `lsrec 1 seats S width W`, `# seed XXXXXXXX` (the seed
it played with; a reader skips `#` lines), then `FRAME HEX` whenever the bundle differs from the one before (it holds
until the next line) and at every 600th bundle, then `end N`, the number of bundles. A file with no end line (its
helper stopped) holds the frames to its last line. `"hashes": "PATH"` writes each state hash the helper's own console
sends (`RUN HASH`, the low 6 bits of the hook's ls_hash, every 4th run whose packet went up), so two replays compare at
the runs both sent. A replay is identical when its bundle digests and its state hashes at every run both sent equal
the recording's; the hashes are only comparable under the same seed (a recording with no `# seed` line was made with
ls_session_seed of its session id, which `%08X` in its name gives: add the line).

### The Satiator launch (a game disc's switchboard)

A game disc's switchboard whose helper has no launcher (caps 20 clear) knocks once for a Satiator after WELCOME
(satlaunch.c: libsatiator's knock, every wait bounded). If one answers, it says HELLO again with caps 100 and is a LOAD
client as the Satiator menu is (*Menu clients*), without MY_GAMES: a LOAD comes for a pick it makes, a partner's or
room's start of another game, and, after a reset, the start still pending (once per start: after a LOADING for it the
helper does not send it again). On LOAD it finds the image in `/online` (each folder's first `.cue`, Track 01's ISO
9660, `XBAND/XBAND.BIN`'s payload match id), says LOADING, mounts the folder's `out.desc` and boots it through the BIOS
from low RAM (satboot.c, the region patched only when the image lacks this console's area letter), the SMPC left idle
first (Sega's XBAND LOADER reads a pad to choose between the switchboard and the stock game). A game not in `/online`
answers LOADING 1. `out.desc` is written beside each disc by mkonline.py (the same bytes the Satiator menu writes).
notes/satiator-launch.md has the call sequence and what only real hardware can answer.

### Link test (linktest/, SBLINK)

A disc with no game that turns the helper call into a measured link: packets of a chosen size and rate go up, the
helper echoes each one, passes it to the peers the player picked, and both sides count. It dials 7926 exactly as the
lobby disc does (or re-attaches to a call left up), says HELLO (version 5, caps `5F | 1000`, game `4C4E4B54`, title
`LINK TEST`), then LT_GO; GO_ACK switches the call to the link test stream until BYE, a hang-up or a HELLO
(re-attach, as in relay mode). A helper without caps 1000 is told apart on the screen; LT_GO is new, so an older disc
or menu never sends it. lobby/mkdisc.py builds the disc with product `SB-LINK` and an XBAND/XBAND.BIN holding only a
payload (FDP2, match `4C4E4B54`, no image), which is what the helper's game shelf and the Satiator menu's Online panel
read, so both list it as LINK TEST.

| Type | Dir | Name | Body |
|---|---|---|---|
| 50 | S->H | LT_GO | ver u8, CONNECT line len+bytes, dial settings len+bytes -> GO_ACK |

The stream has no stuffing; every packet is `sync, length, head, pad, check`. Length is the whole packet (6-255), or
0 then two bytes (256-1024). The check is the lockstep one (c = 5A; c = rol8(c) ^ b over every byte after the sync).
Pad bytes are 30-6F, never a byte control framing stuffs.

| Sync | Dir | Head |
|---|---|---|
| B1 up | S->H | seq u8, t u16 (the Saturn's field count when it was queued); from 8 bytes: ack u16 = the last echo's t (12 bits) << 4, fields since it came (0-14; 15: none) |
| B2 echo | H->S | seq, t of the up packet; the test's size when the direction is down or both, else 6 bytes |
| B3 peer | H->S | peer idx u8, seq u8, t u16, flags u8 (01: its helper bounced our own packet back, so t is ours); the sender's size, at least 8 |
| B4 control | both | type u8, body |

Control: S->H CFG 01 (run u8, size u16, rate u8, direction u8, mode u8 (0 free, k: lockstep window 0 2 4 8 16 30),
ec, compression, modulation, report u8, n u8, n x peer idx; on a change and every 10 s), REPORT 02 (every 4 s: frames
u32, field rate u8, round trip n/min/median/p90 in fields, up and down bytes and packets per second, bad, lost,
resent, overruns, framing, CTS-low fields (FFFF: CTS never seen high), not sent, lockstep steps/s x10 (FFFF: free),
stalled fields, the longest UART service gap in us, drawing us/s, control bytes/s up and down (u16 each); n u8, n x
{peer idx, kind (1 its Saturn, 2 its helper's echo), our offset of it median and minimum u16, lost u8}), INFO 03,
BYE 04 (the helper ends the call), SWEEP 05 (one step's result). H->S PEERS 10 (n, n x {idx, flags (01 picked, 02
its Saturn sends, 04 its helper echoes, 08 lost), name len+bytes}; on a change, at most once a second, and every
15 s), HREPORT 11 (every 4 s: up and down bytes/s, bad, lost, resent, its round trip n/min/median/p90 in ms; n x {idx,
that peer's Saturn's offset of ours, median and minimum}), SET 12 (action u8 (1 redial, 2 sweep, 3 stop the sweep),
then CFG's body: the companion page's knobs), PAD 13 (control frame 60's body, `--debug-remote` only).

Between helpers, D_LT (22): kind 1 DATA (flags: 01 from a Saturn, 02 bounce it if your Saturn does not take it; seq,
t, size u16; the pad is not sent), 2 REFLECT (seq, t, size), 3 REPORT (n x {helper id 8, offset median, minimum}: the
sender's Saturn's offsets of each peer, so each finds its own). A helper delivers DATA to its Saturn only when its
Saturn is in a link test and picked the sender; otherwise it bounces it. An older helper ignores D_LT: that peer stays
"no packets yet".

How each number is made, and what it is measured against:

- Round trip (Saturn): field count when the echo arrives less the t it carries. Counted in video fields of the
  Saturn's own clock, 1 field resolution. The helper's round trip is a second path on another clock: echo sent to the
  Saturn's next packet that acks it, less the fields the Saturn held it. Each side keeps its last 64 samples (the
  helper only those from the last 10 s); both clear when a traffic setting changes.
- Peer round trip: a bounced peer's offset is the round trip itself. Two Saturns' offsets of each other (ours of it,
  its of ours, through the helpers' REPORTs) add up to it, because the two clocks cancel. Each Saturn computes it on
  its own, from opposite halves.
- Drift: how far our minimum offset of a peer moved, per minute, since the first 4 s window (after 20 s). The helper
  computes the same from the Saturn's REPORTs on its own clock, and it measures its Saturn's field rate on that clock
  over the whole run: two consoles' rates give the drift they should show. Under load the offset also carries the
  queue's growth, so drift is a clock reading only on a link that is not filling up.
- Lockstep: a step needs a credit from every picked peer that answers (from the echo when none is picked); each new
  packet from it gives one back, up to window + 1. Steps/s is then about (window + 1) / one-way time.
- The test's own cost: control bytes per second each way (shown and logged), the longest gap between two services of
  the UART (SH-2 free-running timer at phi/128, calibrated against video fields), and the time spent redrawing.
- UART: the program reads the 16550 itself, so LSR's overrun and framing bits are counted at the read that clears
  them. It sends only while CTS is high, once CTS has been seen high.

Modem settings apply by redialling: BYE, hang up, wait 2 s, then the dial. A dial nothing answered (it failed after
10 s or more) calls again after 3 s, up to 4 more times. A failed dial with any modem setting off its default (the
DreamPi's modem failed ATA for `\N0`) falls back by itself: the settings go back to the defaults, 10 s (a DreamPi
listens again ~10 s after a call it ended itself), then the default dial; its dial text ends `(fallback)`. The page's
"Redial with the defaults" is SET action 1 with the four modem knobs at 0. The default is the switchboard's own call (saturn-io's XBAND dial init and `ATS91=15S92=15DT7926`).
Error correction swaps `\N3` in that init line (`\N0`, `\N2`). Compression `AT%C0`, modulation `AT+MS=V22B` (V32,
V32B, V34; the numeric form 2, 9, 10, 11 when the name is refused) and `AT\V1` are each sent alone first, so one the
modem refuses is recorded and left out instead of failing the call. Only `&Q`, `W` and `\N` are in Sega's own init
(XBLIBUS.BIN); none of the rest is documented for the NetLink's modem. Every call starts with `AT`, `ATZ` (below).
The CONNECT line is what saturn-io recorded.

Every dial of 7926 (the switchboard, the lobby disc, the link test; `nlc_modem_reset`) opens the modem without an SMPC
power cycle, sends `AT` then `ATZ`, then saturn-io's own `at`, `ath0`, XBAND dial init and `ATS91=15S92=15DT7926`. On a
real NetLink a dial without the `ATZ` connected at 2400 with an ~860 ms round trip, the same dial after it at 14400
with ~100 ms. A game's own redial after carrier loss (XBAND OS, one init line) still has no `ATZ`.

The sweep (Saturn-driven, also from the page): sizes up at the picked players, then players up (one linked peer at a
time, in the helper's order) at the largest size that passed. Each step first waits until its own packets have all
come back (at most 30 s; or 2 s without an echo, since the helper drops what the line has no room for), settles 3 s
and measures 8 s. The sweep's last step stops the traffic, so the failing setting is not left filling the line. It fails a step on: no echo, a packet that could not be
queued, any loss, or a round trip median over 2 x the first step's + 6 fields or p90 over 3 x + 10.

Limits: 1024 bytes a packet (the Saturn's receive buffer); 6 at least (sync, length, seq, t, check; 8 with the ack).
The Saturn's UART runs at 14400 bps, so 1440 B/s each way is a hard ceiling whatever the line. The send queue is 4 KB:
past the UART's rate, packets are "not sent". Up to 20 players (the helper's links); the screen shows 4 rows at a time.
Toward the Saturn the helper keeps at most 1.5 s of the CONNECT rate (min(CONNECT, 14400) / 10 B/s, 1440 when the
CONNECT has no number; at least 512 B) and 64 packets unacknowledged: an UP's ack names the last echo it got, and
with no new ack for 1 s the line counts as draining at that rate. Data past it is not sent (the helper's "not sent
(line full)"); control always goes. Without it a link over its line rate queued without end in a DreamPi's netlink.py
(50 s on 2026-11-25, so a page's redial ran 53 s late), and the queue being full when the call ended hung netlink.py.
After the Saturn's BYE the helper keeps the call open (reading and dropping) until the far end closes it or 5 s, so
a DreamPi's session ends on the Saturn's hang-up (NO CARRIER) rather than on our close.

The helper logs both sides' numbers every 4 s (`link test, Saturn's numbers` / `helper's numbers`) and appends them
to `sbhelper_linktest.csv` beside its state file (8 MB, then one old copy).

**Lab mode (#20's measurement session).** Off unless the helper runs with `--lab` (or `SBHELPER_LAB=1`); then its
WELCOME says cap 8000 and a link test disc with lab probes (LT_GO v2) is driven through the session S0-S8 over
notes/lab-interface.md's messages. `helper/lab_mode.py` is the glue (its hooks in sbhelper.py are marked "lab mode
hook"); `lab_session.py` schedules one console's steps (resends, keepalive, raw and SD windows, retries at the end);
`lab_gate.py` is S0's version gate; `lab_matrix.py` the plan, the shuffled modem matrix and the answer wrapper's
control file; `lab_seats.py` S5's ten seats (its docstring defines the line trace format); `lab_stamps.py` the
per-hop stamps, H1 probes, NTP and L8; `lab_check.py` the per-step completeness check; `lab_bundle.py` one archive
per DreamPi. Console A (`--lab-role A`) picks the session and both helpers start the steps marked sync together.
Everything lands in `--lab-dir/S<session>/` as JSON lines. `helper/tests/fake_linktest.py` is the disc's side for the
tests (and runs as a process against a real helper).

S6 and S7 (`lab_game.py`) play a game from recorded inputs between two link tests, through existing paths only. The
EXIT step sends the disc back to its front. Console A's helper sends the other the game: disc, recording, stop frame,
seats, pad width and delay. Each helper answers its front's HELLO with T_LOAD of that disc (a pick of its own, as
PICK does; a MiSTer's core is reloaded). Each points its lockstep at a session file under the session's folder: the
host's names the recording (`replay`, *Recorded inputs*), and `.hold` beside it is the stop frame, or the
recording's end when that comes first. At that frame the host stops every console through the "host switches the
game" end (LS_RESET), naming the link test disc. The console then gets T_LOAD of SBLINK, and linktest is identified
again with the same session. The EXIT step is judged then: the game started and stopped at its planned frame.
Recordings are `<id>.lsrec` in `--lab-recordings`; only the host reads one. A front that is not back within the
step's budget fails the step, which goes again once at the end; a late front is still sent back to linktest.

### Asking, picking and the match rule (decision 4)

A asks B; B accepts by asking A back (or declines). Then they are partners, and either picks a game
G that both can play. A pick carries a stamp one higher than any either side has seen, so two picks
at once settle on the same game; the partner's helper takes it and loads the disc where it can. The
pick is the pending start: each helper is READY for its partner in G while its Saturn is in the
switchboard on G, and only then. It is used up at GO. A version 4 switchboard's READY is an ask
plus its current game, and a version 5 helper's READY is read as that.

A match needs both sides: A is READY for B in game G, and B is READY for A in G, in the same
round. The epoch bumps on every change of READY. Each side's GO must name the other side's
current epoch, the same latch the MiSTer `front_door.Session` uses today. Nothing else starts a
game. The higher nonce is master, and its nonce is the seed. Both helpers then queue START for
their Saturn's next POLL.

## 5. Flows

**Online.** A switchboard that reaches its helper is in the lobby; nobody presses anything.

```
 newcomer N (helper)            matchmaker room -1               member H, the longest waiter
  STUN; match         -------->  pops H, records "matched N" on H
                      <--------  H's ip:port
  HELLO (first, DH)  ----------------------------------------->  (not yet a candidate: ignored)
                                 <------ status (every 3 s)  ---  "matched N": N is a candidate
  linked N <-> H  <=================== HELLO x3 =================>  wait again (back of the queue)
  wait                                                             INFO lists: H has M1..Mk, N has H
                                                                   H introduces N <-> each Mi
  N <-> M1..Mk linked directly (tokens vouched by H)
```

On a LAN the announce links household members before any matchmaker request.

**Play.** The menu lists everyone; selecting a player opens ASK TO PLAY, and an ask opens ACCEPT /
DECLINE on the other screen by itself. Partners see the pair's games, playable first, the rest dim
with the reason. One pick:

```
 Saturn A    helper A (MiSTer)              helper B (MiSTer or DreamPi)     Saturn B
  PICK(G) ->  want=G stamp s; load_core  -->  INFO want=G s: want=G; load_core if it has G
  (core reloads: OFF, LOADING)                (MiSTer reloads / player puts in G)
  boots G: HELLO -> WELCOME + pending(G, B)   boots G: HELLO -> WELCOME + pending(G, A)
  "STARTING G WITH B"   READY <-> READY, GO latch, START       "STARTING G WITH A"
  POLL -> START, GO -> relay, SIOF agreement, launch G   ...    same on B
```

The pending start waits 5 minutes for both discs; the switchboard waits 90 s for its START (B
cancels). The pick is used up at GO, so returning from the game starts nothing by itself; the
partnership stays until either cancels or leaves.

**Start a game.** Both players are in the same disc's switchboard and picked it.

```
 Saturn A        helper A               helper B         Saturn B
  (pick)     ->   INFO ready_for=B  -->
                                   <--  INFO ready_for=A
                  GO(G,eA,eB,nA)   <->  GO(G,eB,eA,nB)
  POLL       ->   START(B,G,master,seed)        START(...) <- POLL
  GO         ->   GO_ACK, patch A<->B           GO_ACK      <- GO
  ==== raw: today's SIOF agreement, fixed roles, end to end (proves the relay) ====
  launch G                                                    launch G
```

SIOF is kept because it fails in under 25 s on a broken path, before a game hangs. If it fails,
re-attach and return to the menu.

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
- Every screen is the shared panel (`panel/`), drawn on VDP1 as the lobby disc draws it.
- The Dial/Wait calls stay as the no-helper fallback: rows on the panel while no helper answers.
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
| 7 | the lobby (plan of 2026-11-18, step 1): always findable in room -1, mesh introductions, household election, ask/accept, `online` folder lists, one pick starts both, idle/off/loading timers | MiSTer + Mac rig + headless players on the live matchmaker, all on one LAN (one household) | screenshots of the lobby, the ask prompt, OFF during a reset, both in the same game scene; helper logs (matchmaker requests, relay totals) |
| 8 | the shared panel (`panel/`), the lobby disc, back to the lobby (plan step A) | lobby disc on the MiSTer + the Satiator menu (own-libs build) in the Mac rig + a headless player, live matchmaker | side-by-side shots of the two panels; the ask on the lobby disc; both consoles in the same Die Hard scene; the MiSTer helper log's load_core of the lobby disc after the Mac left the game |
| 9 | rooms in the helper, `sbc.c` and the panel (plan step B) | lobby disc on the MiSTer + the Satiator menu in the Mac rig + headless players | the room list on both screens, a public join, a private invite accepted, a host seat swap, a watcher, Bomberman (8 seats) and Die Hard (2) started from the room with no press on the consoles |

## 8. Open questions for the user

1. (Answered 2026-11-17: room `-1`. Games only reach 00-99; the server takes any two-character
   number, and `-1` is outside what a dial string can give.)
2. (Answered 2026-11-01: a newcomer meets only the players its helper has played with. Replaced
   2026-11-18 by the lobby: everyone found is linked, introduced by the helpers they share.)
3. Is claiming one fixed helper dial number (for example `7926`) fine, and should it be proposed
   upstream?
4. Is the DreamPi at `ssh pi` with the real Saturn available for phase 0 and phase 1?
5. Should AT*NL v2 leave the MiSTer daemon once in-band works, or stay alongside it?
